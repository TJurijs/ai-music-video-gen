"""Local UI only. Never return credentials, token responses, or imported JSON."""
import json
import os
from pathlib import Path
import re
import uuid

from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, HTTPException, Request, Response, UploadFile
from pydantic import ValidationError
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy import update
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, select
from starlette.concurrency import run_in_threadpool

from app.config import provider_settings, settings
from app.database import get_session
from app.models import GenerationJob, PendingShortThumbnail, Scene, SocialPost, SocialVideo, YouTubeShort, YouTubeUpload
from app.services import chatgpt, local_credentials as vault, suno, youtube_auth, youtube_upload, youtube_shorts
from app.services import playlist_library, social_live, social_release, social_sources, social_video, suno_versions, zernio
from app.services.social_status import available_limits, check_slots, refresh as refresh_post
from app.services.generation_service import _job_snapshot
from app.services.media_files import storage_path_is_safe
from app.services.scene_timing import active_video_timing_matches


def local_ui(request: Request, response: Response):
    response.headers["Cache-Control"] = "no-store"
    local = ("localhost", "127.0.0.1", "::1")
    origin = request.headers.get("origin")
    client = request.headers.get("x-studio-ui")
    songwriter = (client == "songwriter" and origin is None
                  and request.url.path.startswith("/api/connections/suno/versions"))
    if (not request.client or request.client.host not in local or request.url.hostname not in local
            or (client != "connections" and not songwriter)):
        raise HTTPException(403, "Open Connections in your local Studio.")
    allowed = {f"http://{host}:{port}" for host in ("127.0.0.1", "localhost") for port in (3000, 3001)}
    if re.fullmatch(r"https?://(?:localhost|127\.0\.0\.1)(?::\d+)?", settings.frontend_url):
        allowed.add(settings.frontend_url)
    if not songwriter and (origin or request.method != "GET") and origin not in allowed:
        raise HTTPException(403, "Use your local Studio address to change connections.")
    try:
        yield
    except (vault.CredentialError, youtube_auth.YouTubeError, chatgpt.ChatGPTError, suno.SunoError, zernio.ZernioError) as exc:
        raise HTTPException(400, str(exc)) from None


router = APIRouter(dependencies=[Depends(local_ui)])


@router.get("/suno")
async def suno_status():
    return await suno.status()


@router.post("/suno/connect")
async def suno_connect(workspaces: bool = False):
    return {"url": await suno.connect(workspaces)}


@router.post("/suno/workspaces")
async def suno_setup_workspaces():
    return await suno.setup_workspaces()


@router.get("/suno/workspaces")
async def suno_workspaces():
    return {"ready": bool(await suno._find_workspace(suno.DRAFTS) and await suno._find_workspace(suno.KEEPERS))}


@router.get("/suno/versions")
def suno_history(db: Session = Depends(get_session)):
    return {"versions": suno_versions.history(db)}


@router.get("/suno/versions/{version}")
def suno_version(version: int, db: Session = Depends(get_session)):
    return suno_versions.load(db, version)


@router.post("/suno/versions")
def save_suno_version(data: suno_versions.SaveVersion, db: Session = Depends(get_session)):
    return suno_versions.save(db, data)


@router.post("/suno/versions/{version}/generate")
async def generate_suno_version(version: int, data: suno_versions.Submission, db: Session = Depends(get_session)):
    return await suno_versions.generate(db, version, data)


@router.post("/suno/versions/{version}/keep/{clip}")
async def keep_suno_take(version: int, clip: str, db: Session = Depends(get_session)):
    return await suno_versions.keep(db, version, clip)


@router.delete("/suno", status_code=204)
async def suno_disconnect():
    await suno.disconnect()


@router.get("/suno/usage")
async def suno_usage():
    return await suno.usage()


@router.post("/suno/songs")
async def suno_create(song: suno.SongRequest):
    return await suno.generate(song)


@router.post("/suno/takes")
async def suno_takes(request: suno.Takes):
    return await suno.takes(request)


@router.get("")
def connections():
    with vault.lock:
        return {
            "providers": {name: {"source": provider_settings.sources[name],
                                 "fallback": provider_settings.fallback(name) == "environment"}
                          for name in vault.PROVIDERS},
            "youtube": youtube_auth.status(),
            "tiktok_paused": zernio.tiktok_paused(),
            "chatgpt": chatgpt.status(),
            "storage": "windows" if os.name == "nt" else "private_file",
        }


