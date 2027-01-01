"""Local playlist entries share the same review, export and receipt flow as Studio projects."""

from datetime import datetime
import json
from pathlib import Path
import re
import shutil
import tempfile
from typing import Literal
import uuid

from fastapi import HTTPException, UploadFile
from pydantic import BaseModel
from sqlalchemy import update
from sqlmodel import Session, select
from starlette.concurrency import run_in_threadpool

from app.config import settings
from app.models import (
    GenerationJob,
    PlaylistDecision,
    PlaylistLibrary,
    Project,
    SocialPost,
    SocialVideo,
    YouTubeShort,
    YouTubeUpload,
)
from app.services import media_files, playlist_scan, social_video, youtube_auth, youtube_shorts
from app.services.urls import to_storage_url


def channel():
    state = youtube_auth.status()
    if not state["channel"] or state["issue"]:
        raise HTTPException(409, "Connect your YouTube channel in Connections first.")
    return state["channel"]["id"]


def current(db, *, lock=False):
    key = channel()
    if lock:
        db.execute(
            update(PlaylistLibrary)
            .where(PlaylistLibrary.channel_id == key)
            .values(updated_at=PlaylistLibrary.updated_at)
        )
        db.expire_all()
    library = db.get(PlaylistLibrary, key)
    if not library:
        raise HTTPException(409, "Refresh the playlist first.")
    return library


def groups(db, library):
    # A playlist scan may predate a deletion. Keep the archived receipt and
    # local file without attaching that old video to the song again.
    removed = set(db.exec(select(YouTubeShort.removed_video_id).where(
        YouTubeShort.channel_id == library.channel_id, YouTubeShort.removed_video_id.is_not(None)
    )))
    items = [item for item in json.loads(library.items) if item["id"] not in removed]
    index = {x["id"]: x for x in items}
    # New Short descriptions point to the channel without embedding a URL.
    # An upload receipt is authoritative even when titles have been edited.
    for short, parent in db.exec(
        select(YouTubeShort.video_id, YouTubeShort.source_video_id)
        .where(YouTubeShort.channel_id == library.channel_id, YouTubeShort.video_id.is_not(None))
    ):
        if short in index and parent in index and short != parent:
            index[parent].pop("parent", None)
            index[parent].pop("method", None)
            index[short].update(parent=parent, method="receipt")
    for choice in db.exec(
        select(PlaylistDecision).where(
            PlaylistDecision.channel_id == library.channel_id, PlaylistDecision.slot == "pair"
        )
    ):
        if choice.video_id not in index or index[choice.video_id].get("method") == "receipt":
            continue
        clip = index[choice.video_id]
        if choice.value == "full":
            clip.pop("parent", None)
            clip.pop("method", None)
        elif choice.value in index and not index[choice.value].get("parent"):
            clip.update(parent=choice.value, method="confirmed")
    result = {x["id"]: dict(x, shorts=[]) for x in items if not x.get("parent")}
    for item in items:
        if item.get("parent") in result:
            result[item["parent"]]["shorts"].append(item)
    return result


def imported_path(db, job):
    receipt = db.get(YouTubeUpload, job.id)
    lib = db.get(PlaylistLibrary, receipt.channel_id) if receipt else None
    path = Path(job.result_path or "")
    if (
        not lib
        or job.status != "completed"
        or receipt.status != "completed"
        or receipt.video_id != job.external_id
        or job.project_id != lib.storage_project
        or not re.fullmatch(r"[a-f0-9]{32}\.mp4", path.name)
        or path.is_symlink()
        or path.parent != (Path(settings.storage_dir) / str(job.project_id)).resolve()
        or not media_files.storage_path_is_safe(str(path))
        or not path.is_file()
        or not path.stat().st_size
    ):
        raise HTTPException(409, "The library copy is missing or invalid.")
    return path


