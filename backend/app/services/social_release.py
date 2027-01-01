"""Reserve a reviewed release together and deliver it using the individual uploaders."""
from dataclasses import dataclass
from pathlib import Path
import time
from typing import Literal
import uuid

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import update
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, select

from app.models import GenerationJob, SocialPost, SocialVideo, YouTubeShort, YouTubeUpload
from app.services import social_video, youtube_auth, youtube_shorts, youtube_upload, zernio
from app.services import playlist_library, social_status

LINK = "{youtube}"
BASE = youtube_shorts.WATCH_URL
CLIP = r"^[a-f0-9]{32}$"
LINK_CHECKS = 26


class Delivery(zernio.Publish):
    video_id: str = Field(pattern=CLIP)
    version: str = Field(pattern=r"^[a-f0-9]{16}$")
    format: Literal["full", "short"]


class Release(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    full: youtube_upload.Publish | None = None
    short: youtube_shorts.PublishShort | None = None
    clip_id: str | None = Field(default=None, pattern=CLIP)
    parent_id: str | None = Field(default=None, pattern=r"^[a-zA-Z0-9_-]{1,64}$")
    playlist_video: str | None = Field(default=None, pattern=r"^[a-zA-Z0-9_-]{11}$")
    posts: list[Delivery] = Field(default_factory=list, max_length=4)
    confirmed: Literal[True]
    previewed: Literal[True]

    @property
    def needs_link(self):
        return bool(self.short or any(LINK in p.caption for p in self.posts))

    @model_validator(mode="after")
    def check_selection(self):
        if not (self.full or self.short or self.posts):
            raise ValueError("Empty release")
        if self.full and self.parent_id:
            raise ValueError("A new video cannot also have an existing link")
        if (self.short or any(p.format == "short" for p in self.posts)) and not self.clip_id:
            raise ValueError("No clip")
        if self.full and self.short and self.full.channel_id != self.short.channel_id:
            raise ValueError("Choose one YouTube channel")
        if self.needs_link and (self.full.privacy != "public" if self.full else not self.parent_id):
            raise ValueError("A public full video is required for links")
        if self.short:
            self.short.metadata(public_video_id=self.parent_id)
        if len({(p.platform, p.format) for p in self.posts}) != len(self.posts):
            raise ValueError("Duplicate destination")
        for p in self.posts:
            if zernio.FULL_POST in p.caption:
                if p.format != "short" or not any(
                    q.format == "full" and q.platform == p.platform and q.account_id == p.account_id
                    and q.username == p.username and q.linkable for q in self.posts
                ):
                    raise ValueError("Select the public full video on the same account")
            expanded = p.caption.replace(LINK, BASE + ("x" * 64))
            if len(expanded.replace(zernio.FULL_POST, "x" * zernio.MAX_POST_LINK)) > 2200:
                raise ValueError("Leave room for the full video URL")
        return self


def preflight(data: Release, key: str):
    for post in data.posts:
        zernio.require_enabled(post.platform)
    yt = data.full or data.short
    if yt:
        status = youtube_auth.status()
        if status["issue"] or (status["channel"] or {}).get("id") != yt.channel_id:
            raise HTTPException(409, "Reconnect the selected YouTube channel.")
        playlists = {v.playlist_id for v in (data.full, data.short) if v and v.playlist_id}
        if playlists and (not status["playlist_access"] or
                          not playlists.issubset({p["id"] for p in youtube_upload.playlists(yt.channel_id)})):
            raise HTTPException(409, "Review the YouTube playlist before publishing.")
    if not data.posts:
        return {}
    accounts = {(a["platform"], a["id"], a["username"]) for a in zernio.accounts(key) if not a["reconnect"]}
    limits = {}
    for post in data.posts:
        if (post.platform, post.account_id, post.username) not in accounts:
            raise HTTPException(409, "A destination changed. Refresh your connected accounts.")
        pair = post.platform, post.account_id
        if pair not in limits:
            limits[pair] = zernio.limits(key, post.account_id, post.platform)
    return limits


@dataclass(frozen=True)
class Task:
    post_id: str
    path: Path
    destination: dict
    parent_post_id: str | None = None
    cover: zernio.Cover | None = None


def reserve(db: Session, assembly_id: int, export: Path, data: Release, limits: dict, covers: dict | None = None):
    """Claim every selected item or none. No remote writes until these rows commit."""
    tasks = []
    try:
        # Serialize with reassembly, individual uploads and changes in other tabs.
        db.execute(update(GenerationJob).where(GenerationJob.id == assembly_id).values(status=GenerationJob.status))
        for pair, info in limits.items():
            needed = sum((p.platform, p.account_id) == pair for p in data.posts)
            limits[pair] = social_status.check_slots(db, *pair, info, needed)
        parent = db.get(YouTubeUpload, assembly_id)
        if data.playlist_video:
            if not parent or parent.video_id != data.playlist_video or data.full:
                raise HTTPException(409, "The library video changed. Refresh your selection.")
            if data.short:
                playlist_library.guard(db, parent, None, "short", playlist=True)
        if data.full:
            values = dict(channel_id=data.full.channel_id, title=data.full.title, privacy=data.full.privacy,
                          status="running", progress=0, message=None)
            claim = insert(YouTubeUpload).values(assembly_id=assembly_id, **values).on_conflict_do_update(
                index_elements=["assembly_id"], set_=values,
                where=(YouTubeUpload.status == "failed") & YouTubeUpload.video_id.is_(None),
            )
            if db.execute(claim).rowcount != 1:
                raise HTTPException(409, "Full video already submitted. Refresh the selection.")
        elif data.needs_link:
            if (not parent or parent.status != "completed" or parent.privacy != "public"
                    or parent.video_id != data.parent_id or data.short and parent.channel_id != data.short.channel_id):
                raise HTTPException(409, "Review the public YouTube video and channel before sharing its link.")
        if data.clip_id and db.exec(select(YouTubeShort.id).where(
            YouTubeShort.id == data.clip_id, YouTubeShort.status == "removed"
        )).first():
            raise HTTPException(409, "That Short was removed. Select a new cut.")
        if data.short:
            clip = db.get(YouTubeShort, data.clip_id)
            if (not clip or clip.assembly_id != assembly_id or not clip.checksum or clip.video_id
                    or clip.status not in ("ready", "failed") or not youtube_shorts.preview_path(export, clip.id).is_file()
                    or (clip.source_video_id, clip.channel_id) not in (("", ""), ("", data.short.channel_id),
                                                                      (data.parent_id, data.short.channel_id))):
                raise HTTPException(409, "The selected Short changed or has already been sent.")
            clip.status, clip.progress, clip.message = "running", 0, None
            clip.title, clip.channel_id = data.short.title, data.short.channel_id
            clip.source_video_id = data.parent_id or ""
        # A teaser depends on the exact full post in this request, regardless
        # of selection order. Never use a matching title or a previous account.
        originals = {}
        for post in sorted(data.posts, key=lambda p: p.format == "short"):
            playlist_library.guard(db, parent, post.account_id, post.format, playlist=bool(data.playlist_video))
            video = db.get(SocialVideo, post.video_id)
            if (not video or video.assembly_id != assembly_id or video.status != "ready"
                    or video.source != ("full" if post.format == "full" else data.clip_id)
                    or not video.checksum or video.checksum[:16] != post.version):
                raise HTTPException(409, "A preview changed. Review it again.")
            path = social_video.path_for(export, video.id)
            if not social_video.intact(video, path):
                raise HTTPException(409, "A preview is missing. Prepare and review it again.")
            destination = post.destination(limits[post.platform, post.account_id], video.duration_ms, video.size,
                                           full=video.source == "full")
            cover = (covers or {}).get(post.format)
            # Social renders can differ from their source by up to 125 ms.
            if cover and cover.frame_ms is not None and cover.frame_ms >= video.duration_ms + 125:
                raise HTTPException(400, "The thumbnail is outside the clip. Choose a new frame.")
            pair = post.platform, post.account_id
            # A profile invitation still needs its full post, even when no
            # permalink is pasted into the caption. Wait for publication only.
            profile = (post.format == "short" and "Full video on my profile" in post.caption
                       and pair in originals)
            dependency = originals[pair] if zernio.FULL_POST in post.caption or profile else None
            row = SocialPost(id=str(uuid.uuid4()), video_id=video.id, platform=post.platform, account_id=post.account_id,
                             username=post.username, caption=post.caption, linkable=post.linkable, status="uploading",
                             message="Waiting for the full video" if dependency else "Waiting in release")
            if post.format == "full":
                originals[pair] = row.id
            db.add(row)
            tasks.append(Task(row.id, path, destination, dependency, cover))
        db.flush()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "A selected post is already submitted or in progress. Refresh the selection.") from None
    return tasks