@router.put("/chatgpt", status_code=204)
async def connect_chatgpt():
    await chatgpt.connect()


@router.delete("/chatgpt", status_code=204)
def disconnect_chatgpt():
    chatgpt.disconnect()


async def read_json(request: Request) -> dict:
    data = bytearray()
    async for chunk in request.stream():
        data.extend(chunk)
        if len(data) > 32768:
            raise HTTPException(413, "Credential input is too large.")
    try:
        value = json.loads(data)
        if isinstance(value, dict):
            return value
    except (ValueError, RecursionError):
        pass
    raise HTTPException(400, "Invalid JSON. Check your credential file.")


@router.put("/keys/{provider}", status_code=204)
async def save_key(provider: str, request: Request):
    if provider not in vault.PROVIDERS:
        raise HTTPException(404, "Unsupported provider.")
    try:
        key = vault.provider_key((await read_json(request)).get("key"))
    except ValueError:
        raise HTTPException(400, "Enter a complete API key without spaces.") from None
    provider_settings.update(provider, key)


@router.delete("/keys/{provider}", status_code=204)
def remove_key(provider: str):
    if provider not in vault.PROVIDERS:
        raise HTTPException(404, "Unsupported provider.")
    provider_settings.update(provider, None)


@router.put("/youtube/client", status_code=204)
async def import_client(request: Request, stage: bool = False):
    youtube_auth.import_client(await read_json(request), stage=stage)


@router.delete("/youtube/replacement", status_code=204)
def cancel_switch():
    youtube_auth.cancel_switch()


@router.delete("/youtube/client", status_code=204)
def forget_client():
    youtube_auth.disconnect(remove_client=True)


@router.post("/youtube/connect")
def connect(request: Request, playlists: bool = False):
    try:
        return {"url": youtube_auth.begin(request.headers["origin"], playlists=playlists)}
    except OSError:
        raise HTTPException(503, "Unable to open the local Google sign-in listener.") from None


@router.delete("/youtube/channel", status_code=204)
def disconnect():
    youtube_auth.disconnect()


@router.get("/youtube/playlists")
def playlists(channel_id: str):
    return youtube_upload.playlists(channel_id)


@router.get("/youtube/thumbnail-limit")
def thumbnail_limit(channel_id: str, db: Session = Depends(get_session)):
    channel = youtube_auth.status().get("channel")
    if not channel or channel["id"] != channel_id:
        raise HTTPException(409, "Refresh to check the connected YouTube channel.")
    return youtube_upload.thumbnail_limit(db, channel_id)


@router.get("/youtube/exports/{assembly_id}")
def upload_status(assembly_id: int, db: Session = Depends(get_session)):
    row = db.get(YouTubeUpload, assembly_id)
    # Older clients only display message. Do not overwrite unrelated upload warnings.
    return {**row.model_dump(), "message": row.message or row.thumbnail_error} if row else None


@router.get("/youtube/exports/{assembly_id}/title")
def full_video_title(assembly_id: int, db: Session = Depends(get_session)):
    parent = youtube_shorts.uploaded_source(db, assembly_id)
    return youtube_upload.video_metadata(parent.channel_id, parent.video_id)


def export_path(db: Session, assembly_id: int) -> Path:
    job = db.get(GenerationJob, assembly_id)
    if job and job.job_type == social_sources.SOURCE:
        return social_sources.source_file(job)
    if job and job.job_type == "playlist":
        return playlist_library.imported_path(db, job)
    if not job or job.job_type != "assembly" or job.status != "completed":
        raise HTTPException(409, "Choose a completed export.")
    latest = db.exec(select(GenerationJob.id).where(
        GenerationJob.project_id == job.project_id, GenerationJob.job_type == "assembly",
    ).order_by(GenerationJob.id.desc())).first()
    if latest != job.id:
        raise HTTPException(409, "The export changed. Refresh and review the current video.")
    scenes = db.exec(select(Scene).where(Scene.project_id == job.project_id)).all()
    # Older assembly jobs recorded the count in cost_detail only.
    count = re.search(r"Concatenating (\d+) scenes", job.cost_detail or "")
    if (not scenes or _job_snapshot(job).get("partial") or (count and int(count[1]) != len(scenes))
            or any(s.status != "done" or not active_video_timing_matches(db, s) for s in scenes)):
        raise HTTPException(409, "Finish all scenes and reassemble before uploading.")
    path = Path(job.result_path or "").resolve()
    if (not storage_path_is_safe(str(path)) or path.suffix.lower() != ".mp4"
            or path.parent != (Path(settings.storage_dir) / str(job.project_id)).resolve()
            or not path.is_file() or not path.stat().st_size):
        raise HTTPException(409, "Export file is missing or invalid. Reassemble the video.")
    return path