def sources(db, lib, export_path):
    found = {}
    for upload in db.exec(
        select(YouTubeUpload)
        .where(
            YouTubeUpload.channel_id == lib.channel_id,
            YouTubeUpload.video_id.is_not(None),
            YouTubeUpload.status == "completed",
        )
        .order_by(YouTubeUpload.assembly_id.desc())
    ):
        if upload.video_id in found:
            continue
        try:
            path = export_path(db, upload.assembly_id)
        except HTTPException:
            continue
        found[upload.video_id] = (db.get(GenerationJob, upload.assembly_id), path)
    return found


def storage(db, lib):
    if lib.storage_project is None:
        project = Project(name="YouTube library")
        db.add(project)
        db.flush()
        lib.storage_project = project.id
    folder = Path(settings.storage_dir).resolve() / str(lib.storage_project)
    if not media_files.storage_path_is_safe(str(folder)) or folder.is_symlink():
        raise HTTPException(409, "Invalid library location.")
    folder.mkdir(exist_ok=True, parents=True)
    return folder


def register(db, lib, item, path, provenance):
    job = GenerationJob(
        project_id=lib.storage_project,
        job_type="playlist",
        status="completed",
        provider="youtube",
        external_id=item["id"],
        result_path=str(path),
        cost_detail=provenance,
        completed_at=datetime.utcnow(),
    )
    db.add(job)
    db.flush()
    db.add(
        YouTubeUpload(
            assembly_id=job.id,
            video_id=item["id"],
            channel_id=lib.channel_id,
            title=item["title"],
            status="completed",
            progress=100,
            privacy=item["privacy"],
        )
    )


def match_exports(db, lib, export_path, copied):
    # Copy, don't mutate project uploads. Reassembly may overwrite an original filename.
    existing = sources(db, lib, export_path)
    items = list(groups(db, lib).values())
    names = [Path(i["filename"]).stem.casefold() for i in items]
    candidates = {}
    for job in db.exec(
        select(GenerationJob).where(
            GenerationJob.job_type == "assembly",
            GenerationJob.status == "completed",
            GenerationJob.id.not_in(select(YouTubeUpload.assembly_id)),
        )
    ):
        name = Path(job.result_path or "").stem.casefold().removesuffix("_final")
        if not name or names.count(name) != 1:
            continue
        try:
            path = export_path(db, job.id)
            candidates.setdefault(name, []).append(path)
        except HTTPException:
            continue
    for name, paths in candidates.items():
        item = items[names.index(name)]
        if (
            len(paths) != 1
            or item["id"] in existing
            or item.get("size")
            and item["size"] != paths[0].stat().st_size
        ):
            continue
        try:
            duration, _, _ = youtube_shorts.source_info(paths[0])
        except youtube_auth.YouTubeError:
            continue
        if abs(duration - item["duration"] * 1000) > 1250:
            continue
        target = storage(db, lib) / (uuid.uuid4().hex + ".mp4")
        copied.append(target)
        shutil.copyfile(paths[0], target)
        register(db, lib, item, target, "Matched " + paths[0].name + " by filename and duration")


def refresh(db, key, export_path):
    owner = channel()
    playlist, items, skipped = playlist_scan.scan(owner)
    old = db.get(PlaylistLibrary, owner)
    previous = json.loads(old.history) if old else []
    db.rollback()
    history = playlist_scan.history(key, items, previous)
    if owner != channel():
        raise HTTPException(409, "YouTube channel changed. Refresh again.")
    copied = []
    try:
        db.execute(
            update(PlaylistLibrary)
            .where(PlaylistLibrary.channel_id == owner)
            .values(updated_at=PlaylistLibrary.updated_at)
        )
        lib = db.get(PlaylistLibrary, owner) or PlaylistLibrary(channel_id=owner)
        lib.playlist_id, lib.title = playlist["id"], playlist["name"]
        lib.items, lib.history = json.dumps(items), json.dumps(history)
        lib.skipped, lib.updated_at = skipped, datetime.utcnow()
        db.add(lib)
        db.flush()
        # Respect later edits and privacy changes to library copies, without rewriting project history.
        index = {item["id"]: item for item in items}
        for upload in db.exec(
            select(YouTubeUpload)
            .join(GenerationJob)
            .where(YouTubeUpload.channel_id == owner, GenerationJob.job_type == "playlist")
        ):
            if upload.video_id in index:
                item = index[upload.video_id]
                upload.title, upload.privacy = item["title"], item["privacy"]
        match_exports(db, lib, export_path, copied)
        db.commit()
    except Exception:
        db.rollback()
        for path in copied:
            media_files.remove_storage_file(str(path))
        raise


