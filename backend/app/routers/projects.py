import os
import shutil
import json
from fastapi import APIRouter, Depends, HTTPException, UploadFile, File, BackgroundTasks
from sqlmodel import Session, select
from sqlalchemy import case, func, text, update
from datetime import datetime
from typing import Optional
from pydantic import BaseModel

from app.database import get_session, engine
from app.models import Project, Song, Scene, Character, CharacterAsset, GenerationJob, YouTubeUpload, ProjectRepository
from app.models import PlaylistLibrary
from studio.portable import repository_status
from app.config import AssistantModel, IMAGE_MODELS, settings
from app.services import openrouter, pricing
from app.services.cast import casting_plan, mentions_character, scene_text
from app.services.image_models import image_connection_error, image_extension, validate_image_model
from app.services.urls import to_storage_url
from app.services.youtube_shorts import active_short
from app.services import social_sources, social_video
from app.services.media_files import (
    IMAGE_EXTENSIONS,
    MAX_IMAGE_UPLOAD_BYTES,
    MediaValidationError,
    remove_storage_file,
    remove_storage_files,
    save_upload_limited,
    storage_path_is_safe,
    upload_destination,
    validate_media_async,
    validated_extension,
)

router = APIRouter()


def _ensure_character_idle(character: Character) -> None:
    if character.portrait_status == "generating":
        raise HTTPException(
            409,
            "Portrait generation is already running for this character. "
            "Wait for it to finish before changing or deleting portraits.",
        )


class ProjectCreate(BaseModel):
    name: str
    description: Optional[str] = None
    style: Optional[str] = None
    aspect_ratio: str = "16:9"
    story_seed: Optional[str] = None


class ProjectUpdate(BaseModel):
    apply_defaults_to_all_scenes: bool = False
    default_image_model: Optional[str] = None
    default_video_model: Optional[str] = None
    default_video_resolution: Optional[str] = None
    name: Optional[str] = None
    description: Optional[str] = None
    style: Optional[str] = None
    aspect_ratio: Optional[str] = None
    story_seed: Optional[str] = None


def _version_costs():
    # Sum before joining scenes so every billable attempt is counted once.
    return (select(GenerationJob.project_id, func.sum(GenerationJob.cost_usd).label("total_usd"),
                   func.count(GenerationJob.id).label("job_count"))
            .where(GenerationJob.billable()).group_by(GenerationJob.project_id).subquery())


@router.get("")
def list_projects(db: Session = Depends(get_session)):
    # Keep one card per root. Count songs and scenes in separate joins so a
    # second song cannot inflate either the scene count or the render count.
    projects = {
        project.id: {
            **project.model_dump(),
            "song_count": song_count,
            "scene_count": 0, "scenes_done": 0, "cover_url": None, "plan_versions": [],
        }
        for project, song_count in db.exec(
            select(Project, func.count(Song.id))
            .outerjoin(Song, Song.project_id == Project.id)
            .where(Project.plan_version_root_id.is_(None))
            .where(Project.id.not_in(select(GenerationJob.project_id).where(
                GenerationJob.job_type == social_sources.SOURCE)))
            .where(Project.id.not_in(select(PlaylistLibrary.storage_project).where(
                PlaylistLibrary.storage_project.is_not(None))))
            .group_by(Project.id).order_by(Project.created_at.desc(), Project.id.desc())
        )
    }
    # A missing still can fall back to the same scene's extracted frame, then
    # the next scene. Read only paths and stop checking disk after a match.
    covers = {}
    for project_id, still, ending in db.exec(
        select(Scene.project_id, Scene.reference_image_path, Scene.extracted_last_frame_path)
        .where(Scene.reference_image_path.is_not(None) | Scene.extracted_last_frame_path.is_not(None))
        .order_by(Scene.project_id, Scene.order, Scene.id)
    ):
        if project_id in covers:
            continue
        for path, mutable in ((still, False), (ending, True)):
            if path and storage_path_is_safe(path) and os.path.isfile(path):
                covers[project_id] = to_storage_url(path, cache_bust=mutable)
                break

    costs = _version_costs()
    for version_id, root_id, name, total, done, linked, spent in db.exec(
        select(Project.id, Project.plan_version_root_id, Project.plan_version_name,
               func.count(Scene.id), func.sum(case((Scene.status == "done", 1), else_=0)),
               ProjectRepository.project_id, costs.c.total_usd)
        .outerjoin(Scene, Scene.project_id == Project.id)
        .outerjoin(ProjectRepository, ProjectRepository.project_id == Project.id)
        .outerjoin(costs, costs.c.project_id == Project.id)
        .group_by(Project.id).order_by(Project.id)
    ):
        card = projects.get(root_id or version_id)
        if card is None:
            continue
        summary = {"scene_count": total, "scenes_done": done, "cover_url": covers.get(version_id)}
        if linked is not None:
            summary["has_repository"] = True
        if root_id is None:
            card.update(summary)
        card["plan_versions"].append({"id": version_id, "name": name or "V1 · Original",
                                      "total_usd": round(spent or 0, 4), **summary})
    return list(projects.values())


