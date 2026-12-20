import os
import json
from datetime import datetime
from fastapi import APIRouter, Depends, HTTPException, UploadFile, File, BackgroundTasks
from sqlmodel import Session, select
from sqlalchemy.exc import IntegrityError

from app.config import AssistantModel
from app.database import get_session, engine
from app.models import Song, Project, GenerationJob
from app.services import pricing
from app.services.media_files import (
    AUDIO_EXTENSIONS,
    MAX_AUDIO_UPLOAD_BYTES,
    MediaValidationError,
    remove_storage_file,
    save_upload_limited,
    upload_destination,
    validate_media_async,
    validated_extension,
)
from app.services.urls import to_storage_url

router = APIRouter()


def _song_payload(song: Song) -> dict:
    payload = song.model_dump()
    payload["file_url"] = (
        to_storage_url(song.file_path)
        if song.file_path and os.path.isfile(song.file_path)
        else None
    )
    return payload


def _ensure_song_slot_available(db: Session, project_id: int) -> None:
    existing = db.exec(
        select(Song).where(Song.project_id == project_id)
    ).first()
    if existing:
        raise HTTPException(
            409,
            f"This project already has a song ({existing.title}). Remove it "
            "before uploading a replacement.",
        )


@router.post("/upload", status_code=201)
async def upload_song(
    project_id: int,
    title: str,
    background_tasks: BackgroundTasks,
    file: UploadFile = File(...),
    artist: str = "",
    db: Session = Depends(get_session),
    llm_model: AssistantModel | None = None,
):
    project = db.get(Project, project_id)
    if not project:
        raise HTTPException(404, "Project not found")
    _ensure_song_slot_available(db, project_id)

    try:
        extension = validated_extension(
            file.filename, AUDIO_EXTENSIONS, fallback="song.mp3",
        )
        dest_path = upload_destination(project_id, "audio", "song", extension)
        await save_upload_limited(
            file, dest_path, max_bytes=MAX_AUDIO_UPLOAD_BYTES,
        )
        await validate_media_async(dest_path, "audio")
    except MediaValidationError as exc:
        remove_storage_file(locals().get("dest_path"))
        raise HTTPException(400, str(exc)) from exc

    song = Song(
        project_id=project_id,
        title=title,
        artist=artist,
        source="upload",
        file_path=dest_path,
        status="pending",
    )
    db.add(song)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        remove_storage_file(dest_path)
        raise HTTPException(
            409,
            "Another song was added to this project at the same time. "
            "The duplicate upload was discarded.",
        ) from exc
    db.refresh(song)

    background_tasks.add_task(_analyze_song_bg, song.id, llm_model)
    return _song_payload(song)


@router.get("/{song_id}")
def get_song(song_id: int, db: Session = Depends(get_session)):
    song = db.get(Song, song_id)
    if not song:
        raise HTTPException(404, "Song not found")
    return _song_payload(song)


@router.post("/{song_id}/analyze", status_code=202)
async def retry_song_analysis(
    song_id: int,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_session),
    llm_model: AssistantModel | None = None,
):
    song = db.get(Song, song_id)
    if not song:
        raise HTTPException(404, "Song not found")
    if song.status in ("pending", "analyzing"):
        raise HTTPException(409, "Song analysis is already running")
    if not song.file_path or not os.path.isfile(song.file_path):
        raise HTTPException(
            400, "Audio file unavailable. Remove this song and upload a saved copy.",
        )
    song.status = "pending"
    song.error_message = None
    db.add(song)
    db.commit()
    background_tasks.add_task(_analyze_song_bg, song.id, llm_model)
    return {
        "message": "Song analysis queued",
        "song_id": song.id,
        "song": _song_payload(song),
    }


@router.delete("/{song_id}", status_code=204)
def delete_song(song_id: int, db: Session = Depends(get_session)):
    song = db.get(Song, song_id)
    if not song:
        raise HTTPException(404, "Song not found")
    if song.status in ("pending", "analyzing"):
        raise HTTPException(409, "Wait for song analysis to finish before deleting it.")
    file_path = song.file_path
    db.delete(song)
    db.commit()
    remove_storage_file(file_path)


# ---------------------------------------------------------------------------
# Background tasks
# ---------------------------------------------------------------------------

async def _analyze_song_bg(song_id: int, llm_model: str | None = None):
    from app.services.audio_analysis import analyze_song
    with Session(engine) as db:
        song = db.get(Song, song_id)
        if not song or not song.file_path:
            return
        song.status = "analyzing"
        song.error_message = None
        # Clear any prior error text from previous failed run
        if song.lyrics and "[Analysis error:" in song.lyrics:
            song.lyrics = song.lyrics.split("\n\n[Analysis error:", 1)[0] or None
        db.add(song); db.commit()
        try:
            result = await analyze_song(song.file_path, song.lyrics)
            song.duration = result["duration"]
            song.bpm = result["bpm"]
            song.key = result["key"]
            song.beats_json = json.dumps(result["beats"])
            song.sections_json = json.dumps(result["sections"])
            song.transcription_json = json.dumps(result["transcription"])
            if result["lyrics"]:
                song.lyrics = result["lyrics"]
            song.status = "ready"
            song.error_message = None

            # Record provider cost only when an API actually transcribed it.
            transcription_provider = result.get("transcription_provider")
            if transcription_provider in ("fal", "openrouter"):
                cost, detail = pricing.transcription_cost(result["duration"])
                db.add(GenerationJob(
                    project_id=song.project_id, job_type="transcription",
                    provider=transcription_provider, status="completed",
                    cost_usd=cost, cost_detail=detail,
                    completed_at=datetime.utcnow(),
                ))

            # Theme analysis — best-effort, don't fail the song if this errors
            if song.lyrics:
                try:
                    from app.services.scene_planner import analyze_song_theme
                    from app.services import openrouter
                    theme = await analyze_song_theme(song.title, song.artist or "", song.lyrics, llm_model=llm_model)
                    song.theme_analysis = json.dumps(theme, ensure_ascii=False)
                    tcost, tdetail = pricing.theme_analysis_cost()
                    tcost, tdetail, external_id, request_json = openrouter.consume_chat_billing(
                        tcost,
                        tdetail,
                    )
                    db.add(GenerationJob(
                        project_id=song.project_id, job_type="llm_theme",
                        provider="openrouter", status="completed",
                        cost_usd=tcost, cost_detail=tdetail,
                        external_id=external_id, request_json=request_json,
                        completed_at=datetime.utcnow(),
                    ))
                except Exception as e:
                    from app.services import openrouter
                    tcost, tdetail = pricing.theme_analysis_cost()
                    tcost, tdetail, external_id, request_json = openrouter.consume_chat_billing(
                        tcost,
                        tdetail,
                    )
                    if external_id:
                        db.add(GenerationJob(
                            project_id=song.project_id,
                            job_type="llm_theme",
                            provider="openrouter",
                            status="failed",
                            cost_usd=tcost,
                            cost_detail=f"{tdetail} · response could not be used",
                            external_id=external_id,
                            request_json=request_json,
                            error=str(e)[:500],
                            completed_at=datetime.utcnow(),
                        ))
                    print(f"Theme analysis failed (non-fatal): {e}")
        except Exception as e:
            song.status = "error"
            song.error_message = str(e)[:500]
        db.add(song); db.commit()
