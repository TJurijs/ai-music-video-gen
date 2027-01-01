import json
import math
import os
import traceback
from datetime import datetime
from fastapi import APIRouter, Depends, HTTPException, UploadFile, File
from fastapi.responses import FileResponse, RedirectResponse
from sqlmodel import Session, select, or_, and_
from pydantic import BaseModel, Field
from typing import Optional

from app.database import engine, get_session
from app.models import Scene, SceneAsset, ScenePromptVersion, SceneReference, Song, Project, Character, GenerationJob
from app.config import AssistantModel, DIRECTOR_MAX_SECONDS, FAL_FRAME_AUDIO_ROUTES, settings, VIDEO_MODELS, video_durations, video_uses_audio_input
from app.services import openrouter, pricing
from app.services.image_models import apply_image_settings
from app.services.video_defaults import apply_video_settings
from app.services.end_frame import target_end_frame, extract_anchor, ensure_end_frame_supported
from app.services.media_files import (
    MAX_IMAGE_UPLOAD_BYTES,
    IMAGE_EXTENSIONS,
    MAX_VIDEO_UPLOAD_BYTES,
    VIDEO_EXTENSIONS,
    MediaValidationError,
    remove_storage_file,
    remove_storage_files,
    safe_original_name,
    save_upload_limited,
    upload_destination,
    validate_media_async,
    validated_extension,
)
from app.services.generation_state import release_stale_scene_claim
from app.services.scene_timing import preserve_video_timing, video_timing_matches, active_video_timing_matches
from app.services.scene_planner import PromptValidationError, resolve_story_brief
from app.services.video_capabilities import video_capability_routes


def _record_failed_chat_billing(
    project_id: int,
    job_type: str,
    fallback_cost: float,
    fallback_detail: str,
    error: Exception,
    scene_id: Optional[int] = None,
) -> None:
    """Persist a billed LLM response even when parsing/validation later fails."""
    cost, detail, external_id, request_json = openrouter.consume_chat_billing(
        fallback_cost,
        fallback_detail,
    )
    if not external_id:
        return
    with Session(engine) as billing_db:
        billing_db.add(GenerationJob(
            project_id=project_id,
            scene_id=scene_id,
            job_type=job_type,
            provider=openrouter.chat_provider(request_json),
            status="failed",
            cost_usd=cost,
            cost_detail=f"{detail} · response could not be used",
            external_id=external_id,
            request_json=request_json,
            error=str(error)[:500],
            completed_at=datetime.utcnow(),
        ))
        billing_db.commit()


def _sync_scene_prompt_pointer(scene: Scene, prompt_type: str, text: str | None) -> None:
    """Mirror an active ScenePromptVersion's text onto the matching `Scene.*_prompt`
    convenience field that downstream code (image/video gen) reads directly."""
    if prompt_type == "image":
        scene.image_prompt = text
    elif prompt_type == "video":
        scene.video_prompt = text


def _sync_scene_asset_pointer(scene: Scene, asset_type: str, file_path: str | None) -> None:
    """Mirror an active SceneAsset's file_path onto the matching `Scene.*_path`
    convenience field."""
    if asset_type == "image":
        scene.reference_image_path = file_path
    elif asset_type == "video":
        scene.video_path = file_path


def _detach_scene_jobs(db: Session, scene_ids: list[int]) -> None:
    """Preserve project cost history when scene rows are replaced/deleted."""
    if not scene_ids:
        return
    jobs = db.exec(
        select(GenerationJob).where(GenerationJob.scene_id.in_(scene_ids))
    ).all()
    for job in jobs:
        job.scene_id = None
        db.add(job)


def _ensure_scene_idle(
    scene: Scene,
    db: Session,
    *,
    include_remote_job: bool = True,
) -> None:
    release_stale_scene_claim(scene, db)
    if scene.generation_run_id or scene.status in ("generating_image", "generating_video"):
        raise HTTPException(
            409,
            "Scene generation is queued or running. Stop it and wait for the "
            "scene to settle before changing its inputs or assets.",
        )
    if include_remote_job:
        remote = db.exec(
            select(GenerationJob)
            .where(
                GenerationJob.scene_id == scene.id,
                GenerationJob.job_type == "video",
                GenerationJob.status == "running",
                or_(GenerationJob.external_id.isnot(None), and_(
                    GenerationJob.provider == "fal", GenerationJob.request_json.isnot(None),
                )),
            )
            .order_by(GenerationJob.id.desc())
        ).first()
        if remote:
            raise HTTPException(
                409,
                f"Provider job {remote.external_id or remote.id} is still active. Retry the "
                "scene to reconcile that job before deleting or replacing it.",
            )


def _refresh_scene_last_frame(scene: Scene, video_path: str | None) -> bool:
    """Keep the chain anchor synchronized with the active video variant."""
    previous_path = scene.extracted_last_frame_path
    if not video_path or not os.path.isfile(video_path):
        remove_storage_file(previous_path)
        scene.extracted_last_frame_path = None
        return False

    from app.services.generation_service import _extract_last_frame
    from app.services.scene_timing import chain_frame_count

    destination = os.path.join(
        settings.storage_dir,
        str(scene.project_id),
        "extracted",
        f"scene_{scene.order}_last.jpg",
    )
    if _extract_last_frame(video_path, destination, chain_frame_count(scene)):
        scene.extracted_last_frame_path = destination
        return True
    remove_storage_file(destination)
    if previous_path and previous_path != destination:
        remove_storage_file(previous_path)
    scene.extracted_last_frame_path = None
    return False


def _save_prompt_version(
    db: Session, scene: Scene, prompt_type: str, text: str,
    source: str, cost_usd: float = 0.0,
) -> Optional[ScenePromptVersion]:
    """Save a new prompt version, mark it active, deactivate prior ones,
    and update the Scene's compat field (image_prompt or video_prompt) so
    downstream code that reads scene.image_prompt etc. picks up the change.

    Skips writing a version when text is empty or unchanged from the active.
    """
    from app.services.versioning import make_active
    if not (text or "").strip():
        return None
    if prompt_type not in ("image", "video"):
        return None

    # Skip if identical to current active version (no spurious history rows)
    current = db.exec(
        select(ScenePromptVersion).where(
            ScenePromptVersion.scene_id == scene.id,
            ScenePromptVersion.prompt_type == prompt_type,
            ScenePromptVersion.is_active == True,  # noqa: E712
        )
    ).first()
    if current and current.text.strip() == text.strip() and current.source == source:
        return current

    version = ScenePromptVersion(
        scene_id=scene.id,
        prompt_type=prompt_type,
        text=text,
        source=source,
        cost_usd=cost_usd,
    )
    make_active(
        db,
        target=version,
        siblings_filter=[
            ScenePromptVersion.scene_id == scene.id,
            ScenePromptVersion.prompt_type == prompt_type,
        ],
        on_active_change=lambda v: (
            _sync_scene_prompt_pointer(scene, prompt_type, v.text),
            db.add(scene),
        ),
    )
    db.commit()
    db.refresh(version)
    return version


def _prompt_version_to_dict(v: ScenePromptVersion) -> dict:
    return {
        "id": v.id,
        "scene_id": v.scene_id,
        "prompt_type": v.prompt_type,
        "text": v.text,
        "source": v.source,
        "cost_usd": v.cost_usd,
        "is_active": v.is_active,
        "created_at": v.created_at.isoformat() if v.created_at else None,
    }

router = APIRouter()


class SceneCreate(BaseModel):
    project_id: int
    order: int
    audio_start: float
    audio_end: float
    description: Optional[str] = None
    video_prompt: Optional[str] = None
    image_prompt: Optional[str] = None
    video_model: str = "happywan"
    image_model: str = "nano-banana-3"
    resolution: str = "720p"
    align_to_beats: bool = True
    audio_sync_enabled: bool = False
    video_reference_mode: str = "frame"
    chain_from_prev: bool = False
    lyrics_segment: Optional[str] = None


class KlingElementSelection(BaseModel):
    character_id: int
    frontal_asset_id: int
    reference_asset_ids: list[int] = Field(min_length=1, max_length=3)


class SceneUpdate(BaseModel):
    kling_elements: Optional[list[KlingElementSelection]] = Field(default=None, max_length=3)
    image_model_override: Optional[bool] = None
    video_model_override: Optional[bool] = None
    order: Optional[int] = None
    audio_start: Optional[float] = None
    audio_end: Optional[float] = None
    description: Optional[str] = None
    video_prompt: Optional[str] = None
    image_prompt: Optional[str] = None
    video_model: Optional[str] = None
    image_model: Optional[str] = None
    resolution: Optional[str] = None
    align_to_beats: Optional[bool] = None
    audio_sync_enabled: Optional[bool] = None
    video_reference_mode: Optional[str] = None
    lyrics_segment: Optional[str] = None
    chain_from_prev: Optional[bool] = None


class SceneTimingUpdate(BaseModel):
    kling_elements: Optional[list[KlingElementSelection]] = Field(default=None, max_length=3)
    image_model: Optional[str] = None
    image_model_override: Optional[bool] = None
    video_model_override: Optional[bool] = None
    video_reference_mode: Optional[str] = None
    chain_from_prev: Optional[bool] = None
    duration: float = Field(gt=0, le=DIRECTOR_MAX_SECONDS, allow_inf_nan=False)
    video_model: Optional[str] = None
    resolution: Optional[str] = None
    audio_sync_enabled: Optional[bool] = None


class EndFrameUpdate(BaseModel):
    source_scene_id: Optional[int] = None


class ExpandPromptsRequest(BaseModel):
    llm_model: Optional[AssistantModel] = None


class GenerateBatchRequest(BaseModel):
    timing_mode: str = Field(default="fixed", pattern="^(fixed|adaptive)$")
    video_reference_mode: str = Field(default="frame", pattern="^(frame|character)$")
    chain_scenes: bool = False
    video_model: Optional[str] = None
    resolution: Optional[str] = None
    audio_sync_enabled: Optional[bool] = None
    plan_token: Optional[str] = Field(default=None, max_length=100)
    project_id: int
    song_id: int
    target_scene_duration: int = Field(default=8, ge=1, le=DIRECTOR_MAX_SECONDS)
    llm_model: Optional[AssistantModel] = None
    story_seed: Optional[str] = None
    # Where in the global scene list this batch fills. Frontend starts at 0
    # and increments by `batch_size` until `has_more=False`. First batch
    # (start_index=0) wipes any existing scenes; subsequent batches append.
    start_index: int = 0
    batch_size: int = 3


@router.get("")
def list_scenes(project_id: int, db: Session = Depends(get_session)):
    scenes = db.exec(
        select(Scene)
        .where(Scene.project_id == project_id)
        .order_by(Scene.order)
    ).all()
    return _scenes_with_urls(scenes, db)


@router.post("", status_code=201)
def create_scene(data: SceneCreate, db: Session = Depends(get_session)):
    project = db.get(Project, data.project_id)
    if not project:
        raise HTTPException(404, "Project not found")
    values = data.model_dump()
    if "video_model" not in data.model_fields_set:
        values["video_model"] = project.default_video_model
    if "resolution" not in data.model_fields_set:
        values["resolution"] = project.default_video_resolution
    scene = Scene(**values)
    payload = {"image_model": data.image_model} if "image_model" in data.model_fields_set else {"image_model_override": False}
    apply_image_settings(scene, payload, db)
    explicit_video = {key: getattr(data, key) for key in ("video_model", "resolution", "audio_sync_enabled", "video_reference_mode") if key in data.model_fields_set}
    payload.update(explicit_video or {"video_model_override": False})
    apply_video_settings(scene, payload, db)
    _validate_video_settings(scene, payload, db)
    if data.chain_from_prev:
        previous = db.exec(select(Scene).where(
            Scene.project_id == data.project_id, Scene.order == data.order - 1
        )).first()
        if not previous or data.video_reference_mode == "character":
            raise HTTPException(400, "Chaining needs a previous scene and a first-frame input.")
    for key, value in payload.items():
        setattr(scene, key, value)
    if data.lyrics_segment is None:
        scene.lyrics_segment = _scene_lyrics(db, scene)
    db.add(scene)
    db.flush()
    for prompt_type, prompt in (("image", data.image_prompt), ("video", data.video_prompt)):
        if prompt:
            _save_prompt_version(db, scene, prompt_type, prompt, source="manual")
    db.commit()
    db.refresh(scene)
    return scene


