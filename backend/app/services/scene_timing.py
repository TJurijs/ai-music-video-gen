"""Keep generated versions tied to the song window they were made for."""
import json
from sqlalchemy.orm import object_session
from sqlmodel import select
from app.models import Scene, SceneAsset

EXPORT_FPS = 24


def cut_frame_count(start: float, end: float, origin: float, fps: int = EXPORT_FPS) -> int:
    """Round absolute song positions once, including for fractional scene lengths."""
    return round((end - origin) * fps) - round((start - origin) * fps)


def chain_frame_count(scene: Scene) -> int:
    """Follow the export clock when caching a take's last visible frame."""
    db = object_session(scene)
    origin, end = scene.audio_start, scene.audio_end
    if db is not None:
        starts = select(Scene.audio_start).where(Scene.project_id == scene.project_id).order_by(Scene.order)
        first = db.scalar(starts.limit(1))
        following = db.scalar(starts.where(Scene.order > scene.order).limit(1))
        if first is not None:
            origin = first
        if following is not None and following >= end - 0.001:
            end = following
    return max(1, cut_frame_count(scene.audio_start, end, origin))


def last_visible_frame_filter(count: int) -> str:
    """Trim extra provider frames or hold a short clip exactly as assembly does."""
    return (f"setpts=PTS-STARTPTS,fps={EXPORT_FPS},tpad=stop_mode=clone:stop={count},"
            f"trim=start_frame={count - 1}:end_frame={count},setpts=PTS-STARTPTS")


def video_timing_matches(scene, asset) -> bool:
    if asset is None:
        return True  # Legacy scenes may only have a file pointer.
    try:
        meta = json.loads(asset.metadata_json or "{}")
        if not isinstance(meta, dict):
            return False
        return all(key not in meta or abs(float(meta[key]) - getattr(scene, key)) < 0.001
                   for key in ("audio_start", "audio_end"))
    except (ValueError, TypeError):
        return False


def active_video_asset(db, scene) -> SceneAsset | None:
    return db.exec(select(SceneAsset).where(SceneAsset.scene_id == scene.id,
        SceneAsset.asset_type == "video", SceneAsset.is_active == True)).first()


def active_video_timing_matches(db, scene) -> bool:
    return video_timing_matches(scene, active_video_asset(db, scene))


def preserve_video_timing(db, scene):
    """Stamp legacy versions before moving a scene, without changing files."""
    assets = db.exec(select(SceneAsset).where(SceneAsset.scene_id == scene.id,
                                             SceneAsset.asset_type == "video")).all()
    if scene.video_path and not any(a.file_path == scene.video_path for a in assets):
        # Preserve pointer-only legacy media as a real version before moving it.
        from app.services.versioning import make_active
        asset = SceneAsset(scene_id=scene.id, asset_type="video", file_path=scene.video_path,
                           model_used=scene.video_model)
        make_active(db, target=asset, siblings_filter=[SceneAsset.scene_id == scene.id,
                                                     SceneAsset.asset_type == "video"])
        assets.append(asset)
    for asset in assets:
        try:
            meta = json.loads(asset.metadata_json or "{}")
        except (ValueError, TypeError):
            meta = {}
        if not isinstance(meta, dict):
            meta = {}
        meta.setdefault("audio_start", scene.audio_start)
        meta.setdefault("audio_end", scene.audio_end)
        asset.metadata_json = json.dumps(meta)
        db.add(asset)
