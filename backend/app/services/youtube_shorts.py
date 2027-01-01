"""Render a square or portrait excerpt for local review or social publishing."""

import hashlib
import logging
import os
from pathlib import Path
import re
import subprocess
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlmodel import Session, select

from app.models import GenerationJob, SocialVideo, YouTubeShort, YouTubeUpload
from app.services.media_files import (
    remove_storage_file,
    storage_path_is_safe,
    validate_media,
)
from app.services.urls import to_storage_url
from app.services.youtube_auth import YouTubeError
from app.services.youtube_upload import Publish, upload


HEIGHTS = {"9:16": 1920, "3:4": 1440, "4:5": 1350, "1:1": 1080}


WATCH_URL = "https://www.youtube.com/watch?v="


class Cut(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    start_ms: int = Field(ge=0)
    end_ms: int = Field(gt=0)
    focus: int = Field(ge=0, le=100, default=50)
    fit: bool = False
    aspect_ratio: Literal["9:16", "3:4", "4:5", "1:1"] = "9:16"

    @model_validator(mode="after")
    def check_range(self):
        if not 1000 <= self.end_ms - self.start_ms <= 180000:
            raise ValueError("Choose a clip between 1 second and 3 minutes.")
        return self


class PublishShort(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, strict=True)
    channel_id: str = Field(min_length=1, max_length=128)
    title: str = Field(min_length=1, max_length=100, pattern=r"^[^<>\r\n]+$")
    tags: list[str] = Field(default_factory=list)
    hashtags: str = Field(default="", max_length=510, pattern=r"^(?:#[\p{L}\p{N}_][\p{L}\p{M}\p{N}_]*(?: #[\p{L}\p{N}_][\p{L}\p{M}\p{N}_]*){0,4})?$")
    playlist_id: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,128}$")
    confirmed: Literal[True]

    def metadata(self, *, public_video_id: str | None) -> Publish:
        link = f"Full video on my channel\n{WATCH_URL}{public_video_id}" if public_video_id else ""
        return Publish(
            channel_id=self.channel_id,
            title=self.title,
            tags=self.tags,
            description="\n\n".join(part for part in (link, self.hashtags) if part),
            playlist_id=self.playlist_id,
            privacy="public",
            made_for_kids=False,
            synthetic=True,
            confirmed=self.confirmed,
        )


def active_short(db: Session, project_id: int) -> bool:
    return (
        db.exec(
            select(YouTubeShort.id)
            .join(GenerationJob)
            .where(
                GenerationJob.project_id == project_id,
                YouTubeShort.status.in_(["rendering", "running"]),
            )
        ).first()
        is not None
    )


def preview_path(source: Path, short_id: str) -> Path:
    directory = source.parent / "shorts"
    target = directory / f"{short_id}.mp4"
    if (
        not re.fullmatch(r"[a-f0-9]{32}", short_id)
        or not storage_path_is_safe(str(target))
        or directory.resolve() != directory
        or target.is_symlink()
    ):
        raise YouTubeError("Invalid Short preview location.")
    return target


def source_info(source: Path):
    try:
        info = validate_media(str(source), "video")
        video = next(
            stream for stream in info["streams"] if stream["codec_type"] == "video"
        )
        width, height = video["width"], video["height"]
        if (
            not width
            or not height
            or not any(s["codec_type"] == "audio" for s in info["streams"])
        ):
            raise YouTubeError("A Short needs an export with both picture and sound.")
        return round(float(info["format"]["duration"]) * 1000), width, height
    except (ValueError, KeyError, TypeError, OSError, StopIteration, OverflowError):
        raise YouTubeError(
            "Could not read the exported video. Check the original file."
        ) from None


def fit_filter(height: int) -> str:
    """Keep the original image, cropping only a dim, blurred background."""
    small = height // 8 * 2
    return (
        "split=2[a][b];"
        f"[a]scale=270:{small}:force_original_aspect_ratio=increase,crop=270:{small},"
        f"gblur=sigma=12,eq=brightness=-0.16,scale=1080:{height},setsar=1[bg];"
        f"[b]scale=1080:{height}:force_original_aspect_ratio=decrease:force_divisible_by=2:flags=lanczos,setsar=1[fg];"
        "[bg][fg]overlay=(W-w)/2:(H-h)/2:shortest=1,format=yuv420p"
    )