def _scene_lyrics(db: Session, scene: Scene) -> str | None:
    """Keep the saved words aligned for manual additions and boundary edits."""
    from app.services.audio_analysis import words_in_range
    song = db.exec(select(Song).where(Song.project_id == scene.project_id)).first()
    if song and song.transcription_json:
        try:
            return words_in_range(json.loads(song.transcription_json), scene.audio_start, scene.audio_end)
        except (ValueError, KeyError, TypeError, AttributeError):
            pass
    return scene.lyrics_segment


@router.get("/{scene_id}")
def get_scene(scene_id: int, db: Session = Depends(get_session)):
    scene = db.get(Scene, scene_id)
    if not scene:
        raise HTTPException(404, "Scene not found")
    return _scene_with_urls(scene, db)


def _validate_video_settings(scene: Scene, payload: dict, db: Session, *, project_override=None):
    if "kling_elements" in payload:
        from app.services.kling_elements import resolve_elements
        bindings = payload.pop("kling_elements")
        try:
            resolve_elements(scene, db, bindings, config=VIDEO_MODELS.get(payload.get("video_model", scene.video_model), {}))
        except RuntimeError as exc:
            raise HTTPException(400, str(exc)) from exc
        payload["kling_elements_json"] = json.dumps(bindings)
    if "video_reference_mode" in payload and payload["video_reference_mode"] not in ("frame", "character"):
        raise HTTPException(400, "video_reference_mode must be 'frame' or 'character'")
    if payload.get("video_reference_mode") == "character":
        payload["chain_from_prev"] = False
    selected_cfg = VIDEO_MODELS.get(payload.get("video_model", scene.video_model), {})
    if selected_cfg.get("fal_kling_mode"):
        payload["video_reference_mode"] = "frame"
    if "video_model" in payload and not selected_cfg.get("supports_reference_images"):
        payload["video_reference_mode"] = "frame"
    if {"video_model", "audio_sync_enabled", "video_reference_mode", "chain_from_prev", "video_model_override"}.intersection(payload):
        try:
            target_end_frame(scene.model_copy(update=payload), selected_cfg)
        except RuntimeError as exc:
            raise HTTPException(400, str(exc)) from exc
    if {"video_model", "audio_sync_enabled", "resolution", "audio_start", "audio_end"}.intersection(payload):
        proposed_model = payload.get("video_model", scene.video_model)
        selected_cfg = VIDEO_MODELS.get(proposed_model)
        if not selected_cfg:
            raise HTTPException(400, f"Unknown video model: {proposed_model}")
        proposed_start = float(payload.get("audio_start", scene.audio_start))
        proposed_end = float(payload.get("audio_end", scene.audio_end))
        if not math.isfinite(proposed_start) or not math.isfinite(proposed_end) or proposed_start < 0 or proposed_end <= proposed_start:
            raise HTTPException(400, "Scene timing must have a non-negative start and an end after its start.")
        proposed_duration = int(round(proposed_end - proposed_start))
        requested_audio = payload.get("audio_sync_enabled", scene.audio_sync_enabled)
        if selected_cfg.get("requires_audio_input"):
            if payload.get("audio_sync_enabled") is False:
                raise HTTPException(400, f"{selected_cfg['name']} requires song sync. Choose another model to turn it off.")
            payload["audio_sync_enabled"] = True
        elif not selected_cfg.get("supports_audio_input"):
            if payload.get("audio_sync_enabled") is True:
                raise HTTPException(400, f"{selected_cfg['name']} does not support song sync.")
            payload["audio_sync_enabled"] = False
            requested_audio = False
        audio_active = video_uses_audio_input(selected_cfg, requested_audio)
        supported = video_durations(selected_cfg, audio_active)
        if proposed_duration not in supported:
            supported_label = (
                f"{supported[0]}–{supported[-1]}s"
                if len(supported) > 20 and supported == list(range(supported[0], supported[-1] + 1))
                else ", ".join(f"{value}s" for value in supported)
            )
            raise HTTPException(
                400,
                f"{selected_cfg.get('name', proposed_model)} cannot render this "
                f"{proposed_duration}s scene. Supported durations: {supported_label}. "
                "Choose a compatible model or change the scene length.",
            )
        resolutions = (selected_cfg.get("audio_resolutions") if audio_active else None) or selected_cfg.get("resolutions", [])
        proposed_resolution = payload.get("resolution", scene.resolution)
        if proposed_resolution not in resolutions:
            raise HTTPException(400, f"{selected_cfg['name']} supports {', '.join(resolutions)} in this mode. Choose a supported resolution.")
        project = project_override or db.get(Project, scene.project_id)
        aspects = (selected_cfg.get("audio_aspects") if audio_active else None) or selected_cfg.get("aspects", [])
        if project and project.aspect_ratio not in aspects:
            raise HTTPException(400, f"{selected_cfg['name']} does not support the project's {project.aspect_ratio} aspect ratio.")


@router.patch("/{scene_id}")
def update_scene(scene_id: int, data: SceneUpdate, db: Session = Depends(get_session)):
    scene = db.get(Scene, scene_id)
    if not scene:
        raise HTTPException(404, "Scene not found")
    payload = data.model_dump(exclude_none=True)
    generation_inputs = {
        "audio_start", "audio_end", "description", "video_prompt",
        "image_prompt", "video_model", "image_model", "resolution",
        "image_model_override",
        "video_model_override",
        "audio_sync_enabled", "video_reference_mode", "chain_from_prev",
        "kling_elements",
    }
    if generation_inputs.intersection(payload):
        _ensure_scene_idle(scene, db)
    apply_image_settings(scene, payload, db)
    apply_video_settings(scene, payload, db)
    _validate_video_settings(scene, payload, db)
    boundary_changed = any(key in payload and abs(payload[key] - getattr(scene, key)) > 0.001 for key in ("audio_start", "audio_end"))
    if boundary_changed:
        _ensure_no_saved_video_job(db, [scene.id])
        preserve_video_timing(db, scene)

    # If user manually edited a prompt, save it as a "manual" version.
    # Pop these out of the payload and handle via _save_prompt_version so
    # versioning stays consistent.
    new_image_prompt = payload.pop("image_prompt", None)
    new_video_prompt = payload.pop("video_prompt", None)

    for k, v in payload.items():
        setattr(scene, k, v)

    if new_image_prompt is not None:
        _save_prompt_version(db, scene, "image", new_image_prompt, source="manual")
    if new_video_prompt is not None:
        _save_prompt_version(db, scene, "video", new_video_prompt, source="manual")
    # Existing successful variants remain valid when prompts/models change;
    # their metadata records what produced them. Timing edits are different:
    # they change clip length and song alignment, so require a new render.
    prompts_changed = new_image_prompt is not None or new_video_prompt is not None
    if prompts_changed or "video_model" in payload:
        if scene.status == "error" and scene.video_path and os.path.exists(scene.video_path):
            scene.status = "done"
    if boundary_changed:
        scene.extracted_last_frame_path = None
        if scene.video_path and os.path.exists(scene.video_path):
            scene.status = "image_ready" if scene.reference_image_path else "pending"
            scene.error_message = (
                "Scene timing changed. Regenerate the video before assembly."
            )
        elif scene.status in ("done", "error"):
            scene.status = "pending"

    # If audio_start/audio_end moved, recompute lyrics_segment from word
    # timestamps so the planner-side prompts and AI Expand always see the
    # actual lyrics that play during this scene.
    if boundary_changed:
        scene.lyrics_segment = _scene_lyrics(db, scene)

    db.add(scene)
    db.commit()
    db.refresh(scene)
    return _scene_with_urls(scene, db)


def _ensure_no_saved_video_job(db, scene_ids):
    pending = db.exec(select(GenerationJob).where(
        GenerationJob.scene_id.in_(scene_ids), GenerationJob.job_type == "video",
        GenerationJob.status == "running",
    )).first()
    if pending:
        raise HTTPException(409, "A scene has a saved video job awaiting recovery. Resume or cancel it before changing timing.")
    scenes = db.exec(select(Scene).where(Scene.id.in_(scene_ids))).all()
    project_ids = list({scene.project_id for scene in scenes})
    assembly = db.exec(select(GenerationJob).where(GenerationJob.project_id.in_(project_ids),
        GenerationJob.job_type == "assembly", GenerationJob.status == "running")).first()
    if assembly:
        raise HTTPException(409, "Wait for the current assembly to finish before changing scene timing.")


@router.post("/{scene_id}/end-frame")
def set_end_frame(scene_id: int, data: EndFrameUpdate, db: Session = Depends(get_session)):
    """Pin a same-project video's exact opening pixels as this shot's end target."""
    destination = None
    try:
        scene = db.get(Scene, scene_id)
        if not scene:
            raise HTTPException(404, "Scene not found")
        _ensure_scene_idle(scene, db, include_remote_job=True)
        if data.source_scene_id is None:
            scene.target_end_frame_path = None
            scene.target_end_frame_source_scene_id = None
        else:
            source = db.get(Scene, data.source_scene_id)
            if not source or source.project_id != scene.project_id:
                raise HTTPException(404, "Source scene must belong to this project")
            if not source.video_path or not active_video_timing_matches(db, source):
                raise HTTPException(400, "Source scene needs an active video for its current timing")
            destination = upload_destination(scene.project_id, "extracted", f"scene_{scene.id}_end_target", "png")
            config = VIDEO_MODELS.get(scene.video_model, {})
            ensure_end_frame_supported(scene, config)
            extract_anchor(source.video_path, destination)
            target_end_frame(scene.model_copy(update={"target_end_frame_path": destination}), config)
            scene.target_end_frame_path = destination
            scene.target_end_frame_source_scene_id = source.id
        db.add(scene)
        db.commit()
        db.refresh(scene)
        return _scene_with_urls(scene, db)
    except HTTPException:
        raise
    except RuntimeError as exc:
        db.rollback()
        remove_storage_file(destination)
        raise HTTPException(400, str(exc)) from exc
    except Exception as exc:
        db.rollback()
        remove_storage_file(destination)
        traceback.print_exc()
        raise HTTPException(500, f"End-frame setup failed ({type(exc).__name__}: {str(exc)[:300]})") from exc