def candidate(item, account):
    matches = account["matches"]
    return next((matches[v["id"]] for v in [item, *item["shorts"]] if v["id"] in matches), None)


def manual(db, lib, item, account, fmt):
    choice = db.get(PlaylistDecision, (lib.channel_id, item["id"], account["id"], fmt))
    if choice:
        return choice.value
    if candidate(item, account) is not None:
        return "review"
    return "unknown" if account["error"] else "unmatched"


def snapshot(db, export_path):
    lib = db.get(PlaylistLibrary, channel())
    if not lib:
        return None
    data = groups(db, lib)
    history = json.loads(lib.history)
    local = sources(db, lib, export_path)
    for item in data.values():
        entry = local.get(item["id"])
        posts = {}
        item.update(assembly=None, url=None, source=None, project_id=None, has_clip=False, short_activity=None)
        if entry:
            job, path = entry
            failed_covers = []
            if db.get(YouTubeUpload, job.id).thumbnail_error:
                failed_covers.append("full")
            item.update(
                assembly=job.id,
                project_id=job.project_id,
                # The same export can be opened from Projects, Open MP4 or the playlist.
                # Keep its saved choices independent of the last playlist refresh time.
                source_created_at=(db.get(Project, job.project_id).created_at if job.job_type == "assembly"
                                   else job.created_at).isoformat(),
                url=to_storage_url(str(path)),
                source=job.cost_detail if job.job_type == "playlist" else "Studio export",
            )
            for cut in db.exec(select(YouTubeShort).where(
                YouTubeShort.assembly_id == job.id, YouTubeShort.removed_video_id.is_(None)
            )):
                available = bool(cut.checksum and youtube_shorts.preview_path(path, cut.id).is_file())
                item["has_clip"] |= available
                if cut.status in ("rendering", "running"):
                    item["short_activity"] = cut.status
                if cut.video_id and cut.channel_id == lib.channel_id:
                    if cut.status == "completed" and cut.thumbnail_error and "short" not in failed_covers:
                        failed_covers.append("short")
                    clip = next((v for v in item["shorts"] if v["id"] == cut.video_id), None)
                    if not clip:
                        clip = dict(
                            id=cut.video_id, title=cut.title, duration=round((cut.end_ms - cut.start_ms) / 1000)
                        )
                        item["shorts"].append(clip)
                    clip.update(local=available, method="receipt")
            if failed_covers:
                item["thumbnail_errors"] = failed_covers
            for receipt, source in db.exec(
                select(SocialPost, SocialVideo.source)
                .join(SocialVideo, SocialVideo.id == SocialPost.video_id)
                .where(SocialVideo.assembly_id == job.id, SocialPost.status != "removed")
                .order_by(SocialPost.created_at.desc())
            ):
                key = (receipt.account_id, "full" if source == "full" else "short")
                if key not in posts or receipt.status == "published" or posts[key] == "failed":
                    posts[key] = receipt.status
        item["accounts"] = []
        for account in history:
            states = {}
            for fmt in ("full", "short"):
                state = posts.get((account["id"], fmt))
                if state in (None, "failed"):
                    decision = manual(db, lib, item, account, fmt)
                    state = decision if not state or decision != "unmatched" else state
                states[fmt] = state
            item["accounts"].append(
                dict(
                    id=account["id"],
                    platform=account["platform"],
                    username=account["username"],
                    candidate=candidate(item, account),
                    **states,
                )
            )
    return dict(
        title=lib.title,
        playlist_id=lib.playlist_id,
        channel_id=lib.channel_id,
        skipped=lib.skipped,
        updated=lib.updated_at.isoformat() + "Z",
        items=list(data.values()),
        media_origin=settings.public_base_url.rstrip("/"),
        accounts=[{k: v for k, v in a.items() if k != "matches"} for a in history],
    )