class PlanVersionCreate(BaseModel):
    name: str
    copy_scenes: bool = True


@router.get("/{project_id}/plan-versions")
def list_plan_versions(project_id: int, db: Session = Depends(get_session)):
    project = db.get(Project, project_id)
    if not project:
        raise HTTPException(404, "Project not found")
    root = project.plan_version_root_id or project.id
    costs = _version_costs()
    return [
        {"id": version.id, "name": version.plan_version_name or "V1 · Original",
         "scene_count": count, "total_usd": round(spent or 0, 4), "job_count": jobs or 0}
        for version, count, spent, jobs in db.exec(
            select(Project, func.count(Scene.id), costs.c.total_usd, costs.c.job_count)
            .outerjoin(Scene, Scene.project_id == Project.id)
            .outerjoin(costs, costs.c.project_id == Project.id)
            .where((Project.id == root) | (Project.plan_version_root_id == root))
            .group_by(Project.id).order_by(Project.id)
        )
    ]


@router.post("/{project_id}/plan-versions", status_code=201)
def create_plan_version(project_id: int, data: PlanVersionCreate, db: Session = Depends(get_session)):
    db.execute(text("BEGIN IMMEDIATE"))
    source = db.get(Project, project_id)
    if not source:
        raise HTTPException(404, "Project not found")
    name = data.name.strip()
    if not 1 <= len(name) <= 80:
        raise HTTPException(400, "Enter a version name from 1 to 80 characters.")
    if source.scene_plan_claim:
        raise HTTPException(409, "Wait for scene planning to finish before creating a version.")
    song = db.exec(select(Song).where(Song.project_id == project_id)).first()
    if not song or song.status != "ready" or not song.file_path:
        raise HTTPException(400, "Prepare the song before creating another scene plan.")
    root = source.plan_version_root_id or source.id
    existing = list_plan_versions(project_id, db)
    if any(item["name"].casefold() == name.casefold() for item in existing):
        raise HTTPException(409, "A plan version already has that name.")
    version = Project(
        name=source.name, description=source.description, style=source.style,
        aspect_ratio=source.aspect_ratio, story_seed=source.story_seed,
        default_image_model=source.default_image_model,
        default_video_model=source.default_video_model,
        default_video_resolution=source.default_video_resolution,
        plan_version_root_id=root, plan_version_name=name,
    )
    db.add(version)
    db.flush()
    copied: list[str] = []

    def copy_media(path: str | None, folder: str, prefix: str) -> str | None:
        if not path or not storage_path_is_safe(path) or not os.path.isfile(path):
            return None
        destination = upload_destination(version.id, folder, prefix, os.path.splitext(path)[1].lstrip("."))
        copied.append(destination)
        shutil.copyfile(path, destination)
        return destination

    try:
        audio = copy_media(song.file_path, "audio", "song")
        if not audio:
            raise HTTPException(400, "The project song is missing from storage.")
        db.add(Song(**song.model_dump(exclude={"id", "project_id", "file_path"}), project_id=version.id, file_path=audio))
        for character in source.characters:
            portrait = copy_media(character.reference_image_path, "characters", "portrait")
            model = character.portrait_model
            clone = Character(
                project_id=version.id, name=character.name, description=character.description,
                trigger_word=character.trigger_word, portrait_model=model,
                reference_image_path=portrait, portrait_status="done" if portrait else "idle",
            )
            db.add(clone)
            if portrait:
                db.flush()
                db.add(CharacterAsset(character_id=clone.id, file_path=portrait, model_used=model))
        if data.copy_scenes:
            from app.models import SceneAsset
            for scene in sorted(source.scenes, key=lambda row: row.order):
                still = copy_media(scene.reference_image_path, "references", "opening")
                end = copy_media(scene.target_end_frame_path, "references", "ending")
                clone = Scene(
                    project_id=version.id, order=scene.order, audio_start=scene.audio_start, audio_end=scene.audio_end,
                    lyrics_segment=scene.lyrics_segment, description=scene.description,
                    video_prompt=scene.video_prompt, image_prompt=scene.image_prompt, prompts_expanded=scene.prompts_expanded,
                    image_model=scene.image_model, image_model_override=scene.image_model_override,
                    video_model=scene.video_model, video_model_override=scene.video_model_override,
                    resolution=scene.resolution, video_reference_mode=scene.video_reference_mode,
                    audio_sync_enabled=scene.audio_sync_enabled, align_to_beats=scene.align_to_beats,
                    chain_from_prev=scene.chain_from_prev, reference_image_path=still, target_end_frame_path=end,
                    status="image_ready" if still else "pending",
                )
                db.add(clone)
                if still:
                    db.flush()
                    db.add(SceneAsset(scene_id=clone.id, asset_type="image", file_path=still, model_used=scene.image_model))
        db.commit()
    except Exception:
        db.rollback()
        remove_storage_files(copied)
        raise
    db.refresh(version)
    return version