@router.post("/{scene_id}/timing")
def update_scene_timing(scene_id: int, data: SceneTimingUpdate, db: Session = Depends(get_session)):
    """Change one scene's length and shift following song windows atomically."""
    try:
        scene = db.get(Scene, scene_id)
        if not scene:
            raise HTTPException(404, "Scene not found")
        following = db.exec(select(Scene).where(Scene.project_id == scene.project_id,
            Scene.order > scene.order).order_by(Scene.order)).all()
        delta = data.duration - (scene.audio_end - scene.audio_start)
        changed = abs(delta) > 0.001
        affected = [scene, *following] if changed else [scene]
        for item in affected:
            _ensure_scene_idle(item, db)
        if changed:
            _ensure_no_saved_video_job(db, [item.id for item in affected])
            previous_end = scene.audio_end
            for item in following:
                if abs(item.audio_start - previous_end) > 0.01:
                    raise HTTPException(409, "The timeline already has a gap or overlap. Fix it before shifting scene lengths.")
                previous_end = item.audio_end
        payload = data.model_dump(exclude_none=True, exclude={"duration"})
        apply_image_settings(scene, payload, db)
        apply_video_settings(scene, payload, db)
        payload["audio_end"] = scene.audio_start + data.duration
        _validate_video_settings(scene, payload, db)
        if changed and abs(data.duration - round(data.duration)) > 0.001:
            raise HTTPException(400, "Choose an exact supported whole-second generation length.")
        song = db.exec(select(Song).where(Song.project_id == scene.project_id)).first()
        words = None
        if song and song.transcription_json:
            try:
                words = json.loads(song.transcription_json)
            except (ValueError, TypeError):
                pass
        for item in affected:
            if changed:
                preserve_video_timing(db, item)
            if item.id == scene_id:
                for key, value in payload.items():
                    setattr(item, key, value)
                if not VIDEO_MODELS[item.video_model].get("supports_reference_images"):
                    item.video_reference_mode = "frame"
            else:
                item.audio_start += delta
                item.audio_end += delta
            if changed:
                item.extracted_last_frame_path = None
                item.status = "image_ready" if item.reference_image_path else "pending"
                item.error_message = "Scene timing changed. Review the prompt and regenerate this video before assembly. Previous versions are preserved."
                if words is not None:
                    from app.services.audio_analysis import words_in_range
                    item.lyrics_segment = words_in_range(words, item.audio_start, item.audio_end)
            db.add(item)
        db.commit()
        return {"scenes": _scenes_with_urls(affected, db), "shifted_scenes": len(following) if changed else 0}
    except HTTPException:
        db.rollback()
        raise
    except Exception as exc:
        db.rollback()
        traceback.print_exc()
        raise HTTPException(500, f"Could not update scene timing ({type(exc).__name__}).") from exc


@router.delete("/{scene_id}", status_code=204)
def delete_scene(scene_id: int, db: Session = Depends(get_session)):
    """Delete a scene and everything attached to it.

    Cascade (handled by SQLModel relationships in `models.py`):
      - SceneAsset rows + on-disk files referenced by them
      - ScenePromptVersion rows (full prompt history for this scene)

    GenerationJob rows are intentionally LEFT in place — they reference
    scene_id but are owned by the project, so per-scene cost history stays
    visible in the project-level breakdown even after a scene is deleted.

    Chain cleanup: if the NEXT scene (order+1) had `chain_from_prev=True`
    pointing at this one, we clear that flag. Otherwise we'd leave a
    dangling link — scene N+1 would think it's chained to a now-deleted
    scene, the chain badge would show "#N" as its source even though N is
    gone, and video gen would fail at the "where's the extracted last
    frame?" check. Clearing the flag keeps the next scene intact (the user
    might still want it) but as a standalone scene that uses its own
    first_frame.
    """
    scene = db.get(Scene, scene_id)
    if not scene:
        raise HTTPException(404, "Scene not found")
    _ensure_scene_idle(scene, db, include_remote_job=True)
    file_paths = [asset.file_path for asset in scene.assets]
    file_paths.extend([
        scene.reference_image_path,
        scene.video_path,
        scene.extracted_last_frame_path,
    ])
    # Find scene N+1 BEFORE deleting N — once N is gone, the FK lookup
    # by order is the only way to find the orphan-link candidate.
    next_scene = db.exec(select(Scene).where(
        Scene.project_id == scene.project_id,
        Scene.order == scene.order + 1,
    )).first()
    if next_scene and next_scene.chain_from_prev:
        next_scene.chain_from_prev = False
        db.add(next_scene)
    _detach_scene_jobs(db, [scene.id])
    db.delete(scene)
    db.commit()
    remove_storage_files(file_paths)


@router.delete("", status_code=200)
def delete_all_scenes(project_id: int, db: Session = Depends(get_session)):
    """Delete every scene and its managed files while preserving project jobs."""
    project = db.get(Project, project_id)
    if not project:
        raise HTTPException(404, "Project not found")
    scenes = db.exec(select(Scene).where(Scene.project_id == project_id)).all()
    for scene in scenes:
        _ensure_scene_idle(scene, db, include_remote_job=True)
    file_paths: list[str | None] = []
    for scene in scenes:
        file_paths.extend(asset.file_path for asset in scene.assets)
        file_paths.extend([
            scene.reference_image_path,
            scene.video_path,
            scene.extracted_last_frame_path,
        ])
    count = len(scenes)
    _detach_scene_jobs(db, [scene.id for scene in scenes if scene.id is not None])
    for s in scenes:
        db.delete(s)
    db.commit()
    remove_storage_files(file_paths)
    return {"deleted": count}


def _planning_video_settings(req, project, db, duration=None):
    key = req.video_model or project.default_video_model
    config = VIDEO_MODELS.get(key)
    if not config or config.get("available") is False:
        raise HTTPException(400, "Choose an available video model before planning scenes.")
    if req.audio_sync_enabled and not config.get("supports_audio_input"):
        raise HTTPException(400, "This video model does not accept an audio reference. Turn it off or choose another model before planning.")
    audio = video_uses_audio_input(config, bool(req.audio_sync_enabled))
    if audio and req.video_reference_mode == "character":
        raise HTTPException(400, "Choose the song reference mode to plan with audio.")
    mode = "audio" if audio else req.video_reference_mode
    route = next((r for r in video_capability_routes(config) if r["mode"] == mode), None)
    if not route or not route["durations"]:
        raise HTTPException(400, "This video model does not support the selected inputs.")
    if req.chain_scenes and not route["firstFrame"]:
        raise HTTPException(400, "Choose a mode with first-frame support to chain scenes.")
    if req.chain_scenes:
        route = {**route, "continuity": "Each scene after the first will use the previous video's final frame. Continue the same camera movement and action from that composition."}
    if config.get("audio_input_mode") == "h3_director":
        route = {**route, "motionScript": (
            "For a long take, write a concise opening video prompt and append [DIRECTOR TIMELINE] on its own line. "
            "Use 1–62 short lines after it, each starting with an increasing whole-second offset relative to THIS clip, "
            "e.g. 8s The camera settles. Keep every offset below the clip length. Carry forward each changed state. "
            "Do not repeat previous actions or reintroduce departed subjects. No other sections after the timeline."
        )}
    resolution = req.resolution or (project.default_video_resolution if project.default_video_resolution in route["resolutions"] else route["resolutions"][0])
    candidate = Scene(project_id=project.id, order=1, audio_start=0, audio_end=duration or route["durations"][0])
    values = {"video_model": key, "resolution": resolution, "audio_sync_enabled": audio, "video_reference_mode": req.video_reference_mode}
    _validate_video_settings(candidate, values, db)
    return key, resolution, audio, route


async def _generate_adaptive_batch(req, db):
    """Same batch endpoint; the first response also pins its full-song outline."""
    from uuid import uuid4
    from app.services import scene_planner
    from app.services.adaptive_planning import plan_adaptive_opening, validate_timeline, validate_batch, song_signature
    from app.services.audio_analysis import words_in_range
    project = db.get(Project, req.project_id)
    song = db.get(Song, req.song_id)
    if not project or not song or song.project_id != req.project_id:
        raise HTTPException(404, "Song not found in this project")
    if song.status != "ready" or not song.duration or not math.isfinite(song.duration) or song.duration <= 0:
        raise HTTPException(400, "Analyze the song before planning its scene lengths.")
    key, resolution, audio, route = _planning_video_settings(req, project, db)
    cast = db.exec(select(Character).where(Character.project_id == project.id).order_by(Character.id)).all()
    existing = db.exec(select(Scene).where(Scene.project_id == project.id).order_by(Scene.order)).all()
    for scene in existing:
        _ensure_scene_idle(scene, db, include_remote_job=True)
    signature = song_signature(song)
    settings_snapshot = {"video_model": key, "resolution": resolution, "audio_sync_enabled": audio,
                         "song_signature": signature, "preferred_length": req.target_scene_duration,
                         "video_reference_mode": req.video_reference_mode, "chain_scenes": req.chain_scenes,
                         "brief": resolve_story_brief(req.story_seed, project.story_seed, project.description),
                         "style": project.style or "", "aspect_ratio": project.aspect_ratio,
                         "cast": [{"id": c.id, "name": c.name, "description": c.description} for c in cast]}
    replay = bool(req.plan_token and req.plan_token == project.scene_plan_token)
    starting = req.start_index == 0 and not replay
    if not starting:
        try:
            saved = json.loads(project.scene_timing_plan_json or "null")
        except ValueError:
            saved = None
        if not isinstance(saved, dict) or project.scene_length_mode != "adaptive":
            raise HTTPException(409, "No saved variable-length outline exists. Start a new scene plan.")
        # Outlines saved before the mode picker always planned independent frame shots.
        saved.setdefault("video_reference_mode", "frame")
        saved.setdefault("chain_scenes", False)
        if req.plan_token and req.plan_token != project.scene_plan_token:
            raise HTTPException(409, "The saved plan belongs to another planning run. Refresh before continuing.")
        if any(saved.get(name) != value for name, value in settings_snapshot.items()) or (project.default_video_model, project.default_video_resolution) != (key, resolution):
            raise HTTPException(409, "The planning model, quality, song, pacing or creative direction changed. Restore the saved settings and brief to continue, or start a new plan.")
        outline = saved["outline"]
        windows = validate_timeline(outline, song.duration, route["durations"])
        prefix = [s for s in existing if s.order <= req.start_index]
        if len(prefix) != req.start_index or any(s.order != i + 1 or (s.audio_start, s.audio_end) != windows[i] for i, s in enumerate(prefix)):
            raise HTTPException(409, "The saved scene prefix no longer matches this timing outline. Start a new plan after manual timing edits.")
        batch_windows = windows[req.start_index:req.start_index + req.batch_size]
        target = [s for s in existing if req.start_index < s.order <= req.start_index + len(batch_windows)]
        if target:
            if len(target) != len(batch_windows) or any((s.audio_start, s.audio_end) != batch_windows[i] for i, s in enumerate(target)):
                raise HTTPException(409, "This batch is incomplete or its timing changed. Review the saved scenes before continuing.")
            return _planning_batch_result(target, req.start_index, len(windows), db)
        if not batch_windows:
            return _planning_batch_result([], req.start_index, len(windows), db)
        if any(s.order > req.start_index for s in existing):
            raise HTTPException(409, "The plan has missing scenes before a later saved scene. Review the timeline before continuing.")
        def parsed(value, fallback):
            try:
                return json.loads(value or "null") or fallback
            except (TypeError, ValueError):
                return fallback
        scenes = await scene_planner.plan_scene_batch(
            title=song.title, artist=song.artist or "", style=project.style or "", aspect_ratio=project.aspect_ratio,
            bpm=song.bpm or 120, key=song.key or "C", sections=parsed(song.sections_json, []), beats=parsed(song.beats_json, []),
            words=parsed(song.transcription_json, []), characters=[{"name": c.name, "description": c.description} for c in cast],
            target_scene_duration=req.target_scene_duration, duration=song.duration,
            llm_model=req.llm_model or settings.default_llm_model,
            story_seed=resolve_story_brief(req.story_seed, project.story_seed, project.description),
            theme_analysis=parsed(song.theme_analysis, {}), full_lyrics=song.lyrics,
            previous_scenes=[{"order": s.order, "audio_start": s.audio_start, "audio_end": s.audio_end,
                              "description": s.description, "image_prompt": s.image_prompt, "video_prompt": s.video_prompt} for s in prefix],
            batch_windows=batch_windows, batch_start_index=req.start_index, total_scenes=len(windows),
            timing_outline=outline, video_contract=route,
        )
        validate_batch(scenes, batch_windows, req.start_index)
    else:
        outline, windows, scenes = await plan_adaptive_opening(
            song=song, project=project, characters=cast,
            brief=resolve_story_brief(req.story_seed, project.story_seed, project.description),
            preferred_length=req.target_scene_duration, route=route, batch_size=req.batch_size,
            llm_model=req.llm_model or settings.default_llm_model,
        )
        # Validate at the persistence boundary too; tests and future adapters
        # cannot bypass model limits or erase a plan with malformed prompts.
        windows = validate_timeline(outline, song.duration, route["durations"])
        batch_windows = windows[:req.batch_size]
        validate_batch(scenes, batch_windows, 0)

    removed = []
    if starting:
        _detach_scene_jobs(db, [s.id for s in existing])
        for scene in existing:
            removed.extend([scene.reference_image_path, scene.video_path, scene.extracted_last_frame_path, scene.target_end_frame_path])
            removed.extend(a.file_path for a in scene.assets)
            db.delete(scene)
        db.flush()
        project.scene_timing_plan_json = json.dumps({**settings_snapshot, "outline": outline}, ensure_ascii=False)
        project.scene_length_mode = "adaptive"
        project.scene_plan_token = req.plan_token or uuid4().hex
        project.target_scene_duration = req.target_scene_duration
        project.default_video_model, project.default_video_resolution = key, resolution
        if req.story_seed is not None:
            project.story_seed = req.story_seed.strip()
        db.add(project)
    try:
        words = json.loads(song.transcription_json or "[]")
    except (TypeError, ValueError):
        words = []
    created = []
    for index, item in enumerate(scenes):
        start, end = batch_windows[index]
        scene = Scene(project_id=project.id, order=req.start_index + index + 1, audio_start=start, audio_end=end,
                      description=item["description"], video_model=key, image_model=project.default_image_model,
                      video_reference_mode=req.video_reference_mode, chain_from_prev=req.chain_scenes and req.start_index + index > 0,
                      resolution=resolution, audio_sync_enabled=audio, prompts_expanded=True,
                      lyrics_segment=words_in_range(words, start, end) if words else "")
        db.add(scene); db.flush()
        _save_prompt_version(db, scene, "image", item["image_prompt"], source="plan")
        _save_prompt_version(db, scene, "video", item["video_prompt"], source="plan")
        created.append(scene)
    cost, detail = pricing.llm_plan_cost()
    cost, detail, external_id, request_json = openrouter.consume_chat_billing(cost, detail)
    db.add(GenerationJob(project_id=project.id, job_type="llm_plan", provider=openrouter.chat_provider(request_json), status="completed",
                         cost_usd=cost, cost_detail=f"{detail} · variable-length batch ({len(created)} scenes)",
                         external_id=external_id, request_json=request_json, completed_at=datetime.utcnow()))
    db.commit()
    remove_storage_files(removed)
    return _planning_batch_result(created, req.start_index, len(windows), db)


