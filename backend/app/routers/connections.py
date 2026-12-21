"""Local UI only. Never return credentials, token responses, or imported JSON."""
import json
import os
from pathlib import Path
import re

from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, HTTPException, Request, Response, UploadFile
from pydantic import ValidationError
from sqlalchemy.dialects.sqlite import insert
from sqlmodel import Session, select

from app.config import provider_settings, settings
from app.database import get_session
from app.models import GenerationJob, Scene, YouTubeUpload
from app.services import chatgpt, local_credentials as vault, youtube_auth, youtube_upload
from app.services.generation_service import _job_snapshot
from app.services.media_files import storage_path_is_safe
from app.services.scene_timing import active_video_timing_matches


def local_ui(request: Request, response: Response):
    response.headers["Cache-Control"] = "no-store"
    local = ("localhost", "127.0.0.1", "::1")
    if (not request.client or request.client.host not in local or request.url.hostname not in local
            or request.headers.get("x-studio-ui") != "connections"):
        raise HTTPException(403, "Open Connections in your local Studio.")
    origin = request.headers.get("origin")
    allowed = {f"http://{host}:{port}" for host in ("127.0.0.1", "localhost") for port in (3000, 3001)}
    if re.fullmatch(r"https?://(?:localhost|127\.0\.0\.1)(?::\d+)?", settings.frontend_url):
        allowed.add(settings.frontend_url)
    if (origin or request.method != "GET") and origin not in allowed:
        raise HTTPException(403, "Use your local Studio address to change connections.")
    try:
        yield
    except (vault.CredentialError, youtube_auth.YouTubeError, chatgpt.ChatGPTError) as exc:
        raise HTTPException(400, str(exc)) from None


router = APIRouter(dependencies=[Depends(local_ui)])


@router.get("")
def connections():
    with vault.lock:
        return {
            "providers": {name: {"source": provider_settings.sources[name],
                                 "fallback": provider_settings.fallback(name) == "environment"}
                          for name in vault.PROVIDERS},
            "youtube": youtube_auth.status(),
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


@router.get("/youtube/exports/{assembly_id}")
def upload_status(assembly_id: int, db: Session = Depends(get_session)):
    return db.get(YouTubeUpload, assembly_id)


def export_path(db: Session, assembly_id: int) -> Path:
    job = db.get(GenerationJob, assembly_id)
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
    image = None
    if thumbnail:
        data = await thumbnail.read(2 * 1024 * 1024 + 1)
        if len(data) > 2 * 1024 * 1024:
            raise HTTPException(413, "Choose a thumbnail up to 2 MB.")
        if data.startswith(b"\xff\xd8\xff"):
            image = ("image/jpeg", data)
        elif data.startswith(b"\x89PNG\r\n\x1a\n"):
            image = ("image/png", data)
        else:
            raise HTTPException(400, "Choose a JPEG or PNG thumbnail.")

    path = export_path(db, assembly_id)
    values = dict(channel_id=meta.channel_id, privacy=meta.privacy, status="running", progress=0, message=None)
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