@router.post("", status_code=201)
def create_project(data: ProjectCreate, db: Session = Depends(get_session)):
    project = Project(**data.model_dump(), default_image_model=settings.default_image_model,
                      default_video_model=settings.default_video_model)
    db.add(project)
    db.commit()
    db.refresh(project)
    return project


class ExpandStyleRequest(BaseModel):
    style: str
    llm_model: Optional[AssistantModel] = None


@router.post("/expand-style")
async def expand_style(req: ExpandStyleRequest):
    """Expand a short rough style/mood string into a detailed style guide.
    Used by the New Project modal and the project header edit button.
    No project_id required — works pre-creation too."""
    if not (req.style or "").strip():
        raise HTTPException(400, "style is required")
    from app.services.scene_planner import expand_style_description
    result = await expand_style_description(
        raw_style=req.style,
        llm_model=req.llm_model or settings.default_llm_model,
    )
    return {"expanded": (result.get("expanded") or req.style).strip()}


@router.get("/{project_id}/repository")
def project_repository(project_id: int, db: Session = Depends(get_session)):
    return repository_status(db, project_id)


@router.get("/{project_id}")
def get_project(project_id: int, db: Session = Depends(get_session)):
    record = db.exec(select(Project, ProjectRepository.project_id)
                     .outerjoin(ProjectRepository, ProjectRepository.project_id == Project.id)
                     .where(Project.id == project_id)).first()
    if not record:
        raise HTTPException(404, "Project not found")
    project, linked = record

    songs = db.exec(select(Song).where(Song.project_id == project_id)).all()
    scenes = db.exec(
        select(Scene).where(Scene.project_id == project_id).order_by(Scene.order)
    ).all()
    characters = db.exec(select(Character).where(Character.project_id == project_id)).all()

    portraits_by_character: dict[int, list[CharacterAsset]] = {}
    if characters:
        portraits = db.exec(
            select(CharacterAsset)
            .where(CharacterAsset.character_id.in_([char.id for char in characters]))
            .order_by(CharacterAsset.created_at.desc(), CharacterAsset.id.desc())
        ).all()
        for portrait in portraits:
            portraits_by_character.setdefault(portrait.character_id, []).append(portrait)

    from app.routers.scenes import _scenes_with_urls
    return {
        **project.model_dump(),
        "has_repository": linked is not None,
        "songs": [_song_with_url(s) for s in songs],
        "scenes": _scenes_with_urls(scenes, db),
        "characters": [
            _char_with_url(c, portraits=portraits_by_character.get(c.id, []))
            for c in characters
        ],
    }


@router.patch("/{project_id}")
def update_project(project_id: int, data: ProjectUpdate, db: Session = Depends(get_session)):
    bulk = data.apply_defaults_to_all_scenes
    if bulk:
        db.execute(text("BEGIN IMMEDIATE"))
    project = db.get(Project, project_id)
    if not project:
        raise HTTPException(404, "Project not found")
    if project.scene_plan_claim:
        raise HTTPException(409, "Scene planning is running. Wait for the current batch before changing the brief, visual style or generation defaults.")
    payload = data.model_dump(exclude_none=True, exclude={"apply_defaults_to_all_scenes"})
    all_scenes = db.exec(select(Scene).where(Scene.project_id == project_id).order_by(Scene.order)).all() if bulk else []
    skipped_video = []
    scene_updates = {}
    if bulk or data.default_image_model is not None:
        from app.routers.scenes import _ensure_scene_idle
        image_model = payload.get("default_image_model", project.default_image_model)
        validate_image_model(image_model)
        inherited = all_scenes if bulk else db.exec(select(Scene).where(Scene.project_id == project_id, Scene.image_model_override == False)).all()  # noqa: E712
        for scene in inherited:
            if bulk and scene.generation_run_id:
                raise HTTPException(409, f"Scene {scene.order} is queued or generating. Wait before applying defaults.")
            _ensure_scene_idle(scene, db)
        for scene in inherited:
            patch = {"image_model": image_model}
            if bulk:
                patch["image_model_override"] = False
            scene_updates[scene.id] = (scene, patch)
    if bulk or {"default_video_model", "default_video_resolution", "aspect_ratio"}.intersection(payload):
        from app.services.video_defaults import validate_video_defaults, apply_video_settings
        from app.routers.scenes import _ensure_scene_idle, _validate_video_settings
        candidate_project = project.model_copy(update=payload)
        video_config = validate_video_defaults(candidate_project.default_video_model,
                                               candidate_project.default_video_resolution,
                                               candidate_project.aspect_ratio)
        if bulk or {"default_video_model", "default_video_resolution"}.intersection(payload):
            from app.services.generation_service import _validate_video_references
            inherited = all_scenes if bulk else db.exec(select(Scene).where(Scene.project_id == project_id, Scene.video_model_override == False)).all()  # noqa: E712
            for scene in inherited:
                _ensure_scene_idle(scene, db, include_remote_job=True)
                patch = {"video_model_override": False}
                apply_video_settings(scene, patch, db, project_override=candidate_project)
                try:
                    _validate_video_settings(scene, patch, db, project_override=candidate_project)
                    if bulk:
                        _validate_video_references(scene.model_copy(update=patch), db, video_config)
                except (HTTPException, RuntimeError) as exc:
                    detail = str(exc.detail) if isinstance(exc, HTTPException) else str(exc)
                    if not bulk:
                        raise HTTPException(exc.status_code, f"Scene {scene.order} follows the project defaults: {detail} Set a scene override first or choose compatible defaults.") from exc
                    skipped_video.append({"order": scene.order, "reason": detail})
                    patch = {"video_model_override": True}
                previous = scene_updates.get(scene.id, (scene, {}))[1]
                scene_updates[scene.id] = (scene, {**previous, **patch})
    # Validate the entire change before applying any scene updates.
    for scene, patch in scene_updates.values():
        for key, value in patch.items():
            setattr(scene, key, value)
        db.add(scene)
    for k, v in payload.items():
        setattr(project, k, v)
    project.updated_at = datetime.utcnow()
    db.add(project)
    db.commit()
    db.refresh(project)
    if bulk:
        return {**project.model_dump(), "defaults_application": {
            "image_scenes": len(all_scenes),
            "video_scenes": len(all_scenes) - len(skipped_video),
            "skipped_video": skipped_video,
        }}
    return project