def _planning_batch_result(scenes, start, total, db):
    next_index = min(total, start + len(scenes))
    return {"batch_scenes": [_scene_with_urls(s, db) for s in scenes], "scenes_so_far": next_index,
            "total_planned": total, "has_more": next_index < total,
            "next_start_index": next_index if next_index < total else None}


@router.post("/generate-batch")
async def generate_scene_batch(req: GenerateBatchRequest, db: Session = Depends(get_session)):
    from app.services.planning_admission import planning_admission
    with planning_admission(db, req.project_id):
        return await _generate_scene_batch_impl(req, db)


async def _generate_scene_batch_impl(req: GenerateBatchRequest, db: Session):
    """Plan + expand a batch of scenes in a single short LLM call.

    Flow (orchestrated by the frontend):
      - First call (start_index=0): deletes any existing scenes, computes the
        full scene-window list from song duration, plans the first batch_size
        scenes. Persists `total_scenes` + `windows` implicitly via the scenes
        themselves (audio_start / audio_end).
      - Subsequent calls (start_index=3, 6, ...): fetches scenes generated so
        far, passes them as continuity context, plans the next batch_size
        scenes with the matching audio windows.
      - Returns has_more=False on the final batch.

    Each call is short (~5-10s for the LLM round-trip + tiny DB writes), so
    the frontend's connection-blip retry logic rarely needs to kick in, and
    the UI sees scenes appear progressively after every batch.
    """
    try:
        if req.start_index < 0:
            raise HTTPException(400, "start_index must be zero or greater")
        if req.batch_size < 1 or req.batch_size > 10:
            raise HTTPException(400, "batch_size must be between 1 and 10")
        if req.timing_mode == "adaptive":
            return await _generate_adaptive_batch(req, db)
        song = db.get(Song, req.song_id)
        if not song or song.project_id != req.project_id:
            raise HTTPException(404, "Song not found in this project")
        if song.status != "ready":
            raise HTTPException(400, "Song not analyzed yet — wait for status: ready")
        project = db.get(Project, req.project_id)
        if not project:
            raise HTTPException(404, "Project not found")
        if req.start_index == 0:
            existing_plan = db.exec(
                select(Scene).where(Scene.project_id == req.project_id)
            ).all()
            for existing_scene in existing_plan:
                _ensure_scene_idle(
                    existing_scene,
                    db,
                    include_remote_job=True,
                )

        # Persist the seed on first batch so AI tools (and the user, on next
        # reload) inherit the same direction.
        if req.start_index == 0 and req.story_seed is not None:
            project.story_seed = req.story_seed.strip()
            db.add(project)

        characters = db.exec(
            select(Character).where(Character.project_id == req.project_id)
        ).all()
        try:
            beats = json.loads(song.beats_json or "[]")
        except Exception:
            beats = []
        try:
            sections = json.loads(song.sections_json or "[]")
        except Exception:
            sections = []
        try:
            words = json.loads(song.transcription_json or "[]")
        except Exception:
            words = []
        try:
            theme_analysis = json.loads(song.theme_analysis or "{}")
        except Exception:
            theme_analysis = {}

        from app.services.scene_planner import plan_scene_batch, compute_scene_windows
        # Reject incompatible defaults before paying for a planning response.
        # The requested scene length is never shortened to fit a model.
        selected_key, selected_resolution, selected_audio, selected_route = _planning_video_settings(req, project, db, req.target_scene_duration)
        if req.start_index > 0 and (project.scene_length_mode == "adaptive" or (selected_key, selected_resolution) != (project.default_video_model, project.default_video_resolution)):
            raise HTTPException(409, "Planning mode, model or quality changed. Continue with the saved planning settings or start a new plan.")
        try:
            windows = compute_scene_windows(song.duration or 0, req.target_scene_duration,
                                            max_duration=max(selected_route["durations"]))
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        if req.start_index == 0:
            project.target_scene_duration = req.target_scene_duration
            db.add(project)
        elif (project.target_scene_duration is not None
                and project.target_scene_duration != req.target_scene_duration):
            raise HTTPException(409, "Scene length changed. Start a new plan to use the new length.")
        total_scenes = len(windows)

        if req.start_index >= total_scenes:
            return {"batch_scenes": [], "scenes_so_far": total_scenes,
                    "total_planned": total_scenes, "has_more": False}

        # First batch wipes any existing scenes so the user gets a clean
        # plan (this matches `replace_existing=true` on the old auto-plan).
        # Keep the old plan intact while the replacement LLM call is running.
        # A replacement also starts with a clean continuity context.
        previous_scenes_raw = [] if req.start_index == 0 else db.exec(
            select(Scene).where(Scene.project_id == req.project_id).order_by(Scene.order)
        ).all()
        previous_scenes = [
            {
                "order": s.order,
                "audio_start": s.audio_start,
                "audio_end": s.audio_end,
                "description": s.description,
                "image_prompt": s.image_prompt,
                "video_prompt": s.video_prompt,
            }
            for s in previous_scenes_raw
        ]

        # A continuation must use the same fixed timeline as its saved prefix.
        # Reject old redistributed plans or manually shifted scenes before any
        # paid request, rather than creating overlaps or gaps in later batches.
        for index in range(req.start_index):
            expected = windows[index]
            saved = next((s for s in previous_scenes_raw if s.order == index + 1), None)
            if saved is None or (saved.audio_start, saved.audio_end) != expected:
                raise HTTPException(409, "Existing scene timings do not match the chosen length. Start a new plan to use fixed-length scenes.")

        batch_windows = windows[req.start_index: req.start_index + req.batch_size]

        # ─── Idempotency guard ──────────────────────────────────────────────
        # If the frontend's per-batch retry kicks in after the previous
        # attempt's DB writes landed but the HTTP response was lost (network
        # blip AFTER commit), we'd otherwise re-run the LLM call and
        # double-insert at the same orders. Detect that case by checking
        # whether scenes already exist for all orders in this batch's window —
        # if so, return them as the batch result and short-circuit.
        target_orders = list(range(req.start_index + 1,
                                   req.start_index + 1 + len(batch_windows)))
        existing_by_order = {s.order: s for s in previous_scenes_raw if s.order in target_orders}
        for existing_scene in existing_by_order.values():
            _ensure_scene_idle(existing_scene, db, include_remote_job=True)
            if (existing_scene.audio_start, existing_scene.audio_end) != windows[existing_scene.order - 1]:
                raise HTTPException(409, "Saved batch timings do not match the chosen scene length. Start a new plan.")
        if req.start_index > 0 and len(existing_by_order) == len(target_orders) and target_orders:
            print(f"[generate-batch] start_index={req.start_index}: scenes at "
                  f"orders {target_orders} already exist — returning idempotent "
                  f"no-op (retry-safe path).")
            existing = [existing_by_order[o] for o in target_orders]
            next_index = req.start_index + len(existing)
            return {
                "batch_scenes": [_scene_with_urls(s, db) for s in existing],
                "scenes_so_far": next_index,
                "total_planned": total_scenes,
                "has_more": next_index < total_scenes,
                "next_start_index": next_index if next_index < total_scenes else None,
            }
        # Partial-overlap case (some scenes exist, others don't): treat as
        # corrupt state, delete the partial ones in this batch's range so the
        # LLM call below can repopulate cleanly without leaving orphans.
        if req.start_index > 0 and existing_by_order:
            print(f"[generate-batch] start_index={req.start_index}: partial overlap "
                  f"({len(existing_by_order)}/{len(target_orders)} scenes already exist) "
                  f"— deleting the partials and re-planning the batch.")

        char_dicts = [{"name": c.name, "description": c.description} for c in characters]
        scene_dicts = await plan_scene_batch(
            title=song.title,
            artist=song.artist or "",
            style=project.style or "",
            aspect_ratio=project.aspect_ratio,
            bpm=song.bpm or 120,
            key=song.key or "C",
            sections=sections,
            beats=beats,
            words=words,
            characters=char_dicts,
            target_scene_duration=req.target_scene_duration,
            duration=song.duration or 0,
            llm_model=req.llm_model or settings.default_llm_model,
            story_seed=resolve_story_brief(req.story_seed, project.story_seed, project.description),
            theme_analysis=theme_analysis,
            full_lyrics=song.lyrics,
            previous_scenes=previous_scenes,
            batch_windows=batch_windows,
            batch_start_index=req.start_index,
            total_scenes=total_scenes,
            video_contract=selected_route,
        )

        # Sanity-check the LLM response BEFORE attempting to insert. The
        # parser returns whatever shape the model emitted — if it's empty or
        # something other than a list of dicts, we'd silently insert nothing
        # and the frontend would loop forever at the same start_index.
        if not isinstance(scene_dicts, list) or not scene_dicts:
            raise HTTPException(
                502,
                f"Generate-batch: LLM returned no scenes for batch starting "
                f"#{req.start_index + 1} ({req.start_index}-{req.start_index + req.batch_size}). "
                f"Got: {type(scene_dicts).__name__}. The model may have hit a content "
                f"filter or returned malformed JSON. Try re-running — transient "
                f"failures are common on per-batch calls.",
            )

        valid_items = [
            (index, item)
            for index, item in enumerate(scene_dicts)
            if (
                isinstance(item, dict)
                and index < len(batch_windows)
                and all(
                    isinstance(item.get(field), str) and item[field].strip()
                    for field in ("description", "image_prompt", "video_prompt")
                )
            )
        ]
        if len(valid_items) != len(batch_windows):
            raise HTTPException(
                502,
                f"Generate-batch returned {len(valid_items)} complete scene "
                f"objects for {len(batch_windows)} requested windows. Every "
                "scene needs description, image_prompt, and video_prompt. "
                "The existing plan was preserved; try re-running.",
            )

        # Only now, after a successful and validated provider response, may a
        # replacement remove existing rows. The delete and inserts share the
        # final transaction below, so an insert failure rolls everything back.
        removed_file_paths: list[str | None] = []
        if req.start_index == 0:
            replaced = db.exec(
                select(Scene).where(Scene.project_id == req.project_id)
            ).all()
        else:
            replaced = list(existing_by_order.values())
        _detach_scene_jobs(
            db,
            [scene.id for scene in replaced if scene.id is not None],
        )
        for replaced_scene in replaced:
            removed_file_paths.extend(asset.file_path for asset in replaced_scene.assets)
            removed_file_paths.extend([
                replaced_scene.reference_image_path,
                replaced_scene.video_path,
                replaced_scene.extracted_last_frame_path,
            ])
            db.delete(replaced_scene)
        db.flush()

        # Persist this batch's scenes one-by-one so frontend polling sees
        # them appear progressively if the request happens to take longer.
        default_res = selected_resolution
        from app.services.audio_analysis import words_in_range
        created: list[Scene] = []
        for i, sd in valid_items:
            order = req.start_index + i + 1
            # Trust the pre-determined window over whatever the LLM returned.
            try:
                s_start, s_end = batch_windows[i]
            except IndexError:
                continue
            lyrics = words_in_range(words, float(s_start), float(s_end)) if words else ""
            scene = Scene(
                project_id=req.project_id,
                order=order,
                audio_start=float(s_start),
                audio_end=float(s_end),
                description=sd.get("description"),
                video_prompt=sd.get("video_prompt"),
                image_prompt=sd.get("image_prompt"),
                lyrics_segment=lyrics,
                video_model=selected_key,
                video_reference_mode=req.video_reference_mode,
                chain_from_prev=req.chain_scenes and order > 1,
                image_model=project.default_image_model,
                resolution=default_res,
                audio_sync_enabled=selected_audio,
                # The batch flow IS the expansion — every scene comes back
                # with a full video_prompt + image_prompt + description, so
                # mark expanded immediately for the green "AI" badge.
                prompts_expanded=True,
            )
            db.add(scene)
            db.flush()
            vp = (sd.get("video_prompt") or "").strip()
            ip = (sd.get("image_prompt") or "").strip()
            if vp:
                _save_prompt_version(db, scene, "video", vp, source="plan")
            if ip:
                _save_prompt_version(db, scene, "image", ip, source="plan")
            created.append(scene)

        # Guard against the "LLM returned a list but every item was unusable"
        # case — without this, next_index would equal start_index, has_more
        # would still be True, and the frontend would re-fire the same batch
        # forever in a tight loop.
        if not created:
            raise HTTPException(
                502,
                f"Generate-batch: LLM returned {len(scene_dicts)} item(s) for batch "
                f"#{req.start_index + 1}, but none were valid scene objects "
                f"(missing description / prompts, wrong shape). Sample: "
                f"{str(scene_dicts[0])[:200] if scene_dicts else '<empty>'}. "
                f"Try re-running.",
            )

        if req.start_index == 0:
            project.default_video_model = selected_key
            project.default_video_resolution = selected_resolution
            project.scene_length_mode = "fixed"
            project.scene_timing_plan_json = None
            project.scene_plan_token = req.plan_token
            db.add(project)
        # Per-batch cost row so the project total grows incrementally rather
        # than only at the end.
        cost, detail = pricing.llm_plan_cost()
        # Scale roughly by batch fraction so 1 batch ≠ full plan cost.
        cost = round(cost * (len(batch_windows) / max(total_scenes, 1)), 4)
        cost, detail, external_id, request_json = openrouter.consume_chat_billing(
            cost,
            detail,
        )
        db.add(GenerationJob(
            project_id=req.project_id, job_type="llm_plan",
            provider=openrouter.chat_provider(request_json), status="completed",
            cost_usd=cost,
            external_id=external_id, request_json=request_json,
            cost_detail=f"{detail} · batch {req.start_index // req.batch_size + 1} ({len(created)} scenes)",
            completed_at=datetime.utcnow(),
        ))
        db.commit()
        remove_storage_files(removed_file_paths)

        next_index = req.start_index + len(created)
        return {
            "batch_scenes": [_scene_with_urls(s, db) for s in created],
            "scenes_so_far": next_index,
            "total_planned": total_scenes,
            "has_more": next_index < total_scenes,
            "next_start_index": next_index if next_index < total_scenes else None,
        }
    except PromptValidationError as exc:
        db.rollback()
        fallback_cost, fallback_detail = pricing.llm_plan_cost()
        _record_failed_chat_billing(req.project_id, "llm_plan", fallback_cost, fallback_detail, exc)
        raise HTTPException(
            502,
            f"The planner returned an incomplete or invalid scene plan. {str(exc)[:300]} "
            "Your existing scenes are unchanged. Review the brief before trying again; no automatic retry was made.",
        ) from exc
    except HTTPException as exc:
        db.rollback()
        fallback_cost, fallback_detail = pricing.llm_plan_cost()
        _record_failed_chat_billing(
            req.project_id,
            "llm_plan",
            fallback_cost,
            fallback_detail,
            exc,
        )
        raise
    except Exception as e:
        db.rollback()
        fallback_cost, fallback_detail = pricing.llm_plan_cost()
        _record_failed_chat_billing(
            req.project_id,
            "llm_plan",
            fallback_cost,
            fallback_detail,
            e,
        )
        print("[generate-batch] uncaught:")
        traceback.print_exc()
        raise HTTPException(
            500,
            f"Generate-batch crashed ({type(e).__name__}: {str(e)[:300]}). "
            f"start_index={req.start_index}, batch_size={req.batch_size}. "
            f"Check backend log for the traceback.",
        )


