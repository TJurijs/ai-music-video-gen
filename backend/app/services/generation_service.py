"""Generation orchestrator: image → video per scene.

Three video providers, picked per scene:

1) OpenRouter image-to-video (default) — most scenes. Sends a first_frame
   (the scene's reference still or, when chained, the prev scene's
   extracted last frame) + optional input_references (Seedance only) to
   OpenRouter's /videos endpoint. Cheap, no audio.

2) fal audio-driven video (opt-in via `scene.audio_sync_enabled`). Seedance
   and Wan 3 R2V use the song slice + character references with no exact first frame;
   Wan 2.7 I2V and LTX 2.5 Fast/Pro A2V use the song slice + scene/chained
   first frame. LTX Pro also offers a separate frame-only route.

3) Direct HeyGen Video 1: exact first-frame animation, character references,
   or the scene song plus named character portraits and a composition still.
   Saved idempotent requests recover uncertain submissions without a new charge.

Other lipsync paths (post-process via OmniHuman / LatentSync / etc) were
explored and removed; the song's audio is otherwise muxed verbatim at the
assembly stage. Runs as a FastAPI BackgroundTask.
"""

import asyncio
import hashlib
import json
import os
import re
import subprocess
import uuid
from datetime import datetime
from functools import lru_cache
import httpx
from sqlmodel import Session, select, or_, and_
from app.config import FAL_FRAME_AUDIO_ROUTES, settings, VIDEO_MODELS, IMAGE_MODELS, video_durations, video_uses_audio_input
from app.models import Scene, SceneAsset, GenerationJob, Project, Character, Song
from app.services import openrouter, fal_client, heygen, pricing
from app.services.image_models import check_image_references, image_extension
from app.services.media_files import remove_storage_file, validate_media
from app.services.versioning import make_active
from app.services.scene_timing import active_video_timing_matches
from app.services.end_frame import target_end_frame, extract_anchor
from app.services.provider_io import log_provider, RemoteJobFailedError
from app.services.video_capabilities import SEEDANCE_REFERENCE_LIMIT, WAN_REFERENCE_LIMIT, validate_reference_count, video_capability_routes
from app.services.reference_inputs import explicit_references, unique_paths, reference_prompt


def _sync_scene_pointer(scene: Scene, asset_type: str, file_path: str | None) -> None:
    """Mirror an active SceneAsset's file_path onto the matching `Scene.*_path`
    convenience field that other code reads directly."""
    if asset_type == "image":
        scene.reference_image_path = file_path
    elif asset_type == "video":
        scene.video_path = file_path


def _save_asset(
    db: Session, scene: Scene, asset_type: str, file_path: str,
    model_used: str, cost_usd: float, cost_detail: str | None = None,
    metadata: dict | None = None,
) -> SceneAsset:
    """Insert a new SceneAsset, deactivate prior actives of the same type for
    this scene, and update the Scene's compat path pointer to the new file."""
    if asset_type == "video":
        # Keep the song window with the render. Equal clip lengths alone do
        # not make a video suitable after its scene moves along the song.
        metadata = dict(metadata or {})
        metadata.setdefault("audio_start", scene.audio_start)
        metadata.setdefault("audio_end", scene.audio_end)
    asset = SceneAsset(
        scene_id=scene.id,
        asset_type=asset_type,
        file_path=file_path,
        model_used=model_used,
        cost_usd=cost_usd,
        cost_detail=cost_detail,
        metadata_json=json.dumps(metadata) if metadata else None,
    )
    make_active(
        db,
        target=asset,
        siblings_filter=[
            SceneAsset.scene_id == scene.id,
            SceneAsset.asset_type == asset_type,
        ],
        on_active_change=lambda a: (
            _sync_scene_pointer(scene, asset_type, a.file_path),
            db.add(scene),
        ),
    )
    db.commit()
    db.refresh(asset)
    return asset


def _activate_asset(db: Session, asset: SceneAsset) -> None:
    """Mark this asset as the active one for its (scene, asset_type)."""
    scene = db.get(Scene, asset.scene_id)
    make_active(
        db,
        target=asset,
        siblings_filter=[
            SceneAsset.scene_id == asset.scene_id,
            SceneAsset.asset_type == asset.asset_type,
        ],
        on_active_change=lambda a: scene and (
            _sync_scene_pointer(scene, a.asset_type, a.file_path),
            db.add(scene),
        ),
    )
    db.commit()


def _storage(project_id: int, *parts) -> str:
    path = os.path.join(settings.storage_dir, str(project_id), *parts)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    return path


def _probe_duration(path: str) -> float | None:
    """Return the exact duration of an audio/video file in seconds (via
    ffprobe), or None if ffprobe isn't available or the file is unreadable.

    Used by the audio-sync route to diagnose duration drift — e.g. when
    fal returns a 9s clip after we asked for 15s, the audio file's actual
    length explains it (the song ended before the requested window did)."""
    try:
        proc = subprocess.run(
            [
                "ffprobe", "-v", "error",
                "-show_entries", "format=duration",
                "-of", "default=noprint_wrappers=1:nokey=1",
                path,
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=10,
        )
        if proc.returncode != 0:
            return None
        return float(proc.stdout.strip())
    except Exception:
        return None


def _extract_last_frame(video_path: str, dest_path: str) -> bool:
    """Extract the last frame of `video_path` to `dest_path` as a JPG.

    Used by scene-chaining: when scene N+1 has `chain_from_prev=True`, its
    video gen takes scene N's actual last rendered frame (this JPG) as its
    `first_frame_path`, producing a pixel-perfect handoff at the seam.

    Implementation: seek to a few seconds before EOF (cheap), then decode
    every frame in that tail window with `-update 1` (no `-frames:v 1`).
    `-update` overwrites the same output file on each decoded frame, so
    the final file on disk is the genuine last frame of the video.

    Historical bug (fixed 2026-05): we used `-sseof -0.5 ... -frames:v 1`,
    which writes the FIRST frame inside the last 0.5s window — i.e. ~12
    frames (at 24fps) before the real end. Scene N+1's chained first
    frame visibly differed from the end of scene N's video.

    Returns True on success, False on failure (e.g. ffmpeg not installed,
    video unreadable). Failure is non-fatal: chaining falls back to the
    planned still on consumption.
    """
    import subprocess
    try:
        os.makedirs(os.path.dirname(dest_path), exist_ok=True)
        proc = subprocess.run(
            [
                "ffmpeg", "-y", "-v", "error",
                # Seek to 3s before EOF. Cheap (no full-video decode) and
                # wide enough to cover any reasonable video framerate +
                # GOP boundary so the decoder lands on a keyframe before
                # the tail.
                "-sseof", "-3",
                "-i", video_path,
                # Overwrite the output file on every decoded frame. After
                # ffmpeg processes the entire tail window, the file on
                # disk holds the *last* decoded frame. NO `-frames:v 1`
                # here — that would stop at the first frame instead.
                "-update", "1",
                "-q:v", "2",              # high JPEG quality
                dest_path,
            ],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=30,
        )
        if proc.returncode != 0 or not os.path.exists(dest_path):
            log_provider(f"[chain] last-frame extract failed for {video_path}: {(proc.stderr or '')[-300:]}")
            return False
        return True
    except Exception as e:
        log_provider(f"[chain] last-frame extract exception for {video_path}: {e}")
        return False


def _conform_audio_driven_video_duration(
    video_path: str, expected: float, *, max_overrun: float = 0.25,
) -> None:
    """Remove provider frame-grid rounding without stretching a short render.

    Hold the final frame for small provider shortfalls (up to 350ms, limited
    to 3% of the scene with a 120ms rounding allowance). Never stretch motion
    or shift song timing. A materially short response remains a recoverable
    provider result; it cannot replace the active scene or trigger a resubmit.
    """
    probe = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0",
         "-show_entries", "stream=duration", "-of", "json", video_path],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30,
    )
    try:
        actual = float(json.loads(probe.stdout)["streams"][0]["duration"])
    except (ValueError, KeyError, IndexError, TypeError) as exc:
        raise RuntimeError("The provider video has no readable video duration.") from exc
    max_hold = max(0.12, min(0.35, expected * 0.03))
    if probe.returncode != 0 or actual < expected - max_hold or actual > expected + max_overrun:
        raise RuntimeError(
            f"The provider returned {actual:.3f}s of video for a {expected:g}s scene. "
            "The saved render was not activated because its duration differs from the scene plan."
        )
    if abs(actual - expected) <= 0.005:
        return
    temporary = f"{video_path}.{uuid.uuid4().hex}.timed.mp4"
    try:
        result = subprocess.run(
            ["ffmpeg", "-y", "-v", "error", "-i", video_path,
             "-map", "0:v:0", "-map", "0:a?",
             "-vf", f"tpad=stop_mode=clone:stop_duration={max_hold}",
             "-t", str(expected), "-c:v", "libx264", "-preset", "fast",
             "-crf", "18", "-c:a", "aac", "-movflags", "+faststart", temporary],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=180,
        )
        if result.returncode != 0:
            raise RuntimeError(f"Could not preserve the scene's exact duration: {result.stderr[-300:]}")
        validate_media(temporary, "video")
        os.replace(temporary, video_path)
    finally:
        remove_storage_file(temporary)


async def _prepare_generated_video(scene: Scene, video_path: str) -> str:
    """Validate a provider download and atomically refresh its chain anchor.

    The prior anchor remains available until both the new video and extracted
    frame pass validation.  A failed provider download can therefore never
    poison downstream chaining or replace a known-good last frame.
    """
    await asyncio.to_thread(validate_media, video_path, "video")
    final_frame = _storage(
        scene.project_id, "extracted", f"scene_{scene.order}_last.jpg",
    )
    temporary_frame = _storage(
        scene.project_id,
        "extracted",
        f"scene_{scene.order}_last_{uuid.uuid4().hex}.tmp.jpg",
    )
    try:
        extracted = await asyncio.to_thread(
            _extract_last_frame, video_path, temporary_frame,
        )
        if not extracted:
            raise RuntimeError(
                "The generated video downloaded, but its final frame could not "
                "be decoded. The render was not activated; retry generation."
            )
        await asyncio.to_thread(validate_media, temporary_frame, "image")
        os.replace(temporary_frame, final_frame)
    finally:
        remove_storage_file(temporary_frame)
    scene.extracted_last_frame_path = final_frame
    return final_frame


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------

async def generate_scene(
    scene_id: int,
    engine,
    phase: str = "all",
    run_id: str | None = None,
    force: bool = False,
) -> None:
    """Run the scene pipeline.

    phase:
      - "image":  reference still only. Lets the user review
                  before paying for video.
      - "video":  video gen. Skips image step if a reference already exists;
                  auto-generates one if missing. Skips image entirely when
                  scene.chain_from_prev is True (the prev scene's extracted
                  last frame is used as the first_frame instead).
      - "all":    image → video.
    """
    with Session(engine) as db:
        scene = db.get(Scene, scene_id)
        if not scene:
            return
        if run_id and scene.generation_run_id != run_id:
            # A stale background callback must never run after a newer claim.
            return
        try:
            # A queued run may have been stopped before its callback starts.
            # Only the atomic claim clears a previous run's cancellation flag.
            if scene.cancel_requested:
                raise asyncio.CancelledError()
            await _run_pipeline(scene, db, engine, phase=phase, force=force)
        except asyncio.CancelledError:
            # User pressed Stop — mark cancelled, don't propagate
            db.refresh(scene)
            has_existing_video = bool(
                scene.video_path and os.path.exists(scene.video_path) and active_video_timing_matches(db, scene)
            )
            scene.status = "done" if has_existing_video else "cancelled"
            scene.error_message = (
                "New generation was cancelled; the existing active video "
                "was preserved."
                if has_existing_video
                else None
            )
            scene.cancel_requested = False
            db.add(scene); db.commit()
        except Exception as e:
            # Variant generation is non-destructive. If an older active video
            # still exists, keep the scene assembly-ready and surface the new
            # attempt's error separately instead of invalidating good work.
            scene.status = (
                "done"
                if scene.video_path and os.path.exists(scene.video_path) and active_video_timing_matches(db, scene)
                else "error"
            )
            resumable = _find_resumable_video_job(db, scene)
            scene.error_message = (
                f"{str(e)[:350]} Resume to retrieve the saved provider job without a new render charge."
                if resumable else str(e)[:500]
            )
            db.add(scene)
            db.commit()
            raise
        finally:
            db.refresh(scene)
            if not run_id or scene.generation_run_id == run_id:
                scene.generation_run_id = None
                scene.generation_phase = None
                scene.generation_requested_at = None
                db.add(scene)
                db.commit()


def _check_cancelled(engine, scene_id: int) -> bool:
    """Re-read the scene from DB to see if cancel was requested mid-flight."""
    with Session(engine) as s:
        sc = s.get(Scene, scene_id)
        return bool(sc and sc.cancel_requested)


def _needs_scene_still(scene: Scene, model: dict, phase: str, force: bool, *, has_references: bool) -> bool:
    """Keep the billable still decision identical in preflight and execution."""
    if phase == "image":
        return True
    if scene.chain_from_prev:
        return False
    audio = video_uses_audio_input(model, scene.audio_sync_enabled)
    if not audio and scene.video_reference_mode == "character" and model.get("supports_reference_images"):
        return False
    if force and phase == "all":
        return True
    if scene.reference_image_path and os.path.isfile(scene.reference_image_path):
        return False
    # Song + reference routes can compose directly from portraits or locations.
    return not (audio and model.get("audio_input_mode") not in FAL_FRAME_AUDIO_ROUTES and has_references)


def _uses_fal_frames(model: dict, *, audio: bool) -> bool:
    """Some fal models expose distinct frame-only and song-driven endpoints."""
    return not audio and bool(model.get("fal_kling_mode") or model.get("fal_frame_mode"))


