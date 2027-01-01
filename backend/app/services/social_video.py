"""Prepare and preview locally. A separate confirmed request submits the exact reviewed file."""
import hashlib
from fractions import Fraction
import os
from pathlib import Path
import re
import subprocess

from sqlmodel import Session, select

from app.models import GenerationJob, SocialPost, SocialVideo
from app.services import youtube_shorts, zernio
from app.services.media_files import remove_storage_file, storage_path_is_safe, validate_media
from app.services.urls import to_storage_url


def active(db: Session, project_id: int) -> bool:
    return db.exec(select(SocialVideo.id).join(GenerationJob).outerjoin(SocialPost).where(
        GenerationJob.project_id == project_id,
        (SocialVideo.status == "rendering") | (SocialPost.status.in_(["uploading", "submitting"])),
    )).first() is not None


def path_for(export: Path, identifier: str):
    directory = export.parent / "social"
    path = directory / f"{identifier}.mp4"
    if (not re.fullmatch(r"[a-f0-9]{32}", identifier) or directory.resolve() != directory
            or not storage_path_is_safe(str(path)) or path.is_symlink()):
        raise zernio.ZernioError("Invalid social video location.")
    return path


def checksum(path: Path):
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def full_video_options(source: Path, length: int, kbps: int):
    """Keep compatible streams intact and strip unrelated tracks and metadata."""
    streams = validate_media(str(source), "video")["streams"]
    video = next(s for s in streams if s["codec_type"] == "video")
    audio = next(s for s in streams if s["codec_type"] == "audio")
    w, h = video["width"], video["height"]
    if any(s.get("rotation") % 180 for s in video.get("side_data_list", []) if s.get("rotation")):
        w, h = h, w
    try:
        fps = Fraction(video.get("avg_frame_rate", "0"))
    except (ValueError, ZeroDivisionError):
        fps = 0
    if (video["codec_name"] == "h264" and video.get("pix_fmt") == "yuv420p"
            and video.get("sample_aspect_ratio", "1:1") == "1:1" and 23 <= fps <= 60
            and max(w, h) <= 1920 and min(w, h) <= 1080 and not (w % 2 or h % 2)
            and not any(s.get("rotation") for s in video.get("side_data_list", []))
            and source.stat().st_size * 8 <= kbps * length):
        options = ["-c:v", "copy"]
    else:
        # ffmpeg applies display rotation before the filter. Scale to fit,
        # retaining the display aspect ratio even for non-square pixels.
        bound_w, bound_h = (1920, 1080) if w >= h else (1080, 1920)
        scale = (f"scale=w='max(2,trunc(min({bound_w},min(ih,{bound_h})*dar)/2)*2)':"
                 f"h='max(2,trunc(ow/dar/2+0.5)*2)':flags=lanczos,setsar=1,fps=30,format=yuv420p")
        options = ["-vf", scale, *encode_options(kbps)]
    if (audio["codec_name"] == "aac" and audio.get("channels") in (1, 2)
            and audio.get("sample_rate") in ("44100", "48000") and int(audio.get("bit_rate", 0)) <= 192000):
        options += ["-c:a", "copy"]
    else:
        options += ["-c:a", "aac", "-ac", "2", "-ar", "48000", "-b:a", "192k"]
    return ["-map", "0:v:0", "-map", "0:a:0", *options]


def encode_options(kbps: int):
    return ["-c:v", "libx264", "-preset", "veryfast", "-crf", "18",
            "-maxrate", f"{kbps}k", "-bufsize", f"{kbps * 2}k"]


def short_options(w: int, h: int, kbps: int):
    # Keep the entire Short. Crop only the dimmed, blurred background.
    if w * 16 == h * 9:
        filters = "[0:v]scale=1080:1920:flags=lanczos,setsar=1,fps=30,format=yuv420p[out]"
    else:
        filters = "[0:v]fps=30," + youtube_shorts.fit_filter(1920) + "[out]"
    return ["-filter_complex", filters, "-map", "[out]", "-map", "0:a:0", *encode_options(kbps),
            "-c:a", "aac", "-b:a", "192k"]