@router.post("/youtube/exports/{assembly_id}", status_code=202)
async def publish(
    assembly_id: int, background_tasks: BackgroundTasks, metadata: str = Form(...),
    thumbnail: UploadFile | None = File(None), db: Session = Depends(get_session),
):
    try:
        meta = youtube_upload.Publish.model_validate_json(metadata)
    except ValidationError:
        raise HTTPException(400, "Check the title, description, tags, visibility and upload confirmation.") from None
    channel = youtube_auth.status()
    if channel["issue"] or not channel["channel"] or channel["channel"]["id"] != meta.channel_id:
        raise HTTPException(409, "Reconnect or refresh to verify your YouTube channel.")
    if meta.playlist_id and not channel.get("playlist_access"):
        raise HTTPException(409, "Enable playlists in Connections before uploading to a playlist.")
    image = await read_thumbnail(thumbnail)

    path = export_path(db, assembly_id)
    values = dict(channel_id=meta.channel_id, title=meta.title, privacy=meta.privacy,
                  status="running", progress=0, message=None)
    claim = insert(YouTubeUpload).values(assembly_id=assembly_id, **values).on_conflict_do_update(
        index_elements=["assembly_id"], set_=values,
        where=(YouTubeUpload.status == "failed") & YouTubeUpload.video_id.is_(None),
    )
    if db.execute(claim).rowcount != 1:
        raise HTTPException(409, "This export is uploading or has already been uploaded. Refresh to see the result.")
    # Re-check under the SQLite write lock before committing the claim.
    export_path(db, assembly_id)
    db.commit()
    background_tasks.add_task(youtube_upload.upload, db.get_bind(), assembly_id, path, meta, image)
    return {"status": "running"}


async def read_thumbnail(thumbnail: UploadFile | None):
    if not thumbnail:
        return None
    data = await thumbnail.read(2 * 1024 * 1024 + 1)
    if len(data) > 2 * 1024 * 1024:
        raise HTTPException(413, "Choose a thumbnail up to 2 MB.")
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg", data
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png", data
    raise HTTPException(400, "Choose a JPEG or PNG thumbnail.")


@router.get("/youtube/exports/{assembly_id}/shorts")
def shorts(assembly_id: int, db: Session = Depends(get_session)):
    youtube_shorts.uploaded_source(db, assembly_id)
    return social_shorts(assembly_id, db)


@router.post("/youtube/exports/{assembly_id}/thumbnail", status_code=204)
async def replace_thumbnail(assembly_id: int, channel_id: str = Form(...), video_id: str = Form(...),
                            short_id: str | None = Form(None), thumbnail: UploadFile = File(...),
                            db: Session = Depends(get_session)):
    image = await read_thumbnail(thumbnail)
    row = db.get(YouTubeShort, short_id) if short_id else db.get(YouTubeUpload, assembly_id)
    if (not row or row.assembly_id != assembly_id or row.status != "completed" or
            row.video_id != video_id or row.channel_id != channel_id):
        raise HTTPException(409, "The selected upload changed. Review the video and channel.")
    if short_id and db.get(PendingShortThumbnail, short_id):
        raise HTTPException(409, "Studio is already setting the thumbnail for this Short.")
    db.rollback()
    error = None
    try:
        await run_in_threadpool(youtube_upload.replace_thumbnail, channel_id, video_id, image, bool(short_id))
    except youtube_upload.ThumbnailError as exc:
        error = exc
    # The receipt may have been archived while we were waiting for YouTube.
    row = db.get(YouTubeShort, short_id) if short_id else db.get(YouTubeUpload, assembly_id)
    if (row and row.assembly_id == assembly_id and row.status == "completed"
            and row.video_id == video_id and row.channel_id == channel_id):
        youtube_upload.thumbnail_result(db, row, image[1], error)
        db.commit()
    if error:
        raise HTTPException(error.status_code, str(error))