def deliver_teasers(engine, waiting: list[Task], key: str):
    """Some platforms report 'published' minutes before the public URL is ready.

    Only poll the existing receipt. A failure on one platform must not cause
    another submission or prevent other platforms from finishing.
    """
    for attempt in range(LINK_CHECKS):
        if not waiting:
            return
        if attempt:
            time.sleep(12)
        for task in waiting.copy():
            with Session(engine) as db:
                row = db.get(SocialPost, task.post_id)
                full = db.get(SocialPost, task.parent_post_id)
                if not row or row.status != "uploading":
                    waiting.remove(task)
                    continue
                if (not full or full.status not in ("processing", "published") or
                        (row.platform, row.account_id, row.username) != (full.platform, full.account_id, full.username)
                        or row.platform == "tiktok" and zernio.tiktok_paused()):
                    waiting.remove(task)
                    continue
                needs_url = zernio.FULL_POST in row.caption
                if full.remote_id and (full.status == "processing" or (needs_url and not zernio.post_link(full))):
                    try:
                        full = social_status.refresh(db, full, key)
                    except zernio.ZernioError:
                        continue
                    if not full or row.status != "uploading":
                        waiting.remove(task)
                        continue
                url = zernio.post_link(full)
                if full.status != "published" or (needs_url and not url):
                    if full.status not in ("processing", "published") or not full.remote_id:
                        waiting.remove(task)
                    continue
                row.caption, row.message = row.caption.replace(zernio.FULL_POST, url or ""), None
                db.commit()
            waiting.remove(task)
            social_video.send(engine, task.post_id, key, task.path, task.destination, task.cover)