def render(source: Path, target: Path, *, full: bool):
    length, w, h = youtube_shorts.source_info(source)
    if not 3000 <= length <= 900000:
        raise zernio.ZernioError("Choose a video from 3 seconds to 15 minutes. Longer videos need a shorter cut.")
    target.parent.mkdir(exist_ok=True)
    temp = target.with_suffix(".tmp.mp4")
    # A previous interrupted render may have left its incomplete file.
    remove_storage_file(str(temp))
    # Leave room for stereo audio, the container and encoder rate control.
    kbps = min(9000, int(280_000_000 * 8 / length) - 224)
    options = full_video_options(source, length, kbps) if full else short_options(w, h, kbps)
    try:
        subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-n", "-i", str(source),
                        *options, "-map_metadata", "-1", "-map_chapters", "-1",
                        "-movflags", "+faststart", str(temp)], check=True, capture_output=True, timeout=3600)
        duration, width, height = youtube_shorts.source_info(temp)
        if abs(length - duration) > 125 or (not full and (width, height) != (1080, 1920)):
            raise zernio.ZernioError("Timing or size changed during conversion. Prepare a new preview.")
        signature = checksum(temp)
        os.replace(temp, target)
        return duration, target.stat().st_size, signature, width, height
    finally:
        remove_storage_file(str(temp))


def prepare(engine, video_id: str, source: Path, target: Path, expected: str | None):
    with Session(engine) as db:
        row = db.get(SocialVideo, video_id)
        if not row or row.status != "rendering":
            return
        try:
            if expected and checksum(source) != expected:
                raise zernio.ZernioError("The Short changed. Prepare it again.")
            row.duration_ms, row.size, row.checksum, row.width, row.height = render(
                source, target, full=row.source == "full"
            )
            row.status = "ready"
        except Exception as exc:
            row.status = "failed"
            row.message = str(exc) if isinstance(exc, zernio.ZernioError) else "Could not prepare the video. Check the source and disk space."
        db.commit()


def intact(row: SocialVideo, path: Path) -> bool:
    if row.source == "full" and not (row.width and row.height):
        return False  # Old full previews are padded to portrait. Never send one as native.
    return bool(row.checksum and not path.is_symlink() and path.is_file() and path.stat().st_size == row.size)


def status(row: SocialVideo, export: Path):
    path = path_for(export, row.id)
    result = {**row.model_dump(exclude={"checksum"}), "url": None}
    if row.source != "full" and not row.width:
        result.update(width=1080, height=1920)
    if row.status == "ready":
        if intact(row, path):
            result["url"] = to_storage_url(str(path), cache_bust=True)
            result["version"] = row.checksum[:16]
        else:
            result["message"] = "Preview missing or changed. Prepare it again."
    return result


def send(engine, post_id: str, key: str, path: Path, destination: dict, cover: zernio.Cover | None = None):
    with Session(engine) as db:
        row = db.get(SocialPost, post_id)
        if not row or row.status != "uploading":
            return
        try:
            zernio.require_enabled(row.platform)
            video = db.get(SocialVideo, row.video_id)
            if not intact(video, path) or checksum(path) != video.checksum:
                video.status, video.message = "failed", "The preview changed. Prepare and review it again."
                raise zernio.ZernioError(video.message)
            if cover:
                cover.apply(key, destination, video.duration_ms)
            url = zernio.upload(key, path)
            zernio.require_enabled(row.platform)
            row.status = "submitting"
            db.commit()
            data = zernio.publish(key, row.id, row.caption, destination, url)
            if not re.fullmatch(zernio.IDENTIFIER, data.get("id") or ""):
                raise zernio.ZernioError(zernio.UNCERTAIN)
            row.remote_id = data["id"]
            row.status, row.url, row.message = zernio.outcome(data, row.platform, row.account_id)
        except Exception as exc:
            if row.status == "submitting" and not isinstance(exc, zernio.Rejected):
                row.status, row.message = "unknown", zernio.UNCERTAIN
            else:
                row.status = "failed"
                row.message = str(exc) if isinstance(exc, zernio.ZernioError) else "Could not transfer the reviewed video."
        db.commit()