async def _run_pipeline(
    scene: Scene,
    db: Session,
    engine,
    phase: str = "all",
    force: bool = False,
) -> None:
    if phase == "image":
        await _generate_image(scene, db)
        if _check_cancelled(engine, scene.id):
            raise asyncio.CancelledError()
        scene.status = (
            "done"
            if scene.video_path and os.path.exists(scene.video_path) and active_video_timing_matches(db, scene)
            else "image_ready"
        )
        db.add(scene); db.commit()
        return

    # Paid work belongs to its saved request, even if the scene's settings,
    # source files, or current catalog changed after submission.
    resumable = _find_resumable_video_job(db, scene)
    if resumable:
        scene.status = "generating_video"
        db.add(scene)
        db.commit()
        resume = (
            _resume_fal_video_job if resumable.provider == "fal"
            else _resume_heygen_video_job if resumable.provider == "heygen"
            else _resume_openrouter_video_job
        )
        await resume(scene, db, resumable, engine)
        scene.status = "done"
        db.add(scene)
        db.commit()
        return

    model_cfg = VIDEO_MODELS.get(scene.video_model)
    if not model_cfg:
        raise RuntimeError(
            f"Unknown video model '{scene.video_model}'. Choose an available "
            "model from the video model reference before generating."
        )
    if model_cfg.get("available") is False:
        raise RuntimeError(model_cfg.get("unavailable_reason") or "This video model is unavailable.")
    if model_cfg.get("standard_unavailable_reason") and not video_uses_audio_input(model_cfg, scene.audio_sync_enabled):
        raise RuntimeError(model_cfg["standard_unavailable_reason"])

    # Decide which video route to take.
    target_end_frame(scene, model_cfg)
    _validate_video_references(scene, db, model_cfg)
    use_audio_sync = video_uses_audio_input(model_cfg, scene.audio_sync_enabled)
    use_fal_frames = _uses_fal_frames(model_cfg, audio=use_audio_sync)
    needs_still = _needs_scene_still(
        scene, model_cfg, phase, force,
        has_references=use_audio_sync and bool(_video_reference_paths(scene, db)),
    )
    if model_cfg.get("provider", "openrouter") == "openrouter" and not use_audio_sync:
        _openrouter_output(scene, db, model_cfg)
    if use_fal_frames:
        _fal_frame_settings(scene, db, model_cfg)
        if not settings.fal_api_key:
            raise RuntimeError("FAL_API_KEY is missing. No image or video generation was submitted.")
    if model_cfg.get("provider") == "heygen" and not settings.heygen_api_key.strip():
        raise RuntimeError("HEYGEN_API_KEY is missing. No image or video generation was submitted.")
    if model_cfg.get("provider") == "heygen":
        _heygen_inputs(scene, db, allow_missing_still=needs_still)
    if use_audio_sync and model_cfg.get("provider") != "heygen" and not settings.fal_api_key:
        raise RuntimeError(
            "Audio-sync requires FAL_API_KEY in .env. Add the key or turn "
            "off audio-sync on this scene. No image or video generation was submitted."
        )
    if use_audio_sync and model_cfg.get("audio_input_mode") in FAL_FRAME_AUDIO_ROUTES:
        _frame_audio_request_settings(scene, db, model_cfg)
    if use_audio_sync and model_cfg.get("audio_input_mode") == "wan_r2v":
        _wan_reference_request_settings(scene, db, model_cfg)
        reference_paths, _, _ = _wan_reference_paths(scene, db, allow_missing_still=needs_still)
        for path in reference_paths:
            await asyncio.to_thread(_validate_wan_reference_image, path)
    if use_audio_sync and model_cfg.get("fal_r2v_model_id") and model_cfg.get("audio_input_mode") != "wan_r2v":
        _validate_seedance_reference_inputs(scene, db, model_cfg, pending_still=needs_still)

    if needs_still:
        await _generate_image(scene, db)
        if _check_cancelled(engine, scene.id):
            raise asyncio.CancelledError()

    if use_fal_frames:
        await _generate_video_fal_frames(scene, db, model_cfg, engine=engine)
    elif model_cfg.get("provider") == "heygen":
        await _generate_video_heygen(scene, db, model_cfg, engine=engine)
    elif use_audio_sync:
        if model_cfg.get("audio_input_mode") in FAL_FRAME_AUDIO_ROUTES:
            await _generate_video_fal_frame_audio(scene, db, model_cfg, engine=engine)
        elif model_cfg.get("audio_input_mode") == "wan_r2v":
            await _generate_video_fal_reference_audio(scene, db, model_cfg, engine=engine)
        else:
            await _generate_video_fal_seedance_audio(scene, db, model_cfg, engine=engine)
    else:
        await _generate_video_openrouter(scene, db, model_cfg, engine=engine)

    scene.status = "done"
    db.add(scene)
    db.commit()


# ---------------------------------------------------------------------------
# Image generation (OpenRouter)
# ---------------------------------------------------------------------------

async def _generate_image(scene: Scene, db: Session) -> None:
    image_cfg = IMAGE_MODELS.get(scene.image_model)
    if not image_cfg or image_cfg.get("available") is False:
        raise RuntimeError(
            (image_cfg or {}).get("unavailable_reason")
            or f"Image model '{scene.image_model}' is unavailable. Choose an available model."
        )
    prompt = scene.image_prompt or scene.description or "Cinematic music video scene"
    prompt = _append_style(prompt, db, scene.project_id)

    # Aspect ratio matters: this image becomes the first frame of the video,
    # which is rendered at project.aspect_ratio. If the image is 1:1 and the
    # video is 16:9, the model has to crop or letterbox — looks bad.
    project = db.get(Project, scene.project_id)
    aspect = project.aspect_ratio if project else "16:9"

    # Scene content decides casting; appended visual-treatment text cannot
    # silently add portraits that are absent from the editor's input summary.
    references = explicit_references(scene, db, "image")
    ref_paths = _generation_reference_paths(scene, db, "image", references=references)
    await asyncio.to_thread(check_image_references, image_cfg, ref_paths)
    char_count = len(_generation_reference_paths(scene, db, "image", references=references, characters_only=True))
    prompt = reference_prompt(prompt, ref_paths, references)

    scene.status = "generating_image"
    db.add(scene); db.commit()
    cost, detail = pricing.image_cost(scene.image_model, len(ref_paths))
    snapshot = {
        "prompt": prompt, "reference_image_paths": ref_paths, "visual_references": references,
        "route": f"openrouter-{image_cfg['route']}", "model_key": scene.image_model,
        "model_id": image_cfg["model_id"], "aspect_ratio": aspect,
    }
    job = _create_job(db, scene, "image", "openrouter", cost, detail, request_snapshot=snapshot)
    dest: str | None = None
    temporary: str | None = None
    try:
        image_result = await openrouter.generate_image(
            prompt, scene.image_model, reference_image_paths=ref_paths,
            aspect_ratio=aspect,
        )
        image_bytes = image_result.data
        if image_result.cost_usd is not None:
            cost = image_result.cost_usd
            detail = f"{detail} · actual OpenRouter usage"
        job.cost_usd = cost
        job.cost_detail = detail
        job.external_id = image_result.generation_id
        job.request_json = json.dumps({
            **snapshot,
            "generation_id": image_result.generation_id,
            "usage": image_result.usage,
        }, ensure_ascii=False)
        # Reserve an asset row first so we can use its id in the filename;
        # then write the bytes to that filename.
        dest = _storage(
            scene.project_id,
            "images",
            f"scene_{scene.id}_{uuid.uuid4().hex}.{image_extension(image_bytes)}",
        )
        temporary = f"{dest}.{uuid.uuid4().hex}.tmp"
        with open(temporary, "xb") as f:
            f.write(image_bytes)
            f.flush()
            os.fsync(f.fileno())
        os.replace(temporary, dest)
        await asyncio.to_thread(validate_media, dest, "image")
        _save_asset(
            db, scene, "image", dest,
            model_used=scene.image_model, cost_usd=cost, cost_detail=detail,
            metadata={
                "prompt": prompt,
                "char_refs": char_count,
                "image_refs": len(ref_paths),
                "visual_references": references,
                "reference_image_paths": ref_paths,
                "provider_cost_usd": image_result.cost_usd,
                "generation_id": image_result.generation_id,
            },
        )
        job.status = "completed"
        job.result_path = dest
    except Exception as e:
        remove_storage_file(temporary)
        if dest and job.result_path != dest:
            remove_storage_file(dest)
        if isinstance(e, openrouter.ImageGenerationError):
            job.external_id = e.generation_id
            if e.cost_usd is not None:
                job.cost_usd = e.cost_usd
                job.cost_detail = f"{detail} · actual OpenRouter usage (failed output)"
            job.request_json = json.dumps({**snapshot, "usage": e.usage}, ensure_ascii=False)
        job.status = "failed"; job.error = str(e); raise
    finally:
        job.completed_at = datetime.utcnow()
        db.add(job); db.commit()


def _generation_reference_paths(scene: Scene, db: Session, usage: str, *, references=None, characters_only=False) -> list[str]:
    references = explicit_references(scene, db, usage) if references is None else references
    # An explicit view can deliberately show a newer appearance from a video.
    # Do not send the old cast portrait as a competing identity for that name.
    names = {" ".join(ref["label"].split()).casefold() for ref in references if ref["role"] == "character"}
    replaced = {
        character.reference_image_path for character in db.exec(
            select(Character).where(Character.project_id == scene.project_id)
        ).all() if " ".join(character.name.split()).casefold() in names
    }
    return unique_paths([path for path in _find_character_references(scene, db) if path not in replaced] + [
        ref["file_path"] for ref in references if not characters_only or ref["role"] == "character"
    ])


def _video_reference_paths(scene: Scene, db: Session) -> list[str]:
    return _generation_reference_paths(scene, db, "video")


def _validate_video_references(scene: Scene, db: Session, config: dict) -> list[dict]:
    """Reject unsupported attachments before any image or video is billed."""
    from app.services.prompt_references import validate_video_prompt_tags
    validate_video_prompt_tags(scene.video_prompt or scene.description or "", config)
    references = explicit_references(scene, db, "video")
    if (scene.video_reference_mode == "character" and config.get("max_reference_images")
            and not video_uses_audio_input(config, scene.audio_sync_enabled)):
        count = len(_generation_reference_paths(scene, db, "video", references=references))
        if count > config["max_reference_images"]:
            raise RuntimeError(
                f"{config['name']} accepts at most {config['max_reference_images']} image references. "
                f"{count} are selected. Remove a reference or set it to Image only."
            )
    if not references:
        return references
    if config.get("fal_kling_mode"):
        from app.services.kling_elements import resolve_elements, resolve_reference_images, validate_reference_inputs
        elements = resolve_elements(scene, db, config=config)
        if config.get("fal_kling_mode") == "o3":
            validate_reference_inputs(elements, resolve_reference_images(scene, db, config))
        return references
    audio = video_uses_audio_input(config, scene.audio_sync_enabled)
    mode = "audio" if audio else scene.video_reference_mode or "frame"
    route = next((item for item in video_capability_routes(config) if item["mode"] == mode), None)
    if not route or not route["imageReferences"]:
        raise RuntimeError(
            f"{config.get('name', scene.video_model)} cannot use attached image references in this mode. "
            "Set these attachments to Image only to compose the first frame, or choose a video reference mode that supports them."
        )
    return references


def _find_character_references(scene: Scene, db: Session) -> list[str]:
    """Return reference image paths for any characters whose name appears in
    ANY of the scene's video_prompt, image_prompt, or description.

    Deliberately read the stored scene content, never a provider prompt that
    includes project style or generated reference instructions. This matches
    the editor's visible cast count and keeps visual treatment out of casting.

    Why all three: when a scene is rewritten to use "they" / "the trio" /
    "she" in the motion prompt (video_prompt) but still names characters
    in the still composition (image_prompt), the names exist in the scene
    record — just not in the field we'd otherwise inspect. Without
    matching against all three, a user who writes pronoun-heavy video
    prompts gets ZERO character refs passed, which on the audio-sync
    (R2V) route means the model has no identity anchor at all.

    Also matches single tokens of multi-word names (e.g. "Elias" matches
    a character named "Elias Thorne"), since people commonly drop surnames
    in dialogue-style prompts.
    """
    chars = db.exec(
        select(Character).where(Character.project_id == scene.project_id)
    ).all()
    haystack = " ".join([
        scene.video_prompt or "",
        scene.image_prompt or "",
        scene.description or "",
    ]).lower()
    refs: list[str] = []
    for c in chars:
        if not c.reference_image_path or not os.path.exists(c.reference_image_path):
            continue
        name = (c.name or "").lower().strip()
        if not name:
            continue
        # Match full name OR any individual token (single-word names match
        # themselves; multi-word names like "Elias Thorne" also match
        # bare "Elias").
        candidates = [name, *name.split()]
        matched = any(
            candidate
            and re.search(
                rf"(?<!\w){re.escape(candidate)}(?!\w)",
                haystack,
                flags=re.IGNORECASE,
            )
            for candidate in candidates
        )
        if matched:
            refs.append(c.reference_image_path)
    return refs


# ---------------------------------------------------------------------------
# Video generation — OpenRouter (text/image to video)
# ---------------------------------------------------------------------------

async def _resume_openrouter_video_job(
    scene: Scene,
    db: Session,
    job: GenerationJob,
    engine=None,
) -> None:
    """Finish an already-submitted OpenRouter job without rebuilding inputs."""
    snapshot = _job_snapshot(job)
    job_id = job.external_id
    if not job_id:
        raise RuntimeError("Saved OpenRouter job has no provider request ID.")
    log_provider(f"[resume] scene {scene.id}: polling existing OpenRouter job {job_id}")

    dest: str | None = None
    try:
        is_cancelled = (
            (lambda: _check_cancelled(engine, scene.id)) if engine else None
        )
        async def fetch_url():
            return await openrouter.poll_video_job(job_id, is_cancelled=is_cancelled)

        dest = _storage(
            scene.project_id,
            "videos",
            f"scene_{scene.id}_{uuid.uuid4().hex}.mp4",
        )
        video_url = await _retrieve_video_result(db, job, dest, fetch_url, openrouter.download_file)
        await _prepare_generated_video(scene, dest)
        _save_asset(
            db,
            scene,
            "video",
            dest,
            model_used=snapshot.get("model_key", scene.video_model),
            cost_usd=job.cost_usd,
            cost_detail=job.cost_detail,
            metadata={
                "duration": snapshot.get("duration"),
                "resolution": snapshot.get("resolution"),
                "aspect": snapshot.get("aspect_ratio"),
                "provider": "openrouter",
                "char_refs": snapshot.get("char_refs", 0),
                "image_refs": snapshot.get("image_refs"),
                "visual_references": snapshot.get("visual_references", []),
                "reference_image_paths": snapshot.get("reference_image_paths", []),
                "reference_mode": snapshot.get("reference_mode", "frame"),
                "chained_from": snapshot.get("chained_from"),
                "resumed": True,
                "target_end_frame_source_scene_id": snapshot.get("target_end_frame_source_scene_id"),
                "target_end_frame_path": snapshot.get("target_end_frame_path"),
            },
        )
        job.status = "completed"
        job.result_url = video_url
        job.result_path = dest
        job.error = None
    except asyncio.CancelledError:
        job.status = "running"
        job.error = (
            "Local polling stopped by user; retry to resume this existing "
            "provider job."
        )
        raise
    except openrouter.RemoteJobPendingError as exc:
        job.status = "running"
        job.error = str(exc)
        raise
    except Exception as exc:
        if dest and job.result_path != dest:
            remove_storage_file(dest)
        _record_video_failure(job, exc)
        raise
    finally:
        job.completed_at = (
            datetime.utcnow()
            if job.status in ("completed", "failed", "cancelled")
            else None
        )
        db.add(job)
        db.add(scene)
        db.commit()