@router.delete("/{project_id}", status_code=204)
def delete_project(project_id: int, db: Session = Depends(get_session)):
    project = db.get(Project, project_id)
    if not project:
        raise HTTPException(404, "Project not found")
    if active_short(db, project_id):
        raise HTTPException(409, "Wait for the Short to finish before deleting the project.")
    if social_video.active(db, project_id):
        raise HTTPException(409, "Wait for the social video to finish before deleting the project.")
    if db.exec(select(YouTubeUpload).join(GenerationJob).where(
        GenerationJob.project_id == project_id, YouTubeUpload.status == "running",
    )).first():
        raise HTTPException(409, "Wait for the YouTube upload before deleting the project.")
    active_job = db.exec(
        select(GenerationJob)
        .where(
            GenerationJob.project_id == project_id,
            GenerationJob.status.in_(["pending", "running"]),
        )
        .order_by(GenerationJob.id.desc())
    ).first()
    if active_job:
        raise HTTPException(
            409,
            f"Project has an active {active_job.job_type} job "
            f"({active_job.external_id or active_job.id}). Stop or reconcile "
            "it before deleting the project.",
        )
    active_song = db.exec(
        select(Song).where(
            Song.project_id == project_id,
            Song.status.in_(["pending", "generating", "analyzing"]),
        )
    ).first()
    active_character = db.exec(
        select(Character).where(
            Character.project_id == project_id,
            Character.portrait_status == "generating",
        )
    ).first()
    if active_song or active_character:
        raise HTTPException(
            409,
            "Project still has background audio or portrait work running. "
            "Wait for it to finish before deleting the project.",
        )

    if project.plan_version_root_id is None:
        alternatives = db.exec(select(Project).where(Project.plan_version_root_id == project_id).order_by(Project.id)).all()
        if alternatives:
            successor = alternatives[0]
            successor.plan_version_root_id = None
            db.add(successor)
            for alternative in alternatives[1:]:
                alternative.plan_version_root_id = successor.id
                db.add(alternative)
    db.delete(project)
    db.commit()

    # Best-effort cleanup of generated assets on disk
    asset_dir = os.path.join(settings.storage_dir, str(project_id))
    if os.path.isdir(asset_dir) and storage_path_is_safe(asset_dir):
        try:
            shutil.rmtree(asset_dir)
        except OSError:
            pass  # don't fail the API call on filesystem issues


# Characters
class CharacterCreate(BaseModel):
    name: str
    description: str
    trigger_word: Optional[str] = None


class CharacterUpdate(BaseModel):
    name: Optional[str] = None
    description: Optional[str] = None
    trigger_word: Optional[str] = None


@router.post("/{project_id}/characters", status_code=201)
def create_character(project_id: int, data: CharacterCreate, db: Session = Depends(get_session)):
    if not db.get(Project, project_id):
        raise HTTPException(404, "Project not found")
    char = Character(project_id=project_id, **data.model_dump())
    db.add(char)
    db.commit()
    db.refresh(char)
    return _char_with_url(char, db)


@router.patch("/{project_id}/characters/{char_id}")
def update_character(project_id: int, char_id: int, data: CharacterUpdate, db: Session = Depends(get_session)):
    char = db.get(Character, char_id)
    if not char or char.project_id != project_id:
        raise HTTPException(404, "Character not found")
    for k, v in data.model_dump(exclude_none=True).items():
        setattr(char, k, v)
    db.add(char); db.commit(); db.refresh(char)
    return _char_with_url(char, db)


@router.delete("/{project_id}/characters/{char_id}", status_code=204)
def delete_character(project_id: int, char_id: int, db: Session = Depends(get_session)):
    char = db.get(Character, char_id)
    if not char or char.project_id != project_id:
        raise HTTPException(404, "Character not found")
    _ensure_character_idle(char)
    _ensure_character_idle(char)
    portrait_paths = [asset.file_path for asset in char.portraits]
    if char.reference_image_path:
        portrait_paths.append(char.reference_image_path)
    db.delete(char)
    db.commit()
    remove_storage_files(portrait_paths)


