"""Attach pinned visual references, first frames and ending targets to a scene."""
import asyncio
import json
import traceback

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import text
from sqlmodel import Session, select

from app.config import VIDEO_MODELS, video_uses_audio_input
from app.database import get_session
from app.models import GenerationJob, Scene, SceneAsset, SceneReference
from app.services.end_frame import target_end_frame
from app.services.media_files import (
    IMAGE_EXTENSIONS, MAX_IMAGE_UPLOAD_BYTES, MediaValidationError,
    remove_storage_file, safe_original_name, save_upload_limited,
    upload_destination, validated_extension,
)
from app.services.versioning import make_active
from app.services.video_capabilities import video_capability_routes
from app.services.visual_references import (
    MAX_SCENE_REFERENCES, VisualInputOptions, VisualInputRequest, VisualSource,
    create_visual_snapshot, resolve_visual_source,
)
from typing import Literal

router = APIRouter()


class VisualReferenceUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    usage: Literal["image", "video", "both"] | None = None
    role: Literal["location", "character"] | None = None
    label: str | None = Field(default=None, max_length=100)
    view: Literal["front", "additional"] | None = None


def _editable_scene(scene_id: int, db: Session) -> Scene:
    from app.routers.scenes import _ensure_scene_idle

    scene = db.get(Scene, scene_id)
    if not scene:
        raise HTTPException(404, "Scene not found.")
    _ensure_scene_idle(scene, db, include_remote_job=True)
    unresolved = db.exec(select(GenerationJob).where(
        GenerationJob.scene_id == scene_id, GenerationJob.job_type == "video",
        GenerationJob.status == "running",
    )).first()
    if unresolved:
        raise HTTPException(409, "This scene has a saved video job. Resume or cancel it before changing visual inputs.")
    return scene


def _validate_purpose(scene: Scene, db: Session, options: VisualInputOptions) -> None:
    if options.purpose == "reference":
        references = db.exec(select(SceneReference.id).where(SceneReference.scene_id == scene.id)).all()
        if len(references) >= MAX_SCENE_REFERENCES:
            raise HTTPException(400, f"A scene can save up to {MAX_SCENE_REFERENCES} reference images. Remove one before adding another.")
    elif options.purpose == "first_frame":
        config = VIDEO_MODELS.get(scene.video_model, {})
        mode = "audio" if video_uses_audio_input(config, scene.audio_sync_enabled) else scene.video_reference_mode or "frame"
        route = next((item for item in video_capability_routes(config) if item["mode"] == mode), None)
        if not route or not route["firstFrame"]:
            raise HTTPException(400, "This model and input mode cannot use an exact first frame. Choose a supported first-frame mode, or add this image as a reference.")
    elif options.purpose == "last_frame":
        # Validate the selected route before doing any extraction. The existing
        # service also checks the path, so use this again on the actual snapshot.
        from app.services.video_capabilities import supports_end_frame_target
        config = VIDEO_MODELS.get(scene.video_model, {})
        audio = video_uses_audio_input(config, scene.audio_sync_enabled)
        if not supports_end_frame_target(config, audio=audio) or scene.video_reference_mode != "frame":
            raise HTTPException(400, "This model and input mode cannot use a last frame. Choose a mode with Last frame support.")


def _commit_snapshot(scene_id: int, source: VisualSource, destination: str, options: VisualInputOptions, db: Session):
    from app.routers.scenes import _scene_with_urls

    # Capture can take a few seconds. Start a fresh write transaction, then check
    # again so a render started during capture cannot receive changed inputs.
    db.rollback()
    db.execute(text("BEGIN IMMEDIATE"))
    scene = _editable_scene(scene_id, db)
    _validate_purpose(scene, db, options)
    crop = options.crop.model_dump() if options.crop else None
    label = options.label or source.label
    provenance = {**source.provenance(), "label": label, "crop": crop}
    if options.purpose == "reference":
        db.add(SceneReference(
            scene_id=scene.id, role=options.role, usage=options.usage, label=label,
            view=options.view, file_path=destination,
            crop_json=json.dumps(crop) if crop else None, **source.provenance(),
        ))
    elif options.purpose == "first_frame":
        asset = SceneAsset(
            scene_id=scene.id, asset_type="image", file_path=destination,
            model_used="reference-snapshot", cost_usd=0,
            cost_detail=f"Selected image: {label}",
            metadata_json=json.dumps({"provider": "local", "visual_source": provenance}, ensure_ascii=False),
        )
        make_active(
            db, target=asset,
            siblings_filter=[SceneAsset.scene_id == scene.id, SceneAsset.asset_type == "image"],
            on_active_change=lambda active: setattr(scene, "reference_image_path", active.file_path),
        )
        scene.chain_from_prev = False
        if not scene.video_path:
            scene.status = "image_ready"
            scene.error_message = None
    else:
        candidate = scene.model_copy(update={"target_end_frame_path": destination})
        target_end_frame(candidate, VIDEO_MODELS.get(scene.video_model, {}))
        scene.target_end_frame_path = destination
        scene.target_end_frame_source_scene_id = source.source_scene_id
    db.add(scene)
    db.flush()
    db.expire(scene, ["visual_references"])
    # Serialize before committing so failures leave both the previous asset and
    # its database pointer intact; cleanup may then safely remove the new file.
    result = _scene_with_urls(scene, db)
    db.commit()
    return result