async def _resume_fal_video_job(
    scene: Scene,
    db: Session,
    job: GenerationJob,
    engine=None,
    *, resumed=True,
) -> None:
    """Finish an already-submitted fal job from its persisted queue URLs."""
    snapshot = _job_snapshot(job)
    submission = snapshot.get("submission")
    if not isinstance(submission, dict) and not job.result_url:
        job.status = "running"
        job.error = "Saved fal job is missing its queue URLs and cannot be resumed."
        job.completed_at = None
        db.add(job)
        db.commit()
        raise RuntimeError(job.error)

    log_provider(f"[resume] scene {scene.id}: polling existing fal job {job.external_id}")
    dest: str | None = None
    try:
        is_cancelled = (
            (lambda: _check_cancelled(engine, scene.id)) if engine else None
        )
        async def fetch_url():
            if not isinstance(submission, dict):
                raise RuntimeError("Saved fal job is missing queue URLs needed to refresh its download link.")
            result = await fal_client.poll(
                submission, timeout=900, interval=8, is_cancelled=is_cancelled,
            )
            video_url = fal_client.extract_video_url(result)
            if not video_url:
                raise RuntimeError("fal completed the saved job but returned no playable video URL.")
            return video_url

        dest = _storage(
            scene.project_id,
            "videos",
            f"scene_{scene.id}_{uuid.uuid4().hex}.mp4",
        )
        video_url = await _retrieve_video_result(db, job, dest, fetch_url, fal_client.download_file)
        if snapshot.get("route") in ("kling-elements", "fal-frames"):
            actual = await asyncio.to_thread(_probe_duration, dest)
            if actual is None or abs(actual - snapshot["duration"]) > 0.05:
                raise RuntimeError(f"{snapshot.get('model_key', 'fal')} returned {actual}s for a {snapshot['duration']}s scene. The active video was preserved. Resume retrieves the same provider job without a new render charge.")
        if snapshot.get("route") in (*FAL_FRAME_AUDIO_ROUTES.values(), "wan-r2v-audio"):
            await _conform_fal_audio_duration(dest, snapshot["duration"], snapshot["route"])
        await _prepare_generated_video(scene, dest)
        rendered_duration = await asyncio.to_thread(_probe_duration, dest)
        audio_duration = snapshot.get("audio_duration")
        route = snapshot.get("route", "fal-video")
        _save_asset(
            db,
            scene,
            "video",
            dest,
            model_used=snapshot.get("model_key", scene.video_model),
            cost_usd=job.cost_usd,
            cost_detail=job.cost_detail,
            metadata={
                "duration": snapshot.get("duration"),
                "rendered_duration": (
                    round(rendered_duration, 2) if rendered_duration else None
                ),
                "audio_duration": audio_duration,
                "resolution": snapshot.get("resolution"),
                "aspect": snapshot.get("aspect_ratio"),
                "provider": "fal",
                "route": route,
                "audio_synced": route not in ("kling-elements", "fal-frames"),
                "audio_reference_used": route not in ("kling-elements", "fal-frames"),
                "reference_mode": (
                    "frame" if route in (*FAL_FRAME_AUDIO_ROUTES.values(), "kling-elements", "fal-frames") else "references"
                ),
                "frame_anchoring": snapshot.get("frame_anchoring"),
                "image_refs": snapshot.get("image_refs"),
                "visual_references": snapshot.get("visual_references", []),
                "reference_image_paths": snapshot.get("reference_image_paths", []),
                "char_refs": snapshot.get("char_refs"),
                "frame_ref_included": snapshot.get("frame_ref_included"),
                "chained_from": snapshot.get("chained_from"),
                "audio_start": snapshot.get("audio_start", scene.audio_start),
                "audio_end": snapshot.get("audio_end", scene.audio_end),
                "resumed": resumed,
                "elements": snapshot.get("elements"),
                "target_end_frame_used": bool(snapshot.get("target_end_frame_path")),
            },
        )
        job.status = "completed"
        job.result_url = video_url
        job.result_path = dest
        job.error = None
    except asyncio.CancelledError as exc:
        _record_fal_cancellation(job, exc)
        raise
    except fal_client.RemoteJobPendingError as exc:
        job.status = "running"
        job.error = str(exc)
        raise
    except Exception as exc:
        if dest and job.result_path != dest:
            remove_storage_file(dest)
        _record_video_failure(job, exc)
        raise
    finally:
        job.completed_at = (
            datetime.utcnow()
            if job.status in ("completed", "failed", "cancelled")
            else None
        )
        db.add(job)
        db.add(scene)
        db.commit()

def _kling_request_settings(scene, db, config):
    from app.services.kling_elements import resolve_elements, element_prompt, resolve_reference_images, validate_reference_inputs
    if scene.audio_sync_enabled:
        raise RuntimeError("Kling on fal does not accept uploaded audio references. Turn Audio reference off.")
    if scene.video_reference_mode != "frame":
        raise RuntimeError("This Kling workflow combines Elements with first-frame mode. Select First frame.")
    duration = _exact_video_duration(scene, config)
    if abs((scene.audio_end - scene.audio_start) - duration) > 0.001:
        raise RuntimeError("Kling requires a whole-second scene length from 3 to 15s. Change the length explicitly before generating; your scene timing has not been changed.")
    project = db.get(Project, scene.project_id)
    aspect = project.aspect_ratio if project else "16:9"
    if scene.resolution not in config["resolutions"] or aspect not in config["aspects"]:
        raise RuntimeError(f"{config['name']} requires {', '.join(config['resolutions'])} and a supported project format.")
    elements = resolve_elements(scene, db, config=config)
    images = resolve_reference_images(scene, db, config)
    if config.get("fal_kling_mode") == "o3":
        validate_reference_inputs(elements, images)
    for image in images:
        try:
            media = validate_media(image["file_path"], "image")
        except ValueError as exc:
            raise RuntimeError(f"Reference '{image['label']}' is unreadable. Attach another image.") from exc
        stream = next((stream for stream in media.get("streams", []) if stream.get("codec_type") == "video"), {})
        width, height = int(stream.get("width") or 0), int(stream.get("height") or 0)
        if min(width, height) < 300 or not 0.4 <= width / max(height, 1) <= 2.5 or os.path.getsize(image["file_path"]) > 50 * 1024 * 1024:
            raise RuntimeError(f"Reference '{image['label']}' needs at least 300px on each side, an aspect ratio from 0.4 to 2.5, and a file under 50MB. Use a larger crop or another image.")
    prompt = element_prompt(_append_style(scene.video_prompt or scene.description or "Cinematic shot", db, scene.project_id), elements, images)
    target_end_frame(scene, config)
    return duration, aspect, prompt, elements


def _fal_frame_settings(scene, db, config):
    if config.get("fal_kling_mode"):
        return _kling_request_settings(scene, db, config)
    from app.services.fal_frames import frame_payload
    if scene.audio_sync_enabled or scene.video_reference_mode != "frame":
        raise RuntimeError(f"{config['name']} requires First frame mode with song input off.")
    duration = _exact_video_duration(scene, config)
    project = db.get(Project, scene.project_id)
    aspect = project.aspect_ratio if project else "16:9"
    prompt = _append_style(scene.video_prompt or scene.description or "Cinematic shot", db, scene.project_id)
    # Validate the final prompt and all options before even a preparatory still is billed.
    frame_payload(config, prompt, duration, scene.resolution, aspect, "pending", target_end_frame(scene, config))
    return duration, aspect, prompt, []


async def _generate_video_fal_frames(scene, db, config, engine=None):
    """Submit once, save the exact payload, then use the shared fal recovery path."""
    from app.services.kling_elements import build_payload, resolve_reference_images
    from app.services.fal_frames import frame_payload, validate_frame
    duration, aspect, prompt, elements = _fal_frame_settings(scene, db, config)
    with_elements = bool(config.get("fal_kling_mode"))
    images = resolve_reference_images(scene, db, config) if with_elements else []
    first = scene.reference_image_path
    previous = None
    if scene.chain_from_prev:
        previous = db.exec(select(Scene).where(Scene.project_id == scene.project_id, Scene.order == scene.order - 1)).first()
        if not previous or not active_video_timing_matches(db, previous):
            raise RuntimeError("Generate the previous scene for its current song timing before chaining.")
        first = previous.extracted_last_frame_path
    if not first or not os.path.isfile(first):
        raise RuntimeError(f"{config['name']} needs a scene still or the previous rendered final frame.")
    end = target_end_frame(scene, config)
    paths = list(dict.fromkeys([first] + ([end] if end else []) + [p for e in elements for p in e["paths"]] + [image["file_path"] for image in images]))
    # Decode all selected files locally before uploading or submitting paid work.
    for path in paths:
        if with_elements:
            await asyncio.to_thread(validate_media, path, "image")
        else:
            await asyncio.to_thread(validate_frame, path, config)
    urls = dict(zip(paths, await asyncio.gather(*(fal_client.upload_file(p) for p in paths))))
    inputs = [{"frontal_image_url": urls[e["paths"][0]], "reference_image_urls": [urls[p] for p in e["paths"][1:]]} for e in elements]
    if with_elements:
        payload = build_payload(config, prompt, duration, urls[first], urls[end] if end else None, inputs, [urls[image["file_path"]] for image in images])
    else:
        payload = frame_payload(config, prompt, duration, scene.resolution, aspect, urls[first], urls[end] if end else None)
    cost, detail = pricing.video_cost(scene.video_model, duration, scene.resolution)
    snapshot = {"route": "kling-elements" if with_elements else "fal-frames", "model_key": scene.video_model, "model_id": config["model_id"],
                "duration": duration, "resolution": scene.resolution, "aspect_ratio": aspect,
                "reference_mode": "frame", "char_refs": len(elements) + sum(image["role"] == "character" for image in images), "payload": payload,
                "elements": [{k: v for k, v in e.items() if k != "paths"} for e in elements],
                "visual_references": explicit_references(scene, db, "video"),
                "reference_image_paths": [p for element in elements for p in element["paths"]] + [image["file_path"] for image in images],
                "image_refs": sum(len(element["paths"]) for element in elements) + len(images),
                "individual_reference_ids": [image["id"] for image in images],
                "target_end_frame_path": end, "first_frame_path": first,
                "chained_from": previous.id if previous else None,
                "audio_start": scene.audio_start, "audio_end": scene.audio_end}
    job = _create_job(db, scene, "video", "fal", cost, detail, request_snapshot=snapshot)
    try:
        if engine and _check_cancelled(engine, scene.id):
            raise asyncio.CancelledError()
        submission = await fal_client.submit(config["model_id"], payload)
        if not submission.get("request_id"):
            raise RuntimeError("fal returned no request ID. Check provider history before generating again.")
        snapshot["submission"] = submission
        job.external_id = submission["request_id"]
        job.request_json = json.dumps(snapshot, ensure_ascii=False)
        job.status = "running"
        scene.status = "generating_video"
        scene.openrouter_job_id = job.external_id
        db.add_all([job, scene]); db.commit()
    except asyncio.CancelledError as exc:
        _record_fal_cancellation(job, exc)
        db.add(job); db.commit()
        raise
    except Exception as exc:
        _record_video_failure(job, exc)
        if not job.external_id and (isinstance(exc, httpx.RequestError) or not re.search(r"fal submit failed \(4(?!08|29)\d\d\)", str(exc))):
            # fal has no idempotency key for this API. A lost POST response
            # cannot justify another paid submission; hold for reconciliation.
            snapshot["submission_uncertain"] = True
            job.request_json = json.dumps(snapshot, ensure_ascii=False)
            job.status = "running"
            job.error = f"{config['name']} submission was not confirmed. Check fal queue history and recover its request URLs before submitting again. " + str(exc)
        job.completed_at = datetime.utcnow() if job.status == "failed" else None
        db.add(job); db.commit()
        raise
    await _resume_fal_video_job(scene, db, job, engine, resumed=False)


def _openrouter_output(scene: Scene, db: Session, model_cfg: dict) -> tuple[int, str, str]:
    """Validate the actual output settings before even a preparatory still is billed."""
    duration = _exact_video_duration(scene, model_cfg)
    if scene.video_reference_mode == "character" and not model_cfg.get("supports_reference_images"):
        raise RuntimeError(
            f"{model_cfg['name']} does not support separate character references. "
            "Switch to First frame or choose a model with a character mode."
        )
    supported_res = model_cfg.get("resolutions") or ["720p"]
    if scene.resolution not in supported_res:
        raise RuntimeError(f"{model_cfg['name']} does not support {scene.resolution}. Choose {', '.join(supported_res)}.")
    project = db.get(Project, scene.project_id)
    aspect = project.aspect_ratio if project else "16:9"
    if aspect not in (model_cfg.get("aspects") or [aspect]):
        raise RuntimeError(f"{model_cfg['name']} does not support project aspect {aspect}. Choose a compatible model.")
    return duration, scene.resolution, aspect