# ---------------------------------------------------------------------------
# Character image: upload your own
# ---------------------------------------------------------------------------
@router.post("/{project_id}/characters/{char_id}/image", status_code=201)
async def upload_character_image(
    project_id: int, char_id: int,
    file: UploadFile = File(...),
    db: Session = Depends(get_session),
):
    char = db.get(Character, char_id)
    if not char or char.project_id != project_id:
        raise HTTPException(404, "Character not found")
    _ensure_character_idle(char)

    try:
        ext = validated_extension(
            file.filename, IMAGE_EXTENSIONS, fallback="portrait.jpg",
        )
        dest_path = upload_destination(
            project_id, "characters", f"char_{char_id}_upload", ext,
        )
        await save_upload_limited(
            file, dest_path, max_bytes=MAX_IMAGE_UPLOAD_BYTES,
        )
        await validate_media_async(dest_path, "image")
    except MediaValidationError as exc:
        remove_storage_file(locals().get("dest_path"))
        raise HTTPException(400, str(exc)) from exc

    # Deactivate prior portraits, save this upload as a new active asset.
    # Snapshot the current description so the variant + description stay
    # bundled — activating this asset later will also restore that snapshot
    # onto the parent character.
    from app.services.versioning import make_active
    asset = CharacterAsset(
        character_id=char_id,
        file_path=dest_path,
        model_used="uploaded",
        cost_usd=0.0,
        description=char.description,
    )
    make_active(
        db,
        target=asset,
        siblings_filter=[CharacterAsset.character_id == char_id],
        on_active_change=lambda a: (
            setattr(char, "reference_image_path", a.file_path),
            db.add(char),
        ),
    )
    db.commit()
    db.refresh(char)
    return _char_with_url(char, db)


# ---------------------------------------------------------------------------
# Character image: AI-generate from description
# ---------------------------------------------------------------------------
class GeneratePortraitRequest(BaseModel):
    image_model: str | None = None


@router.post("/{project_id}/characters/{char_id}/portrait", status_code=201)
async def generate_character_portrait(
    project_id: int, char_id: int,
    req: GeneratePortraitRequest,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_session),
):
    char = db.get(Character, char_id)
    if not char or char.project_id != project_id:
        raise HTTPException(404, "Character not found")
    model = req.image_model
    if model is None:
        project = db.get(Project, project_id)
        if not project:
            raise HTTPException(404, "Project not found")
        model = project.default_image_model
    validate_image_model(model)
    if error := image_connection_error(IMAGE_MODELS[model]):
        raise HTTPException(400, error)
    claimed = db.exec(
        update(Character)
        .where(
            Character.id == char_id,
            Character.project_id == project_id,
            Character.portrait_status != "generating",
        )
        .values(
            portrait_status="generating",
            portrait_error=None,
            portrait_model=model,
        )
    )
    if claimed.rowcount != 1:
        db.rollback()
        raise HTTPException(409, "Portrait generation is already running")
    db.commit()
    background_tasks.add_task(_generate_portrait_bg, char_id, model)
    return {"message": "Portrait generation started", "character_id": char_id}


# ---------------------------------------------------------------------------
# Portrait history — list / activate / delete versions
# ---------------------------------------------------------------------------
@router.get("/{project_id}/characters/{char_id}/portraits")
def list_character_portraits(project_id: int, char_id: int, db: Session = Depends(get_session)):
    char = db.get(Character, char_id)
    if not char or char.project_id != project_id:
        raise HTTPException(404, "Character not found")
    rows = db.exec(
        select(CharacterAsset)
        .where(CharacterAsset.character_id == char_id)
        .order_by(CharacterAsset.created_at.desc())
    ).all()
    return [_portrait_to_dict(p) for p in rows]


@router.post("/{project_id}/characters/{char_id}/portraits/{asset_id}/activate")
def activate_character_portrait(project_id: int, char_id: int, asset_id: int, db: Session = Depends(get_session)):
    char = db.get(Character, char_id)
    if not char or char.project_id != project_id:
        raise HTTPException(404, "Character not found")
    _ensure_character_idle(char)
    asset = db.get(CharacterAsset, asset_id)
    if not asset or asset.character_id != char_id:
        raise HTTPException(404, "Portrait not found")

    # On activate: restore both the file pointer AND the description snapshot
    # that was current when this variant was generated. Without the description
    # swap, the character's description (which drives every scene's
    # image_prompt via AI Expand) stays out-of-sync with the visible portrait.
    from app.services.versioning import make_active
    make_active(
        db,
        target=asset,
        siblings_filter=[CharacterAsset.character_id == char_id],
        on_active_change=lambda a: (
            setattr(char, "reference_image_path", a.file_path),
            setattr(char, "description", a.description) if a.description else None,
            db.add(char),
        ),
    )
    db.commit()
    return _char_with_url(char, db)