@router.post("/{scene_id}/chain-next")
def chain_to_next(scene_id: int, db: Session = Depends(get_session)):
    """Make sure scene N+1 exists and is chained to scene N.

    Used by the "chain to next" icon on each scene row. The icon answers the
    question "should the NEXT clip pick up exactly where this one ends?" —
    not "where did the previous clip end?" That direction makes the icon
    actionable on scene 1 (where it's the natural way to add scene 2), and
    keeps the meaning consistent for every later scene too.

    Three cases:
      1. Scene N+1 doesn't exist yet → create it with chain_from_prev=True,
         empty prompts (user fills via the wand button), inheriting model
         settings from this scene, audio window placed right after this one.
      2. Scene N+1 exists with chain_from_prev=False → flip it on.
      3. Scene N+1 exists with chain_from_prev=True → no-op.

    Returns the (created or updated) next scene.
    """
    scene = db.get(Scene, scene_id)
    if not scene:
        raise HTTPException(404, "Scene not found")

    next_scene = db.exec(select(Scene).where(
        Scene.project_id == scene.project_id,
        Scene.order == scene.order + 1,
    )).first()

    if next_scene:
        if not next_scene.chain_from_prev:
            next_scene.chain_from_prev = True
            db.add(next_scene)
            db.commit()
            db.refresh(next_scene)
        return _scene_with_urls(next_scene, db)

    # Case 1: create. Inherit per-scene settings from THIS scene so the user
    # doesn't have to re-pick models/resolution every time they add a scene.
    duration = scene.audio_end - scene.audio_start
    if duration <= 0:
        raise HTTPException(400, "The source scene must have a positive duration.")
    next_scene = Scene(
        project_id=scene.project_id,
        order=scene.order + 1,
        audio_start=scene.audio_end,
        audio_end=scene.audio_end + duration,
        description="",
        # Leave prompts empty — the user populates them via the wand button
        # (vision-grounded continuation prompt) or by typing manually.
        video_prompt=None,
        image_prompt=None,
        chain_from_prev=True,
        video_model=scene.video_model,
        image_model=scene.image_model,
        image_model_override=scene.image_model_override,
        video_model_override=scene.video_model_override,
        resolution=scene.resolution,
        audio_sync_enabled=video_uses_audio_input(
            VIDEO_MODELS.get(scene.video_model, {}), scene.audio_sync_enabled,
        ),
        align_to_beats=scene.align_to_beats,
        prompts_expanded=False,
        status="pending",
    )
    db.add(next_scene)
    db.commit()
    db.refresh(next_scene)
    return _scene_with_urls(next_scene, db)


def _scene_prompt_image_role(scene: Scene) -> str:
    """Match prompt-generation image roles to the selected render payload."""
    config = VIDEO_MODELS.get(scene.video_model, {})
    mode = "audio" if video_uses_audio_input(config, scene.audio_sync_enabled) else scene.video_reference_mode
    route = next((route for route in video_capability_routes(config) if route["mode"] == mode), {})
    if route.get("firstFrame"):
        return "first_frame"
    if mode == "audio" and route.get("imageReferences"):
        return "composition_reference"
    # Standard character mode sends named cast portraits, never the scene still.
    return "none"


@router.post("/{scene_id}/expand-prompts")
async def expand_prompts(
    scene_id: int,
    req: Optional[ExpandPromptsRequest] = None,
    db: Session = Depends(get_session),
):
    """Re-generate detailed video/image prompts for a scene using LLM."""
    scene = None
    try:
        scene = db.get(Scene, scene_id)
        if not scene:
            raise HTTPException(404, "Scene not found")

        project = db.get(Project, scene.project_id)
        if not project:
            raise HTTPException(404, "Project not found")
        characters = db.exec(
            select(Character).where(Character.project_id == scene.project_id)
        ).all()

        # Look up neighboring scenes for narrative context
        prev_scene = db.exec(
            select(Scene).where(
                Scene.project_id == scene.project_id,
                Scene.order < scene.order,
            ).order_by(Scene.order.desc())
        ).first()
        next_scene = db.exec(
            select(Scene).where(
                Scene.project_id == scene.project_id,
                Scene.order > scene.order,
            ).order_by(Scene.order)
        ).first()

        from app.services.scene_planner import generate_scene_prompts
        prompts = await generate_scene_prompts(
            description=scene.description or "",
            style=project.style or "",
            characters=[{"name": c.name, "description": c.description} for c in characters],
            lyrics=scene.lyrics_segment or "",
            previous_scene=prev_scene.description if prev_scene else None,
            next_scene=next_scene.description if next_scene else None,
            previous_image_prompt=prev_scene.image_prompt if prev_scene else None,
            next_image_prompt=next_scene.image_prompt if next_scene else None,
            duration_seconds=scene.audio_end - scene.audio_start,
            story_seed=resolve_story_brief(project.story_seed, project.description),
            scene_order=scene.order,
            total_scenes=len(db.exec(select(Scene.id).where(Scene.project_id == scene.project_id)).all()),
            first_frame_path=(
                prev_scene.extracted_last_frame_path if prev_scene else None
            ) if scene.chain_from_prev else scene.reference_image_path,
            target_end_frame_path=scene.target_end_frame_path,
            scene_image_role=_scene_prompt_image_role(scene),
            llm_model=(req.llm_model if req else None) or settings.default_llm_model,
        )
        # Only overwrite if the LLM gave us a non-empty string — never clobber
        # existing prompts with empty strings from a flaky response.
        new_vp = (prompts.get("video_prompt") or "").strip()
        new_ip = (prompts.get("image_prompt") or "").strip()
        if new_vp:
            _save_prompt_version(db, scene, "video", new_vp, source="expand")
        if new_ip:
            _save_prompt_version(db, scene, "image", new_ip, source="expand")
        if new_vp or new_ip:
            scene.prompts_expanded = True
        db.add(scene)

        # Record LLM expand cost
        exp_cost, exp_detail = pricing.llm_expand_cost()
        exp_cost, exp_detail, external_id, request_json = openrouter.consume_chat_billing(
            exp_cost,
            exp_detail,
        )
        db.add(GenerationJob(
            project_id=scene.project_id, scene_id=scene.id, job_type="llm_expand",
            provider=openrouter.chat_provider(request_json), status="completed",
            cost_usd=exp_cost, cost_detail=exp_detail,
            external_id=external_id, request_json=request_json,
            completed_at=datetime.utcnow(),
        ))

        db.commit()
        db.refresh(scene)
        return _scene_with_urls(scene, db)
    except PromptValidationError as exc:
        db.rollback()
        fallback_cost, fallback_detail = pricing.llm_expand_cost()
        _record_failed_chat_billing(
            scene.project_id, "llm_expand", fallback_cost, fallback_detail, exc, scene_id=scene_id,
        )
        raise HTTPException(
            502,
            f"Prompt generation returned an incomplete or invalid response. {str(exc)[:300]} "
            "Your saved prompts are unchanged. Try a different planning model or edit the prompts manually.",
        ) from exc
    except HTTPException:
        raise
    except Exception as exc:
        db.rollback()
        if scene is not None:
            fallback_cost, fallback_detail = pricing.llm_expand_cost()
            _record_failed_chat_billing(
                scene.project_id, "llm_expand", fallback_cost, fallback_detail, exc, scene_id=scene_id,
            )
        print("[expand-prompts] uncaught:")
        traceback.print_exc()
        raise HTTPException(500, f"Prompt expansion failed ({type(exc).__name__}: {str(exc)[:300]}).") from exc