async def _generate_video_openrouter(scene: Scene, db: Session, model_cfg: dict, engine=None) -> None:
    scene.status = "generating_video"
    db.add(scene); db.commit()

    resumable = _find_resumable_video_job(
        db, scene, "openrouter", route="openrouter-video",
    )
    if resumable:
        await _resume_openrouter_video_job(scene, db, resumable, engine)
        return
    references = _validate_video_references(scene, db, model_cfg)

    duration, resolution, aspect_ratio = _openrouter_output(scene, db, model_cfg)
    prompt = scene.video_prompt or scene.description or "Cinematic music video scene"
    prompt = _append_style(prompt, db, scene.project_id)

    # Frame conditioning and character-reference conditioning are distinct
    # OpenRouter modes. Sending both does not blend them: frame_images takes
    # precedence and the provider ignores input_references. Construct exactly
    # the mode selected on this scene.
    requested_reference_mode = getattr(scene, "video_reference_mode", "frame") or "frame"
    use_character_references = (
        requested_reference_mode == "character"
        and bool(model_cfg.get("supports_reference_images"))
    )
    if use_character_references and scene.chain_from_prev:
        raise RuntimeError(
            "Character-reference mode cannot be combined with scene chaining. "
            "Switch this scene to Frame mode or turn chaining off."
        )

    char_refs = _video_reference_paths(scene, db) if use_character_references else []
    char_count = len(_generation_reference_paths(scene, db, "video", references=references, characters_only=True)) if use_character_references else 0
    prompt = reference_prompt(prompt, char_refs, references)
    if use_character_references and not char_refs:
        raise RuntimeError(
            "Reference mode needs at least one attached image or named cast character "
            "with a portrait. Add an image reference or a character portrait before generating."
        )

    # Frame mode defaults to this scene's planned still. A chained scene uses
    # the previous clip's extracted final pixels. Character mode deliberately
    # sends no frame_images, otherwise OpenRouter would ignore the portraits.
    first_frame_path = None if use_character_references else scene.reference_image_path
    end_frame_path = target_end_frame(scene, model_cfg)
    if scene.chain_from_prev and not use_character_references:
        prev_scene = db.exec(
            select(Scene).where(
                Scene.project_id == scene.project_id,
                Scene.order == scene.order - 1,
            )
        ).first()
        if not prev_scene:
            raise RuntimeError(
                f"Scene {scene.id} has chain_from_prev=True but no previous "
                f"scene exists at order {scene.order - 1}."
            )
        if not active_video_timing_matches(db, prev_scene):
            raise RuntimeError(
                f"Scene {prev_scene.order}'s video belongs to an earlier song window. "
                "Regenerate it for its current timing before using its final frame."
            )
        if not prev_scene.extracted_last_frame_path or not os.path.exists(prev_scene.extracted_last_frame_path):
            raise RuntimeError(
                f"Scene {scene.id} is chained from scene {prev_scene.id} (order "
                f"{prev_scene.order}), but that scene's video hasn't been "
                f"rendered yet (no extracted last frame). Generate scene "
                f"{prev_scene.order} first, then retry."
            )
        first_frame_path = prev_scene.extracted_last_frame_path

        if end_frame_path:
            first_frame_path = _storage(scene.project_id, "extracted", f"scene_{scene.id}_start_{uuid.uuid4().hex}.png")
            await asyncio.to_thread(extract_anchor, prev_scene.video_path, first_frame_path, last=True)

    if not use_character_references and (not first_frame_path or not os.path.isfile(first_frame_path)):
        raise RuntimeError("Frame mode requires a first-frame image. Generate a still or choose another frame.")

    # Audio is never sent to this OpenRouter route — the song's audio is muxed
    # in verbatim at assembly time, so model-generated audio would just be
    # overwritten. Pricing reflects video-only (no audio surcharge).
    cost, detail = pricing.video_cost(
        scene.video_model, duration, resolution, with_audio=False,
        input_images=len(char_refs) if use_character_references else 1 + int(bool(end_frame_path)),
    )
    if char_refs:
        detail += f" + {len(char_refs)} image ref(s)"
        detail += " + character-reference mode"
    elif first_frame_path:
        detail += " + frame mode"
    if scene.chain_from_prev:
        detail += " + chained"
    if end_frame_path:
        detail += " + end-frame target"
    request_snapshot = {
        "route": "openrouter-video",
        "model_key": scene.video_model,
        "model_id": model_cfg["model_id"],
        "duration": duration,
        "resolution": resolution,
        "aspect_ratio": aspect_ratio,
        "reference_mode": "character" if use_character_references else "frame",
        "char_refs": char_count,
        "image_refs": len(char_refs),
        "visual_references": references,
        "reference_image_paths": char_refs,
        "prompt": prompt,
        "chained_from": prev_scene.id if scene.chain_from_prev else None,
    }
    if end_frame_path:
        with open(first_frame_path, "rb") as source:
            first_hash = hashlib.sha256(source.read()).hexdigest()
        with open(end_frame_path, "rb") as source:
            end_hash = hashlib.sha256(source.read()).hexdigest()
        request_snapshot.update({
            "first_frame_path": first_frame_path,
            "target_end_frame_path": end_frame_path,
            "target_end_frame_source_scene_id": scene.target_end_frame_source_scene_id,
            "first_frame_sha256": first_hash,
            "end_frame_sha256": end_hash,
            "prompt": prompt,
        })
    job = _create_job(
        db, scene, "video", "openrouter", cost, detail,
        request_snapshot=request_snapshot,
    )
    dest: str | None = None
    try:
        if job.external_id:
            job_id = job.external_id
            log_provider(f"[resume] scene {scene.id}: polling existing OpenRouter job {job_id}")
        else:
            if engine and _check_cancelled(engine, scene.id):
                raise asyncio.CancelledError()
            job_id = await openrouter.submit_video_job(
                prompt=prompt,
                model_id=model_cfg["model_id"],
                duration=duration,
                aspect_ratio=aspect_ratio,
                resolution=resolution,
                first_frame_path=first_frame_path,
                reference_image_paths=char_refs,
                **({"last_frame_path": end_frame_path} if end_frame_path else {}),
            )
            scene.openrouter_job_id = job_id
            job.external_id = job_id
            job.status = "running"
            db.add(scene); db.add(job); db.commit()

        scene_id = scene.id
        is_cancelled = (lambda: _check_cancelled(engine, scene_id)) if engine else None
        video_url = await openrouter.poll_video_job(job_id, is_cancelled=is_cancelled)
        job.result_url = video_url
        db.add(job)
        db.commit()
        dest = _storage(
            scene.project_id,
            "videos",
            f"scene_{scene.id}_{uuid.uuid4().hex}.mp4",
        )
        await openrouter.download_file(video_url, dest)
        await _prepare_generated_video(scene, dest)

        _save_asset(
            db, scene, "video", dest,
            model_used=request_snapshot.get("model_key", scene.video_model),
            cost_usd=cost, cost_detail=detail,
            metadata={
                "duration": request_snapshot.get("duration", duration),
                "resolution": request_snapshot.get("resolution", resolution),
                "aspect": request_snapshot.get("aspect_ratio", aspect_ratio),
                "provider": "openrouter",
                "char_refs": request_snapshot.get("char_refs", char_count),
                "image_refs": request_snapshot.get("image_refs", len(char_refs)),
                "visual_references": request_snapshot.get("visual_references", []),
                "reference_image_paths": request_snapshot.get("reference_image_paths", []),
                "reference_mode": request_snapshot.get("reference_mode", "frame"),
                "chained_from": request_snapshot.get("chained_from"),
                "target_end_frame_source_scene_id": request_snapshot.get("target_end_frame_source_scene_id"),
                "target_end_frame_path": request_snapshot.get("target_end_frame_path"),
            },
        )

        job.status = "completed"
        job.result_url = video_url
        job.result_path = dest
        job.error = None
    except asyncio.CancelledError:
        # OpenRouter exposes no cancellation endpoint in this integration.
        # Keep the handle so a retry resumes polling rather than paying twice.
        job.status = "running" if job.external_id else "cancelled"
        job.error = (
            "Local polling stopped by user; retry to resume this existing "
            "provider job."
        )
        raise
    except openrouter.RemoteJobPendingError as e:
        job.status = "running"
        job.error = str(e)
        raise
    except Exception as e:
        if dest and job.result_path != dest:
            remove_storage_file(dest)
        _record_video_failure(job, e)
        raise
    finally:
        job.completed_at = (
            datetime.utcnow()
            if job.status in ("completed", "failed", "cancelled")
            else None
        )
        db.add(job); db.add(scene); db.commit()


# ---------------------------------------------------------------------------
# fal video with opening/closing stills and song input
# ---------------------------------------------------------------------------

async def _conform_fal_audio_duration(destination: str, duration: int, route: str) -> None:
    # H3 aligns its output to an internal frame grid and can overrun by ~0.7s.
    # Trim only the tail, keeping the performance on the original song clock.
    options = {"max_overrun": 0.75} if route in ("h3-max-audio", "h3-max-turbo-audio") else {}
    await asyncio.to_thread(_conform_audio_driven_video_duration, destination, duration, **options)


def _frame_audio_request_settings(scene: Scene, db: Session, model_cfg: dict) -> tuple:
    _validate_video_references(scene, db, model_cfg)
    duration = _exact_video_duration(scene, model_cfg)
    supported_res = model_cfg.get("audio_resolutions") or model_cfg.get("resolutions") or []
    if scene.resolution not in supported_res:
        raise RuntimeError(
            f"{model_cfg['name']} song sync does not support {scene.resolution}. "
            f"Choose {', '.join(supported_res)} before generating."
        )
    project = db.get(Project, scene.project_id)
    aspect = project.aspect_ratio if project else "16:9"
    supported_aspects = model_cfg.get("audio_aspects") or model_cfg.get("aspects", [])
    if aspect not in supported_aspects:
        raise RuntimeError(
            f"{model_cfg['name']} song sync does not support project aspect {aspect}. "
            f"Supported aspects: {', '.join(supported_aspects)}."
        )
    prompt = _append_style(
        scene.video_prompt or scene.description or "Cinematic music video shot",
        db, scene.project_id,
    )
    _validate_frame_audio_prompt(prompt, model_cfg, duration)
    return duration, scene.resolution, aspect, prompt


def _validate_frame_audio_prompt(prompt: str, model_cfg: dict, duration: int) -> None:
    mode = model_cfg.get("audio_input_mode")
    if mode in ("h3_max", "h3_turbo") and len(prompt) > 50000:
        raise RuntimeError("H3 Max accepts at most 50,000 prompt characters including the visual style.")
    if mode == "wan_i2v" and len(prompt) > 5000:
        raise RuntimeError("Wan 2.7 song sync accepts at most 5,000 prompt characters, including the project style.")
    if mode == "h3_director":
        from app.services import fal_director
        if not fal_director.transport_available():
            raise RuntimeError("H3 Max Director needs the app's WebRTC dependency. Install the backend requirements and restart.")
        if len(prompt) > 50000:
            raise RuntimeError("H3 Max Director accepts up to 50,000 prompt characters.")
        fal_director.split_timeline(prompt, duration)


def _validate_fal_audio_start_frame(path: str, config: dict) -> None:
    limit_mb = config.get("frame_max_mb", 20 if config.get("audio_input_mode") == "wan_i2v" else None)
    if limit_mb and os.path.getsize(path) > limit_mb * 1024 * 1024:
        raise RuntimeError(f"{config['name']}'s first frame must be at most {limit_mb} MB. Use a smaller scene image.")


