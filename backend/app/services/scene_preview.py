"""Preview single takes with their song or match joins for muted autoplay."""
import hashlib
import json
import logging
import math
import os
import subprocess
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from functools import lru_cache

from fastapi import HTTPException
from sqlmodel import Session, select

from app.config import settings
from app.models import Scene, SceneAsset, Song
from app.services import assembly
from app.services.scene_timing import (
    active_video_asset,
    cut_frame_count,
    video_timing_matches,
)

log = logging.getLogger(__name__)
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


def _signature(path: str) -> tuple[str, int, int]:
    stat = os.stat(path)
    return os.path.abspath(path), stat.st_size, stat.st_mtime_ns


def _encode_preview(scene: Scene, identity: list, args: list[str]) -> str:
    key = hashlib.sha256(json.dumps(identity).encode()).hexdigest()[:24]
    directory = os.path.join(settings.storage_dir, str(scene.project_id), "previews")
    os.makedirs(directory, exist_ok=True)
    destination = os.path.join(directory, f"scene_{scene.id}_{key}.mp4")
    with _preview_lock(destination):
        if os.path.isfile(destination) and os.path.getsize(destination):
            return destination
        temporary = os.path.join(directory, f".{uuid.uuid4().hex}.mp4")
        try:
            proc = subprocess.run([
                "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
                *args, "-movflags", "+faststart", temporary,
            ], capture_output=True, text=True, timeout=120, check=False)
            if proc.returncode:
                raise RuntimeError(f"ffmpeg preview failed: {proc.stderr[-1200:]}")
            os.replace(temporary, destination)
        finally:
            if os.path.exists(temporary):
                os.remove(temporary)
    return destination


def prepare_scene_preview(scene: Scene, db: Session) -> str:
    if not scene.video_path or not os.path.isfile(scene.video_path):
        raise HTTPException(404, "Scene video not found")
    song = db.exec(select(Song).where(Song.project_id == scene.project_id)).first()
    if not song or not song.file_path or not os.path.isfile(song.file_path):
        raise HTTPException(404, "Project song not found")
    start, end = preview_window(scene, active_video_asset(db, scene))
    sources = [_signature(scene.video_path), _signature(song.file_path)]
    # Keep single takes and downloads unchanged, replacing only provider audio.
    return _encode_preview(scene, ["preview-v1", sources, start, end], [
        "-i", scene.video_path, "-ss", str(start), "-i", song.file_path,
        "-map", "0:v:0", "-map", "1:a:0", "-c:v", "copy",
        "-af", f"atrim=duration={end - start},asetpts=PTS-STARTPTS,apad",
        "-c:a", "aac", "-b:a", "192k", "-shortest",
    ])


@lru_cache(maxsize=256)
def _dimensions(source):
    return assembly._probe_video_dims(source[0])


@lru_cache(maxsize=128)
def _join_corrections(left, right, counts, size, fps):
    # Both players need the same measurement. Cache by the two actual source
    # files and their export frame counts, never by scene number alone.
    from app.services.chain_matching import chain_filters
    return chain_filters([left[0], right[0]], counts, [1], size, fps)


def prepare_autoplay(scene: Scene, db: Session) -> str:
    """Render only the requested picture, using the same two joins as assembly."""
    if not scene.video_path or not os.path.isfile(scene.video_path):
        raise HTTPException(404, "Scene video not found")
    scenes = db.exec(select(Scene).where(
        Scene.project_id == scene.project_id,
    ).order_by(Scene.order)).all()
    index = next(i for i, item in enumerate(scenes) if item.id == scene.id)
    assets = {i: active_video_asset(db, scenes[i])
              for i in range(max(0, index - 1), min(len(scenes), index + 2))}

    def current(i: int) -> bool:
        item, asset = scenes[i], assets[i]
        return (video_timing_matches(item, asset)
                and (asset is None or asset.file_path == item.video_path))

    if not current(index):
        raise HTTPException(409, "Scene video changed. Reopen the preview.")
    links = [
        i for i in (index, index + 1)
        if 0 < i < len(scenes)
        and all(current(j) and scenes[j].status == "done" for j in (i - 1, i))
        and abs(scenes[i - 1].audio_end - scenes[i].audio_start) <= 0.001
        and assembly.linked_take(scenes[i - 1], scenes[i], assets[i])
    ]
    if not links:
        return scene.video_path

    try:
        # A third clip of another resolution can change assembly's target size.
        # Probe once per file version, even as the browser preloads both sides.
        sources = {i: _signature(item.video_path) for i, item in enumerate(scenes)
                   if item.status == "done" and item.video_path and os.path.isfile(item.video_path)}
        links = [i for i in links if i - 1 in sources and i in sources]
        if not links:
            return scene.video_path
        with ThreadPoolExecutor(max_workers=4) as probes:
            dims = [d for d in probes.map(_dimensions, sources.values()) if d]
        if not dims:
            return scene.video_path
        width, height, fps = assembly._pick_common_dims(dims)
        origin = scenes[0].audio_start

        def count(i: int) -> int:
            end = scenes[i + 1].audio_start if i + 1 in sources else scenes[i].audio_end
            return cut_frame_count(scenes[i].audio_start, end, origin, fps)

        corrections = []
        matched = []
        for i in links:
            pair = (sources[i - 1], sources[i], (count(i - 1), count(i)))
            side = 0 if i > index else 1
            filters = _join_corrections(*pair, (width, height), fps)
            if any(filters):
                # Normalize both sides of a corrected cut. Even a take with
                # unchanged exposure can include an extra frame at the join.
                matched.append((pair, side))
                corrections.extend(filters[side])
        if not matched:
            return scene.video_path
        filters = assembly.clip_filter(width, height, fps, count(index), corrections)
        # Autoplay already plays the original song on one continuous clock.
        return _encode_preview(scene, ["autoplay-v1", matched, filters], [
            "-i", scene.video_path, "-map", "0:v:0", "-an", "-vf", filters,
            "-c:v", "libx264", "-crf", "18", "-preset", "veryfast", "-pix_fmt", "yuv420p",
        ])
    except (OSError, RuntimeError, subprocess.SubprocessError, ValueError):
        log.warning("Could not match autoplay scene %s, using original", scene.id, exc_info=True)
        return scene.video_path