class ContinuationPromptRequest(BaseModel):
    llm_model: Optional[AssistantModel] = None


@router.post("/{scene_id}/continuation-prompt")
async def generate_continuation_prompt(
    scene_id: int,
    req: Optional[ContinuationPromptRequest] = None,
    db: Session = Depends(get_session),
):
    """Generate this scene's motion prompt from the previous rendered last frame
    and any configured end-frame target.

    Used when `chain_from_prev` is on and the user hasn't manually written
    a prompt yet: feeds the real last-frame image into a vision-LLM along
    with the project style, story seed, characters, and lyrics segment,
    so the resulting motion flows naturally from where the previous video
    ended — no teleporting characters, no jump cuts.

    Preconditions:
      - prev scene exists (i.e. this scene's order >= 2)
      - prev scene has a rendered video AND an extracted_last_frame file
        on disk (`generation_service._extract_last_frame` ran successfully)

    If those aren't met, returns a 400 with an actionable message — typically
    "generate scene N first."
    """
    import os
    scene = None
    try:
        scene = db.get(Scene, scene_id)
        if not scene:
            raise HTTPException(404, "Scene not found")

        project = db.get(Project, scene.project_id)
        if not project:
            raise HTTPException(404, "Project not found")

        scene_image_role = _scene_prompt_image_role(scene)
        if scene_image_role == "none":
            raise HTTPException(
                400,
                "This video mode does not use the previous scene's image. Use AI Expand, "
                "or choose a mode that accepts a first frame or composition reference.",
            )
        prev_scene = db.exec(
            select(Scene).where(
                Scene.project_id == scene.project_id,
                Scene.order == scene.order - 1,
            )
        ).first()
        if not prev_scene:
            raise HTTPException(
                400,
                f"Scene #{scene.order} has no previous scene to chain from "
                f"(it's the first scene). Use AI Expand instead.",
            )
        if not prev_scene.extracted_last_frame_path or not os.path.exists(
            prev_scene.extracted_last_frame_path
        ):
            raise HTTPException(
                400,
                f"Scene #{prev_scene.order}'s last frame isn't available yet — "
                f"generate its video first so the chain handoff frame exists. "
                f"This endpoint feeds that real frame into the LLM as visual "
                f"context, so without it there's nothing to continue from.",
            )

        characters = db.exec(
            select(Character).where(Character.project_id == scene.project_id)
        ).all()

        # Song-level context — without these, the continuation LLM has no
        # signal for mood/arc/narrative and every chained scene drifts into
        # "more of the same." Load the song's theme_analysis JSON and full
        # lyrics so the LLM can pitch the new clip to the right emotional
        # beat (early establishment vs climax vs resolution).
        song = db.exec(
            select(Song).where(Song.project_id == scene.project_id)
            .order_by(Song.created_at.desc())
        ).first()
        try:
            theme_analysis = json.loads(song.theme_analysis) if song and song.theme_analysis else None
            if not isinstance(theme_analysis, dict):
                theme_analysis = None
        except Exception:
            theme_analysis = None
        full_lyrics = song.lyrics if song else None

        # Arc-so-far — descriptions of every prior scene, so the LLM sees
        # what beats and verbs already happened and avoids recycling them.
        prior_scenes = db.exec(
            select(Scene).where(
                Scene.project_id == scene.project_id,
                Scene.order < scene.order,
            ).order_by(Scene.order)
        ).all()
        all_prev_scenes = [
            {
                "order": s.order,
                "description": s.description or "",
                "video_prompt": s.video_prompt or "",
            }
            for s in prior_scenes
        ]

        # Narrative position — where this clip sits in the song. Drives
        # the stage cue (OPENING / RISING / MID / CLIMAX / RESOLUTION).
        song_duration = (song.duration if song and song.duration else 0.0)
        position_pct = None
        if song_duration > 0:
            # Use the midpoint of this scene's window so a 4s clip near the
            # end doesn't get bucketed as "earlier than it really is."
            midpoint = (scene.audio_start + scene.audio_end) / 2.0
            position_pct = max(0.0, min(1.0, midpoint / song_duration))
        # Rough scene-count estimate so the prompt can say "scene 4 of ~9"
        total_scenes_estimate = None
        if song_duration > 0:
            avg_dur = scene.audio_end - scene.audio_start
            if avg_dur > 0:
                total_scenes_estimate = max(1, int(round(song_duration / avg_dur)))

        from app.services.scene_planner import generate_continuation_prompts
        prompts = await generate_continuation_prompts(
            last_frame_path=prev_scene.extracted_last_frame_path,
            style=project.style or "",
            characters=[{"name": c.name, "description": c.description} for c in characters],
            lyrics=scene.lyrics_segment or "",
            duration_seconds=scene.audio_end - scene.audio_start,
            story_seed=resolve_story_brief(project.story_seed, project.description),
            prev_description=prev_scene.description,
            prev_video_prompt=prev_scene.video_prompt,
            this_description=scene.description,
            theme_analysis=theme_analysis,
            full_lyrics=full_lyrics,
            all_prev_scenes=all_prev_scenes,
            audio_position_pct=position_pct,
            total_scenes_estimate=total_scenes_estimate,
            scene_order=scene.order,
            target_end_frame_path=scene.target_end_frame_path,
            scene_image_role=scene_image_role,
            llm_model=(req.llm_model if req else None) or settings.default_llm_model,
        )

        new_vp = (prompts.get("video_prompt") or "").strip()
        new_desc = (prompts.get("description") or "").strip()
        if not new_vp:
            raise HTTPException(
                502,
                "Continuation LLM returned empty video_prompt. The model may "
                "have refused the input image (content filter on the last "
                "frame) or returned malformed JSON. Try a different LLM, or "
                "write the prompt manually.",
            )

        # Persist via the versioning helper — same source label so the
        # history makes it obvious this came from the continuation path
        # (versus a plain `expand` or `plan`).
        # NOTE: deliberately NOT writing image_prompt. Chained scenes use the
        # prev video's extracted last frame as their first_frame at render
        # time; any image_prompt would be silently ignored and would mislead
        # the user about what the model actually sees. Keep it empty here.
        _save_prompt_version(db, scene, "video", new_vp, source="continuation")
        if new_desc:
            # Trim to a sane length so it fits the row's truncated header
            # line. The LLM was told ≤120 chars; clamp defensively anyway.
            scene.description = new_desc[:140]
        scene.prompts_expanded = True
        db.add(scene)

        # Cost row — reuse the existing llm_expand pricing slot. This call
        # ships an image to the LLM so it's a bit pricier than text-only
        # expand, but the difference is small (~$0.001-0.005). Tag the
        # cost_detail so it shows up distinctly in the job log.
        exp_cost, exp_detail = pricing.llm_expand_cost()
        exp_cost, exp_detail, external_id, request_json = openrouter.consume_chat_billing(
            exp_cost,
            exp_detail,
        )
        db.add(GenerationJob(
            project_id=scene.project_id, scene_id=scene.id, job_type="llm_expand",
            provider=openrouter.chat_provider(request_json), status="completed",
            cost_usd=exp_cost,
            external_id=external_id, request_json=request_json,
            cost_detail=f"{exp_detail} · continuation (vision-grounded on prev last frame)",
            completed_at=datetime.utcnow(),
        ))

        db.commit()
        db.refresh(scene)
        return _scene_with_urls(scene, db)
    except PromptValidationError as exc:
        db.rollback()
        fallback_cost, fallback_detail = pricing.llm_expand_cost()
        _record_failed_chat_billing(
            scene.project_id, "llm_expand", fallback_cost,
            f"{fallback_detail} · continuation", exc, scene_id=scene_id,
        )
        raise HTTPException(
            502,
            f"Continuation returned an incomplete or invalid response. {str(exc)[:300]} "
            "Your saved scene is unchanged. Try a different planning model or edit its motion prompt manually.",
        ) from exc
    except HTTPException:
        raise
    except Exception as e:
        db.rollback()
        if scene is not None:
            fallback_cost, fallback_detail = pricing.llm_expand_cost()
            _record_failed_chat_billing(
                scene.project_id, "llm_expand", fallback_cost,
                f"{fallback_detail} · continuation", e, scene_id=scene_id,
            )
        print("[continuation-prompt] uncaught:")
        traceback.print_exc()
        raise HTTPException(
            500,
            f"Continuation-prompt endpoint crashed ({type(e).__name__}: {str(e)[:300]}).",
        )


class SoftenPromptRequest(BaseModel):
    field: str  # "video_prompt" | "image_prompt"
    llm_model: Optional[AssistantModel] = None


@router.post("/{scene_id}/soften-prompt")
async def soften_scene_prompt(
    scene_id: int,
    req: SoftenPromptRequest,
    db: Session = Depends(get_session),
):
    """Rewrite a scene's video_prompt or image_prompt to bypass content
    filters while preserving cinematic intent. Use when video gen returns
    'content may have been filtered'."""
    scene = db.get(Scene, scene_id)
    if not scene:
        raise HTTPException(404, "Scene not found")
    if req.field not in ("video_prompt", "image_prompt"):
        raise HTTPException(400, "field must be video_prompt or image_prompt")

    project = db.get(Project, scene.project_id)
    raw = getattr(scene, req.field) or ""
    if not raw.strip():
        raise HTTPException(400, f"{req.field} is empty")

    from app.services.scene_planner import soften_prompt as _soften
    result = await _soften(
        raw_prompt=raw,
        style=project.style if project else "",
        error_message=scene.error_message or "",
        llm_model=req.llm_model or settings.default_llm_model,
    )
    new_text = (result.get("softened") or "").strip()
    if not new_text:
        raise HTTPException(500, "Soften returned empty result")
    prompt_type = "video" if req.field == "video_prompt" else "image"
    _save_prompt_version(db, scene, prompt_type, new_text, source="soften")
    # Reset error so the user can retry generation
    scene.error_message = None
    if scene.status == "error":
        scene.status = "image_ready" if scene.reference_image_path else "pending"

    cost, detail = pricing.llm_expand_cost()
    cost, detail, external_id, request_json = openrouter.consume_chat_billing(
        cost,
        detail,
    )
    db.add(GenerationJob(
        project_id=scene.project_id, scene_id=scene_id, job_type="llm_expand",
        provider=openrouter.chat_provider(request_json), status="completed",
        external_id=external_id, request_json=request_json,
        cost_usd=cost, cost_detail=f"Soften {req.field} — {detail}",
        completed_at=datetime.utcnow(),
    ))
    db.add(scene); db.commit(); db.refresh(scene)
    return _scene_with_urls(scene, db)