async def _generate_video_fal_frame_audio(
    scene: Scene, db: Session, model_cfg: dict, engine=None,
) -> None:
    """Render a scene with its song excerpt and selected opening/closing stills."""
    if not settings.fal_api_key:
        raise RuntimeError("Audio-sync requires FAL_API_KEY in .env.")

    mode = model_cfg["audio_input_mode"]
    route = FAL_FRAME_AUDIO_ROUTES[mode]
    director = mode == "h3_director"
    model_name = model_cfg.get("name", scene.video_model)

    scene.status = "generating_video"
    db.add(scene); db.commit()

    resumable = _find_resumable_video_job(
        db, scene, "fal", route=route,
    )
    if resumable:
        await _resume_fal_video_job(scene, db, resumable, engine)
        return

    duration, resolution, aspect, prompt = _frame_audio_request_settings(scene, db, model_cfg)
    end_frame_path = target_end_frame(scene, model_cfg)
    cost, detail = pricing.video_cost_fal_frame_audio(
        scene.video_model, duration, resolution,
    )
    anchoring = model_cfg.get("frame_anchoring", "exact")
    detail += f" + {anchoring} first frame"
    if end_frame_path:
        detail += " + last-frame target"
    if scene.chain_from_prev:
        detail += " + chained"

    snapshot: dict = {
        "route": route,
        "model_key": scene.video_model,
        "model_id": model_cfg["fal_audio_model_id"],
        "duration": duration,
        "resolution": resolution,
        "aspect_ratio": aspect,
        "chained_from": None,
        "audio_duration": None,
        "frame_anchoring": anchoring,
    }
    first_frame_path = scene.reference_image_path
    previous_scene_id: int | None = None
    if scene.chain_from_prev:
        prev_scene = db.exec(select(Scene).where(
            Scene.project_id == scene.project_id,
            Scene.order == scene.order - 1,
        )).first()
        if prev_scene and not active_video_timing_matches(db, prev_scene):
            raise RuntimeError(
                f"Scene {prev_scene.order}'s video belongs to an earlier song window. "
                "Regenerate it for its current timing before using its final frame."
            )
        if (
            not prev_scene
            or not prev_scene.extracted_last_frame_path
            or not os.path.exists(prev_scene.extracted_last_frame_path)
        ):
            raise RuntimeError(
                f"{model_name} audio mode needs the previous scene's extracted last "
                "frame. Generate the previous scene first or turn chaining off."
            )
        first_frame_path = prev_scene.extracted_last_frame_path
        previous_scene_id = prev_scene.id
    if not first_frame_path or not os.path.exists(first_frame_path):
        raise RuntimeError(
            f"{model_name} audio mode needs an opening still. Generate this "
            "scene's still first, or chain it from a rendered previous scene."
        )
    _validate_fal_audio_start_frame(first_frame_path, model_cfg)

    # PCM avoids MP3 encoder padding changing the length LTX uses to render.
    # Pad beyond the song end so even the final planned scene stays full length.
    audio_path = await _extract_audio_segment(scene, db, max_duration=duration, lossless=True)
    audio_actual_dur = await asyncio.to_thread(_probe_duration, audio_path)
    uploads = [
        fal_client.upload_file(audio_path),
        fal_client.upload_file(first_frame_path),
    ]
    if end_frame_path:
        uploads.append(fal_client.upload_file(end_frame_path))
    audio_url, image_url, *end_urls = await asyncio.gather(*uploads)
    snapshot.update({
        "chained_from": previous_scene_id,
        "audio_duration": audio_actual_dur,
        "first_frame_path": first_frame_path,
        "target_end_frame_path": end_frame_path,
        "target_end_frame_source_scene_id": scene.target_end_frame_source_scene_id,
    })
    job = _create_job(
        db,
        scene,
        "video",
        "fal",
        cost,
        detail,
        request_snapshot=snapshot,
    )

    dest: str | None = None
    try:
        is_cancelled = (lambda: _check_cancelled(engine, scene.id)) if engine else None
        if is_cancelled and is_cancelled():
            raise asyncio.CancelledError()
        common = {
            "fal_model_id": snapshot["model_id"], "prompt": prompt,
            "image_url": image_url, "audio_url": audio_url,
        }
        end_url = end_urls[0] if end_urls else None
        if director:
            from app.services import fal_director

            def save_session(session_id: str) -> None:
                job.external_id = session_id
                db.add(job)
                db.commit()

            dest = _storage(scene.project_id, "videos", f"scene_{scene.id}_{uuid.uuid4().hex}.mp4")
            job.status = "running"
            db.add(job)
            db.commit()
            await fal_director.render_clip(
                prompt=prompt, duration=duration, resolution=resolution, aspect_ratio=aspect,
                image_url=image_url, end_image_url=end_url, audio_url=audio_url,
                output_path=dest, is_cancelled=is_cancelled, on_session=save_session,
            )
        else:
            if mode == "ltx_a2v":
                submission = await fal_client.submit_ltx_audio_video(
                    **common, aspect_ratio=aspect,
                )
            elif mode == "h3_lip_sync":
                submission = await fal_client.submit_h3_lip_sync(
                    snapshot["model_id"], image_url, audio_url, resolution,
                )
            elif mode in ("h3_max", "h3_turbo"):
                submission = await fal_client.submit_h3_max_video(
                    **common, duration=duration, resolution=resolution, end_image_url=end_url,
                )
            elif mode in ("seedance_25_frames", "seedance_26_frames", "seedance_25_flash_frames"):
                submission = await fal_client.submit_seedance_25_audio_video(
                    **common, duration=duration, resolution=resolution,
                    aspect_ratio=aspect, end_image_url=end_url,
                )
            else:
                submission = await fal_client.submit_wan_audio_video(
                    **common, duration=duration, resolution=resolution,
                    **({"end_image_url": end_url} if end_url else {}),
                )
            request_id = submission.get("request_id")
            if not request_id:
                raise RuntimeError(f"fal returned no request_id: {submission}")
            snapshot["submission"] = submission
            job.request_json = json.dumps(snapshot, ensure_ascii=False)
            scene.openrouter_job_id = request_id
            job.external_id = request_id
            job.status = "running"
            db.add(scene); db.add(job); db.commit()

            result = await fal_client.poll(submission, timeout=900, interval=8, is_cancelled=is_cancelled)
            video_url = fal_client.extract_video_url(result)
            if not video_url:
                raise RuntimeError(f"fal {model_name} returned no video URL. Full body: {str(result)[:600]}")
            job.result_url = video_url
            db.add(job)
            db.commit()
            dest = _storage(
                scene.project_id, "videos", f"scene_{scene.id}_{uuid.uuid4().hex}.mp4",
            )
            await fal_client.download_file(video_url, dest)
        await _conform_fal_audio_duration(dest, duration, route)
        await _prepare_generated_video(scene, dest)
        rendered_dur = await asyncio.to_thread(_probe_duration, dest)
        audio_actual_dur = snapshot.get("audio_duration")

        _save_asset(
            db, scene, "video", dest,
            model_used=snapshot.get("model_key", scene.video_model),
            cost_usd=cost,
            cost_detail=detail,
            metadata={
                "duration": duration,
                "rendered_duration": round(rendered_dur, 2) if rendered_dur else None,
                "audio_duration": round(audio_actual_dur, 2) if audio_actual_dur else None,
                "resolution": resolution,
                "provider": "fal",
                "route": route,
                "aspect": aspect,
                "audio_synced": True,
                "reference_mode": "frame",
                "frame_anchoring": anchoring,
                "target_end_frame_used": bool(end_frame_path),
                "target_end_frame_path": end_frame_path,
                "target_end_frame_source_scene_id": scene.target_end_frame_source_scene_id,
                "chained_from": snapshot.get("chained_from"),
            },
        )
        job.status = "completed"
        job.result_path = dest
        job.error = None
    except asyncio.CancelledError as exc:
        if director:
            remove_storage_file(dest)
            job.status = "cancelled"
            job.error = "Director recording stopped."
        else:
            _record_fal_cancellation(job, exc)
        raise
    except fal_client.RemoteJobPendingError as e:
        job.status = "running"
        job.error = str(e)
        raise
    except Exception as e:
        if dest and job.result_path != dest:
            remove_storage_file(dest)
        if director:
            job.status = "failed"
            job.error = str(e)
        else:
            _record_video_failure(job, e)
        raise
    finally:
        job.completed_at = (
            datetime.utcnow()
            if job.status in ("completed", "failed", "cancelled")
            else None
        )
        db.add(job); db.add(scene); db.commit()


# ---------------------------------------------------------------------------
# fal Seedance reference-to-video (audio-sync path, per-scene opt-in)
# ---------------------------------------------------------------------------

def _wan_reference_request_settings(scene: Scene, db: Session, model_cfg: dict) -> tuple:
    """Validate the selected Wan family before any upload or paid still."""
    raw_duration = scene.audio_end - scene.audio_start
    durations = video_durations(model_cfg, True)
    if round(raw_duration) not in durations or abs(raw_duration - round(raw_duration)) > 0.001:
        raise RuntimeError(
            f"{model_cfg['name']} song reference requires a whole-second scene length from "
            f"{durations[0]} to {durations[-1]} seconds."
        )
    duration, resolution, aspect, prompt = _frame_audio_request_settings(scene, db, model_cfg)
    prompt += "\n\nUse Audio 1 as the song reference for the visible performance and movement."
    paths, has_frame, _ = _wan_reference_paths(scene, db, allow_missing_still=True)
    cast = db.exec(select(Character).where(Character.project_id == scene.project_id)).all()
    for index, path in enumerate(paths, start=1):
        roles = []
        if index == 1 and has_frame:
            roles.append("scene composition and visual style reference, not an exact first frame")
        names = [character.name for character in cast if character.reference_image_path == path]
        if names:
            roles.append("appearance reference for " + ", ".join(names))
        if roles:
            prompt += f"\nImage {index}: {'; '.join(roles)}."
    prompt = reference_prompt(prompt, paths, explicit_references(scene, db, "video"))
    if len(prompt) > 20000:
        raise RuntimeError(f"{model_cfg['name']} accepts at most 20,000 prompt characters, including project style and audio guidance.")
    song = db.exec(select(Song).where(Song.project_id == scene.project_id)).first()
    if not song or not song.file_path or not os.path.isfile(song.file_path):
        raise RuntimeError("The project song file is missing. Reference audio cannot be sliced.")
    return duration, resolution, aspect, prompt


def _wan_reference_paths(
    scene: Scene, db: Session, *, allow_missing_still: bool = False,
) -> tuple[list[str], int, int | None]:
    """Resolve the entire selected reference set; never silently drop a ref."""
    config = VIDEO_MODELS[scene.video_model]
    model_name = config["name"]
    maximum = config.get("max_reference_images", WAN_REFERENCE_LIMIT)
    frame = scene.reference_image_path
    previous_id = None
    if scene.chain_from_prev:
        previous = db.exec(select(Scene).where(
            Scene.project_id == scene.project_id, Scene.order == scene.order - 1,
        )).first()
        if previous and not active_video_timing_matches(db, previous):
            raise RuntimeError(
                f"Scene {previous.order}'s video belongs to an earlier song window. "
                "Regenerate it for its current timing before using its final frame."
            )
        if not previous or not previous.extracted_last_frame_path or not os.path.isfile(previous.extracted_last_frame_path):
            raise RuntimeError(f"{model_name} song reference needs the previous scene's rendered last frame when chaining is enabled.")
        frame, previous_id = previous.extracted_last_frame_path, previous.id
    has_frame = bool(frame and os.path.isfile(frame))
    portraits = _video_reference_paths(scene, db)
    paths = unique_paths(([frame] if has_frame else []) + portraits)
    # The pipeline creates a scene still before video generation when missing.
    pending_still = allow_missing_still and not has_frame and not scene.chain_from_prev
    if len(paths) + int(pending_still) > maximum:
        raise RuntimeError(f"{model_name} accepts at most {maximum} reference images including the scene still, named portraits and attached images. Remove some references or set them to Image only.")
    if not paths and not pending_still:
        raise RuntimeError(f"{model_name} song reference needs a scene still or a named cast character with a portrait.")
    for path in paths:
        if os.path.splitext(path)[1].lower() not in (".jpg", ".jpeg", ".png", ".bmp", ".webp"):
            raise RuntimeError(f"{model_name} reference images must be JPG, PNG, BMP or WEBP.")
        if os.path.getsize(path) > 20 * 1024 * 1024:
            raise RuntimeError(f"Each {model_name} reference image must be at most 20 MB.")
    return paths, int(has_frame), previous_id


def _validate_wan_reference_image(path: str) -> None:
    version = os.stat(path)
    _validate_wan_reference_image_content(path, version.st_size, version.st_mtime_ns)


def _validate_wan_reference_files(scene: Scene, db: Session, *, allow_missing_still=False) -> None:
    paths, _, _ = _wan_reference_paths(scene, db, allow_missing_still=allow_missing_still)
    for path in paths:
        _validate_wan_reference_image(path)


@lru_cache(maxsize=128)
def _validate_wan_reference_image_content(path: str, size: int, modified: int) -> None:
    """Check native Wan media bounds locally; no image is sent for this check."""
    try:
        metadata = validate_media(path, "image")
        stream = next(item for item in metadata["streams"] if item.get("codec_type") == "video")
        width, height = stream["width"], stream["height"]
    except (ValueError, KeyError, StopIteration) as exc:
        raise RuntimeError("The reference image is unreadable. Replace it with a valid JPG, PNG, BMP or WEBP.") from exc
    if stream.get("codec_name") not in ("mjpeg", "png", "bmp", "webp"):
        raise RuntimeError("Reference images must contain JPG, PNG, BMP or WEBP data.")
    if not (240 <= width <= 8000 and 240 <= height <= 8000) or max(width, height) / min(width, height) > 8:
        raise RuntimeError("Reference images need 240–8000 pixels per side and an aspect ratio of at most 8:1.")
    if stream.get("codec_name") == "png":
        alpha = subprocess.run(
            ["ffmpeg", "-v", "info", "-i", path, "-vf",
             "format=rgba,alphaextract,signalstats,metadata=print", "-frames:v", "1", "-f", "null", "-"],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30,
        )
        minimum = re.search(r"lavfi\.signalstats\.YMIN=(\d+)", alpha.stderr)
        if alpha.returncode != 0 or not minimum:
            raise RuntimeError("Could not verify the PNG reference. Use an opaque PNG or JPG.")
        if int(minimum.group(1)) < 255:
            raise RuntimeError("PNG reference images must be opaque. Flatten the transparent background first.")


def _validate_seedance_reference_inputs(scene: Scene, db: Session, model_cfg: dict, *, pending_still: bool = False) -> None:
    """Validate the actual audio route before paid still generation or submission."""
    _exact_video_duration(scene, model_cfg)
    resolutions = model_cfg.get("audio_resolutions") or model_cfg["resolutions"]
    if scene.resolution not in resolutions:
        raise RuntimeError(f"{model_cfg['name']} audio mode does not support {scene.resolution}. Choose {', '.join(resolutions)} before generating.")
    project = db.get(Project, scene.project_id)
    aspect = project.aspect_ratio if project else "16:9"
    aspects = model_cfg.get("audio_aspects") or model_cfg["aspects"]
    if aspect not in aspects:
        raise RuntimeError(f"{model_cfg['name']} audio mode does not support project aspect {aspect}. Supported aspects: {', '.join(aspects)}.")
    _validate_video_references(scene, db, model_cfg)
    portraits = _video_reference_paths(scene, db)
    frame = scene.reference_image_path
    if scene.chain_from_prev:
        previous = db.exec(select(Scene).where(
            Scene.project_id == scene.project_id, Scene.order == scene.order - 1,
        )).first()
        frame = previous.extracted_last_frame_path if previous else None
        if previous and not active_video_timing_matches(db, previous):
            raise RuntimeError(
                f"Scene {previous.order}'s video belongs to an earlier song window. "
                "Regenerate it for its current timing before using its final frame."
            )
        if not frame or not os.path.isfile(frame):
            raise RuntimeError("Generate the previous scene before using its last frame.")
    has_frame = bool(frame and os.path.isfile(frame))
    count = len(unique_paths(([frame] if has_frame else []) + portraits)) + int(pending_still and not has_frame)
    validate_reference_count(count, SEEDANCE_REFERENCE_LIMIT, model_cfg["name"])


async def _generate_video_fal_seedance_audio(
    scene: Scene, db: Session, model_cfg: dict, engine=None,
) -> None:
    """Keep the Seedance entry point while sharing the reference lifecycle."""
    await _generate_video_fal_reference_audio(scene, db, model_cfg, engine=engine)


