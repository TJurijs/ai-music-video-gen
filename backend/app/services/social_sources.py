"""Finished local videos for the same publishing workflow as project exports."""
from datetime import datetime
from pathlib import Path
import re
import uuid

from fastapi import HTTPException, UploadFile
from sqlalchemy import update
from sqlmodel import Session, select
from starlette.concurrency import run_in_threadpool

from app.config import settings
from app.models import GenerationJob, Project, YouTubeUpload
from app.services import media_files, social_video, youtube_shorts
from app.services.urls import to_storage_url

SOURCE = "social_source"


def source_file(job: GenerationJob):
    root = Path(settings.storage_dir).resolve() / str(job.project_id)
    path = Path(job.result_path or "")
    if (job.status != "completed" or not re.fullmatch(r"[a-f0-9]{32}\.mp4", path.name)
            or path.parent != root or root.is_symlink() or path.is_symlink()
            or not media_files.storage_path_is_safe(str(path)) or not path.is_file() or not path.stat().st_size):
        raise HTTPException(409, "The original MP4 is missing. Open it again.")
    return path


def list_sources(db: Session, export_path):
    files = []
    seen = set()
    # The playlist can hold a frozen copy of an earlier project export.
    # Route identical files back to that release, including its post history.
    imported = {}
    for copy in db.exec(select(GenerationJob).where(GenerationJob.job_type == "playlist",
                                                   GenerationJob.status == "completed")):
        try:
            path = export_path(db, copy.id)
        except HTTPException:
            continue
        imported.setdefault(path.stat().st_size, []).append((path, copy.external_id))
    for job, project, upload in db.exec(
        select(GenerationJob, Project, YouTubeUpload)
        .join(Project, Project.id == GenerationJob.project_id)
        .outerjoin(YouTubeUpload, YouTubeUpload.assembly_id == GenerationJob.id)
        .where(GenerationJob.job_type.in_([SOURCE, "assembly"]))
        .order_by(GenerationJob.id.desc())
    ):
        standalone = job.job_type == SOURCE
        if not standalone:
            if project.id in seen:
                continue
            seen.add(project.id)
        try:
            path = export_path(db, job.id)
        except HTTPException:
            continue
        video_id = upload and upload.video_id
        copies = imported.get(path.stat().st_size)
        if not video_id and copies:
            digest = social_video.checksum(path)
            video_id = next((vid for p, vid in copies if social_video.checksum(p) == digest), None)
        files.append(dict(id=job.id, project_id=project.id, title=(upload and upload.title) or project.name,
                          created=job.created_at.isoformat(), url=to_storage_url(str(path)),
                          video_id=video_id, standalone=standalone))
    return {"media_origin": settings.public_base_url.rstrip("/"), "files": files}


async def open_file(db: Session, file: UploadFile, export_path):
    name = media_files.safe_original_name(file.filename, "")
    if not name.lower().endswith(".mp4"):
        raise HTTPException(400, "Choose an MP4 file with audio.")
    root = Path(settings.storage_dir).resolve()
    path = root / (uuid.uuid4().hex + ".mp4")
    try:
        await media_files.save_upload_limited(file, str(path), max_bytes=media_files.MAX_VIDEO_UPLOAD_BYTES)
        return await run_in_threadpool(register, db, path, Path(name).stem, export_path)
    except media_files.MediaValidationError as exc:
        raise HTTPException(400, str(exc)) from None
    finally:
        media_files.remove_storage_file(str(path))


def register(db: Session, path: Path, title: str, export_path):
    with path.open("rb") as stream:
        if stream.read(8)[4:] != b"ftyp":
            raise HTTPException(400, "Choose a playable MP4 file.")
    duration, _, _ = youtube_shorts.source_info(path)
    if duration < 1000:
        raise HTTPException(400, "Choose a video at least one second long.")
    digest = social_video.checksum(path)
    # Reopening an identical export must preserve its clips and post receipts.
    # Compare bytes for the same-sized candidates only, preferring published copies.
    candidates = db.exec(select(GenerationJob, YouTubeUpload).outerjoin(YouTubeUpload)
                         .where(GenerationJob.job_type.in_(["assembly", "playlist", SOURCE]),
                                GenerationJob.status == "completed")
                         .order_by(YouTubeUpload.video_id.is_not(None).desc(), GenerationJob.id.desc())).all()
    for job, upload in candidates:
        try:
            source = export_path(db, job.id)
        except HTTPException:
            continue
        if source.stat().st_size == path.stat().st_size and social_video.checksum(source) == digest:
            return {"id": job.id,
                    "project": job.project_id if job.job_type == "assembly" else None,
                    "video_id": upload and upload.video_id}
    # Serialize concurrent opens of the same file.
    db.execute(update(GenerationJob).where(GenerationJob.job_type == SOURCE,
                                          GenerationJob.external_id == digest).values(external_id=digest))
    for existing in db.exec(select(GenerationJob).where(GenerationJob.job_type == SOURCE,
                                                        GenerationJob.external_id == digest)):
        try:
            source_file(existing)
            return {"id": existing.id}
        except HTTPException:
            continue
    project = Project(name=re.sub(r"[<>\r\n]", "", title).strip() or "Untitled video")
    db.add(project)
    db.flush()
    target = path.parent / str(project.id) / path.name
    if target.parent.is_symlink() or not media_files.storage_path_is_safe(str(target)):
        raise HTTPException(409, "Invalid local video folder.")
    target.parent.mkdir(exist_ok=True)
    path.replace(target)
    try:
        job = GenerationJob(project_id=project.id, job_type=SOURCE, status="completed", provider="local",
                            result_path=str(target), external_id=digest, completed_at=datetime.utcnow())
        db.add(job)
        db.flush()
        identifier = job.id
        db.commit()
        return {"id": identifier}
    except Exception:
        db.rollback()
        media_files.remove_storage_file(str(target))
        raise
