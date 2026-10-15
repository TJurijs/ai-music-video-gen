from fastapi import HTTPException

from app.config import IMAGE_MODELS
from app.models import Project


def validate_image_model(key: str) -> None:
    model = IMAGE_MODELS.get(key)
    if not model or model.get("available") is False:
        raise HTTPException(400, f"Image model '{key}' is unavailable. Choose an available image model.")


def apply_image_settings(scene, payload: dict, db) -> None:
    if not {"image_model", "image_model_override"}.intersection(payload):
        return
    override = payload.get("image_model_override", "image_model" in payload)
    project = db.get(Project, scene.project_id)
    key = payload.get("image_model", scene.image_model) if override else project.default_image_model
    validate_image_model(key)
    payload.update(image_model=key, image_model_override=override)
