"""Reconcile saved receipts with the connected owners' current posts.

Publishing history supplies the platform IDs. Only the live account list
determines presence. Missing entries require a separate local confirmation.
"""

import re
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

import httpx
from fastapi import HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import update
from sqlmodel import Session, select

from app.models import (
    PlaylistLibrary,
    SocialPost,
    SocialVideo,
    YouTubeShort,
    YouTubeUpload,
)
from app.services import (
    local_credentials,
    playlist_library,
    playlist_scan,
    youtube_auth,
    youtube_upload,
    zernio,
)


class ConfirmRemoved(BaseModel):
    # YouTube uses the original video ID. Social receipts use the local
    # delivery ID so an old browser tab cannot unlock a later upload.
    ids: list[str] = Field(min_length=1, max_length=50)


@dataclass
class Entry:
    id: str
    platform: str
    account_id: str
    username: str
    format: str
    status: str = "unknown"
    url: str | None = None


def youtube_status(entries):
    if not entries:
        return
    parent = entries[0]
    try:
        token = youtube_auth.upload_token(parent.account_id)
        # Request the full video with each batch as an ownership/control check.
        for start in range(1, max(2, len(entries)), 49):
            batch = [parent, *entries[start : start + 49]]
            result = (
                httpx.get(
                    f"{youtube_upload.DATA}/videos",
                    headers={"Authorization": f"Bearer {token}"},
                    timeout=15,
                    params={
                        "part": "snippet,status",
                        "id": ",".join(row.id for row in batch),
                        "fields": "nextPageToken,items(id,snippet/channelId,status(privacyStatus,uploadStatus))",
                    },
                )
                .raise_for_status()
                .json()
            )
            if result.get("nextPageToken") or not isinstance(result["items"], list):
                return
            found = {item["id"]: item for item in result["items"]}
            if any(
                item["snippet"]["channelId"] != parent.account_id
                for item in found.values()
            ):
                return
            for row in batch:
                if row.id not in found:
                    if row is parent or parent.id in found:
                        row.status = "missing"
                    continue
                state = found[row.id]["status"]
                if state["uploadStatus"] == "processed" and state["privacyStatus"] in (
                    "private",
                    "unlisted",
                    "public",
                ):
                    row.status = (
                        "live"
                        if state["privacyStatus"] == "public"
                        else state["privacyStatus"]
                    )
    except (
        httpx.HTTPError,
        youtube_auth.YouTubeError,
        local_credentials.CredentialError,
        TypeError,
        KeyError,
        ValueError,
        AttributeError,
    ):
        return


def social_status(key, posts):
    if not posts or not key:
        return
    try:
        accounts = {
            (a["platform"], a["id"], a["username"]): a
            for a in zernio.accounts(key)
            if not a["reconnect"]
        }
    except (zernio.ZernioError, TypeError, KeyError, ValueError, AttributeError):
        return
    # Fetch each account only once, regardless of how many cuts were posted.
    feeds = {}
    for entry, remote, public in posts:
        account = accounts.get((entry.platform, entry.account_id, entry.username))
        if not account or not re.fullmatch(zernio.IDENTIFIER, remote or ""):
            continue
        if entry.platform == "tiktok" and zernio.tiktok_paused():
            continue
        try:
            if entry.account_id not in feeds:
                feeds[entry.account_id] = None
                feed = playlist_scan.history_page(
                    key, account, f"/accounts/{entry.account_id}/posts", strict=True
                )
                feeds[entry.account_id] = {
                    str(identifier): url for identifier, _, url in feed
                }
            feed = feeds[entry.account_id]
            if feed is None:
                continue
            data = zernio._request(key, "GET", f"/posts/{remote}")
            if data.get("id") != remote:
                continue
            matches = [
                p
                for p in data["platforms"]
                if p.get("platform") == entry.platform
                and p.get("accountId") == entry.account_id
            ]
            if (
                len(matches) != 1
                or matches[0].get("status", data.get("status")) != "published"
            ):
                continue
            identifier = str(matches[0].get("platformPostId") or "")
            if not identifier.isdecimal():
                continue
            if identifier in feed:
                entry.status, entry.url = "live", feed[identifier] or None
            elif public:
                entry.status = "missing"
        except (zernio.ZernioError, TypeError, KeyError, ValueError, AttributeError):
            continue


def receipts(db, assembly):
    parent = db.get(YouTubeUpload, assembly)
    youtube = []
    if parent and parent.video_id and parent.status == "completed":
        youtube.append(Entry(parent.video_id, "youtube", parent.channel_id, "", "full"))
        ids = set(
            db.exec(
                select(YouTubeShort.video_id).where(
                    YouTubeShort.assembly_id == assembly,
                    YouTubeShort.status == "completed",
                    YouTubeShort.channel_id == parent.channel_id,
                    YouTubeShort.video_id.is_not(None),
                )
            )
        )
        library = db.get(PlaylistLibrary, parent.channel_id)
        if library:
            song = playlist_library.groups(db, library).get(parent.video_id)
            if song:
                ids.update(
                    s["id"] for s in song["shorts"] if s.get("method") != "title"
                )
        youtube.extend(
            Entry(vid, "youtube", parent.channel_id, "", "short") for vid in sorted(ids)
        )
    posts = [
        (
            Entry(
                post.id,
                post.platform,
                post.account_id,
                post.username,
                "full" if source == "full" else "short",
            ),
            post.remote_id,
            post.linkable,
        )
        for post, source in db.exec(
            select(SocialPost, SocialVideo.source)
            .join(SocialVideo)
            .where(
                SocialVideo.assembly_id == assembly,
                SocialPost.status == "published",
            )
            .order_by(SocialPost.id)
        )
    ]
    return youtube, posts


def check(
    db: Session, assembly: int, key: str, confirmation: ConfirmRemoved | None = None
):
    youtube, posts = receipts(db, assembly)
    db.rollback()  # No database lock during remote reads.
    with ThreadPoolExecutor(max_workers=2) as pool:
        future = pool.submit(youtube_status, youtube)
        social_status(key, posts)
        future.result()
    entries = [*youtube, *(row for row, _, _ in posts)]
    if not confirmation:
        return entries
    wanted = set(confirmation.ids)
    missing = [row for row in entries if row.id in wanted and row.status == "missing"]
    if len(missing) != len(wanted):
        raise HTTPException(
            409,
            "A post is still present or could not be verified. Check live status again.",
        )
    # Serialize with publishing. Check the original account, format and ID again.
    db.execute(
        update(YouTubeUpload)
        .where(YouTubeUpload.assembly_id == assembly)
        .values(status=YouTubeUpload.status)
    )
    current, social = receipts(db, assembly)
    if [e.id for e in current] != [e.id for e in youtube] or [
        (e.id, e.account_id, e.username, remote, public) for e, remote, public in social
    ] != [
        (e.id, e.account_id, e.username, remote, public) for e, remote, public in posts
    ]:
        raise HTTPException(409, "Publishing history changed. Check live status again.")
    for row in missing:
        if row.platform != "youtube":
            playlist_library.mark_removed(db, assembly, row.id)
        else:
            if row.format != "short" or youtube[0].status not in (
                "live",
                "private",
                "unlisted",
            ):
                raise HTTPException(
                    409, "Check the original video on YouTube before replacing a Short."
                )
            playlist_library.archive_short(db, assembly, row.account_id, row.id)
    db.commit()
    return [row for row in entries if row.id not in wanted]
