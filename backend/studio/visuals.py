"""Use the studio's own version and snapshot endpoints for visual inputs."""
import json
import math
from typing import Literal

from .core import Studio, StudioError, fields, pick, tool


def _frames(row):
    return pick(row, "order", "chain_from_prev", "reference_image_url", "target_end_frame_url",
                "video_url", "video_timing_stale")


def _references(row):
    return [fields(**pick(ref, "id", "label", "role", "view", "usage", "url", "source_kind",
                          "source_asset_id", "source_character_id", "source_portrait_asset_id",
                          "source_generation_job_id", "timestamp_seconds"))
            for ref in row["visual_references"]]


def _versions(items):
    return [pick(item, "id", "asset_type", "is_active", "model_used", "cost_usd", "created_at", "url")
            for item in items]


@tool(read_only=True)
def scene_assets(api: Studio, project: int, scene: int) -> dict:
    """List saved still/video IDs, active inputs, references and reusable AI image job IDs for a scene number."""
    row = api.scene(project, scene)
    images = api.get(f"scenes/{row['id']}/reference-images")
    return {**_frames(row), "assets": _versions(row["assets"]), "references": _references(row),
            "generated_images": [pick(job, "id", "label", "url") for job in images if job["status"] == "completed"]}


@tool
def select_asset(api: Studio, project: int, scene: int, asset: int) -> dict:
    """Activate a saved still or video by asset ID. Selecting a still leaves any previous-scene chain enabled."""
    row = api.scene(project, scene)
    result = api.post(f"scenes/{row['id']}/assets/{asset}/activate")
    return {**_frames(result), "selected_asset": asset}


def _attach(api, project, row, options, source_scene, timestamp, character, generated_job, file, asset):
    if sum(value is not None for value in (source_scene, character, generated_job, file)) != 1:
        raise StudioError("Choose exactly one source: source_scene, character, generated_job or file.")
    if timestamp is not None and (source_scene is None or not math.isfinite(timestamp) or timestamp < 0):
        raise StudioError("Use a nonnegative timestamp in seconds with a source scene.")
    if asset is not None and source_scene is None and character is None:
        raise StudioError("An asset ID requires a source scene or character.")

    route = f"scenes/{row['id']}/visual-inputs"
    if file is not None:
        return api.upload(f"{route}/upload", file, metadata=json.dumps(options))
    if character is not None:
        source = {"source_kind": "portrait", "source_character_id": character, "portrait_asset_id": asset}
    elif generated_job is not None:
        source = {"source_kind": "generated_image", "source_generation_job_id": generated_job}
    else:
        other = api.scene(project, source_scene)
        if timestamp is None and asset is None and other.get("chain_from_prev"):
            raise StudioError("The source scene is chained. Choose a saved still asset or a video timestamp.")
        source = {"source_kind": "video_frame" if timestamp is not None else "scene_image",
                  "source_scene_id": other["id"], "source_asset_id": asset, "timestamp_seconds": timestamp}
    return api.post(route, **options, **fields(**source))


@tool
def set_frame(
    api: Studio, project: int, scene: int, frame: Literal["first", "last", "clear_last"],
    source_scene: int | None = None, timestamp: float | None = None, character: int | None = None,
    generated_job: int | None = None, file: str | None = None, asset: int | None = None,
) -> dict:
    """Pin a first or last image from a scene number, portrait by character ID, AI job or local file. Use clear_last alone.

    For a shared join, set last from the next scene's still. A timestamp selects a video frame in
    seconds from that clip's start. An asset ID selects a particular saved version. First disables chaining.
    """
    row = api.scene(project, scene)
    if frame == "clear_last":
        if any(value is not None for value in (source_scene, timestamp, character, generated_job, file, asset)):
            raise StudioError("Clear the last frame without specifying a source.")
        return _frames(api.post(f"scenes/{row['id']}/end-frame", source_scene_id=None))
    return _frames(_attach(api, project, row, {"purpose": f"{frame}_frame"},
                           source_scene, timestamp, character, generated_job, file, asset))


@tool
def add_reference(
    api: Studio, project: int, scene: int, source_scene: int | None = None,
    timestamp: float | None = None, character: int | None = None, generated_job: int | None = None,
    file: str | None = None, asset: int | None = None, role: Literal["character", "location"] | None = None,
    usage: Literal["image", "video", "both"] = "image", label: str = "",
    view: Literal["front", "additional"] = "front",
) -> dict:
    """Attach a reference from a scene number, portrait by character ID, AI job or local file. Defaults to still generation.

    A timestamp selects a video frame in seconds from the source clip's start. An asset ID picks a
    particular version. Use the same character label for additional views. References are snapshots.
    """
    row = api.scene(project, scene)
    options = {"purpose": "reference", "role": role or ("character" if character is not None else "location"),
               "usage": usage, "view": view, "label": label}
    result = _attach(api, project, row, options, source_scene, timestamp, character, generated_job, file, asset)
    return {"scene": scene, "references": _references(result)}


@tool
def edit_reference(
    api: Studio, project: int, scene: int, reference: int, usage: Literal["image", "video", "both"] | None = None,
    role: Literal["character", "location"] | None = None, label: str | None = None,
    view: Literal["front", "additional"] | None = None,
) -> dict:
    """Update an attached reference by ID from scene_assets, keeping the pinned pixels."""
    changes = fields(usage=usage, role=role, label=label, view=view)
    if not changes:
        raise StudioError("Supply at least one of usage, role, label or view.")
    row = api.scene(project, scene)
    result = api.patch(f"scenes/{row['id']}/visual-references/{reference}", **changes)
    return {"scene": scene, "references": _references(result)}


@tool(read_only=True)
def portraits(api: Studio, project: int, character: int) -> dict:
    """List active and previous portraits for a character ID, including selectable portrait asset IDs."""
    return {"character": character, "portraits": _versions(api.get(f"projects/{project}/characters/{character}/portraits"))}


@tool
def select_portrait(api: Studio, project: int, character: int, asset: int) -> dict:
    """Restore a portrait asset and its saved character description. Existing pinned references stay unchanged."""
    result = api.post(f"projects/{project}/characters/{character}/portraits/{asset}/activate")
    return pick(result, "id", "name", "reference_image_url", "description")


@tool
def upload_portrait(api: Studio, project: int, character: int, file: str) -> dict:
    """Upload a local image as a new active portrait for a character ID, keeping earlier versions."""
    result = api.upload(f"projects/{project}/characters/{character}/image", file)
    active = next(item for item in result["portraits"] if item["is_active"])
    return {"character": character, "asset": active["id"], "url": active.get("url")}