@router.post("/{scene_id}/visual-inputs", status_code=201)
async def add_visual_input(scene_id: int, data: VisualInputRequest, db: Session = Depends(get_session)):
    destination = None
    try:
        scene = _editable_scene(scene_id, db)
        _validate_purpose(scene, db, data)
        source = resolve_visual_source(db, scene, data)
        destination = upload_destination(scene.project_id, "references", f"scene_{scene.id}", "png")
        await asyncio.to_thread(create_visual_snapshot, source, destination, data.crop)
        return _commit_snapshot(scene_id, source, destination, data, db)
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
        raise HTTPException(500, f"Adding visual input failed ({type(exc).__name__}: {str(exc)[:300]})") from exc


@router.post("/{scene_id}/visual-inputs/upload", status_code=201)
async def upload_visual_input(
    scene_id: int,
    file: UploadFile = File(...),
    metadata: str = Form("{}"),
    db: Session = Depends(get_session),
):
    original = destination = None
    try:
        try:
            options = VisualInputOptions.model_validate_json(metadata)
        except ValidationError as exc:
            raise HTTPException(422, "Invalid image options: " + "; ".join(error["msg"] for error in exc.errors())) from exc
        scene = _editable_scene(scene_id, db)
        _validate_purpose(scene, db, options)
        ext = validated_extension(file.filename, IMAGE_EXTENSIONS, fallback="image.png")
        original = upload_destination(scene.project_id, "references", f"scene_{scene.id}_upload", ext)
        await save_upload_limited(file, original, max_bytes=MAX_IMAGE_UPLOAD_BYTES)
        source = VisualSource(
            file_path=original, source_kind="upload",
            label=safe_original_name(file.filename, "Uploaded image")[:100],
        )
        destination = upload_destination(scene.project_id, "references", f"scene_{scene.id}", "png")
        await asyncio.to_thread(create_visual_snapshot, source, destination, options.crop)
        return _commit_snapshot(scene_id, source, destination, options, db)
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
        raise HTTPException(500, f"Image reference upload failed ({type(exc).__name__}: {str(exc)[:300]})") from exc
    finally:
        remove_storage_file(original)
        await file.close()


@router.delete("/{scene_id}/visual-references/{reference_id}")
def delete_visual_reference(scene_id: int, reference_id: int, db: Session = Depends(get_session)):
    from app.routers.scenes import _scene_with_urls

    try:
        db.rollback()
        db.execute(text("BEGIN IMMEDIATE"))
        scene = _editable_scene(scene_id, db)
        reference = db.get(SceneReference, reference_id)
        if not reference or reference.scene_id != scene.id:
            raise HTTPException(404, "Reference image not found in this scene.")
        db.delete(reference)
        db.flush()
        db.expire(scene, ["visual_references"])
        result = _scene_with_urls(scene, db)
        db.commit()
        # Keep immutable pixels for any saved request or generated variant.
        return result
    except HTTPException:
        db.rollback()
        raise
    except Exception as exc:
        db.rollback()
        traceback.print_exc()
        raise HTTPException(500, f"Removing visual reference failed ({type(exc).__name__}: {str(exc)[:300]})") from exc


@router.patch("/{scene_id}/visual-references/{reference_id}")
def update_visual_reference(scene_id: int, reference_id: int, data: VisualReferenceUpdate, db: Session = Depends(get_session)):
    from app.routers.scenes import _scene_with_urls

    try:
        db.rollback()
        db.execute(text("BEGIN IMMEDIATE"))
        scene = _editable_scene(scene_id, db)
        reference = db.get(SceneReference, reference_id)
        if not reference or reference.scene_id != scene.id:
            raise HTTPException(404, "Reference image not found in this scene.")
        updates = data.model_dump(exclude_unset=True)
        if any(value is None for value in updates.values()):
            raise HTTPException(422, "Reference settings cannot be empty.")
        values = {key: getattr(reference, key) for key in ("usage", "role", "label", "view")}
        values.update(updates)
        try:
            options = VisualInputOptions(**values)
        except ValidationError as exc:
            raise HTTPException(422, "; ".join(error["msg"] for error in exc.errors())) from exc
        if not options.label:
            raise HTTPException(422, "Give this reference a short name so the prompt can identify it.")
        for key in values:
            setattr(reference, key, getattr(options, key))
        db.add(reference)
        db.flush()
        db.expire(scene, ["visual_references"])
        result = _scene_with_urls(scene, db)
        db.commit()
        return result
    except HTTPException:
        db.rollback()
        raise
    except Exception as exc:
        db.rollback()
        traceback.print_exc()
        raise HTTPException(500, f"Updating visual reference failed ({type(exc).__name__}: {str(exc)[:300]})") from exc
