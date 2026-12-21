import os
import json
from datetime import datetime
from fastapi import APIRouter, Depends, HTTPException, UploadFile, File, BackgroundTasks
from pydantic import BaseModel, Field
from sqlmodel import Session, select
from sqlalchemy import update
from sqlalchemy.exc import IntegrityError

from app.config import AssistantModel, settings
from app.database import get_session, engine
from app.models import Song, Project, GenerationJob, Scene
from app.services import pricing
from app.services.lyrics import align_lyrics, words_in_range
from app.services.vocal_timing import TimingMode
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
MAX_LYRICS = 20000


class LyricsUpdate(BaseModel):
    lyrics: str = Field(min_length=1, max_length=MAX_LYRICS)
    previous_lyrics: str | None


def _clean_lyrics(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\r", "\n").strip()


def _apply_word_timings(db: Session, song: Song, words: list[dict]) -> None:
    song.transcription_json = json.dumps(words, ensure_ascii=False)
    for scene in db.exec(select(Scene).where(Scene.project_id == song.project_id)).all():
        scene.lyrics_segment = words_in_range(words, scene.audio_start, scene.audio_end)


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
    timing: TimingMode = "scribe",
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

    background_tasks.add_task(_analyze_song_bg, song.id, llm_model, timing)
    return _song_payload(song)


@router.get("/{song_id}")
def get_song(song_id: int, db: Session = Depends(get_session)):
    song = db.get(Song, song_id)
    if not song:
        raise HTTPException(404, "Song not found")
    return _song_payload(song)


@router.patch("/{song_id}/lyrics")
def update_lyrics(song_id: int, body: LyricsUpdate, db: Session = Depends(get_session)):
    """Save corrected lyrics and matching scene excerpts as one local edit."""
    song = db.get(Song, song_id)
    if not song:
        raise HTTPException(404, "Song not found")
    if song.status != "ready":
        raise HTTPException(409, "Wait for song analysis to finish before editing lyrics.")
    if body.previous_lyrics != song.lyrics:
        raise HTTPException(409, "Lyrics changed in another window. Refresh before editing again.")
    lyrics = _clean_lyrics(body.lyrics)
    if not lyrics:
        raise HTTPException(422, "Enter lyrics before saving.")
    try:
        words = align_lyrics(json.loads(song.transcription_json or "[]"), lyrics)
    except (TypeError, KeyError, json.JSONDecodeError) as exc:
        raise HTTPException(422, "Could not read the saved word timings.") from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    if words:
        _apply_word_timings(db, song, words)
    song.lyrics = lyrics
    db.commit()
    db.refresh(song)
    return _song_payload(song)


@router.post("/{song_id}/analyze", status_code=202)
async def retry_song_analysis(
    song_id: int,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_session),
    llm_model: AssistantModel | None = None,
    timing: TimingMode = "scribe",
    vocals_only: bool = False,
    keep_lyrics: bool = False,
):
    song = db.get(Song, song_id)
    if not song:
        raise HTTPException(404, "Song not found")
    if song.status in ("pending", "analyzing"):
        raise HTTPException(409, "Song analysis is already running")
    if vocals_only and (song.status != "ready" or not song.duration or not settings.fal_api_key):
        raise HTTPException(409, "A ready song and a fal connection are required for word timing.")
    if not song.file_path or not os.path.isfile(song.file_path):
        raise HTTPException(
            400, "Audio file unavailable. Remove this song and upload a saved copy.",
        )
    claim = db.execute(update(Song).where(Song.id == song_id, Song.status == song.status)
                       .values(status="pending", error_message=None))
    if claim.rowcount != 1:
        db.rollback()
        raise HTTPException(409, "Song analysis is already running")
    db.commit()
    if vocals_only:
        background_tasks.add_task(_refresh_vocals_bg, song.id, timing, keep_lyrics)
    else:
        background_tasks.add_task(_analyze_song_bg, song.id, llm_model, timing)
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

def _record_transcription(db: Session, song: Song, provider: str, method: str):
    cost, detail = pricing.transcription_cost(song.duration, method)
    db.add(GenerationJob(
        project_id=song.project_id, job_type="transcription", provider=provider,
        status="completed", cost_usd=cost, cost_detail=detail, completed_at=datetime.utcnow(),
    ))


async def _refresh_vocals_bg(song_id: int, timing: TimingMode, keep_lyrics: bool):
    """Re-detect words without re-running beats, theme analysis, or video work."""
    from app.services.audio_analysis import _transcribe
    with Session(engine) as db:
        song = db.get(Song, song_id)
        if not song or song.status != "pending":
            return
        song.status = "analyzing"
        db.commit()
        try:
            words, text, method = await _transcribe(song.file_path, song.duration, timing)
            if method == "openrouter":
                raise ValueError("Connect fal for word timing.")
            _record_transcription(db, song, "fal", method)
            db.commit()
            if not words:
                raise ValueError("No timed vocals were detected.")
            if keep_lyrics and song.lyrics:
                words = align_lyrics(words, song.lyrics)
            else:
                song.lyrics = text
            _apply_word_timings(db, song, words)
            song.error_message = None
        except Exception as exc:
            db.rollback()
            problem = (str(exc)[:300] if isinstance(exc, ValueError)
                       else "Vocal detection failed. Check fal job status before retrying.")
            song.error_message = f"Previous lyrics and timing kept. {problem}"
        song.status = "ready"
        db.commit()


async def _analyze_song_bg(song_id: int, llm_model: str | None = None, timing: TimingMode = "scribe"):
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
            result = await analyze_song(song.file_path, song.lyrics, timing)
            song.duration = result["duration"]
            song.bpm = result["bpm"]
            song.key = result["key"]
            song.beats_json = json.dumps(result["beats"])
            song.sections_json = json.dumps(result["sections"])
            if result["transcription"]:
                _apply_word_timings(db, song, result["transcription"])
            if result["lyrics"]:
                song.lyrics = result["lyrics"]
            song.status = "ready"
            song.error_message = None

            # Record provider cost only when an API actually transcribed it.
            transcription_provider = result.get("transcription_provider")
            if transcription_provider in ("fal", "openrouter"):
                _record_transcription(db, song, transcription_provider, result["transcription_method"])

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
                        provider=openrouter.chat_provider(request_json), status="completed",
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
                            provider=openrouter.chat_provider(request_json),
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
