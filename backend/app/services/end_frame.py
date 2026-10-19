"""Explicit closing-shot targets; ordinary scene chaining remains unchanged."""
import os
import subprocess

from app.config import video_uses_audio_input
from app.services.media_files import storage_path_is_safe, validate_media
from app.services.video_capabilities import supports_end_frame_target


def target_end_frame(scene, config: dict) -> str | None:
    path = scene.target_end_frame_path
    if not path:
        return None
    if not supports_end_frame_target(config):
        raise RuntimeError("This model route does not support an end-frame target. Choose Wan 3.0 on OpenRouter or Kling 3.0 / O3 on fal, or remove the target.")
    if video_uses_audio_input(config, scene.audio_sync_enabled) or scene.video_reference_mode != "frame":
        raise RuntimeError("End-frame targets require frame mode with Audio reference off.")
    if not storage_path_is_safe(path) or not os.path.isfile(path):
        raise RuntimeError("The saved end-frame target is missing. Set the target again before generating.")
    return path


def extract_anchor(video_path: str, destination: str, *, last: bool = False) -> None:
    """Save decoded source pixels as PNG, avoiding the normal JPEG chain cache."""
    if not storage_path_is_safe(video_path) or not os.path.isfile(video_path):
        raise RuntimeError("The source video is missing or outside app storage.")
    command = ["ffmpeg", "-hide_banner", "-loglevel", "error"]
    if last:
        command += ["-sseof", "-1"]
    command += ["-i", video_path, "-an"]
    if not last:
        command += ["-frames:v", "1"]
    command += ["-fps_mode", "passthrough", "-update", "1", "-y", destination]
    result = subprocess.run(command, capture_output=True, timeout=60)
    if result.returncode:
        raise RuntimeError("Could not extract the source video's anchor frame.")
    validate_media(destination, "image")
