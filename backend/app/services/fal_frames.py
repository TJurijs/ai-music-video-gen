"""Schema-specific single-shot fal adapters. No implicit Elements or song inputs."""

import os

from app.services.media_files import validate_media


def validate_frame(path: str, config: dict) -> None:
    data = validate_media(path, "image")
    limit = config.get("frame_max_mb")
    if limit and os.path.getsize(path) > limit * 1024 * 1024:
        raise RuntimeError(f"{config['name']} accepts frame images up to {limit} MB.")
    stream = next((s for s in data.get("streams", []) if s.get("codec_type") == "video"), {})
    if config.get("frame_min_edge"):
        w, h = int(stream.get("width") or 0), int(stream.get("height") or 0)
        if min(w, h) < config["frame_min_edge"] or not 0.4 <= w / max(h, 1) <= 2.5:
            raise RuntimeError(f"{config['name']} needs at least 300 px on each side and a 0.4–2.5 aspect ratio.")
    if config["fal_frame_mode"] == "flux31" and stream.get("codec_name") not in {"mjpeg", "png", "webp"}:
        raise RuntimeError("FLUX 3.1 requires a JPEG, PNG or WebP opening frame.")


def frame_payload(config, prompt, duration, resolution, aspect, first, end=None):
    mode = config["fal_frame_mode"]
    if not first or duration not in config["durations"] or resolution not in config["resolutions"] or aspect not in config["aspects"]:
        raise RuntimeError(f"Check the opening frame, length, resolution and aspect for {config['name']}.")
    if end and (not config["supports_last_frame"] or duration > config.get("end_frame_max_seconds", duration)):
        raise RuntimeError(f"{config['name']} does not accept a last frame at this length.")
    payload = {"prompt": prompt, "duration": duration, "resolution": resolution.lower()}
    if mode in ("kling4", "kling4_flash"):
        payload["start_image_url"] = first
    elif mode in ("omni", "ltx_pro", "flux31"):
        payload.update(image_url=first, aspect_ratio=aspect)
        if mode == "ltx_pro":
            if len(prompt) > 5000:
                raise RuntimeError("LTX 2.5 Pro accepts up to 5,000 characters including the visual style.")
            payload.update(generate_audio=False, fps=24)
        if mode == "flux31" and resolution == "4K":
            payload["resolution"] = "2160p"
    else:
        raise RuntimeError("Unknown fal frame adapter.")
    if end:
        payload["end_image_url"] = end
    return payload
