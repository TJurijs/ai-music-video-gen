"""Generate reusable images without replacing a scene still or cast portrait."""
import asyncio
import hashlib
import json
import os
import traceback
from datetime import datetime
from pathlib import Path
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text, update
from sqlmodel import Session, select

from app.config import IMAGE_MODELS
from app.database import engine, get_session
from app.models import Character, CharacterAsset, GenerationJob, Scene, SceneAsset, SceneReference
from app.services import openrouter
from app.services.image_models import check_image_reference_count, check_image_references, image_connection_error, image_extension
from app.services.media_files import remove_storage_file, storage_path_is_safe, upload_destination
from app.services.pricing import image_cost
from app.services.urls import to_storage_url
from app.services.visual_references import VisualInputRequest, VisualSource, create_visual_snapshot, resolve_visual_source

router = APIRouter()


class ReferenceGuide(BaseModel):
    model_config = ConfigDict(extra="forbid")
    # A saved attachment can itself be the guide, including an uploaded or cropped image.
    reference_id: int | None = Field(default=None, gt=0)
    source: VisualInputRequest | None = None


class ReferenceGenerationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    request_id: UUID
    prompt: str = Field(min_length=3, max_length=12000)
    label: str = Field(default="AI image", min_length=1, max_length=100)
    image_model: str
    aspect_ratio: str = "1:1"
    guides: list[ReferenceGuide] = Field(default_factory=list, max_length=16)


def _snapshot(job):
    try:
        value = json.loads(job.request_json or "{}")
        return value if isinstance(value, dict) else {}
    except (ValueError, TypeError):
        return {}


def _public(job):
    snapshot = _snapshot(job)
    return {
        "id": job.id, "status": job.status, "error": job.error,
        "url": to_storage_url(job.result_path) if job.status == "completed" and storage_path_is_safe(job.result_path or "") else None,
        "prompt": snapshot.get("prompt", ""), "label": snapshot.get("label", "AI image"),
        "image_model": snapshot.get("image_model", ""), "provider": job.provider,
        "aspect_ratio": snapshot.get("aspect_ratio", "1:1"), "guide_count": len(snapshot.get("guides", [])),
        "cost_usd": job.cost_usd, "cost_detail": job.cost_detail, "created_at": job.created_at,
    }


def _jobs(db, project_id):
    return [job for job in db.exec(select(GenerationJob).where(
        GenerationJob.project_id == project_id, GenerationJob.job_type == "image",
    ).order_by(GenerationJob.id.desc())).all() if _snapshot(job).get("route") == "reference-image"]


@router.get("/{scene_id}/reference-images")
def list_reference_images(scene_id: int, db: Session = Depends(get_session)):
    scene = db.get(Scene, scene_id)
    if not scene:
        raise HTTPException(404, "Scene not found.")
    return [_public(job) for job in _jobs(db, scene.project_id)]