class Decision(BaseModel):
    account_id: str = ""
    slot: Literal["full", "short", "pair"]
    value: str


def decide(db, video_id, decision):
    lib = current(db, lock=True)
    songs = groups(db, lib)
    if decision.slot == "pair":
        valid = any(
            s["id"] == video_id
            and s["method"] in ("title", "confirmed")
            and decision.value in (item["id"], "full")
            for item in songs.values()
            for s in item["shorts"]
        )
        if (
            not valid
            or decision.account_id
            or db.exec(select(YouTubeShort).where(YouTubeShort.video_id == video_id)).first()
        ):
            raise HTTPException(409, "This pairing changed. Reload your library.")
    elif (
        video_id not in songs
        or decision.value not in ("posted", "missing", "reset")
        or not any(a["id"] == decision.account_id for a in json.loads(lib.history))
    ):
        raise HTTPException(409, "Review the song and destination again.")
    key = (lib.channel_id, video_id, decision.account_id, decision.slot)
    row = db.get(PlaylistDecision, key)
    if decision.value == "reset":
        if row:
            db.delete(row)
    else:
        db.merge(PlaylistDecision(channel_id=lib.channel_id, video_id=video_id, **decision.model_dump()))
    db.commit()


def archive_short(db: Session, assembly_id: int, owner: str, video_id: str):
    """Keep local media as history. Release the unique time range for a fresh cut."""
    db.execute(update(YouTubeShort).where(
        YouTubeShort.assembly_id == assembly_id, YouTubeShort.channel_id == owner,
        YouTubeShort.video_id == video_id, YouTubeShort.status == "completed",
    ).values(status="removed", removed_video_id=video_id, video_id=None, message=None))
    # This also handles a playlist link with no local Short MP4 attached.
    library = db.get(PlaylistLibrary, owner)
    if library:
        library.items = json.dumps([i for i in json.loads(library.items) if i["id"] != video_id])


def mark_removed(db: Session, assembly_id: int, post_id: str):
    """Record a manual deletion locally. A stale page cannot release a newer post."""
    changed = db.execute(update(SocialPost).where(
        SocialPost.id == post_id,
        SocialPost.status == "published",
        SocialPost.video_id.in_(select(SocialVideo.id).where(SocialVideo.assembly_id == assembly_id)),
    ).values(status="removed", message=None).execution_options(synchronize_session=False))
    if changed.rowcount != 1:
        raise HTTPException(409, "This post changed. Refresh the publishing history.")
    db.expire_all()
    post = db.get(SocialPost, post_id)
    video = db.get(SocialVideo, post.video_id)
    parent = db.get(YouTubeUpload, assembly_id)
    if parent and parent.video_id:
        # Zernio's cached captions can still match a manually deleted post.
        # Override the match for just this channel, song, account and format.
        db.merge(PlaylistDecision(
            channel_id=parent.channel_id, video_id=parent.video_id, account_id=post.account_id,
            slot="full" if video.source == "full" else "short", value="missing",
        ))


def guard(db, parent, account_id, fmt, *, playlist=False):
    if not parent or not parent.video_id:
        if playlist:
            raise HTTPException(409, "Review the full video in the playlist library.")
        return
    lib = db.get(PlaylistLibrary, parent.channel_id)
    song = groups(db, lib).get(parent.video_id) if lib else None
    if playlist and (not song or channel() != parent.channel_id):
        raise HTTPException(409, "The playlist changed. Review the current song.")
    if not song:
        return
    if playlist and not account_id:
        if (
            song["shorts"]
            or db.exec(
                select(YouTubeShort.id).where(
                    YouTubeShort.assembly_id == parent.assembly_id, YouTubeShort.video_id.is_not(None)
                )
            ).first()
        ):
            raise HTTPException(409, "This song already has a YouTube Short. Refresh your library.")
        return
    account = next((a for a in json.loads(lib.history) if a["id"] == account_id), None)
    if playlist and not account:
        raise HTTPException(409, "Check the account and refresh your library.")
    if account and manual(db, lib, song, account, fmt) in ("posted", "review", "unknown"):
        raise HTTPException(409, "This destination may already have the video. Check the playlist library.")
    if (
        playlist
        and db.exec(
            select(SocialPost.id)
            .join(SocialVideo)
            .where(
                SocialVideo.assembly_id == parent.assembly_id,
                SocialPost.account_id == account_id,
                SocialPost.status.not_in(("failed", "removed")),
                (SocialVideo.source == "full") if fmt == "full" else (SocialVideo.source != "full"),
            )
        ).first()
    ):
        raise HTTPException(409, "Already submitted for this song and format. Refresh your library.")