@router.post("/{scene_id}/dismiss-error")
def dismiss_scene_error(scene_id: int, db: Session = Depends(get_session)):
    """Clear a scene's error banner without touching its assets.

    Sets `scene.error_message=None` and resets `scene.status` to whatever
    the scene's on-disk state actually warrants:
      - has video → "done"  (the error was on a retry after success — the
        clip is still there, the error is from a later attempt)
      - has only image → "image_ready"
      - nothing on disk → "pending"

    Doesn't delete assets, doesn't touch prompts. Just stops the row from
    shouting red — the user can retry generation independently. Other
    scenes were never blocked by this scene's error (they can still
    generate); this is purely a UI/state cleanup. (Exception: scenes
    chained from THIS one still need this scene's `extracted_last_frame_path`
    to exist — dismissing the error doesn't change that, the user would
    have to either retry-and-succeed here, or disable chain on the
    downstream scene.)
    """
    scene = db.get(Scene, scene_id)
    if not scene:
        raise HTTPException(404, "Scene not found")
    import os as _os
    if not active_video_timing_matches(db, scene):
        raise HTTPException(409, "This video belongs to an older song window. Regenerate it before dismissing the timing warning.")
    if scene.video_path and _os.path.exists(scene.video_path):
        scene.status = "done"
    elif scene.reference_image_path and _os.path.exists(scene.reference_image_path):
        scene.status = "image_ready"
    else:
        scene.status = "pending"
    scene.error_message = None
    scene.cancel_requested = False  # also clear any stale cancel flag
    db.add(scene); db.commit(); db.refresh(scene)
    return _scene_with_urls(scene, db)


@router.post("/{scene_id}/clear")
def clear_scene(scene_id: int, db: Session = Depends(get_session)):
    """Wipe all generated assets for a scene (images, videos + files on disk)
    but keep the scene row + plan/prompts. Resets status to 'pending' so the
    user can re-generate fresh."""
    scene = db.get(Scene, scene_id)
    if not scene:
        raise HTTPException(404, "Scene not found")
    _ensure_scene_idle(scene, db, include_remote_job=True)

    assets = db.exec(select(SceneAsset).where(SceneAsset.scene_id == scene_id)).all()
    file_paths = [asset.file_path for asset in assets]
    file_paths.append(scene.extracted_last_frame_path)
    for a in assets:
        db.delete(a)

    scene.reference_image_path = None
    scene.video_path = None
    scene.extracted_last_frame_path = None
    scene.openrouter_job_id = None
    scene.cancel_requested = False
    scene.error_message = None
    scene.status = "pending"
    db.add(scene); db.commit()
    deleted_files = remove_storage_files(file_paths)
    return {
        "scene_id": scene_id,
        "assets_removed": len(assets),
        "files_deleted": deleted_files,
    }


# Backward-compat alias — historical callers in this module use this name.
# The actual implementation lives in app.services.urls.to_storage_url.
from app.services.urls import to_storage_url as _to_storage_url  # noqa: E402


def _asset_to_dict(a: SceneAsset) -> dict:
    return {
        "id": a.id,
        "scene_id": a.scene_id,
        "asset_type": a.asset_type,
        "model_used": a.model_used,
        "cost_usd": a.cost_usd,
        "cost_detail": a.cost_detail,
        "metadata_json": a.metadata_json,
        "is_active": a.is_active,
        "created_at": a.created_at.isoformat() if a.created_at else None,
        "url": _to_storage_url(a.file_path),
    }


def _scenes_with_urls(scenes: list[Scene], db: Session) -> list[dict]:
    """Load version histories in bulk for the frequently polled project view."""
    if not scenes:
        return []
    scene_ids = [scene.id for scene in scenes]
    assets_by_scene: dict[int, list[SceneAsset]] = {}
    prompts_by_scene: dict[int, list[ScenePromptVersion]] = {}
    references_by_scene: dict[int, list[SceneReference]] = {}
    for reference in db.exec(
        select(SceneReference).where(SceneReference.scene_id.in_(scene_ids)).order_by(SceneReference.id)
    ).all():
        references_by_scene.setdefault(reference.scene_id, []).append(reference)
    for asset in db.exec(
        select(SceneAsset).where(SceneAsset.scene_id.in_(scene_ids))
        .order_by(SceneAsset.created_at.desc(), SceneAsset.id.desc())
    ).all():
        assets_by_scene.setdefault(asset.scene_id, []).append(asset)
    for version in db.exec(
        select(ScenePromptVersion).where(ScenePromptVersion.scene_id.in_(scene_ids))
        .order_by(ScenePromptVersion.created_at.desc(), ScenePromptVersion.id.desc())
    ).all():
        prompts_by_scene.setdefault(version.scene_id, []).append(version)
    return [
        _scene_with_urls(
            scene, assets=assets_by_scene.get(scene.id, []),
            prompt_versions=prompts_by_scene.get(scene.id, []),
            visual_references=references_by_scene.get(scene.id, []),
        ) for scene in scenes
    ]


def _scene_with_urls(
    scene: Scene, db: Optional[Session] = None,
    *, assets: list[SceneAsset] | None = None,
    prompt_versions: list[ScenePromptVersion] | None = None,
    visual_references: list[SceneReference] | None = None,
) -> dict:
    # Commit expires ORM fields. model_dump() does not reload them, so a
    # just-saved planning batch otherwise loses id/timing/model in its reply.
    from sqlalchemy import inspect as sa_inspect
    if db is not None and sa_inspect(scene).expired:
        db.refresh(scene)
    d = scene.model_dump()
    from app.services.visual_references import visual_reference_to_dict
    if visual_references is None and db is not None:
        visual_references = db.exec(select(SceneReference).where(SceneReference.scene_id == scene.id).order_by(SceneReference.id)).all()
    d["visual_references"] = [visual_reference_to_dict(reference) for reference in visual_references or []]
    d["kling_elements"] = json.loads(scene.kling_elements_json or "[]")
    d["reference_image_url"] = _to_storage_url(scene.reference_image_path)
    d["video_url"] = _to_storage_url(scene.video_path)
    d["target_end_frame_url"] = _to_storage_url(scene.target_end_frame_path)
    # Used by the chain UI to display the actual handoff frame.
    # cache_bust=True because this file is REWRITTEN IN PLACE on every video
    # regen of the source scene (same filename `scene_N_last.jpg`). Without
    # the mtime query string, the URL is stable and the browser serves the
    # cached previous JPG even after the file changes on disk — which makes
    # the "chained from prev" preview look like it's from an earlier video.
    d["extracted_last_frame_url"] = _to_storage_url(scene.extracted_last_frame_path, cache_bust=True)
    d["duration"] = round(scene.audio_end - scene.audio_start, 2)
    if assets is None and db is not None:
        assets = db.exec(
            select(SceneAsset).where(SceneAsset.scene_id == scene.id).order_by(SceneAsset.created_at.desc())
        ).all()
    if prompt_versions is None and db is not None:
        prompt_versions = db.exec(
            select(ScenePromptVersion)
            .where(ScenePromptVersion.scene_id == scene.id)
            .order_by(ScenePromptVersion.created_at.desc())
        ).all()
    d["assets"] = [_asset_to_dict(a) for a in assets or []]
    active_video = next((a for a in assets or [] if a.asset_type == "video" and a.is_active), None)
    d["video_timing_stale"] = bool(active_video and not video_timing_matches(scene, active_video))
    if active_video and not video_timing_matches(scene, active_video) and not scene.generation_run_id:
        d["status"] = "image_ready" if scene.reference_image_path else "pending"
        d["error_message"] = "Scene timing changed. Review the prompt and regenerate this video before assembly. Previous versions are preserved."
    d["prompt_versions"] = [_prompt_version_to_dict(v) for v in prompt_versions or []]
    return d


# ---------------------------------------------------------------------------
# Prompt version endpoints — list / activate / delete
# ---------------------------------------------------------------------------

@router.get("/{scene_id}/prompts")
def list_scene_prompts(
    scene_id: int,
    prompt_type: Optional[str] = None,  # filter to "image" or "video"
    db: Session = Depends(get_session),
):
    scene = db.get(Scene, scene_id)
    if not scene:
        raise HTTPException(404, "Scene not found")
    q = select(ScenePromptVersion).where(ScenePromptVersion.scene_id == scene_id)
    if prompt_type in ("image", "video"):
        q = q.where(ScenePromptVersion.prompt_type == prompt_type)
    versions = db.exec(q.order_by(ScenePromptVersion.created_at.desc())).all()
    return [_prompt_version_to_dict(v) for v in versions]


@router.post("/{scene_id}/prompts/{version_id}/activate")
def activate_prompt_version(scene_id: int, version_id: int, db: Session = Depends(get_session)):
    scene = db.get(Scene, scene_id)
    if not scene:
        raise HTTPException(404, "Scene not found")
    _ensure_scene_idle(scene, db)
    version = db.get(ScenePromptVersion, version_id)
    if not version or version.scene_id != scene_id:
        raise HTTPException(404, "Prompt version not found")

    from app.services.versioning import make_active
    make_active(
        db,
        target=version,
        siblings_filter=[
            ScenePromptVersion.scene_id == scene_id,
            ScenePromptVersion.prompt_type == version.prompt_type,
        ],
        on_active_change=lambda v: (
            _sync_scene_prompt_pointer(scene, v.prompt_type, v.text),
            db.add(scene),
        ),
    )
    db.commit()
    return _scene_with_urls(scene, db)


@router.delete("/{scene_id}/prompts/{version_id}", status_code=204)
def delete_prompt_version(scene_id: int, version_id: int, db: Session = Depends(get_session)):
    from app.services.versioning import delete_and_promote
    version = db.get(ScenePromptVersion, version_id)
    if not version or version.scene_id != scene_id:
        raise HTTPException(404, "Prompt version not found")
    scene = db.get(Scene, scene_id)
    if scene:
        _ensure_scene_idle(scene, db)
    prompt_type = version.prompt_type
    delete_and_promote(
        db,
        deleted=version,
        siblings_filter=[
            ScenePromptVersion.scene_id == scene_id,
            ScenePromptVersion.prompt_type == prompt_type,
        ],
        on_active_change=lambda nxt: (
            _sync_scene_prompt_pointer(scene, prompt_type, nxt.text if nxt else None),
            db.add(scene),
        ),
    )
    db.commit()


# ---------------------------------------------------------------------------
# Scene asset endpoints — list versions and pick which is active
# ---------------------------------------------------------------------------

@router.get("/{scene_id}/assets")
def list_scene_assets(scene_id: int, db: Session = Depends(get_session)):
    scene = db.get(Scene, scene_id)
    if not scene:
        raise HTTPException(404, "Scene not found")
    assets = db.exec(
        select(SceneAsset).where(SceneAsset.scene_id == scene_id).order_by(SceneAsset.created_at.desc())
    ).all()
    return [_asset_to_dict(a) for a in assets]


@router.post("/{scene_id}/assets/{asset_id}/activate")
def activate_scene_asset(scene_id: int, asset_id: int, db: Session = Depends(get_session)):
    scene = db.get(Scene, scene_id)
    if not scene:
        raise HTTPException(404, "Scene not found")
    _ensure_scene_idle(scene, db)
    asset = db.get(SceneAsset, asset_id)
    if not asset or asset.scene_id != scene_id:
        raise HTTPException(404, "Asset not found")
    if not os.path.isfile(asset.file_path):
        raise HTTPException(409, "Asset file is missing from storage")
    if asset.asset_type == "video" and not video_timing_matches(scene, asset):
        raise HTTPException(409, "This version belongs to an older scene timing. Restore its song window or generate a new video.")

    from app.services.versioning import make_active
    make_active(
        db,
        target=asset,
        siblings_filter=[
            SceneAsset.scene_id == scene_id,
            SceneAsset.asset_type == asset.asset_type,
        ],
        on_active_change=lambda a: (
            _sync_scene_asset_pointer(scene, a.asset_type, a.file_path),
            db.add(scene),
        ),
    )
    if asset.asset_type == "video":
        _refresh_scene_last_frame(scene, asset.file_path)
    db.commit()
    return _scene_with_urls(scene, db)