async def _generate_video_fal_reference_audio(
    scene: Scene, db: Session, model_cfg: dict, engine=None,
) -> None:
    """Shared fal R2V lifecycle, with separate Wan and Seedance contracts."""
    is_wan = model_cfg.get("audio_input_mode") == "wan_r2v"
    route = "wan-r2v-audio" if is_wan else "seedance-r2v"
    model_name = model_cfg.get("name", scene.video_model)
    if not settings.fal_api_key:
        raise RuntimeError(
            f"Audio-sync requires FAL_API_KEY in .env — the fal {model_name} R2V "
            "endpoint isn't reachable via OpenRouter. Add the key or turn "
            "off audio-sync on this scene."
        )

    scene.status = "generating_video"
    db.add(scene); db.commit()

    resumable = _find_resumable_video_job(
        db, scene, "fal", route=route,
    )
    if resumable:
        await _resume_fal_video_job(scene, db, resumable, engine)
        return

    references = _validate_video_references(scene, db, model_cfg)
    if not is_wan:
        _validate_seedance_reference_inputs(scene, db, model_cfg)

    fal_model_id = model_cfg["fal_r2v_model_id"]

    duration = _exact_video_duration(scene, model_cfg)

    supported_res = (
        model_cfg.get("audio_resolutions")
        or model_cfg.get("resolutions")
        or ["720p"]
    )
    resolution = scene.resolution if scene.resolution in supported_res else supported_res[0]

    project = db.get(Project, scene.project_id)
    aspect_ratio = project.aspect_ratio if project else "16:9"
    if aspect_ratio not in (model_cfg.get("aspects") or []):
        aspect_ratio = (model_cfg.get("aspects") or ["16:9"])[0]

    # Build the prompt + style suffix (same as OpenRouter route).
    prompt = scene.video_prompt or scene.description or "Cinematic music video shot"
    prompt = _append_style(prompt, db, scene.project_id)
    if is_wan:
        duration, resolution, aspect_ratio, prompt = _wan_reference_request_settings(scene, db, model_cfg)

    # Build the list of reference images Seedance R2V will see. The model
    # accepts up to 9 image_urls and treats them all as references with no
    # "first frame" semantics — it composes the shot itself, biased by
    # whichever images it sees. We pack the list in this order:
    #
    #   1. Scene first-frame source (chained prev's last frame, OR this
    #      scene's planned still). Gives compositional + setting anchor.
    #   2. Character portraits for any cast member named in the prompt.
    #      Provides identity anchor (~70% weight per ByteDance docs).
    #
    # At least ONE image is required by fal — if no first-frame source AND
    # no named character with a portrait, we surface an actionable error.
    image_ref_paths: list[str] = []

    # 1) First-frame source
    if scene.chain_from_prev:
        prev_scene = db.exec(select(Scene).where(
            Scene.project_id == scene.project_id,
            Scene.order == scene.order - 1,
        )).first()
        if prev_scene and not active_video_timing_matches(db, prev_scene):
            raise RuntimeError(
                f"Scene {prev_scene.order}'s video belongs to an earlier song window. "
                "Regenerate it for its current timing before using its final frame."
            )
        if prev_scene and prev_scene.extracted_last_frame_path and os.path.exists(
            prev_scene.extracted_last_frame_path
        ):
            image_ref_paths.append(prev_scene.extracted_last_frame_path)
    elif scene.reference_image_path and os.path.exists(scene.reference_image_path):
        image_ref_paths.append(scene.reference_image_path)

    # 2) Character portraits
    n_frame = int(bool(image_ref_paths))
    char_ref_paths = _video_reference_paths(scene, db)
    image_ref_paths.extend(char_ref_paths)
    image_ref_paths = unique_paths(image_ref_paths)
    previous_scene_id = None
    if is_wan:
        image_ref_paths, n_frame, previous_scene_id = _wan_reference_paths(scene, db)
        for path in image_ref_paths:
            await asyncio.to_thread(_validate_wan_reference_image, path)
    if not is_wan:
        prompt = reference_prompt(prompt, image_ref_paths, references)

    if not image_ref_paths:
        raise RuntimeError(
            "Audio-sync (Seedance R2V) needs at least one reference image. "
            "Either generate this scene's reference still (click Img), or "
            "mention a cast character with a portrait in the prompt. The "
            "fal endpoint doesn't accept a first_frame, but it does take "
            "up to 9 image_urls — your still and character portraits both "
            "go in there as references."
        )

    # Every selected identity must reach the provider; never discard a
    # character reference to squeeze an incompatible selection into a job.
    if not is_wan:
        validate_reference_count(len(image_ref_paths), SEEDANCE_REFERENCE_LIMIT, model_cfg["name"])

    # Slice the scene's audio window from the song. fal needs a public URL
    # so we upload after slicing.
    if is_wan:
        audio_path = await _extract_audio_segment(scene, db, max_duration=duration, lossless=True)
    else:
        audio_path = await _extract_audio_segment(
            scene, db, max_duration=duration - 0.15,
        )

    # Probe the actual on-disk audio duration. This is the most common
    # cause of "I asked for 15s but got 9s out of Seedance R2V": the song
    # ended before the scene window did, so ffmpeg's slice is shorter than
    # requested, and the model caps the video to match the audio.
    audio_actual_dur = await asyncio.to_thread(_probe_duration, audio_path)
    if is_wan:
        maximum = max(video_durations(model_cfg, True))
        if audio_actual_dur is None or audio_actual_dur > maximum + 0.0001 or abs(audio_actual_dur - duration) > 0.01:
            raise RuntimeError(f"{model_name} reference audio must match the requested scene length and be at most {maximum} seconds.")
        if os.path.getsize(audio_path) > 15 * 1024 * 1024:
            raise RuntimeError(f"{model_name} reference audio must be at most 15 MB.")
    if audio_actual_dur is not None and audio_actual_dur < (duration - 0.3):
        # The slice is meaningfully shorter than we asked for — log a
        # warning so the user sees the cap reason in the backend output.
        log_provider(
            f"[fal {route}] WARNING scene {scene.id}: requested duration "
            f"{duration}s but audio slice is only {audio_actual_dur:.2f}s long. "
            f"The song probably ended before the scene window did. fal will "
            f"likely cap the rendered video to ~{audio_actual_dur:.1f}s."
        )

    # Bound memory and network usage for casts of up to 50 images.
    slots = asyncio.Semaphore(4)
    async def upload(path):
        async with slots:
            return await fal_client.upload_file(path)
    uploaded = await asyncio.gather(*(upload(path) for path in [audio_path, *image_ref_paths]))
    audio_url = uploaded[0]
    image_ref_urls = list(uploaded[1:])

    cost, detail = pricing.video_cost_fal_seedance_r2v(
        scene.video_model, duration, resolution,
    )
    char_count = len(_generation_reference_paths(scene, db, "video", references=references, characters_only=True))
    detail += f" + {len(image_ref_paths)} image ref(s)"

    request_snapshot = {
        "route": route,
        "model_key": scene.video_model,
        "model_id": fal_model_id,
        "duration": duration,
        "resolution": resolution,
        "aspect_ratio": aspect_ratio,
        "audio_duration": audio_actual_dur,
        "image_refs": len(image_ref_urls),
        "char_refs": char_count,
        "visual_references": references,
        "reference_image_paths": image_ref_paths,
        "prompt": prompt,
        "frame_ref_included": bool(n_frame),
        "chained_from": previous_scene_id,
        "audio_start": scene.audio_start,
        "audio_end": scene.audio_end,
    }
    submission: dict | None = None
    job = _create_job(
        db, scene, "video", "fal", cost, detail,
        request_snapshot=request_snapshot,
    )

    dest: str | None = None
    try:
        if submission is None:
            if engine and _check_cancelled(engine, scene.id):
                raise asyncio.CancelledError()
            submit_reference = (
                fal_client.submit_wan_reference_audio_video if is_wan
                else fal_client.submit_seedance_audio_video
            )
            submission = await submit_reference(
                fal_model_id=fal_model_id,
                prompt=prompt,
                image_urls=image_ref_urls,
                audio_urls=[audio_url],
                duration=duration,
                resolution=resolution,
                aspect_ratio=aspect_ratio,
            )
            request_id = submission.get("request_id")
            if not request_id:
                raise RuntimeError(f"fal returned no request_id: {submission}")
            request_snapshot["submission"] = submission
            job.request_json = json.dumps(request_snapshot, ensure_ascii=False)
            scene.openrouter_job_id = request_id
            job.external_id = request_id
            job.status = "running"
            db.add(scene); db.add(job); db.commit()

        # Preserve the queue handle whenever cancellation cannot be confirmed.
        is_cancelled = (
            (lambda: _check_cancelled(engine, scene.id)) if engine else None
        )
        result = await fal_client.poll(
            submission,
            timeout=900,
            interval=8,
            is_cancelled=is_cancelled,
        )
        video_url = fal_client.extract_video_url(result)
        if not video_url:
            raise RuntimeError(
                f"fal {model_name} R2V returned no .mp4 URL in the response. "
                f"Full body: {str(result)[:600]}"
            )
        job.result_url = video_url
        db.add(job)
        db.commit()

        dest = _storage(
            scene.project_id,
            "videos",
            f"scene_{scene.id}_{uuid.uuid4().hex}.mp4",
        )
        await fal_client.download_file(video_url, dest)
        if is_wan:
            await asyncio.to_thread(_conform_audio_driven_video_duration, dest, duration)
        await _prepare_generated_video(scene, dest)

        # Probe the actual rendered duration. If it's noticeably shorter
        # than what we requested, the metadata makes the cause obvious in
        # the UI (and the backend log surfaces it on the spot).
        rendered_dur = await asyncio.to_thread(_probe_duration, dest)
        if rendered_dur is not None and rendered_dur < (duration - 0.3):
            log_provider(
                f"[fal {route}] scene {scene.id}: requested {duration}s, "
                f"got {rendered_dur:.2f}s rendered. "
                f"Audio slice was {audio_actual_dur or '?'}s — likely the cap."
            )

        _save_asset(
            db, scene, "video", dest,
            model_used=request_snapshot.get("model_key", scene.video_model),
            cost_usd=cost,
            cost_detail=detail,
            metadata={
                "duration": duration,
                # Actual on-disk duration of the rendered video. When this
                # is < `duration`, audio was the limiting factor (fal caps
                # video to audio length when audio is provided).
                "rendered_duration": round(rendered_dur, 2) if rendered_dur else None,
                "audio_duration": round(audio_actual_dur, 2) if audio_actual_dur else None,
                "resolution": resolution,
                "aspect": aspect_ratio,
                "provider": "fal",
                "route": route,
                "audio_synced": True,
                "audio_reference_used": True,
                "reference_mode": "references",
                "chained_from": previous_scene_id,
                "image_refs": request_snapshot.get("image_refs", len(image_ref_urls)),
                "char_refs": request_snapshot.get("char_refs", char_count),
                "visual_references": request_snapshot.get("visual_references", []),
                "reference_image_paths": request_snapshot.get("reference_image_paths", []),
                "frame_ref_included": request_snapshot.get(
                    "frame_ref_included",
                    bool(n_frame),
                ),
            },
        )

        # Extract the actual last frame — same as the OpenRouter path —
        # so downstream chaining works even when this scene used R2V.
        job.status = "completed"
        job.result_url = video_url
        job.result_path = dest
        job.error = None
    except asyncio.CancelledError as exc:
        _record_fal_cancellation(job, exc)
        raise
    except fal_client.RemoteJobPendingError as e:
        job.status = "running"
        job.error = str(e)
        raise
    except Exception as e:
        if dest and job.result_path != dest:
            remove_storage_file(dest)
        _record_video_failure(job, e)
        raise
    finally:
        job.completed_at = (
            datetime.utcnow()
            if job.status in ("completed", "failed", "cancelled")
            else None
        )
        db.add(job); db.add(scene); db.commit()


async def _extract_audio_segment(
    scene: Scene, db: Session, max_duration: float | None = None,
    *, lossless: bool = False,
) -> str:
    """Slice and silence-pad a scene window to its requested audio length.

    Seedance callers retain their explicit 150ms safety margin. Wan/LTX
    use PCM WAV, with no encoder padding or margin, to preserve exact timing.
    Cache keys include the source file version; incomplete writes are atomic.
    """
    song = db.exec(select(Song).where(Song.project_id == scene.project_id)).first()
    if not song or not song.file_path or not os.path.isfile(song.file_path):
        raise RuntimeError(
            "No song file on disk for this project — can't slice audio. "
            "Re-upload or re-generate the song before using audio-sync."
        )

    # Match the studio's millisecond timeline for both playback and generation.
    start = round(scene.audio_start, 3)
    end = round(scene.audio_end, 3)
    natural_dur = max(0.0, end - start)
    duration = min(natural_dur, max_duration) if max_duration is not None else natural_dur
    if duration <= 0:
        raise RuntimeError(
            f"Scene {scene.id} has audio_start={start} >= audio_end={end}; "
            f"can't slice a non-positive duration."
        )

    source_stat = os.stat(song.file_path)
    source_version = hashlib.sha256(
        f"decoded-v2:{song.file_path}:{source_stat.st_mtime_ns}:{source_stat.st_size}".encode()
    ).hexdigest()[:12]
    extension = "wav" if lossless else "mp3"
    dest = _storage(
        scene.project_id, "audio_segments",
        f"scene_{scene.id}_{source_version}_{start}-{end}_d{duration:.3f}_padded.{extension}",
    )
    # Skip re-running ffmpeg if the file's already on disk for this exact window.
    if os.path.exists(dest) and os.path.getsize(dest) > 0:
        log_provider(f"[audio slice] scene {scene.id}: reusing cached {dest}")
        return dest

    temporary = f"{dest}.{uuid.uuid4().hex}.tmp.{extension}"
    codec_args = (
        ["-c:a", "pcm_s16le", "-ar", "48000", "-ac", "2"]
        if lossless else ["-c:a", "libmp3lame", "-q:a", "2"]
    )
    # Seek on the decoded output so MP3 frames have their bit reservoir and
    # filter history. Input seeking can mute the first consonant of a short take.
    cmd = [
        "ffmpeg", "-y", "-v", "error",
        "-i", song.file_path,
        "-ss", f"{start}",
        "-vn", "-af", "apad", "-t", f"{duration}",
        *codec_args,
        temporary,
    ]
    try:
        proc = await asyncio.to_thread(
            subprocess.run, cmd, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=60,
        )
        if proc.returncode != 0 or not os.path.exists(temporary):
            raise RuntimeError(
                f"ffmpeg failed to slice scene audio: {(proc.stderr or '')[-400:]}"
            )
        actual_duration = await asyncio.to_thread(_probe_duration, temporary)
        if actual_duration is None or abs(actual_duration - duration) > (0.01 if lossless else 0.1):
            raise RuntimeError(
                f"Scene audio must be {duration:.3f}s, but the extracted file is "
                f"{actual_duration}s. No video generation was submitted."
            )
        os.replace(temporary, dest)
    finally:
        remove_storage_file(temporary)
    log_provider(
        f"[audio slice] scene {scene.id}: {duration:.2f}s from {start:.2f}s -> {end:.2f}s "
        f"out of song={song.file_path} -> {dest}"
    )
    return dest