class PortraitDescriptionUpdate(BaseModel):
    description: str


@router.patch("/{project_id}/characters/{char_id}/portraits/{asset_id}")
def update_portrait_description(
    project_id: int, char_id: int, asset_id: int,
    payload: PortraitDescriptionUpdate,
    db: Session = Depends(get_session),
):
    """Edit a portrait variant's bundled description. When the variant is
    currently active, also propagates the new description onto the parent
    character so AI Expand picks it up immediately."""
    char = db.get(Character, char_id)
    asset = db.get(CharacterAsset, asset_id)
    if not char or char.project_id != project_id or not asset or asset.character_id != char_id:
        raise HTTPException(404, "Portrait not found")
    _ensure_character_idle(char)
    asset.description = payload.description
    db.add(asset)
    if asset.is_active:
        char.description = payload.description
        db.add(char)
    db.commit()
    db.refresh(asset)
    return _portrait_to_dict(asset)


@router.delete("/{project_id}/characters/{char_id}/portraits/{asset_id}", status_code=204)
def delete_character_portrait(project_id: int, char_id: int, asset_id: int, db: Session = Depends(get_session)):
    from app.services.versioning import delete_and_promote
    asset = db.get(CharacterAsset, asset_id)
    char = db.get(Character, char_id)
    if not asset or asset.character_id != char_id or not char or char.project_id != project_id:
        raise HTTPException(404, "Portrait not found")
    _ensure_character_idle(char)

    file_path = asset.file_path
    delete_and_promote(
        db,
        deleted=asset,
        siblings_filter=[CharacterAsset.character_id == char_id],
        on_active_change=lambda nxt: (
            setattr(char, "reference_image_path", nxt.file_path if nxt else None),
            db.add(char),
        ),
    )
    db.commit()

    remove_storage_file(file_path)


# ---------------------------------------------------------------------------
# AI character writing uses the scenes saved in this plan version only.
# ---------------------------------------------------------------------------
def _casting_scenes(db: Session, project_id: int):
    return db.exec(select(Scene).where(Scene.project_id == project_id).order_by(Scene.order)).all()


class ExpandCharacterRequest(BaseModel):
    llm_model: Optional[AssistantModel] = None


@router.post("/{project_id}/characters/{char_id}/expand")
async def expand_character(
    project_id: int, char_id: int,
    req: ExpandCharacterRequest,
    db: Session = Depends(get_session),
):
    char = db.get(Character, char_id)
    if not char or char.project_id != project_id:
        raise HTTPException(404, "Character not found")
    project = db.get(Project, project_id)
    song = db.exec(select(Song).where(Song.project_id == project_id)).first()

    theme: dict = {}
    if song and song.theme_analysis:
        try:
            import json as _json
            theme = _json.loads(song.theme_analysis)
        except Exception:
            theme = {}

    from app.services.scene_planner import expand_character_description
    result = await expand_character_description(
        name=char.name,
        current_description=char.description,
        scene_plan=casting_plan(_casting_scenes(db, project_id), char.name),
        style=project.style if project else "",
        theme_analysis=theme,
        llm_model=req.llm_model or settings.default_llm_model,
    )
    new_desc = (result.get("description") or "").strip()
    if not new_desc:
        raise HTTPException(500, "AI Expand returned empty description")
    char.description = new_desc
    if result.get("trigger_word"):
        char.trigger_word = result["trigger_word"][:40]

    cost, detail = pricing.llm_expand_cost()
    cost, detail, external_id, request_json = openrouter.consume_chat_billing(
        cost,
        detail,
    )
    db.add(GenerationJob(
        project_id=project_id, job_type="llm_expand",
        provider=openrouter.chat_provider(request_json), status="completed",
        external_id=external_id, request_json=request_json,
        cost_usd=cost, cost_detail=f"Character expand — {detail}",
        completed_at=datetime.utcnow(),
    ))
    db.add(char); db.commit(); db.refresh(char)
    return _char_with_url(char, db)