def render(source: Path, target: Path, cut: Cut) -> str:
    """Encode the selected interval once. Both preview and transfer use this file."""
    total_ms, _, _ = source_info(source)
    if cut.end_ms > total_ms:
        raise YouTubeError(
            "The selection extends beyond the export. Choose a new end time."
        )
    target.parent.mkdir(exist_ok=True)
    temporary = target.with_suffix(".tmp.mp4")
    duration = (cut.end_ms - cut.start_ms) / 1000
    # Match object-fit: cover and object-position in the editor. Crop before
    # scaling to avoid allocating a very wide intermediate image.
    height = HEIGHTS[cut.aspect_ratio]
    crop = (
        f"crop=w='min(iw,ih*1080/{height})':h='min(ih,iw*{height}/1080)':"
        f"x='(iw-ow)*{cut.focus}/100':y='(ih-oh)*{cut.focus}/100':exact=1"
    )
    try:
        subprocess.run(
            [
                "ffmpeg",
                "-nostdin",
                "-v",
                "error",
                "-n",
                "-ss",
                f"{cut.start_ms / 1000:.3f}",
                "-i",
                str(source),
                "-t",
                f"{duration:.3f}",
                "-map",
                "0:v:0",
                "-map",
                "0:a:0",
                "-map_metadata",
                "-1",
                "-map_chapters",
                "-1",
                "-vf",
                fit_filter(height) if cut.fit else f"{crop},scale=1080:{height}:flags=lanczos,setsar=1,format=yuv420p",
                "-c:v",
                "libx264",
                "-crf",
                "18",
                "-preset",
                "veryfast",
                "-c:a",
                "aac",
                "-b:a",
                "256k",
                "-movflags",
                "+faststart",
                str(temporary),
            ],
            check=True,
            capture_output=True,
            timeout=300,
        )
        length, w, h = source_info(temporary)
        if (
            (w, h) != (1080, height)
            or abs(length - duration * 1000) > 85
            or length > 180000
        ):
            raise YouTubeError(
                "The Short did not match the selection. Please adjust the trim and retry."
            )
        with temporary.open("rb") as file:
            checksum = hashlib.file_digest(file, "sha256").hexdigest()
        os.replace(temporary, target)
        return checksum
    finally:
        remove_storage_file(str(temporary))


def prepare(engine, short_id: str, source: Path, cut: Cut, publish: Publish | None = None):
    try:
        target = preview_path(source, short_id)
        checksum = render(source, target, cut)
        with Session(engine) as db:
            row = db.get(YouTubeShort, short_id)
            if not row or row.status != "rendering":
                remove_storage_file(str(target))
                return
            # Keep one local draft per export. Never remove upload receipts.
            old = db.exec(
                select(YouTubeShort).where(
                    YouTubeShort.assembly_id == row.assembly_id,
                    YouTubeShort.id != row.id,
                    YouTubeShort.status.in_(["ready", "failed"]),
                    YouTubeShort.video_id.is_(None),
                    YouTubeShort.title == "",
                    YouTubeShort.id.not_in(select(SocialVideo.source).where(SocialVideo.assembly_id == row.assembly_id)),
                )
            ).all()
            stale = [preview_path(source, item.id) for item in old]
            for item in old:
                db.delete(item)
            # Keep the export locked between a confirmed direct render and upload.
            row.status, row.checksum = ("running" if publish else "ready"), checksum
            assembly_id = row.assembly_id
            db.commit()
    except Exception as exc:
        logging.getLogger(__name__).exception("Short preview failed")
        with Session(engine) as db:
            row = db.get(YouTubeShort, short_id)
            if row and row.status == "rendering":
                row.status = "failed"
                row.message = (
                    str(exc)
                    if isinstance(exc, YouTubeError)
                    else "Could not render the Short. Check available disk space and try again."
                )
                db.commit()
        return
    for path in stale:
        remove_storage_file(str(path))
    if publish:
        upload(engine, assembly_id, target, publish, None, short_id=short_id)


def status(row: YouTubeShort, source: Path) -> dict:
    file = preview_path(source, row.id)
    return {
        **row.model_dump(exclude={"checksum", "created_at"}),
        "message": row.message or row.thumbnail_error,
        "aspect_ratio": row.aspect_ratio or "9:16",
        "url": to_storage_url(str(file)) if row.checksum and file.is_file() else None,
    }


def uploaded_source(db: Session, assembly_id: int) -> YouTubeUpload:
    upload = db.get(YouTubeUpload, assembly_id)
    if not upload or upload.status != "completed" or not upload.video_id:
        raise YouTubeError("Upload the full video before creating a Short.")
    return upload