@router.get("/{scene_id}/reference-images/guides")
def list_reference_guides(scene_id: int, db: Session = Depends(get_session)):
    scene = db.get(Scene, scene_id)
    if not scene:
        raise HTTPException(404, "Scene not found.")
    guides = []
    by_source = {}
    def add(key, label, kind, path, guide, *, source_key=None):
        if path and storage_path_is_safe(path) and os.path.isfile(path):
            identity = source_key or key
            if identity in by_source:
                by_source[identity]["aliases"].append(key)
                return
            item = {"key": key, "aliases": [], "label": label, "kind": kind, "url": to_storage_url(path), "guide": guide}
            guides.append(item)
            by_source[identity] = item
    for portrait, character in db.exec(select(CharacterAsset, Character).join(Character, Character.id == CharacterAsset.character_id).where(
        Character.project_id == scene.project_id, CharacterAsset.is_active == True,
    )).all():
        add(f"portrait-{portrait.id}", character.name, "Portrait", portrait.file_path,
            {"source": {"source_kind": "portrait", "portrait_asset_id": portrait.id}})
    for asset, owner in db.exec(select(SceneAsset, Scene).join(Scene, Scene.id == SceneAsset.scene_id).where(
        Scene.project_id == scene.project_id, SceneAsset.asset_type == "image", SceneAsset.is_active == True,
    )).all():
        add(f"still-{asset.id}", f"Scene {owner.order} still", "Scene image", asset.file_path,
            {"source": {"source_kind": "scene_image", "source_asset_id": asset.id}})
    for job in _jobs(db, scene.project_id):
        if job.status == "completed":
            add(f"generated-{job.id}", _snapshot(job).get("label", "AI image"), "AI image", job.result_path,
                {"source": {"source_kind": "generated_image", "source_generation_job_id": job.id}})
    for reference, owner in db.exec(select(SceneReference, Scene).join(Scene, Scene.id == SceneReference.scene_id).where(
        Scene.project_id == scene.project_id,
    )).all():
        source_key = None
        # An uncropped attachment is a pinned copy, not another camera view.
        # Keep crops, video captures and distinct portrait versions separate.
        if not reference.crop_json:
            if reference.source_kind == "portrait" and reference.source_portrait_asset_id:
                source_key = f"portrait-{reference.source_portrait_asset_id}"
            elif reference.source_kind == "scene_image" and reference.source_asset_id:
                source_key = f"still-{reference.source_asset_id}"
            elif reference.source_kind == "generated_image" and reference.source_generation_job_id:
                source_key = f"generated-{reference.source_generation_job_id}"
        add(f"reference-{reference.id}", reference.label, f"Scene {owner.order} reference", reference.file_path,
            {"reference_id": reference.id}, source_key=source_key)
    return guides


def _existing(db, project_id, request_id, fingerprint):
    for job in _jobs(db, project_id):
        saved = _snapshot(job)
        if saved.get("request_id") == str(request_id):
            if saved.get("fingerprint") != fingerprint:
                raise HTTPException(409, "This generation request was already used with different settings. Start a new variation.")
            return job
    return None


@router.post("/{scene_id}/reference-images/generate", status_code=202)
async def generate_reference_image(scene_id: int, data: ReferenceGenerationRequest, background: BackgroundTasks, db: Session = Depends(get_session)):
    pinned = []
    admitted = False
    try:
        scene = db.get(Scene, scene_id)
        if not scene:
            raise HTTPException(404, "Scene not found.")
        project_id = scene.project_id
        fingerprint = hashlib.sha256(data.model_dump_json(exclude={"request_id"}).encode()).hexdigest()
        existing = _existing(db, project_id, data.request_id, fingerprint)
        if existing:
            return _public(existing)
        config = IMAGE_MODELS.get(data.image_model)
        if not config or config.get("available") is False:
            raise HTTPException(400, "Choose an available image model.")
        if not data.prompt.strip() or not data.label.strip():
            raise HTTPException(400, "Enter a prompt and a short image label.")
        if data.aspect_ratio not in ("1:1", "3:4", "4:3", "9:16", "16:9"):
            raise HTTPException(400, "Choose a supported image shape.")
        try:
            check_image_reference_count(config, len(data.guides))
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        if error := image_connection_error(config):
            raise HTTPException(400, error)
        guides = []
        for guide in data.guides:
            if bool(guide.reference_id) == bool(guide.source):
                raise HTTPException(422, "Each guide must select exactly one saved image.")
            if guide.reference_id:
                reference = db.get(SceneReference, guide.reference_id)
                owner = db.get(Scene, reference.scene_id) if reference else None
                if not reference or not owner or owner.project_id != project_id:
                    raise HTTPException(404, "Guide images must belong to this project.")
                source = VisualSource(reference.file_path, "upload", reference.label)
            else:
                source = resolve_visual_source(db, scene, guide.source)
            destination = upload_destination(project_id, "references", "ai_guide", "png")
            pinned.append(destination)
            await asyncio.to_thread(create_visual_snapshot, source, destination, guide.source.crop if guide.source else None)
            guides.append({"file_path": destination, "label": source.label, "source": guide.model_dump(mode="json")})
        try:
            await asyncio.to_thread(check_image_references, config, pinned)
        except (ValueError, OSError) as exc:
            raise HTTPException(400, str(exc)) from exc
        db.rollback()
        db.execute(text("BEGIN IMMEDIATE"))
        if not db.get(Scene, scene_id):
            raise HTTPException(404, "The scene was removed while preparing these images.")
        existing = _existing(db, project_id, data.request_id, fingerprint)
        if existing:
            return _public(existing)
        if any(job.status in ("pending", "running") for job in _jobs(db, project_id)):
            raise HTTPException(409, "A reference image is already generating in this project. Wait for it to finish.")
        price, detail = image_cost(data.image_model, len(guides))
        snapshot = {**data.model_dump(mode="json"), "route": "reference-image", "origin_scene_id": scene_id,
                    "fingerprint": fingerprint, "guides": guides}
        job = GenerationJob(project_id=project_id, scene_id=None, job_type="image", provider=config["provider"],
                            cost_usd=price, cost_detail=detail, request_json=json.dumps(snapshot, ensure_ascii=False))
        db.add(job); db.flush()
        result = _public(job)
        db.commit()
        admitted = True
        background.add_task(run_reference_image, job.id)
        return result
    except HTTPException:
        db.rollback()
        raise
    except Exception as exc:
        db.rollback(); traceback.print_exc()
        raise HTTPException(500, f"Could not prepare reference generation ({type(exc).__name__}: {str(exc)[:200]}).") from exc
    finally:
        if not admitted:
            for path in pinned:
                remove_storage_file(path)