@router.delete("/{scene_id}/assets/{asset_id}", status_code=204)
def delete_scene_asset(scene_id: int, asset_id: int, db: Session = Depends(get_session)):
    """Delete a single asset version. Promotes the next-most-recent asset of
    the same type to active if the deleted one was active."""
    from app.services.versioning import delete_and_promote
    asset = db.get(SceneAsset, asset_id)
    if not asset or asset.scene_id != scene_id:
        raise HTTPException(404, "Asset not found")
    scene = db.get(Scene, scene_id)
    if not scene:
        raise HTTPException(404, "Scene not found")
    _ensure_scene_idle(scene, db)
    asset_type = asset.asset_type
    file_path = asset.file_path
    was_active = bool(asset.is_active)

    promoted = delete_and_promote(
        db,
        deleted=asset,
        siblings_filter=[
            SceneAsset.scene_id == scene_id,
            SceneAsset.asset_type == asset_type,
        ],
        on_active_change=lambda nxt: (
            _sync_scene_asset_pointer(scene, asset_type, nxt.file_path if nxt else None),
            db.add(scene),
        ),
    )
    if asset_type == "video" and was_active:
        if promoted and not video_timing_matches(scene, promoted):
            scene.extracted_last_frame_path = None
            scene.status = "image_ready" if scene.reference_image_path else "pending"
            scene.error_message = "Scene timing changed. Regenerate this video before assembly."
        else:
            _refresh_scene_last_frame(scene, promoted.file_path if promoted else None)
    db.commit()

    remove_storage_file(file_path)


# ---------------------------------------------------------------------------
# Manual asset I/O — first-frame / audio-chunk download + video upload
# ---------------------------------------------------------------------------
# These let the user round-trip a scene's inputs through external tools (e.g.
# fal's Seedance web UI, a local video editor) and bring the result back in.
# Without them the user can't easily verify what the pipeline is actually
# sending the model, or skip generation when they already have the clip.

@router.get("/{scene_id}/first-frame")
def download_first_frame(scene_id: int, db: Session = Depends(get_session)):
    """Return the still that video gen would use as the first frame:
       - Chained scene → the previous scene's extracted last frame
       - Otherwise → this scene's active reference image
    Falls through with 404 when neither exists."""
    scene = db.get(Scene, scene_id)
    if not scene:
        raise HTTPException(404, "Scene not found")
    src_path: Optional[str] = None
    label = "scene_first_frame"
    if scene.chain_from_prev:
        prev = db.exec(
            select(Scene).where(
                Scene.project_id == scene.project_id,
                Scene.order == scene.order - 1,
            )
        ).first()
        if not prev or not prev.extracted_last_frame_path:
            raise HTTPException(
                400,
                "Chained scene has no upstream frame yet — generate the "
                "previous scene's video first.",
            )
        src_path = prev.extracted_last_frame_path
        label = f"scene_{scene.order}_chained_from_{prev.order}_last_frame"
    elif scene.reference_image_path:
        src_path = scene.reference_image_path
        label = f"scene_{scene.order}_first_frame"

    if not src_path or not os.path.exists(src_path):
        raise HTTPException(404, "First frame not available — nothing generated or chained yet.")

    ext = src_path.rsplit(".", 1)[-1].lower() if "." in src_path else "jpg"
    return FileResponse(
        src_path,
        media_type=f"image/{'jpeg' if ext == 'jpg' else ext}",
        filename=f"{label}.{ext}",
    )


@router.get("/{scene_id}/autoplay")
def autoplay_scene_video(scene_id: int, db: Session = Depends(get_session), source: Optional[str] = None):
    """Resolve the current take to a range-enabled, immutable playback URL."""
    from app.services.scene_preview import prepare_autoplay

    scene = db.get(Scene, scene_id)
    if not scene:
        raise HTTPException(404, "Scene not found")
    # A sequence keeps its original song and take list while other renders
    # can finish in the background. Never redirect a stale URL to a newer take.
    if source is not None and source != _to_storage_url(scene.video_path):
        raise HTTPException(409, "Scene video changed. Reopen the preview.")
    path = prepare_autoplay(scene, db)
    return RedirectResponse(_to_storage_url(path), headers={"Cache-Control": "no-store"})


@router.get("/{scene_id}/preview-video")
def preview_scene_video(scene_id: int, db: Session = Depends(get_session), download: bool = False):
    """Serve a cached clip with only the original song, using one media clock."""
    try:
        scene = db.get(Scene, scene_id)
        if not scene:
            raise HTTPException(404, "Scene not found")
        from app.services.scene_preview import prepare_scene_preview
        from app.services.urls import to_storage_url
        path = prepare_scene_preview(scene, db)
        if download:
            return FileResponse(path, media_type="video/mp4", filename=f"scene-{scene.order}-with-song.mp4")
        return RedirectResponse(to_storage_url(path), headers={"Cache-Control": "no-store"})
    except HTTPException:
        raise
    except Exception as e:
        traceback.print_exc()
        raise HTTPException(500, f"Video preview failed ({type(e).__name__}: {str(e)[:300]})")


@router.get("/{scene_id}/audio-chunk")
async def download_audio_chunk(scene_id: int, db: Session = Depends(get_session), preview: bool = False):
    """Preview the full edit or download the provider-specific audio input."""
    scene = db.get(Scene, scene_id)
    if not scene:
        raise HTTPException(404, "Scene not found")
    from app.services.generation_service import _extract_audio_segment
    config = VIDEO_MODELS.get(scene.video_model, {})
    audio_active = video_uses_audio_input(config, scene.audio_sync_enabled)
    # Keep the whole scene for playback, even when a provider requires a shorter input.
    lossless = preview or (audio_active and config.get("audio_input_mode") in (*FAL_FRAME_AUDIO_ROUTES, "wan_r2v"))
    duration = scene.audio_end - scene.audio_start
    limit = duration - 0.15 if audio_active and not lossless else duration
    try:
        path = await _extract_audio_segment(scene, db, max_duration=limit, lossless=lossless)
    except Exception as e:
        raise HTTPException(500, f"Audio slice failed ({type(e).__name__}: {str(e)[:200]})")
    if not os.path.exists(path):
        raise HTTPException(500, "Audio slice helper returned a path that doesn't exist on disk.")
    if preview:
        return FileResponse(path, media_type="audio/wav", headers={"Cache-Control": "private, no-cache"})
    return FileResponse(
        path,
        media_type="audio/wav" if lossless else "audio/mpeg",
        filename=f"scene_{scene.order}_{scene.audio_start:.1f}-{scene.audio_end:.1f}s.{'wav' if lossless else 'mp3'}",
    )


async def _store_scene_image_upload(scene_id: int, file: UploadFile, db: Session, *, end_frame: bool):
    destination = None
    try:
        scene = db.get(Scene, scene_id)
        if not scene:
            raise HTTPException(404, "Scene not found")
        _ensure_scene_idle(scene, db, include_remote_job=True)
        ext = validated_extension(file.filename, IMAGE_EXTENSIONS, fallback="image.png")
        destination = upload_destination(scene.project_id, "extracted" if end_frame else "images",
                                         f"scene_{scene.id}_{'end_target' if end_frame else 'upload'}", ext)
        await save_upload_limited(file, destination, max_bytes=MAX_IMAGE_UPLOAD_BYTES)
        await validate_media_async(destination, "image")
        if end_frame:
            candidate = scene.model_copy(update={"target_end_frame_path": destination})
            target_end_frame(candidate, VIDEO_MODELS.get(scene.video_model, {}))
            scene.target_end_frame_path = destination
            scene.target_end_frame_source_scene_id = None
        else:
            from app.services.versioning import make_active
            asset = SceneAsset(scene_id=scene.id, asset_type="image", file_path=destination,
                               model_used="uploaded", cost_usd=0.0,
                               cost_detail="Uploaded scene image",
                               metadata_json=json.dumps({"provider": "upload", "uploaded_filename": safe_original_name(file.filename, "image.png")}))
            make_active(db, target=asset,
                        siblings_filter=[SceneAsset.scene_id == scene.id, SceneAsset.asset_type == "image"],
                        on_active_change=lambda active: setattr(scene, "reference_image_path", active.file_path))
            # A deliberate upload selects this image for the next generation.
            scene.chain_from_prev = False
            scene.video_reference_mode = "frame"
            if not scene.video_path:
                scene.status = "image_ready"
                scene.error_message = None
        db.add(scene)
        db.flush()
        response = _scene_with_urls(scene, db)
        db.commit()
        return response
    except HTTPException:
        db.rollback()
        remove_storage_file(destination)
        raise
    except (MediaValidationError, RuntimeError) as exc:
        db.rollback()
        remove_storage_file(destination)
        raise HTTPException(400, str(exc)) from exc
    except Exception as exc:
        db.rollback()
        remove_storage_file(destination)
        traceback.print_exc()
        raise HTTPException(500, f"Image upload failed ({type(exc).__name__}: {str(exc)[:300]})") from exc


@router.post("/{scene_id}/upload-image", status_code=201)
async def upload_scene_image(scene_id: int, file: UploadFile = File(...), db: Session = Depends(get_session)):
    """Add a preserved still variant and select it as this scene's image input."""
    return await _store_scene_image_upload(scene_id, file, db, end_frame=False)


@router.post("/{scene_id}/end-frame/upload", status_code=201)
async def upload_scene_end_frame(scene_id: int, file: UploadFile = File(...), db: Session = Depends(get_session)):
    """Pin an uploaded ending image on a route supporting target end frames."""
    return await _store_scene_image_upload(scene_id, file, db, end_frame=True)


@router.post("/{scene_id}/upload-video", status_code=201)
async def upload_scene_video(
    scene_id: int,
    file: UploadFile = File(...),
    db: Session = Depends(get_session),
):
    """Skip generation — upload a pre-made MP4 and register it as the
    scene's active video variant. Status flips to 'done', last_frame gets
    re-extracted so downstream chaining stays consistent."""
    scene = db.get(Scene, scene_id)
    if not scene:
        raise HTTPException(404, "Scene not found")
    _ensure_scene_idle(scene, db, include_remote_job=True)

    filename = safe_original_name(file.filename, "uploaded.mp4")
    try:
        ext = validated_extension(
            file.filename, VIDEO_EXTENSIONS, fallback="uploaded.mp4",
        )
        dest_path = upload_destination(
            scene.project_id, "videos", f"scene_{scene.id}_upload", ext,
        )
        await save_upload_limited(
            file, dest_path, max_bytes=MAX_VIDEO_UPLOAD_BYTES,
        )
        await validate_media_async(dest_path, "video")
    except MediaValidationError as exc:
        remove_storage_file(locals().get("dest_path"))
        raise HTTPException(400, str(exc)) from exc

    # Register as a new video asset and make it active via the same path the
    # generated videos take, so the variant gallery / activate / delete flow
    # works identically.
    from app.services.versioning import make_active
    from app.services.generation_service import _prepare_generated_video

    # Validate extraction before registering the asset. The helper updates
    # the stable chain anchor atomically, preserving the old one on failure.
    try:
        last_frame_dest = await _prepare_generated_video(scene, dest_path)
    except Exception as exc:
        remove_storage_file(dest_path)
        raise HTTPException(400, str(exc)) from exc

    asset = SceneAsset(
        scene_id=scene.id,
        asset_type="video",
        file_path=dest_path,
        is_active=False,  # make_active flips this
        model_used="uploaded",
        cost_usd=0.0,
        cost_detail="user-uploaded video (no generation cost)",
        metadata_json=json.dumps({"provider": "upload", "uploaded_filename": filename}),
    )
    make_active(
        db,
        target=asset,
        siblings_filter=[
            SceneAsset.scene_id == scene.id,
            SceneAsset.asset_type == "video",
        ],
        on_active_change=lambda a: setattr(scene, "video_path", a.file_path),
    )

    scene.extracted_last_frame_path = last_frame_dest

    scene.status = "done"
    scene.error_message = None
    db.add(scene)
    db.commit()
    return {"scene_id": scene.id, "asset_id": asset.id, "file_path": dest_path}