@router.get("/social/{assembly_id}/shorts")
def social_shorts(assembly_id: int, db: Session = Depends(get_session)):
    source = export_path(db, assembly_id)
    rows = db.exec(select(YouTubeShort).where(
        YouTubeShort.assembly_id == assembly_id,
    ).order_by(YouTubeShort.created_at.desc())).all()
    pending = set(db.exec(select(PendingShortThumbnail.short_id).join(YouTubeShort).where(
        YouTubeShort.assembly_id == assembly_id)).all())
    return [{**youtube_shorts.status(row, source), "thumbnail_pending": row.id in pending} for row in rows]


@router.post("/youtube/exports/{assembly_id}/shorts", status_code=202)
def prepare_short(assembly_id: int, cut: youtube_shorts.Cut, background_tasks: BackgroundTasks,
                  db: Session = Depends(get_session)):
    return start_short(assembly_id, cut, background_tasks, db)


@router.post("/social/{assembly_id}/shorts", status_code=202)
def prepare_clip(assembly_id: int, cut: youtube_shorts.Cut, background_tasks: BackgroundTasks,
                 db: Session = Depends(get_session)):
    return start_short(assembly_id, cut, background_tasks, db, local_only=True)


@router.post("/youtube/exports/{assembly_id}/shorts/publish", status_code=202)
def publish_direct(assembly_id: int, cut: youtube_shorts.Cut, data: youtube_shorts.PublishShort,
                   background_tasks: BackgroundTasks, db: Session = Depends(get_session)):
    return start_short(assembly_id, cut, background_tasks, db, data)


def short_metadata(parent: YouTubeUpload, data: youtube_shorts.PublishShort) -> youtube_upload.Publish:
    channel = youtube_auth.status()
    if (channel["issue"] or not channel["channel"] or channel["channel"]["id"] != data.channel_id
            or data.channel_id != parent.channel_id):
        raise HTTPException(409, "Reconnect the channel that uploaded the full video.")
    if not channel["playlist_access"]:
        raise HTTPException(409, "Enable playlists in Connections before uploading the Short.")
    try:
        return data.metadata(public_video_id=parent.video_id if parent.privacy == "public" else None)
    except ValidationError:
        raise HTTPException(400, "Check the title and tags before uploading.") from None


def start_short(assembly_id: int, cut: youtube_shorts.Cut, background_tasks: BackgroundTasks,
                db: Session, data: youtube_shorts.PublishShort | None = None, *, local_only: bool = False):
    source = export_path(db, assembly_id)
    parent = None if local_only else youtube_shorts.uploaded_source(db, assembly_id)
    meta = short_metadata(parent, data) if data else None
    duration, _, _ = youtube_shorts.source_info(source)
    if cut.end_ms > duration:
        raise HTTPException(400, "The selection extends beyond the export.")
    short_id = uuid.uuid4().hex
    youtube_shorts.preview_path(source, short_id)
    db.add(YouTubeShort(id=short_id, assembly_id=assembly_id, channel_id=parent.channel_id if parent else "",
                       source_video_id=parent.video_id if parent else "", title=meta.title if meta else "", **cut.model_dump()))
    try:
        db.flush()
        export_path(db, assembly_id)
        if meta and db.exec(select(YouTubeShort.id).where(
            YouTubeShort.assembly_id == assembly_id, YouTubeShort.video_id.is_not(None),
            YouTubeShort.start_ms == cut.start_ms, YouTubeShort.end_ms == cut.end_ms,
        )).first():
            db.rollback()
            raise HTTPException(409, "This excerpt was already uploaded.")
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "A Short is already rendering or uploading. Check its progress.") from None
    background_tasks.add_task(youtube_shorts.prepare, db.get_bind(), short_id, source, cut, meta)
    return {"id": short_id}


