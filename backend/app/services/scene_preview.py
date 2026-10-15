"""Locally mux scene previews so the browser uses one audio/video clock."""
import hashlib
import json
import math
import os
import subprocess
import threading
import uuid
from contextlib import contextmanager

from fastapi import HTTPException
from sqlmodel import Session, select

from app.config import settings
from app.models import Scene, SceneAsset, Song
from app.services.scene_timing import video_timing_matches

_locks: dict[str, tuple[threading.Lock, int]] = {}
_locks_guard = threading.Lock()


@contextmanager
def _preview_lock(key: str):
    with _locks_guard:
        lock, users = _locks.get(key, (threading.Lock(), 0))
        _locks[key] = (lock, users + 1)
    try:
        with lock:
            yield
    finally:
        with _locks_guard:
            _, users = _locks[key]
            if users == 1:
                del _locks[key]
            else:
                _locks[key] = (lock, users - 1)


def preview_window(scene: Scene, asset: SceneAsset | None) -> tuple[float, float]:
    try:
        meta = json.loads(asset.metadata_json or "{}") if asset else {}
        start, end = meta.get("audio_start"), meta.get("audio_end")
        if (isinstance(start, (int, float)) and isinstance(end, (int, float))
                and math.isfinite(start) and math.isfinite(end) and 0 <= start < end):
            return float(start), float(end)
    except (ValueError, TypeError, AttributeError):
        pass
    if not video_timing_matches(scene, asset):
        raise HTTPException(409, "This video's original song timing is unknown. Regenerate it to preview with the song.")
    return scene.audio_start, scene.audio_end


def prepare_scene_preview(scene: Scene, db: Session) -> str:
    if not scene.video_path or not os.path.isfile(scene.video_path):
        raise HTTPException(404, "Scene video not found")
    song = db.exec(select(Song).where(Song.project_id == scene.project_id)).first()
    if not song or not song.file_path or not os.path.isfile(song.file_path):
        raise HTTPException(404, "Project song not found")
    asset = db.exec(select(SceneAsset).where(
        SceneAsset.scene_id == scene.id, SceneAsset.asset_type == "video",
        SceneAsset.is_active == True,  # noqa: E712
    )).first()
    start, end = preview_window(scene, asset)
    # Immutable cache names invalidate on either source changing in place,
    # changing variants or moving the song window. Never modify original media.
    sources = []
    for path in (scene.video_path, song.file_path):
        stat = os.stat(path)
        sources.append((os.path.abspath(path), stat.st_size, stat.st_mtime_ns))
    key = hashlib.sha256(json.dumps(["preview-v1", sources, start, end]).encode()).hexdigest()[:24]
    directory = os.path.join(settings.storage_dir, str(scene.project_id), "previews")
    os.makedirs(directory, exist_ok=True)
    destination = os.path.join(directory, f"scene_{scene.id}_{key}.mp4")
    with _preview_lock(destination):
        if os.path.isfile(destination) and os.path.getsize(destination):
            return destination
        temporary = os.path.join(directory, f".{uuid.uuid4().hex}.mp4")
        try:
            # Copy picture packets unchanged. Decode the song once, trim to the
            # saved excerpt, reset its clock and pad silence for a longer tail.
            # Explicit mapping discards the model's generated audio entirely.
            proc = subprocess.run([
                "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
                "-i", scene.video_path, "-ss", str(start), "-i", song.file_path,
                "-map", "0:v:0", "-map", "1:a:0", "-c:v", "copy",
                "-af", f"atrim=duration={end - start},asetpts=PTS-STARTPTS,apad",
                "-c:a", "aac", "-b:a", "192k", "-shortest",
                "-movflags", "+faststart", temporary,
            ], capture_output=True, text=True, timeout=120)
            if proc.returncode:
                raise RuntimeError(f"ffmpeg preview failed: {proc.stderr[-1200:]}")
            os.replace(temporary, destination)
        finally:
            if os.path.exists(temporary):
                os.remove(temporary)
    return destination