async def attach(db: Session, video_id: str, clip_id: str, upload: UploadFile, export_path):
    owner = channel()
    if not (upload.filename or "").lower().endswith(".mp4"):
        raise HTTPException(400, "Choose an MP4 file.")
    with tempfile.TemporaryDirectory() as temp:
        path = Path(temp) / "source.mp4"
        try:
            await media_files.save_upload_limited(upload, str(path), max_bytes=media_files.MAX_VIDEO_UPLOAD_BYTES)
        except media_files.MediaValidationError as exc:
            raise HTTPException(400, str(exc)) from None
        await run_in_threadpool(import_file, db, owner, video_id, clip_id, path, export_path)


def import_file(db, owner, video_id, clip_id, path, export_path):
    with path.open("rb") as stream:
        if stream.read(8)[4:] != b"ftyp":
            raise HTTPException(400, "Choose a playable MP4 video.")
    duration, width, height = youtube_shorts.source_info(path)
    lib = current(db, lock=True)
    item = groups(db, lib).get(video_id)
    if owner != lib.channel_id or not item:
        raise HTTPException(409, "Playlist changed. Review the song again.")
    entry = sources(db, lib, export_path).get(video_id)
    expected = item
    if clip_id:
        if not entry:
            raise HTTPException(409, "Attach the full video first.")
        expected = next((v for v in item["shorts"] if v["id"] == clip_id), None)
        if clip_id != "new" and (not expected or expected["method"] == "title"):
            raise HTTPException(409, "Confirm which Short belongs to this video first.")
        if not 1000 <= duration <= 180000 or width > height:
            raise HTTPException(400, "Choose a square or portrait clip of 1–180 seconds.")
        if clip_id == "new" and item["shorts"]:
            raise HTTPException(409, "Attach the matching YouTube Short using its file button.")
    elif entry:
        raise HTTPException(409, "This full video is already available.")
    if expected and abs(duration - expected["duration"] * 1000) > 1500:
        raise HTTPException(400, f"Wrong length. YouTube lists {expected['duration']} seconds for this video.")
    identifier = uuid.uuid4().hex
    if clip_id:
        job, export = entry
        if (
            expected
            and db.exec(
                select(YouTubeShort).where(YouTubeShort.assembly_id == job.id, YouTubeShort.video_id == clip_id)
            ).first()
        ):
            raise HTTPException(409, "This Short is already linked.")
        target = youtube_shorts.preview_path(export, identifier)
        target.parent.mkdir(exist_ok=True)
        ratio = min(youtube_shorts.HEIGHTS, key=lambda r: abs(1080 / youtube_shorts.HEIGHTS[r] - width / height))
        db.add(
            YouTubeShort(
                id=identifier,
                assembly_id=job.id,
                channel_id=owner,
                source_video_id=video_id,
                start_ms=0,
                end_ms=duration,
                focus=50,
                aspect_ratio=ratio,
                imported=True,
                title=(expected or item)["title"],
                video_id=clip_id if expected else None,
                privacy=expected["privacy"] if expected else "public",
                status="completed" if expected else "ready",
                progress=100,
                checksum=social_video.checksum(path),
            )
        )
    else:
        target = storage(db, lib) / (identifier + ".mp4")
        register(db, lib, item, target, "Attached MP4")
    try:
        db.flush()
        shutil.copyfile(path, target)
        db.commit()
    except Exception:
        db.rollback()
        media_files.remove_storage_file(str(target))
        raise
