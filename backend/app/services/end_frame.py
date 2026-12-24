"""Explicit closing-shot targets; ordinary scene chaining remains unchanged."""
import os
import subprocess

from app.config import video_uses_audio_input
from app.services.media_files import storage_path_is_safe, validate_media
from app.services.scene_timing import last_visible_frame_filter
from app.services.video_capabilities import supports_end_frame_target


def ensure_end_frame_supported(scene, config: dict) -> bool:
    audio = video_uses_audio_input(config, scene.audio_sync_enabled)
    if config.get("end_frame_max_seconds") and scene.audio_end - scene.audio_start > config["end_frame_max_seconds"] + 0.001:
        raise RuntimeError(f"{config['name']} accepts a last frame for up to {config['end_frame_max_seconds']} seconds. Shorten the scene or remove its last frame.")
    if scene.video_reference_mode != "frame":
        raise RuntimeError("End-frame targets require frame mode.")
    if audio and not supports_end_frame_target(config, audio=True):
        raise RuntimeError("This route requires Audio reference off for a last frame. Choose a model that supports a last frame with Song sync to use both.")
    if not supports_end_frame_target(config, audio=audio):
        raise RuntimeError("This mode does not support an end-frame target. Choose HappyWan in frame mode, or filter Models by Last frame.")
    return audio


def target_end_frame(scene, config: dict) -> str | None:
    path = scene.target_end_frame_path
    if not path:
        return None
    audio = ensure_end_frame_supported(scene, config)
    if not storage_path_is_safe(path) or not os.path.isfile(path):
        raise RuntimeError("The saved end-frame target is missing. Set the target again before generating.")
    if audio or config.get("fal_frame_mode"):
        limit_mb = config.get("frame_max_mb")
        if limit_mb and os.path.getsize(path) > limit_mb * 1024 * 1024:
            raise RuntimeError(f"{config['name']}'s last frame must be at most {limit_mb} MB. Use a smaller target image.")
    return path


def extract_anchor(video_path: str, destination: str, *, last: bool = False, frame_count: int | None = None) -> None:
    """Save decoded source pixels as PNG, avoiding the normal JPEG chain cache."""
    if not storage_path_is_safe(video_path) or not os.path.isfile(video_path):
        raise RuntimeError("The source video is missing or outside app storage.")
    command = ["ffmpeg", "-hide_banner", "-loglevel", "error"]
    if last and frame_count is None:
        command += ["-sseof", "-1"]
    command += ["-i", video_path, "-map", "0:v:0", "-an"]
    if last and frame_count is not None:
        command += ["-vf", last_visible_frame_filter(frame_count)]
    if not last or frame_count is not None:
        command += ["-frames:v", "1"]
    command += ["-fps_mode", "passthrough", "-update", "1", "-y", destination]
    result = subprocess.run(command, capture_output=True, timeout=60)
    if result.returncode:
        raise RuntimeError("Could not extract the source video's anchor frame.")
    validate_media(destination, "image")