def _closest_supported(value: int, options: list[int]) -> int:
    if not options:
        return value
    return min(options, key=lambda x: (abs(x - value), x))


def _duration_label(durations: list[int]) -> str:
    if len(durations) > 3 and durations == list(range(durations[0], durations[-1] + 1)):
        return f"{durations[0]}–{durations[-1]}s"
    return ", ".join(f"{value}s" for value in durations)


def _exact_video_duration(scene: Scene, model_cfg: dict) -> int:
    """Require the provider to support the planned scene length exactly."""
    duration = int(round(scene.audio_end - scene.audio_start))
    supported = video_durations(model_cfg, scene.audio_sync_enabled)
    if duration not in supported:
        supported_label = _duration_label(supported)
        raise RuntimeError(
            f"{model_cfg.get('name', scene.video_model)} cannot render scene "
            f"#{scene.order} at {duration}s. Supported durations: "
            f"{supported_label}. Choose a compatible model or change the "
            "scene length. No generation was submitted."
        )
    return duration


def _heygen_inputs(scene: Scene, db: Session, *, allow_missing_still: bool = False) -> tuple[str, list[str], str]:
    """Separate exact-frame inputs from references; portraits anchor identity."""
    cfg = VIDEO_MODELS[scene.video_model]
    references = _validate_video_references(scene, db, cfg)
    audio = video_uses_audio_input(cfg, scene.audio_sync_enabled)
    reference = audio or scene.video_reference_mode == "character"
    mode = "reference_to_video" if reference else "image_to_video"
    raw_prompt = scene.video_prompt or scene.description or "Cinematic music video shot"
    prompt = _append_style(raw_prompt, db, scene.project_id)
    portraits = _video_reference_paths(scene, db) if reference else []
    frame = scene.reference_image_path
    if scene.chain_from_prev:
        if reference and not audio:
            raise RuntimeError("Character-reference mode and scene chaining are mutually exclusive.")
        previous = db.exec(select(Scene).where(
            Scene.project_id == scene.project_id, Scene.order == scene.order - 1,
        )).first()
        if not previous or not active_video_timing_matches(db, previous):
            raise RuntimeError("The previous scene needs a video matching its current song timing.")
        frame = previous.extracted_last_frame_path
        if not frame or not os.path.isfile(frame):
            raise RuntimeError("Generate the previous scene's video before using its final frame.")
    paths = unique_paths(portraits)
    if not reference or audio:
        if frame and os.path.isfile(frame):
            if frame not in paths:
                paths.append(frame)
        elif not allow_missing_still and not paths:
            raise RuntimeError("HeyGen needs a scene image or a named character with an active portrait.")
    if reference and not paths and not allow_missing_still:
        raise RuntimeError("HeyGen reference mode needs a named character portrait or scene image.")
    pending_frame = audio and allow_missing_still and not (frame and os.path.isfile(frame))
    if len(paths) + int(pending_frame) > 9:
        raise RuntimeError("HeyGen accepts at most nine reference images, including named portraits and attached images. Remove some references or set them to Image only.")
    characters = db.exec(select(Character).where(Character.project_id == scene.project_id)).all()
    labels = []
    if reference:
        for index, path in enumerate(paths, 1):
            if any(ref["file_path"] == path for ref in references):
                continue
            names = [c.name for c in characters if c.reference_image_path == path and path in portraits]
            if names:
                labels.append(f"<Picture {index}> is the authoritative portrait of {', '.join(names)}. Preserve this character's face, hair and identity.")
            else:
                labels.append(f"<Picture {index}> guides the setting, lighting and composition. Character identity must follow the separately supplied portraits.")
        prompt += "\n\n[REFERENCE IMAGES]\n" + "\n".join(labels)
        prompt = reference_prompt(prompt, paths, references, picture=True)
    if audio:
        prompt += (
            "\n\n[SONG REFERENCE]\n<Audio 1> is the exact song excerpt for this scene. "
            "Synchronize the described performance and mouth movements to its recorded sung vocal, "
            "including its language, rhythm, sustained notes and breaths. During instrumental pauses, "
            "do not invent speech or singing. Do not replace, translate, paraphrase or change the song's timing."
        )
    if len(prompt) > 16000:
        raise RuntimeError("HeyGen accepts at most 16,000 prompt characters, including style and reference instructions.")
    for path in paths:
        if os.path.getsize(path) > 16 * 1024 * 1024:
            raise RuntimeError("HeyGen reference images must be at most 16 MB.")
    return mode, paths, prompt


async def _generate_video_heygen(scene: Scene, db: Session, model_cfg: dict, engine=None) -> None:
    duration = int(round(scene.audio_end - scene.audio_start))
    if duration not in model_cfg["durations"]:
        raise RuntimeError("HeyGen supports whole-second scene lengths from 5 to 15 seconds.")
    if scene.resolution not in model_cfg["resolutions"]:
        raise RuntimeError("Choose 480p or 768p before generating with HeyGen.")
    project = db.get(Project, scene.project_id)
    aspect = project.aspect_ratio if project else "16:9"
    if aspect not in model_cfg["aspects"]:
        raise RuntimeError(f"HeyGen does not support project aspect {aspect}.")
    mode, paths, prompt = _heygen_inputs(scene, db)
    audio = video_uses_audio_input(model_cfg, scene.audio_sync_enabled)
    audio_path = await _extract_audio_segment(scene, db, max_duration=duration, lossless=True) if audio else None
    cost, detail = pricing.video_cost_heygen(duration, scene.resolution, reference=mode == "reference_to_video")
    snapshot = {
        "route": "heygen-reference-audio" if audio else "heygen-references" if mode == "reference_to_video" else "heygen-frame",
        "model_key": scene.video_model, "model_id": model_cfg["model_id"],
        "duration": duration, "resolution": scene.resolution, "aspect_ratio": aspect,
        "reference_mode": "song" if audio else scene.video_reference_mode,
        "audio_synced": audio, "audio_start": scene.audio_start, "audio_end": scene.audio_end,
        "chained_from": scene.order - 1 if scene.chain_from_prev else None,
        "char_refs": len(_generation_reference_paths(scene, db, "video", characters_only=True)) if mode == "reference_to_video" else 0,
        "image_refs": len(paths),
        "visual_references": explicit_references(scene, db, "video"),
        "reference_image_paths": paths,
        "idempotency_key": str(uuid.uuid4()),
    }
    scene.status = "generating_video"
    db.add(scene)
    job = _create_job(db, scene, "video", "heygen", cost, detail, request_snapshot=snapshot)
    try:
        refs = []
        for index, path in enumerate(paths):
            if engine and _check_cancelled(engine, scene.id):
                raise asyncio.CancelledError()
            asset_id = await heygen.upload_file(path, snapshot["idempotency_key"] + f":image:{index}")
            refs.append({"type": "asset_id", "asset_id": asset_id})
        payload = {
            "model": model_cfg["model_id"], "mode": mode, "prompt": prompt,
            "prompt_enhancement": "disabled", "duration": duration,
            "resolution": scene.resolution, "aspect_ratio": aspect,
        }
        if mode == "image_to_video":
            payload["image"] = refs[0]
        else:
            payload["reference_images"] = refs
        if audio_path:
            asset_id = await heygen.upload_file(audio_path, snapshot["idempotency_key"] + ":audio")
            payload["reference_audio"] = [{"type": "asset_id", "asset_id": asset_id}]
        if engine and _check_cancelled(engine, scene.id):
            raise asyncio.CancelledError()
        # Persist exactly the payload we'll submit. A connection lost after
        # acceptance can then be recovered with the same idempotency key.
        snapshot["payload"] = payload
        job.request_json = json.dumps(snapshot, ensure_ascii=False)
        job.status = "running"
        db.add(job)
        db.commit()
    except asyncio.CancelledError:
        job.status = "cancelled"
        job.error = "Cancelled before video submission."
        db.add(job); db.commit()
        raise
    except Exception as exc:
        job.status = "failed"
        job.error = str(exc)
        db.add(job); db.commit()
        raise
    await _resume_heygen_video_job(scene, db, job, engine)


async def _resume_heygen_video_job(scene: Scene, db: Session, job: GenerationJob, engine=None) -> None:
    snapshot = _job_snapshot(job)
    dest = None
    try:
        if not job.external_id:
            payload = snapshot.get("payload")
            idem = snapshot.get("idempotency_key")
            if not payload or not idem:
                raise RuntimeError("The saved HeyGen submission is missing its payload or idempotency key.")
            if (datetime.utcnow() - job.created_at).total_seconds() >= 24 * 3600:
                raise heygen.RemoteJobPendingError(
                    "HeyGen's 24-hour idempotency window expired before a video ID was saved. "
                    "Reconcile this request with HeyGen before another paid submission."
                )
            if engine and _check_cancelled(engine, scene.id):
                raise asyncio.CancelledError()
            job.external_id = await heygen.submit_video(payload, idem)
            db.add(job); db.commit()
        is_cancelled = (lambda: _check_cancelled(engine, scene.id)) if engine else None

        async def fetch_url():
            return await heygen.poll_video_job(job.external_id, is_cancelled=is_cancelled)

        dest = _storage(scene.project_id, "videos", f"scene_{scene.id}_{uuid.uuid4().hex}.mp4")
        video_url = await _retrieve_video_result(db, job, dest, fetch_url, heygen.download_file)
        await _prepare_generated_video(scene, dest)
        _save_asset(
            db, scene, "video", dest, model_used=snapshot.get("model_key", "heygen-video-1"),
            cost_usd=job.cost_usd, cost_detail=job.cost_detail,
            metadata={key: snapshot.get(key) for key in (
                "duration", "resolution", "reference_mode", "audio_synced", "char_refs", "image_refs",
                "chained_from", "audio_start", "audio_end", "visual_references", "reference_image_paths",
            )} | {"provider": "heygen", "aspect": snapshot.get("aspect_ratio")},
        )
        job.status = "completed"
        job.result_url = video_url
        job.result_path = dest
        job.error = None
    except asyncio.CancelledError:
        job.status = "running"
        job.error = "Local polling stopped; resume this existing HeyGen render without another render charge."
        raise
    except Exception as exc:
        if dest and job.result_path != dest:
            remove_storage_file(dest)
        _record_video_failure(job, exc)
        raise
    finally:
        job.completed_at = datetime.utcnow() if job.status in ("completed", "failed", "cancelled") else None
        db.add(job); db.add(scene); db.commit()


def _append_style(prompt: str, db: Session, project_id: int) -> str:
    """Append the project's style/mood as a guaranteed suffix on every render
    prompt so the look stays consistent across images and videos regardless
    of what the LLM put in the per-scene prompt.

    Idempotent: skipped if the prompt already contains a [STYLE] block (the
    new structured tagged format), since the planner has already woven the
    project style into that block. Old-format prompts (free-form text) still
    get the suffix as a safety net."""
    project = db.get(Project, project_id)
    style = (project.style or "").strip() if project else ""
    if not style:
        return prompt
    if "[STYLE]" in prompt:
        return prompt
    return (
        f"{prompt}\n\nVisual treatment only (subordinate to the shot above): {style}\n"
        "Apply compatible color, texture and lighting cues only. Preserve the shot's "
        "subject, starting composition, camera direction and destination. Ignore any "
        "subject, setting or camera instruction in the style guide that conflicts "
        "with this scene or its supplied frame anchors."
    )


