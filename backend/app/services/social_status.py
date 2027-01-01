"""Follow submitted posts while Studio is running, independently of browser tabs."""

import asyncio
import logging
import re
import time
from datetime import timedelta

from sqlalchemy import update
from sqlalchemy.exc import SQLAlchemyError
from sqlmodel import Session, select

from app.models import SocialPost
from app.services import zernio

logger = logging.getLogger(__name__)


def available_limits(db: Session, platform: str, account_id: str, limits: dict):
    """Reserve local transfers too. Call under the write lock when claiming a release."""
    public = {k: v for k, v in limits.items() if not k.startswith("_")}
    if "remaining" not in limits or limits["remaining"] is None:
        return public
    active = ("uploading", "submitting", "processing")
    pending = db.exec(select(SocialPost).where(
        SocialPost.account_id == account_id, SocialPost.platform == platform,
        SocialPost.status.in_((*active, "unknown", "published")),
    )).all()
    counted = limits.get("_counted", set())
    checked = limits["_checked"]
    reserved = sum(
        post.remote_id not in counted and (
            post.status in active or post.created_at >= checked or
            post.status == "unknown" and post.created_at > checked - timedelta(days=1)
        ) for post in pending
    )
    remaining = limits["remaining"] - reserved
    public["remaining"] = max(0, remaining)
    public["allowed"] = limits["allowed"] and remaining > 0
    expires = limits.get("_expires", [])
    for required, field in ((1, "next_at"), (2, "pair_at")):
        index = required - remaining - 1
        if 0 <= index < len(expires) and required <= limits["total"]:
            public[field] = expires[index].isoformat()
    return public


def check_slots(db, platform, account_id, limits, needed):
    info = available_limits(db, platform, account_id, limits)
    remaining = info.get("remaining")
    if remaining is not None and remaining < needed:
        name = "TikTok" if platform == "tiktok" else "Instagram"
        raise zernio.Rejected(f"{name} has {remaining} uploads left. Refresh limits and retry manually.")
    return info


def refresh(db: Session, post: SocialPost, key: str) -> SocialPost | None:
    """Fetch without holding a transaction. A late check cannot undo a newer result."""
    identifier, previous, message = post.id, post.status, post.message
    remote = post.remote_id
    if not re.fullmatch(zernio.IDENTIFIER, remote or ""):
        raise zernio.ZernioError("Invalid publishing receipt. Check Zernio.")
    db.expunge(post)
    db.rollback()
    zernio.check(key, post)
    if previous != post.status or previous == "published" or message != post.message:
        db.execute(
            update(SocialPost)
            .where(
                SocialPost.id == identifier,
                SocialPost.remote_id == remote,
                SocialPost.platform == post.platform,
                SocialPost.account_id == post.account_id,
                SocialPost.status == previous,
            )
            .values(status=post.status, url=post.url, message=post.message, linkable=post.linkable)
        )
        db.commit()
    return db.get(SocialPost, identifier)


def poll_pending(engine, key: str, retries: dict[str, tuple[float, int]]):
    """Poll only acknowledged deliveries. Back off independently on provider errors."""
    if not key:
        return
    with Session(engine) as db:
        pending = db.exec(
            select(SocialPost.id).where(
                SocialPost.status == "processing", SocialPost.remote_id.is_not(None)
            ).order_by(SocialPost.created_at)
        ).all()
    for identifier in retries.keys() - set(pending):
        retries.pop(identifier)
    for identifier in pending:
        due, delay = retries.get(identifier, (0, 15))
        if time.monotonic() < due:
            continue
        try:
            with Session(engine) as db:
                post = db.get(SocialPost, identifier)
                if not post or post.status != "processing":
                    continue
                if post.platform == "tiktok" and zernio.tiktok_paused():
                    continue
                current = refresh(db, post, key)
                if not current or current.status != "processing":
                    retries.pop(identifier, None)
                    continue
        except (zernio.ZernioError, SQLAlchemyError, ValueError, TypeError, KeyError, AttributeError) as exc:
            # Never log a credential, raw provider payload, or a signed URL.
            logger.warning("Post status check deferred for %s (%s)", identifier, type(exc).__name__)
            delay = min(delay * 2, 600)
        else:
            delay = min(delay + 5, 120)
        retries[identifier] = (time.monotonic() + delay, delay)


async def follow_uploads(engine, publishing_key):
    retries = {}
    while True:
        try:
            await asyncio.to_thread(poll_pending, engine, publishing_key(), retries)
        except (SQLAlchemyError, OSError) as exc:
            logger.warning("Background status check deferred (%s)", type(exc).__name__)
        await asyncio.sleep(10)