@router.post("/{project_id}/characters/{char_id}/regenerate")
async def regenerate_character(
    project_id: int, char_id: int,
    req: ExpandCharacterRequest,
    db: Session = Depends(get_session),
):
    """Reroll a character: throw away the current description and design a
    fresh take from the name + project style + song theme. Name and
    portrait history are preserved — only the description (and trigger
    word) get replaced. Useful when the existing description doesn't
    match your vision or got too off-style and you want a fresh attempt
    that keeps the character's identity (name) intact.
    """
    char = db.get(Character, char_id)
    if not char or char.project_id != project_id:
        raise HTTPException(404, "Character not found")
    project = db.get(Project, project_id)
    song = db.exec(select(Song).where(Song.project_id == project_id)).first()

    theme: dict = {}
    if song and song.theme_analysis:
        try:
            import json as _json
            theme = _json.loads(song.theme_analysis)
        except Exception:
            theme = {}

    # Collect other characters so the reroll can contrast against them.
    other_chars = [
        {"name": c.name, "description": c.description}
        for c in db.exec(select(Character).where(Character.project_id == project_id)).all()
        if c.id != char_id and c.description
    ]

    from app.services.scene_planner import expand_character_description
    result = await expand_character_description(
        name=char.name,
        current_description="",
        scene_plan=casting_plan(_casting_scenes(db, project_id), char.name),
        style=project.style if project else "",
        theme_analysis=theme,
        llm_model=req.llm_model or settings.default_llm_model,
        other_characters=other_chars or None,
        previous_description=char.description or None,
    )
    new_desc = (result.get("description") or "").strip()
    if not new_desc:
        raise HTTPException(500, "Regenerate returned empty description")
    char.description = new_desc
    if result.get("trigger_word"):
        char.trigger_word = result["trigger_word"][:40]

    cost, detail = pricing.llm_expand_cost()
    cost, detail, external_id, request_json = openrouter.consume_chat_billing(
        cost,
        detail,
    )
    db.add(GenerationJob(
        project_id=project_id, job_type="llm_expand",
        provider=openrouter.chat_provider(request_json), status="completed",
        external_id=external_id, request_json=request_json,
        cost_usd=cost, cost_detail=f"Character regenerate — {detail}",
        completed_at=datetime.utcnow(),
    ))
    db.add(char); db.commit(); db.refresh(char)
    return _char_with_url(char, db)


async def _generate_portrait_bg(char_id: int, image_model: str):
    from app.services import openrouter
    with Session(engine) as db:
        char = db.get(Character, char_id)
        if not char:
            return
        project = db.get(Project, char.project_id)
        style = (project.style or "").strip() if project else ""
        dest_path: str | None = None
        temporary_path: str | None = None

        # Mark as generating
        char.portrait_status = "generating"
        char.portrait_error = None
        char.portrait_model = image_model
        db.add(char); db.commit()

        image_result = None
        try:
            # Reference portraits feed downstream image + video gen via
            # input_references for identity anchoring. The portrait simply
            # reflects the project's visual style — no forced stylization.
            # If a particular video model refuses photoreal portraits
            # (Seedance has this filter), the user picks a permissive
            # alternative (Kling, MiniMax Hailuo, Wan, Veo with
            # personGeneration). See VIDEO_MODELS in config.py for the
            # permissiveness notes.
            base = (
                "Generate ONE square single-camera photograph, showing ONE person ONCE. "
                "One continuous head-and-shoulders composition filling the whole canvas, "
                "with one centered face, sharp eyes and a plain continuous background. "
                "No panels, contact sheets, alternate views, repeated subjects, borders, "
                "blurred sidebars or mirrored background fill. "
                f"The subject is {char.name}. "
                f"Subject: {char.description} "
                "Composition: head-and-shoulders framing, looking at camera, sharp focus, "
                "neutral simple background, even lighting so the character is fully readable. "
                "Output the image directly — do NOT respond with a text description."
            )
            if style:
                prompt = (
                    f"{base}\n\nVisual treatment only, subordinate to the single-person "
                    f"portrait composition above: {style}\n"
                    "Keep the plain portrait background; do not introduce scenery or extra views."
                )
            else:
                prompt = base + " Photorealistic, professional reference photo."
            image_result = await openrouter.generate_image(prompt, image_model, aspect_ratio="1:1")
            image_bytes = image_result.data
            dest_path = upload_destination(
                char.project_id, "characters", f"char_{char_id}_generated", image_extension(image_bytes),
            )
            temporary_path = f"{dest_path}.tmp"
            with open(temporary_path, "xb") as f:
                f.write(image_bytes)
                f.flush()
                os.fsync(f.fileno())
            os.replace(temporary_path, dest_path)
            await validate_media_async(dest_path, "image")

            estimated_cost, detail = pricing.image_cost(image_model)
            cost = image_result.cost_usd if image_result.cost_usd is not None else estimated_cost
            if image_result.cost_usd is not None:
                detail += " · actual OpenRouter usage"

            # Deactivate prior actives, save new asset, point char.reference_image_path at it.
            # The description that drove this generation is snapshot onto the
            # asset so the variant + description stay bundled (activating an
            # old variant later restores its matching description).
            from app.services.versioning import make_active
            asset = CharacterAsset(
                character_id=char_id,
                file_path=dest_path,
                model_used=image_model,
                cost_usd=cost,
                description=char.description,
            )
            make_active(
                db,
                target=asset,
                siblings_filter=[CharacterAsset.character_id == char_id],
                on_active_change=lambda a: (
                    setattr(char, "reference_image_path", a.file_path),
                    db.add(char),
                ),
            )
            char.portrait_status = "done"
            db.add(char)

            db.add(GenerationJob(
                project_id=char.project_id, job_type="image",
                provider=IMAGE_MODELS[image_model]["provider"], status="completed",
                cost_usd=cost, cost_detail=f"Character portrait — {detail}",
                external_id=image_result.generation_id,
                request_json=json.dumps({
                    "generation_id": image_result.generation_id,
                    "model_key": image_model,
                    "usage": image_result.usage,
                }, ensure_ascii=False),
                completed_at=datetime.utcnow(),
            ))
            db.commit()
        except Exception as e:
            remove_storage_file(temporary_path)
            remove_storage_file(dest_path)
            billed = e if isinstance(e, openrouter.ImageGenerationError) else image_result
            if billed is not None and billed.cost_usd is not None:
                db.add(GenerationJob(
                    project_id=char.project_id, job_type="image", provider="openrouter", status="failed",
                    cost_usd=billed.cost_usd, cost_detail=f"Character portrait — {image_model} · actual OpenRouter usage",
                    external_id=billed.generation_id, error=str(e)[:300],
                    request_json=json.dumps({"model_key": image_model, "usage": billed.usage}, ensure_ascii=False),
                    completed_at=datetime.utcnow(),
                ))
            char.portrait_status = "error"
            char.portrait_error = str(e)[:300]
            db.add(char); db.commit()
            print(f"Character portrait gen failed: {e}")