@router.post("/youtube/exports/{assembly_id}/shorts/{short_id}/publish", status_code=202)
def publish_short(assembly_id: int, short_id: str, data: youtube_shorts.PublishShort,
                  background_tasks: BackgroundTasks, db: Session = Depends(get_session)):
    return submit_short(assembly_id, short_id, data, background_tasks, db)


@router.post("/youtube/exports/{assembly_id}/shorts/{short_id}/publish-with-thumbnail", status_code=202)
async def publish_short_with_thumbnail(assembly_id: int, short_id: str, background_tasks: BackgroundTasks,
                                       metadata: str = Form(...), thumbnail: UploadFile = File(...),
                                       db: Session = Depends(get_session)):
    try:
        data = youtube_shorts.PublishShort.model_validate_json(metadata)
    except ValidationError:
        raise HTTPException(400, "Check the Short title, tags and playlist.") from None
    image = await read_thumbnail(thumbnail)
    return await run_in_threadpool(submit_short, assembly_id, short_id, data, background_tasks, db, image)


def submit_short(assembly_id, short_id, data, background_tasks, db, image=None):
    source = export_path(db, assembly_id)
    parent = youtube_shorts.uploaded_source(db, assembly_id)
    short = db.get(YouTubeShort, short_id)
    if (not short or short.assembly_id != assembly_id or not short.checksum or
            (short.source_video_id, short.channel_id) not in (("", ""), (parent.video_id, parent.channel_id))):
        raise HTTPException(409, "Prepare and review this Short before uploading.")
    meta = short_metadata(parent, data)
    path = youtube_shorts.preview_path(source, short.id)
    if not path.is_file():
        raise HTTPException(409, "Preview missing. Prepare and review this Short again.")
    try:
        claim = db.execute(update(YouTubeShort).where(
            YouTubeShort.id == short_id, YouTubeShort.status.in_(["ready", "failed"]),
            YouTubeShort.video_id.is_(None), YouTubeShort.checksum == short.checksum,
        ).values(status="running", title=meta.title, progress=0, message=None,
                 channel_id=parent.channel_id, source_video_id=parent.video_id))
        if claim.rowcount != 1:
            raise HTTPException(409, "This Short changed or has already been uploaded. Refresh to check.")
        export_path(db, assembly_id)
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "This excerpt was already uploaded or another Short is in progress.") from None
    background_tasks.add_task(youtube_upload.upload, db.get_bind(), assembly_id, path, meta, image,
                              short_id=short_id)
    return {"status": "running"}


def publishing_key() -> str:
    return getattr(provider_settings.settings, "zernio_api_key", "").strip()


@router.get("/social-sources")
def social_sources_list(db: Session = Depends(get_session)):
    return social_sources.list_sources(db, export_path)


@router.post("/social-sources")
async def social_source_open(file: UploadFile, db: Session = Depends(get_session)):
    return await social_sources.open_file(db, file, export_path)


@router.get("/playlist")
def library(db: Session = Depends(get_session)):
    return playlist_library.snapshot(db, export_path)


@router.post("/playlist/refresh")
def refresh_library(db: Session = Depends(get_session)):
    playlist_library.refresh(db, publishing_key(), export_path)
    return library(db)


@router.post("/playlist/{video_id}/decision")
def library_decision(video_id: str, decision: playlist_library.Decision, db: Session = Depends(get_session)):
    playlist_library.decide(db, video_id, decision)
    return library(db)


@router.post("/playlist/{video_id}/media")
async def library_media(video_id: str, file: UploadFile, clip: str = "", db: Session = Depends(get_session)):
    await playlist_library.attach(db, video_id, clip, file, export_path)
    return await run_in_threadpool(library, db)