def scene_generation_preflight(
    scene: Scene,
    db: Session,
    *,
    phase: str,
    force: bool = False,
) -> dict:
    """Describe what a scene generation request will submit before billing."""
    errors: list[str] = []
    warnings: list[str] = []
    estimated_cost = 0.0
    provider: str | None = None
    route: str | None = None
    video_cost_estimate = 0.0
    image_cost_estimate = 0.0

    if scene.generation_run_id:
        errors.append(
            f"Scene generation is already queued or running ({scene.generation_phase or 'unknown phase'})."
        )

    resumable = _find_resumable_video_job(db, scene) if phase in ("video", "all") else None
    if resumable:
        snapshot = _job_snapshot(resumable)
        provider = resumable.provider
        if provider == "fal" and not settings.fal_api_key:
            errors.append("FAL_API_KEY is missing; the saved fal job cannot be retrieved.")
        if provider == "openrouter" and not settings.openrouter_api_key:
            errors.append("OPENROUTER_API_KEY is missing; the saved OpenRouter job cannot be retrieved.")
        if provider == "heygen" and not settings.heygen_api_key.strip():
            errors.append("HEYGEN_API_KEY is missing; the saved HeyGen job cannot be retrieved.")
        if provider == "fal" and not resumable.result_url and not isinstance(snapshot.get("submission"), dict):
            errors.append("The saved fal request is missing its queue URLs; restore the saved request before resuming.")
        return {
            "scene_id": scene.id,
            "scene_order": scene.order,
            "ready": not errors,
            "errors": errors,
            "warnings": [
                f"Provider job {resumable.external_id} is already submitted. "
                "Resume retrieves that render with its saved settings and no new render charge."
            ],
            "provider": provider,
            "route": snapshot.get("route", f"{provider}-video"),
            "will_generate_image": False,
            "estimated_image_cost": 0.0,
            "estimated_video_cost": 0.0,
            "estimated_cost": 0.0,
            "resuming": True,
            "resumable_job_id": resumable.id,
        }

    model_cfg = VIDEO_MODELS.get(scene.video_model)
    prompt = scene.video_prompt or scene.description or ""
    if phase in ("video", "all"):
        try:
            if target_end_frame(scene, model_cfg or {}):
                warnings.append("End-frame target is enabled. Match quality and motion at the join must be checked after rendering.")
        except RuntimeError as exc:
            errors.append(str(exc))
    char_refs = _find_character_references(scene, db)
    if phase in ("video", "all") and model_cfg:
        try:
            _validate_video_references(scene, db, model_cfg)
            char_refs = _video_reference_paths(scene, db)
        except RuntimeError as exc:
            errors.append(str(exc))
    audio_sync = bool(model_cfg and video_uses_audio_input(model_cfg, scene.audio_sync_enabled))
    character_mode = bool(
        model_cfg
        and not audio_sync
        and scene.video_reference_mode == "character"
        and model_cfg.get("supports_reference_images")
    )
    has_still = bool(
        scene.reference_image_path and os.path.exists(scene.reference_image_path)
    )
    image_will_generate = _needs_scene_still(
        scene, model_cfg or {}, phase, force, has_references=bool(char_refs)
    )

    if image_will_generate:
        if not settings.openrouter_api_key:
            errors.append("OPENROUTER_API_KEY is missing. Image generation cannot be submitted.")
        if scene.image_model not in IMAGE_MODELS:
            errors.append(
                f"Unknown image model '{scene.image_model}'. Choose an available image model."
            )
        elif IMAGE_MODELS[scene.image_model].get("available") is False:
            errors.append(IMAGE_MODELS[scene.image_model].get("unavailable_reason") or "This image model is unavailable.")
        else:
            image_cfg = IMAGE_MODELS[scene.image_model]
            if phase == "image":
                provider, route = "openrouter", f"openrouter-{image_cfg['route']}"
            try:
                paths = _generation_reference_paths(scene, db, "image")
                check_image_references(image_cfg, paths)
                image_cost_estimate, _ = pricing.image_cost(scene.image_model, len(paths))
                estimated_cost += image_cost_estimate
            except (OSError, RuntimeError, ValueError) as exc:
                errors.append(str(exc))

    if phase in ("video", "all"):
        if not model_cfg:
            errors.append(
                f"Unknown video model '{scene.video_model}'. Choose an available video model."
            )
        else:
            if model_cfg.get("available") is False:
                errors.append(model_cfg.get("unavailable_reason") or "This video model is unavailable.")
            if model_cfg.get("standard_unavailable_reason") and not audio_sync:
                errors.append(model_cfg["standard_unavailable_reason"])
            raw_duration = int(round(scene.audio_end - scene.audio_start))
            durations = video_durations(model_cfg, scene.audio_sync_enabled)
            duration = raw_duration
            supported_res = (
                model_cfg.get("audio_resolutions")
                if audio_sync
                else model_cfg.get("resolutions")
            ) or ["720p"]
            resolution = (
                scene.resolution
                if scene.resolution in supported_res
                else supported_res[0]
            )
            if duration not in durations:
                supported_label = _duration_label(durations)
                errors.append(
                    f"{model_cfg.get('name', scene.video_model)} cannot render "
                    f"this {duration}s scene. Supported durations: "
                    f"{supported_label}. Choose a compatible model or change "
                    "the scene length."
                )
            if resolution != scene.resolution:
                errors.append(
                    f"{model_cfg['name']} does not support {scene.resolution} in this mode. "
                    f"Choose {', '.join(supported_res)} before generating."
                )

            project = db.get(Project, scene.project_id)
            aspect = project.aspect_ratio if project else "16:9"
            supported_aspects = (model_cfg.get("audio_aspects") if audio_sync else None) or model_cfg.get("aspects") or [aspect]
            if aspect not in supported_aspects:
                errors.append(
                    f"{model_cfg['name']} does not support project aspect {aspect} in this mode. "
                    f"Supported aspects: {', '.join(supported_aspects)}."
                )

            if scene.audio_sync_enabled and not audio_sync:
                warnings.append(
                    "Audio sync is enabled on the scene but this model cannot "
                    "accept reference audio; the OpenRouter video-only route will be used."
                )

            if _uses_fal_frames(model_cfg, audio=audio_sync):
                provider, route = "fal", "kling-elements" if model_cfg.get("fal_kling_mode") else "fal-frames"
                if not settings.fal_api_key:
                    errors.append(f"FAL_API_KEY is missing. {model_cfg['name']} cannot be submitted.")
                try:
                    _fal_frame_settings(scene, db, model_cfg)
                except RuntimeError as exc:
                    errors.append(str(exc))
                video_cost_estimate, _ = pricing.video_cost(scene.video_model, duration, resolution)
            elif model_cfg.get("provider") == "heygen":
                provider = "heygen"
                route = "heygen-reference-audio" if audio_sync else "heygen-references" if character_mode else "heygen-frame"
                if not settings.heygen_api_key.strip():
                    errors.append("HEYGEN_API_KEY is missing; HeyGen video generation cannot be submitted.")
                video_cost_estimate, _ = pricing.video_cost_heygen(
                    duration, resolution, reference=audio_sync or character_mode,
                )
                try:
                    _heygen_inputs(scene, db, allow_missing_still=image_will_generate)
                except RuntimeError as exc:
                    errors.append(str(exc))
                if audio_sync:
                    song = db.exec(select(Song).where(Song.project_id == scene.project_id)).first()
                    if not song or not song.file_path or not os.path.isfile(song.file_path):
                        errors.append("The project song file is missing; reference audio cannot be sliced.")
                    warnings.append("HeyGen receives the song and named cast portraits as references. Exact first-frame continuity and precise singing/lip sync are not guaranteed.")
            elif audio_sync:
                provider = "fal"
                if model_cfg.get("audio_input_mode") in FAL_FRAME_AUDIO_ROUTES:
                    route = FAL_FRAME_AUDIO_ROUTES[model_cfg["audio_input_mode"]]
                    video_cost_estimate, _ = pricing.video_cost_fal_frame_audio(
                        scene.video_model, duration, resolution,
                    )
                else:
                    route = "wan-r2v-audio" if model_cfg.get("audio_input_mode") == "wan_r2v" else "seedance-r2v"
                    video_cost_estimate, _ = pricing.video_cost_fal_seedance_r2v(
                        scene.video_model, duration, resolution,
                    )
                if not settings.fal_api_key:
                    errors.append("FAL_API_KEY is missing; audio-sync cannot be submitted.")
                song = db.exec(
                    select(Song).where(Song.project_id == scene.project_id)
                ).first()
                if not song or not song.file_path or not os.path.exists(song.file_path):
                    errors.append("The project song file is missing; reference audio cannot be sliced.")
            else:
                provider = "openrouter"
                route = "openrouter-video"
                if not settings.openrouter_api_key:
                    errors.append(
                        "OPENROUTER_API_KEY is missing; video generation cannot be submitted."
                    )
                video_cost_estimate, _ = pricing.video_cost(
                    scene.video_model, duration, resolution, with_audio=False,
                    input_images=len(char_refs) if character_mode else 1 + int(bool(scene.target_end_frame_path)),
                )

            previous_scene = None
            if scene.chain_from_prev:
                previous_scene = db.exec(select(Scene).where(
                    Scene.project_id == scene.project_id,
                    Scene.order == scene.order - 1,
                )).first()
            chain_timing_valid = bool(
                previous_scene and active_video_timing_matches(db, previous_scene)
            )
            if previous_scene and not chain_timing_valid:
                errors.append(
                    f"Scene {previous_scene.order}'s video belongs to an earlier song window. "
                    "Regenerate it for its current timing before using its final frame."
                )
            has_chain_frame = bool(
                previous_scene
                and chain_timing_valid
                and previous_scene.extracted_last_frame_path
                and os.path.exists(previous_scene.extracted_last_frame_path)
            )

            if audio_sync and model_cfg.get("audio_input_mode") in FAL_FRAME_AUDIO_ROUTES:
                try:
                    full_prompt = _append_style(prompt or "Cinematic music video shot", db, scene.project_id)
                    _validate_frame_audio_prompt(full_prompt, model_cfg, duration)
                    frame_path = (
                        previous_scene.extracted_last_frame_path if has_chain_frame
                        else scene.reference_image_path if has_still and not image_will_generate else None
                    )
                    if frame_path:
                        _validate_fal_audio_start_frame(frame_path, model_cfg)
                except RuntimeError as exc:
                    errors.append(str(exc))
                if model_cfg.get("frame_anchoring"):
                    warnings.append(model_cfg["audio_note"])
                if scene.chain_from_prev and not has_chain_frame:
                    errors.append(
                        f"{model_cfg['name']} audio mode needs the previous scene's rendered last frame."
                    )
                elif not scene.chain_from_prev and not (has_still or image_will_generate):
                    errors.append(f"{model_cfg['name']} audio mode needs a scene reference still.")
                if scene.video_reference_mode == "character":
                    warnings.append(
                        "Song sync uses the scene still or chained first frame; separate character portraits are not sent."
                    )
            elif audio_sync:
                if model_cfg.get("fal_r2v_model_id") and model_cfg.get("audio_input_mode") != "wan_r2v":
                    try:
                        _validate_seedance_reference_inputs(scene, db, model_cfg, pending_still=image_will_generate)
                    except RuntimeError as exc:
                        errors.append(str(exc))
                if model_cfg.get("audio_input_mode") == "wan_r2v":
                    for validate in (
                        lambda: _wan_reference_request_settings(scene, db, model_cfg),
                        lambda: _validate_wan_reference_files(scene, db, allow_missing_still=image_will_generate),
                    ):
                        try:
                            validate()
                        except RuntimeError as exc:
                            if str(exc) not in errors:
                                errors.append(str(exc))
                has_seedance_reference = bool(
                    has_chain_frame
                    or (not scene.chain_from_prev and (has_still or image_will_generate))
                    or char_refs
                )
                if not has_seedance_reference:
                    errors.append(
                        f"{model_cfg.get('name', scene.video_model)} audio mode needs a scene image or a named cast "
                        "character with an active portrait."
                    )
                warnings.append(
                    "Reference audio mode composes a new opening frame; exact "
                    "first/last-frame conditioning is not used."
                )
                if model_cfg.get("audio_input_mode") == "wan_r2v":
                    warnings.append(f"{model_cfg['name']} receives the song as an audio reference. Precise singing or lip sync is not yet verified.")
            elif character_mode:
                if scene.chain_from_prev:
                    errors.append(
                        "Character-reference mode and scene chaining are mutually exclusive."
                    )
                if not char_refs:
                    errors.append(
                        "Reference mode needs an attached image or a named cast character "
                        "with an active portrait."
                    )
                warnings.append(
                    "Character-reference mode does not send the saved first frame."
                )
            else:
                if scene.video_reference_mode == "character" and not model_cfg.get(
                    "supports_reference_images"
                ):
                    errors.append(
                        f"{model_cfg.get('name', scene.video_model)} does not "
                        "support separate character references on this route."
                    )
                if scene.chain_from_prev and not has_chain_frame:
                    errors.append(
                        "The previous scene must finish rendering before this "
                        "chained scene can generate."
                    )
                elif not scene.chain_from_prev and not (has_still or image_will_generate):
                    errors.append("A reference still is required for frame mode.")

            # Never quote a cheaper resolution in place of an unsupported one.
            if resolution != scene.resolution:
                video_cost_estimate = 0.0
            estimated_cost += video_cost_estimate

    return {
        "scene_id": scene.id,
        "scene_order": scene.order,
        "ready": not errors,
        "errors": errors,
        "warnings": warnings,
        "provider": provider,
        "route": route,
        "will_generate_image": image_will_generate,
        "estimated_image_cost": round(image_cost_estimate, 4),
        "estimated_video_cost": round(video_cost_estimate, 4),
        "estimated_cost": round(estimated_cost, 4),
        "resuming": False,
        "resumable_job_id": None,
    }


# ---------------------------------------------------------------------------
# Helpers
def _create_job(
    db: Session, scene: Scene, job_type: str, provider: str,
    cost_usd: float = 0.0, cost_detail: str | None = None,
    request_snapshot: dict | None = None,
) -> GenerationJob:
    job = GenerationJob(
        project_id=scene.project_id,
        scene_id=scene.id,
        job_type=job_type,
        provider=provider,
        status="pending",
        cost_usd=cost_usd,
        cost_detail=cost_detail,
        request_json=json.dumps(request_snapshot, ensure_ascii=False) if request_snapshot else None,
    )
    db.add(job); db.commit(); db.refresh(job)
    return job


def _find_resumable_video_job(
    db: Session,
    scene: Scene,
    provider: str | None = None,
    route: str | None = None,
) -> GenerationJob | None:
    jobs = db.exec(
        select(GenerationJob)
        .where(
            GenerationJob.scene_id == scene.id,
            GenerationJob.job_type == "video",
            GenerationJob.provider.in_([provider] if provider else ["openrouter", "fal", "heygen"]),
            GenerationJob.status == "running",
            or_(GenerationJob.external_id.isnot(None), and_(
                GenerationJob.provider.in_(["heygen", "fal"]), GenerationJob.request_json.isnot(None),
            )),
        )
        .order_by(GenerationJob.id.desc())
    ).all()
    if route is None:
        return jobs[0] if jobs else None
    for job in jobs:
        snapshot = _job_snapshot(job)
        if snapshot.get("route") == route:
            return job
    return None


def _record_video_failure(job: GenerationJob, error: Exception) -> None:
    """Only a confirmed remote failure permits a fresh paid submission.

    Polling, downloading and local decoding failures cannot establish that a
    remote render failed. Keep its ID and result URL available for recovery.
    """
    job.status = (
        "running" if (job.external_id or (
            job.provider == "heygen" and job.status == "running" and _job_snapshot(job).get("payload")
        )) and not isinstance(error, RemoteJobFailedError)
        else "failed"
    )
    job.error = str(error)


def _record_fal_cancellation(job: GenerationJob, error: asyncio.CancelledError) -> None:
    confirmed = isinstance(error, fal_client.RemoteJobCancelledError)
    job.status = "cancelled" if confirmed or not job.external_id else "running"
    job.error = (
        "Cancelled by user."
        if job.status == "cancelled"
        else "Local work stopped; resume the saved provider job without another render charge."
    )


def _job_snapshot(job: GenerationJob) -> dict:
    try:
        snapshot = json.loads(job.request_json or "{}")
    except (ValueError, TypeError):
        return {}
    return snapshot if isinstance(snapshot, dict) else {}


async def _retrieve_video_result(db, job, destination, fetch_url, download) -> str:
    """Use a saved result even if polling is down; refresh expired URLs once."""
    had_saved_url = bool(job.result_url)
    if not job.result_url:
        job.result_url = await fetch_url()
        db.add(job)
        db.commit()
    try:
        await download(job.result_url, destination)
    except httpx.HTTPStatusError as exc:
        if not had_saved_url or exc.response.status_code not in (401, 403, 404, 410):
            raise
        job.result_url = await fetch_url()
        db.add(job)
        db.commit()
        await download(job.result_url, destination)
    return job.result_url
