"""Apply selected Short covers after YouTube has finished processing the video."""
import asyncio
import logging
import time

import httpx
from sqlalchemy import update
from sqlalchemy.exc import SQLAlchemyError
from sqlmodel import Session, select

from app.models import PendingShortThumbnail, YouTubeShort, YouTubeThumbnailLimit, YouTubeUpload
from app.services import local_credentials, youtube_upload as youtube

logger = logging.getLogger(__name__)
WARNING = "Short uploaded. Check its thumbnail in YouTube Studio."


def import_legacy_limits(engine, last_write):
    """Approximate the last failed request only for pre-upgrade daily limits."""
    retry_at = min(last_write, time.time()) + 86400
    if retry_at <= time.time():
        return
    with Session(engine) as db:
        channels = set()
        for model in (YouTubeUpload, YouTubeShort):
            channels.update(db.exec(select(model.channel_id).where(
                model.thumbnail_error == youtube.THUMBNAIL_LIMIT, model.status == "completed",
                model.video_id.is_not(None),
            )))
        for channel in channels:
            if not db.get(YouTubeThumbnailLimit, channel):
                db.add(YouTubeThumbnailLimit(channel_id=channel, retry_at=retry_at, source="legacy"))
        db.commit()


def matches(short, pending):
    return (short and short.status == "completed" and short.video_id == pending.video_id
            and short.channel_id == pending.channel_id)


def apply_cover(engine, pending):
    """Return False only for a retryable read. Never retry a video upload."""
    token = youtube.upload_token(pending.channel_id)
    with httpx.Client(headers={"Authorization": f"Bearer {token}"}, timeout=25) as client:
        if not youtube.ready_for_thumbnail(client, pending.channel_id, pending.video_id, short=True):
            return False
        with Session(engine) as db:
            if not matches(db.get(YouTubeShort, pending.short_id), pending):
                return True
        youtube.set_thumbnail(client, pending.video_id, (pending.mime, pending.image))
        return True


def poll_pending(engine):
    with Session(engine) as db:
        ids = db.exec(select(PendingShortThumbnail.short_id).where(
            PendingShortThumbnail.check_after <= time.time())).all()
    for short_id in ids:
        with Session(engine) as db:
            job = db.get(PendingShortThumbnail, short_id)
            if not job or job.check_after > time.time():
                continue
            if not matches(db.get(YouTubeShort, short_id), job):
                db.delete(job)
                db.commit()
                continue
            # Leave no database locks open during Google requests.
            db.expunge(job)
            db.rollback()
            claimed = db.execute(update(PendingShortThumbnail).where(
                PendingShortThumbnail.short_id == short_id,
                PendingShortThumbnail.check_after == job.check_after,
            ).values(check_after=time.time() + 180))
            db.commit()
            if not claimed.rowcount:
                continue
        error = None
        try:
            done = apply_cover(engine, job)
        except youtube.ThumbnailError as exc:
            done, error = True, exc
        except (youtube.YouTubeError, local_credentials.CredentialError):
            done, error = True, WARNING
        except (httpx.HTTPError, ValueError, TypeError, KeyError, AttributeError):
            done = False
        with Session(engine) as db:
            pending = db.get(PendingShortThumbnail, short_id)
            if not pending or pending.video_id != job.video_id:
                continue
            short = db.get(YouTubeShort, short_id)
            if not matches(short, job):
                db.delete(pending)
            elif not done and pending.attempts < 29:
                pending.attempts += 1
                pending.check_after = time.time() + min(120, 10 * pending.attempts)
            else:
                youtube.thumbnail_result(db, short, job.image, error if done else WARNING)
                db.delete(pending)
            db.commit()


async def follow_uploads(engine):
    while True:
        try:
            await asyncio.to_thread(poll_pending, engine)
        except (SQLAlchemyError, OSError) as exc:
            logger.warning("Short thumbnail check deferred (%s)", type(exc).__name__)
        await asyncio.sleep(10)