@router.post("/social/{assembly_id}/release", status_code=202)
async def release(assembly_id: int, background_tasks: BackgroundTasks, metadata: str = Form(...),
                  thumbnail: UploadFile | None = File(None),
                  full_thumbnail: UploadFile | None = File(None), short_thumbnail: UploadFile | None = File(None),
                  full_frame_ms: int | None = Form(None, ge=0), short_frame_ms: int | None = Form(None, ge=0),
                  db: Session = Depends(get_session)):
    try:
        data = social_release.Release.model_validate_json(metadata)
    except ValidationError:
        raise HTTPException(400, "Check the selected posts, titles, captions and confirmation.") from None
    # Older clients attached "thumbnail" exclusively to YouTube.
    if thumbnail and (not data.full or full_thumbnail or full_frame_ms is not None):
        raise HTTPException(400, "Choose a full YouTube upload to include a thumbnail.")
    covers = {}
    for fmt, file, offset in (("full", full_thumbnail, full_frame_ms), ("short", short_thumbnail, short_frame_ms)):
        if not file and offset is None:
            continue
        social = any(p.format == fmt for p in data.posts)
        youtube = getattr(data, fmt)
        if not (social or youtube) or (offset is not None and not social) or (youtube and not file):
            raise HTTPException(400, "Match each thumbnail to a selected video.")
        covers[fmt] = zernio.Cover(await read_thumbnail(file), offset)
    image = await read_thumbnail(thumbnail) if thumbnail else covers.get("full", zernio.Cover()).image
    short_image = covers.get("short", zernio.Cover()).image
    key = publishing_key() if data.posts else ""
    # Network checks must not block playback or status polling in other tabs.
    destinations = await run_in_threadpool(social_release.preflight, data, key)
    export = export_path(db, assembly_id)
    tasks = social_release.reserve(db, assembly_id, export, data, destinations, covers)
    export_path(db, assembly_id)
    db.commit()
    background_tasks.add_task(social_release.deliver, db.get_bind(), assembly_id, export, data, tasks, image, key, short_image)
    return {"count": len(data.posts) + bool(data.full) + bool(data.short)}


@router.put("/zernio/tiktok-pause", status_code=204)
def tiktok_pause(paused: bool):
    with vault.lock:
        vault.write(zernio.PAUSE_FILE, {"paused": True} if paused else None)


@router.get("/zernio/accounts")
def zernio_accounts():
    return zernio.accounts(publishing_key())


@router.get("/zernio/accounts/{account_id}/limits")
def publishing_limits(account_id: str, platform: zernio.Platform, db: Session = Depends(get_session)):
    return available_limits(db, platform, account_id, zernio.limits(publishing_key(), account_id, platform))


@router.get("/social/{assembly_id}")
def social_status(assembly_id: int, db: Session = Depends(get_session)):
    export = export_path(db, assembly_id)
    videos = db.exec(select(SocialVideo).where(SocialVideo.assembly_id == assembly_id)).all()
    posts = db.exec(select(SocialPost).join(SocialVideo).where(
        SocialVideo.assembly_id == assembly_id).order_by(SocialPost.created_at.desc())).all()
    return {"videos": [social_video.status(row, export) for row in videos],
            "posts": [{**post.model_dump(), "share_url": zernio.post_link(post)} for post in posts]}


@router.post("/social/{assembly_id}/live")
def live_status(assembly_id: int, confirmed: social_live.ConfirmRemoved | None = None,
                db: Session = Depends(get_session)):
    export_path(db, assembly_id)
    return social_live.check(db, assembly_id, publishing_key(), confirmed)


@router.post("/social/{assembly_id}/prepare/{source}", status_code=202)
def social_prepare(assembly_id: int, source: str, background_tasks: BackgroundTasks, db: Session = Depends(get_session)):
    export = export_path(db, assembly_id)
    path, expected = export, None
    if source != "full":
        clip = db.get(YouTubeShort, source)
        if not clip or clip.assembly_id != assembly_id or not clip.checksum or clip.status == "removed":
            raise HTTPException(409, "Choose a prepared Short from this export.")
        path, expected = youtube_shorts.preview_path(export, source), clip.checksum
        if not path.is_file():
            raise HTTPException(409, "Prepare this Short again.")
    video = db.exec(select(SocialVideo).where(SocialVideo.assembly_id == assembly_id,
                                              SocialVideo.source == source)).first()
    if not video:
        video = SocialVideo(id=uuid.uuid4().hex, assembly_id=assembly_id, source=source)
        db.add(video)
    else:
        if video.status != "failed" and not (
            video.status == "ready" and not social_video.intact(video, social_video.path_for(export, video.id))
        ):
            raise HTTPException(409, "A preview already exists. Refresh the preview.")
        # Rebuild in place to preserve past receipts and duplicate protection.
        busy = select(SocialPost.id).where(
            SocialPost.video_id == video.id, SocialPost.status.in_(["uploading", "submitting"])
        ).exists()
        changed = db.execute(update(SocialVideo).where(
            SocialVideo.id == video.id, SocialVideo.status == video.status, ~busy,
        ).values(status="rendering", message=None, checksum=None).execution_options(synchronize_session=False))
        if not changed.rowcount:
            raise HTTPException(409, "Already rendering or uploading. Refresh the preview.")
    target = social_video.path_for(export, video.id)
    try:
        db.flush()
        export_path(db, assembly_id)
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "Already preparing this video.") from None
    background_tasks.add_task(social_video.prepare, db.get_bind(), video.id, path, target, expected)
    return {"id": video.id}