# ---------------------------------------------------------------------------
# Suggest characters from saved shots or a song and brief for early casting.
# ---------------------------------------------------------------------------
class SuggestCharactersRequest(BaseModel):
    llm_model: Optional[AssistantModel] = None
    visual_style: Optional[str] = None
    count: int = 3


@router.post("/{project_id}/characters/suggest", status_code=201)
async def suggest_characters(
    project_id: int,
    req: SuggestCharactersRequest,
    db: Session = Depends(get_session),
):
    project = db.get(Project, project_id)
    if not project:
        raise HTTPException(404, "Project not found")

    # Pull theme from the project's first song (if any)
    song = db.exec(select(Song).where(Song.project_id == project_id)).first()
    theme_data: dict = {}
    if song and song.theme_analysis:
        try:
            parsed = json.loads(song.theme_analysis)
            if isinstance(parsed, dict):
                theme_data = parsed
        except ValueError:
            pass

    style = req.visual_style or project.style or theme_data.get("suggested_visual_style") or ""

    from app.services.scene_planner import suggest_characters as _suggest
    shots = _casting_scenes(db, project_id)
    names = db.exec(select(Character.name).where(Character.project_id == project_id)).all()
    suggestions = await _suggest(
        theme_data, style, req.count, llm_model=req.llm_model,
        scene_plan=casting_plan(shots), existing_names=list(names),
        brief=project.story_seed if project.story_seed is not None else project.description,
    )

    # Persist each as a Character row (no portraits yet — user generates 1 by 1)
    created = []
    known = {name.strip().casefold() for name in names}
    text = "\n".join(scene_text(s) for s in shots)
    for s in suggestions:
        if len(created) >= req.count:
            break
        if not isinstance(s, dict) or not isinstance(s.get("name"), str):
            continue
        name = s["name"].strip()[:80]
        description = s.get("description") or s.get("role_in_song")
        if not name or not isinstance(description, str) or not description.strip() or name.casefold() in known:
            continue
        if shots and not mentions_character(text, name):
            continue
        known.add(name.casefold())
        c = Character(project_id=project_id, name=name, description=description.strip())
        db.add(c)
        created.append(c)

    # Cost tracking
    cost, detail = pricing.character_suggest_cost(req.count)
    cost, detail, external_id, request_json = openrouter.consume_chat_billing(
        cost,
        detail,
    )
    db.add(GenerationJob(
        project_id=project_id, job_type="llm_chars",
        provider=openrouter.chat_provider(request_json), status="completed",
        external_id=external_id, request_json=request_json,
        cost_usd=cost, cost_detail=detail,
        completed_at=datetime.utcnow(),
    ))
    db.commit()

    for character in created:
        db.refresh(character)
    return {
        "characters": [_char_with_url(c, db) for c in created],
        "visual_style_used": style,
    }


# ---------------------------------------------------------------------------
# Helper: serialize character with image URL + portrait history
# ---------------------------------------------------------------------------
def _portrait_to_dict(a: CharacterAsset) -> dict:
    return {
        "id": a.id,
        "character_id": a.character_id,
        "model_used": a.model_used,
        "cost_usd": a.cost_usd,
        "is_active": a.is_active,
        "created_at": a.created_at.isoformat() if a.created_at else None,
        "description": a.description,
        "url": to_storage_url(a.file_path),
    }


def _char_with_url(
    char: Character, db: Optional[Session] = None,
    *, portraits: list[CharacterAsset] | None = None,
) -> dict:
    d = char.model_dump()
    d["reference_image_url"] = to_storage_url(char.reference_image_path)
    if portraits is None and db is not None:
        portraits = db.exec(
            select(CharacterAsset)
            .where(CharacterAsset.character_id == char.id)
            .order_by(CharacterAsset.created_at.desc())
        ).all()
    d["portraits"] = [_portrait_to_dict(p) for p in portraits or []]
    return d


def _song_with_url(song: Song) -> dict:
    d = song.model_dump()
    d["file_url"] = to_storage_url(song.file_path) if song.file_path and os.path.exists(song.file_path) else None
    return d
