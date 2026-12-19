"""Resolve project defaults without silently changing a scene's timing or inputs."""
from fastapi import HTTPException

from app.config import VIDEO_MODELS, video_uses_audio_input
from app.models import Project


def validate_video_defaults(model_key: str, resolution: str, aspect: str) -> dict:
    model = VIDEO_MODELS.get(model_key)
    if not model or model.get("available") is False or model.get("standard_unavailable_reason"):
        raise HTTPException(400, "Choose an available default video model.")
    audio = video_uses_audio_input(model)
    resolutions = (model.get("audio_resolutions") if audio else None) or model.get("resolutions", [])
    aspects = (model.get("audio_aspects") if audio else None) or model.get("aspects", [])
    if resolution not in resolutions:
        raise HTTPException(400, f"{model['name']} supports {', '.join(resolutions)}. Choose a supported default quality.")
    if aspect not in aspects:
        raise HTTPException(400, f"{model['name']} does not support the project's {aspect} format.")
    return model


def apply_video_settings(scene, payload: dict, db, *, project_override=None) -> None:
    """An explicit model/quality/input-mode choice detaches from defaults.

    Resetting to defaults is a deliberate action; callers still validate the
    resulting scene against timing, end targets, and the active route.
    """
    keys = {"video_model", "resolution", "audio_sync_enabled", "video_reference_mode"}
    if not (keys | {"video_model_override"}).intersection(payload):
        return
    override = payload.get("video_model_override", bool(keys.intersection(payload)))
    if not override:
        project = project_override or db.get(Project, scene.project_id)
        if not project:
            raise HTTPException(404, "Project not found")
        config = validate_video_defaults(project.default_video_model, project.default_video_resolution, project.aspect_ratio)
        payload.update(video_model=project.default_video_model,
                       resolution=project.default_video_resolution,
                       audio_sync_enabled=bool(config.get("requires_audio_input")))
        # Kling accepts portraits together with a frame, never by themselves.
        if not config.get("supports_reference_images") or config.get("fal_kling_mode"):
            payload["video_reference_mode"] = "frame"
    payload["video_model_override"] = override
