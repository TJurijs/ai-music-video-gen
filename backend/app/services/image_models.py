import os
from functools import lru_cache

from fastapi import HTTPException

from app.config import IMAGE_MODELS, settings
from app.services import chatgpt
from app.models import Project
from app.services.media_files import validate_media


def image_extension(data: bytes, default: str = "jpg") -> str:
    """Some generated PNGs were previously saved with a .jpg suffix."""
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if data.startswith(b"\xff\xd8\xff"):
        return "jpg"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    return default


def check_image_reference_count(model: dict, count: int) -> None:
    limit = model.get("max_reference_images", 0) if model.get("supports_reference_images") else 0
    if count > limit:
        raise ValueError(
            f"{model['name']} accepts up to {limit} reference images. "
            f"You have {count}, including any portraits. Remove images or choose another image model."
        )


@lru_cache(maxsize=256)
def _dimensions(path: str, mtime_ns: int, size: int) -> tuple[int, int]:
    # Avoid probing the same immutable snapshots again at submission time.
    streams = validate_media(path, "image")["streams"]
    stream = next(item for item in streams if item.get("codec_type") == "video")
    return stream["width"], stream["height"]


def check_image_references(model: dict, paths: list[str]) -> None:
    """Apply constraints to the ordered and deduplicated provider inputs."""
    check_image_reference_count(model, len(paths))
    for index, path in enumerate(paths, 1):
        if not path or not os.path.isfile(path):
            raise ValueError(f"Reference image {index} is missing. Attach the image again.")
        if not model.get("reference_min_edge") and not model.get("reference_max_pixels"):
            continue
        info = os.stat(path)
        width, height = _dimensions(path, info.st_mtime_ns, info.st_size)
        minimum = model.get("reference_min_edge")
        maximum = model.get("reference_max_pixels")
        if minimum and min(width, height) < minimum:
            raise ValueError(
                f"Reference image {index} is {width}×{height}. {model['name']} requires "
                f"at least {minimum} px per side. Use a larger crop or choose another image model."
            )
        if maximum and width * height > maximum:
            raise ValueError(
                f"Reference image {index} is {width}×{height}. {model['name']} accepts "
                f"up to {maximum:,} pixels per image. Use a smaller image."
            )


def image_connection_error(model: dict) -> str | None:
    if model["provider"] == "codex":
        if not chatgpt.saved().get("models"):
            return chatgpt.DISCONNECTED
    elif not settings.openrouter_api_key:
        return "OPENROUTER_API_KEY is missing. Image generation cannot be submitted."
    return None


def validate_image_model(key: str) -> None:
    model = IMAGE_MODELS.get(key)
    if not model or model.get("available") is False:
        raise HTTPException(400, (model or {}).get("unavailable_reason")
                            or f"Image model '{key}' is unavailable. Choose an available image model.")
    if model["provider"] == "codex" and (error := image_connection_error(model)):
        raise HTTPException(400, error)


def apply_image_settings(scene, payload: dict, db) -> None:
    if not {"image_model", "image_model_override"}.intersection(payload):
        return
    override = payload.get("image_model_override", "image_model" in payload)
    project = db.get(Project, scene.project_id)
    key = payload.get("image_model", scene.image_model) if override else project.default_image_model
    validate_image_model(key)
    payload.update(image_model=key, image_model_override=override)