@router.post("/social/{assembly_id}/publish/{video_id}", status_code=202)
def social_publish(assembly_id: int, video_id: str, data: zernio.Publish, background_tasks: BackgroundTasks,
                   db: Session = Depends(get_session)):
    zernio.require_enabled(data.platform)
    if zernio.FULL_POST in data.caption or social_release.LINK in data.caption:
        raise HTTPException(400, "Wait for the full video link or edit the caption.")
    video = db.get(SocialVideo, video_id)
    if not video or video.assembly_id != assembly_id or video.status != "ready" or not video.checksum:
        raise HTTPException(409, "Prepare and review this video before publishing.")
    path = social_video.path_for(export_path(db, assembly_id), video.id)
    if not social_video.intact(video, path):
        raise HTTPException(409, "Preview missing or changed. Prepare it again.")
    key = publishing_key()
    account = next((row for row in zernio.accounts(key) if row["platform"] == data.platform
                    and row["id"] == data.account_id and row["username"] == data.username and not row["reconnect"]), None)
    if not account:
        raise HTTPException(409, "The selected account changed. Refresh and review the destination.")
    limits = zernio.limits(key, data.account_id, data.platform)
    db.execute(update(GenerationJob).where(GenerationJob.id == assembly_id).values(status=GenerationJob.status))
    limits = check_slots(db, data.platform, data.account_id, limits, 1)
    destination = data.destination(limits, video.duration_ms, video.size, full=video.source == "full")
    post = SocialPost(id=str(uuid.uuid4()), video_id=video.id, platform=data.platform,
                      account_id=data.account_id, username=data.username, caption=data.caption, linkable=data.linkable)
    db.add(post)
    try:
        db.flush()
        export_path(db, assembly_id)
        # Account validation takes place over the network. The file may have been
        # rebuilt by another tab before we acquired the write lock.
        reviewed = video.checksum
        db.refresh(video)
        if video.source != "full" and db.exec(select(YouTubeShort.id).where(
            YouTubeShort.id == video.source, YouTubeShort.status == "removed"
        )).first():
            raise HTTPException(409, "That Short was removed. Select a new cut.")
        playlist_library.guard(db, db.get(YouTubeUpload, assembly_id), data.account_id,
                               "full" if video.source == "full" else "short")
        if video.status != "ready" or video.checksum != reviewed:
            db.rollback()
            raise HTTPException(409, "The preview changed. Review it again.")
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "Already sent to this account. Check the post status.") from None
    background_tasks.add_task(social_video.send, db.get_bind(), post.id, key, path, destination)
    return {"id": post.id}


@router.post("/social/{assembly_id}/removed/{post_id}", status_code=204)
def mark_post_removed(assembly_id: int, post_id: str, db: Session = Depends(get_session)):
    playlist_library.mark_removed(db, assembly_id, post_id)
    db.commit()


@router.post("/social/{assembly_id}/check/{post_id}")
def check_post(assembly_id: int, post_id: str, db: Session = Depends(get_session)):
    post = db.exec(select(SocialPost).join(SocialVideo).where(
        SocialPost.id == post_id, SocialVideo.assembly_id == assembly_id)).first()
    if not post or not post.remote_id or post.status not in ("processing", "published"):
        raise HTTPException(409, "No submitted post to check.")
    zernio.require_enabled(post.platform)
    result = refresh_post(db, post, publishing_key())
    if not result:
        raise HTTPException(409, "Publishing history changed. Refresh the selection.")
    return result