def deliver(engine, assembly_id: int, export: Path, data: Release, tasks: list[Task], image, key: str, short_image=None):
    """Continue after the browser closes. Never replay a request with an uncertain result."""
    pending = {t.post_id for t in tasks}
    try:
        if data.full:
            youtube_upload.upload(engine, assembly_id, export, data.full, image)
        public_video_id = None
        if data.needs_link:
            with Session(engine) as db:
                parent = db.get(YouTubeUpload, assembly_id)
                if (parent and parent.status == "completed" and parent.video_id and parent.privacy == "public"
                        and (not data.parent_id or parent.video_id == data.parent_id)
                        and (not data.short or parent.channel_id == data.short.channel_id)):
                    public_video_id = parent.video_id
                    if data.short:
                        clip = db.get(YouTubeShort, data.clip_id)
                        clip.source_video_id = public_video_id
                        db.commit()
            if data.short and public_video_id:
                youtube_upload.upload(engine, assembly_id, youtube_shorts.preview_path(export, data.clip_id),
                                      data.short.metadata(public_video_id=public_video_id), short_image, short_id=data.clip_id)
        link = BASE + public_video_id if public_video_id else ""
        waiting = []
        for task in tasks:
            with Session(engine) as db:
                row = db.get(SocialPost, task.post_id)
                if not row or row.status != "uploading" or (LINK in row.caption and not link):
                    continue
                row.caption = row.caption.replace(LINK, link)
                if task.parent_post_id:
                    db.commit()
                    waiting.append(task)
                    continue
                row.message = None
                db.commit()
            social_video.send(engine, task.post_id, key, task.path, task.destination, task.cover)
            pending.remove(task.post_id)
        deliver_teasers(engine, waiting, key)
    finally:
        # Do not silently leave a dependent item uploading when the public link never arrived.
        with Session(engine) as db:
            reason = "Not sent. Check the full YouTube upload and its visibility before retrying."
            if data.short:
                clip = db.get(YouTubeShort, data.clip_id)
                if clip and clip.status == "running" and not clip.video_id:
                    clip.status, clip.message = "failed", reason
                    if not clip.source_video_id:
                        clip.channel_id = ""
            for post_id in pending:
                post = db.get(SocialPost, post_id)
                if post and post.status == "uploading":
                    post.status, post.message = "failed", reason if LINK in post.caption else "Transfer interrupted."
                    if any(task.post_id == post_id and task.parent_post_id for task in tasks) and LINK not in post.caption:
                        post.message = "Short not sent. Check the full post before retrying only the Short."
            db.commit()