async def run_reference_image(job_id: int):
    """Claim once. Never automatically repeat a potentially billed request."""
    submitted = False
    try:
        with Session(engine) as db:
            claim = db.execute(update(GenerationJob).where(GenerationJob.id == job_id, GenerationJob.status == "pending").values(status="running"))
            db.commit()
            if claim.rowcount != 1:
                return
            job = db.get(GenerationJob, job_id)
            snapshot = _snapshot(job)
            paths = [guide["file_path"] for guide in snapshot["guides"]]
            if any(not storage_path_is_safe(path) or not os.path.isfile(path) for path in paths):
                raise ValueError("A saved guide image is missing. No provider call was made.")
            prompt = snapshot["prompt"].strip() + "\n\nCreate one image, not a collage, contact sheet or multi-panel layout."
            if paths:
                prompt += "\nAttached guide images, in order:\n" + "\n".join(f"Image {i}: {guide['label']}" for i, guide in enumerate(snapshot["guides"], 1))
            submitted = True
            result = await openrouter.generate_image(prompt, model=snapshot["image_model"],
                reference_image_paths=paths, aspect_ratio=snapshot["aspect_ratio"])
            # Persist billing and original bytes before decoding; a bad response must not erase a charge.
            job.external_id = result.generation_id
            if result.cost_usd is not None:
                job.cost_usd = result.cost_usd
                job.cost_detail = f"AI reference · {snapshot['image_model']} · actual OpenRouter usage"
            snapshot["usage"] = result.usage
            job.request_json = json.dumps(snapshot, ensure_ascii=False)
            db.add(job); db.commit()
            original = upload_destination(job.project_id, "references", "ai_original", image_extension(result.data))
            Path(original).write_bytes(result.data)
            job.result_path = original
            db.add(job); db.commit()
            destination = upload_destination(job.project_id, "references", "ai_image", "png")
            await asyncio.to_thread(create_visual_snapshot, VisualSource(original, "generated_image", snapshot["label"]), destination)
            job.result_path = destination
            job.status = "completed"
            job.completed_at = datetime.utcnow()
            db.add(job); db.commit()
    except Exception as exc:
        traceback.print_exc()
        with Session(engine) as db:
            job = db.get(GenerationJob, job_id)
            if not job:
                return
            if isinstance(exc, openrouter.ImageGenerationError):
                job.external_id = exc.generation_id
                if exc.cost_usd is not None:
                    job.cost_usd = exc.cost_usd
                    job.cost_detail = "AI reference · actual OpenRouter usage (failed output)"
                snapshot = _snapshot(job); snapshot["usage"] = exc.usage
                job.request_json = json.dumps(snapshot, ensure_ascii=False)
            job.status = "failed"
            detail = "A provider charge may have occurred; check history before generating a new variation." if submitted else "No provider request was made."
            if submitted and job.provider == "codex":
                detail = "The request may count toward your ChatGPT usage."
            job.error = f"{str(exc)[:600]} No automatic retry was made. {detail}"
            job.completed_at = datetime.utcnow()
            db.add(job); db.commit()
