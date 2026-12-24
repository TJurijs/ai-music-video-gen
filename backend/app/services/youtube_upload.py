"""Upload a server-selected export or Short. Never persist upload URLs or bearer tokens."""
import hashlib
from pathlib import Path
import re
import time
from urllib.parse import urlsplit
from typing import Literal

import httpx
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlmodel import Session

from app.models import YouTubeShort, YouTubeUpload
from app.services.youtube_auth import YouTubeError, upload_token


UPLOAD = "https://www.googleapis.com/upload/youtube/v3"
DATA = "https://youtube.googleapis.com/youtube/v3"
CHUNK = 4 * 1024 * 1024
UNCERTAIN = "Upload interrupted. Check YouTube Studio for a copy before retrying."


class Publish(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    channel_id: str = Field(min_length=1, max_length=128)
    title: str = Field(min_length=1, max_length=100)
    description: str = ""
    tags: list[str] = Field(default_factory=list)
    playlist_id: str | None = Field(default=None, pattern=r"^[a-zA-Z0-9_-]{1,128}$")
    privacy: Literal["private", "unlisted", "public"] = "private"
    made_for_kids: bool
    synthetic: bool
    confirmed: Literal[True]

    @model_validator(mode="after")
    def check_content(self):
        if any(c in self.title + self.description for c in "<>") or len(self.description.encode()) > 5000:
            raise ValueError("Invalid title or description")
        if any(not t or "," in t for t in self.tags):
            raise ValueError("Empty or invalid tag")
        if len(",".join(f'"{t}"' if " " in t else t for t in self.tags)) > 500:
            raise ValueError("Too many tags")
        return self

    def resource(self):
        return {
            "snippet": {"title": self.title, "description": self.description,
                        "tags": self.tags, "categoryId": "10"},
            "status": {"privacyStatus": self.privacy, "selfDeclaredMadeForKids": self.made_for_kids,
                       "containsSyntheticMedia": self.synthetic},
        }


def video_title(channel_id: str, video_id: str) -> str:
    """Read the current title, including changes made in YouTube Studio."""
    try:
        token = upload_token(channel_id)
        result = httpx.get(
            f"{DATA}/videos", headers={"Authorization": f"Bearer {token}"}, timeout=12,
            params={"part": "snippet", "id": video_id, "fields": "items(id,snippet(channelId,title))"},
        ).raise_for_status().json()
        for item in result.get("items", []):
            snippet = item["snippet"]
            if item["id"] == video_id and snippet["channelId"] == channel_id and snippet["title"]:
                return snippet["title"]
    except (httpx.HTTPError, KeyError, TypeError, ValueError):
        pass
    raise YouTubeError("Could not read the full video's title from YouTube.")


def playlists(channel_id: str) -> list[dict]:
    token = upload_token(channel_id)
    items = []
    params = {"part": "snippet,status", "mine": "true", "maxResults": 50,
              "fields": "nextPageToken,items(id,snippet(title,channelId),status/privacyStatus)"}
    try:
        with httpx.Client(headers={"Authorization": f"Bearer {token}"}, timeout=20) as client:
            while True:
                page = client.get(f"{DATA}/playlists", params=params).raise_for_status().json()
                for item in page.get("items", []):
                    if item["snippet"]["channelId"] == channel_id:
                        items.append({"id": item["id"], "name": item["snippet"]["title"],
                                      "privacy": item["status"]["privacyStatus"]})
                if not page.get("nextPageToken"):
                    return items
                params["pageToken"] = page["nextPageToken"]
    except (httpx.HTTPError, KeyError, ValueError):
        raise YouTubeError("Could not load playlists. Refresh before choosing a destination.") from None


def _check_playlist(client, meta: Publish):
    result = client.get(f"{DATA}/playlists", params={
        "part": "snippet", "id": meta.playlist_id, "fields": "items(id,snippet/channelId)",
    }).raise_for_status().json()
    if not any(item["id"] == meta.playlist_id and item["snippet"]["channelId"] == meta.channel_id
               for item in result.get("items", [])):
        raise YouTubeError("Playlist unavailable on this channel. Refresh and review your selection.")


def video_session(client, meta, size):
    result = client.post(
        f"{UPLOAD}/videos", params={"uploadType": "resumable", "part": "snippet,status",
                                    "notifySubscribers": "false"},
        headers={"X-Upload-Content-Type": "video/mp4", "X-Upload-Content-Length": str(size)},
        json=meta.resource(),
    )
    if result.is_error:
        if result.status_code == 401:
            raise YouTubeError("Google requires a new sign-in. Reconnect in Connections.")
        if result.status_code == 403:
            raise YouTubeError("YouTube refused the upload. Check channel permissions and API quota.")
        raise YouTubeError(f"YouTube rejected the upload request ({result.status_code}). Check your video details.")
    url = result.headers.get("location", "")
    parsed = urlsplit(url)
    if parsed.scheme != "https" or parsed.netloc not in ("www.googleapis.com", "youtube.googleapis.com"):
        raise YouTubeError("Google did not return a valid YouTube upload session.")
    return url


def transfer(client, url, file, size, progress):
    offset = 0
    retries = 0
    probe = False
    while offset < size:
        if probe:
            content, span = b"", f"bytes */{size}"
        else:
            file.seek(offset)
            content = file.read(CHUNK)
            if not content:
                raise YouTubeError(UNCERTAIN)
            span = f"bytes {offset}-{offset + len(content) - 1}/{size}"
        try:
            result = client.put(url, content=content, headers={
                "Content-Type": "video/mp4", "Content-Range": span,
            })
        except httpx.TransportError:
            result = None
        if result is None or result.status_code in (500, 502, 503, 504):
            if retries >= 3:
                raise YouTubeError(UNCERTAIN)
            time.sleep(2**retries)
            retries += 1
            # Query committed bytes on the SAME session, never start another video.
            probe = True
            continue
        if result.status_code in (200, 201):
            data = result.json()
            if not re.fullmatch(r"[\w-]{1,64}", data.get("id", ""), re.ASCII):
                raise YouTubeError(UNCERTAIN)
            return data
        if result.status_code != 308:
            raise YouTubeError(f"YouTube stopped the upload ({result.status_code}). {UNCERTAIN}")
        match = re.fullmatch(r"bytes=0-(\d+)", result.headers.get("range", ""))
        received = int(match[1]) + 1 if match else 0
        if received < offset or received > size or (received == offset and not probe):
            raise YouTubeError(UNCERTAIN)
        if received > offset:
            retries = 0
        offset, probe = received, False
        progress(min(99, 100 * offset // size))
    raise YouTubeError(UNCERTAIN)


def upload(engine, assembly_id: int, path: Path, meta: Publish, thumbnail: tuple[str, bytes] | None,
           *, short_id: str | None = None):
    def save(**fields):
        with Session(engine) as db:
            row = db.get(YouTubeShort, short_id) if short_id else db.get(YouTubeUpload, assembly_id)
            if not row or row.assembly_id != assembly_id or row.status != "running":
                raise YouTubeError("Upload is no longer active.")
            for key, value in fields.items():
                setattr(row, key, value)
            db.add(row)
            db.commit()

    try:
        token = upload_token(meta.channel_id)
        with httpx.Client(headers={"Authorization": f"Bearer {token}"}, timeout=90) as client:
            if meta.playlist_id:
                try:
                    _check_playlist(client, meta)
                except (httpx.HTTPError, KeyError, ValueError):
                    raise YouTubeError("Could not verify the selected playlist. Upload has not started.") from None
            with path.open("rb") as file:
                if short_id:
                    with Session(engine) as db:
                        short = db.get(YouTubeShort, short_id)
                        if (not short or short.status != "running" or short.assembly_id != assembly_id
                                or short.channel_id != meta.channel_id
                                or hashlib.file_digest(file, "sha256").hexdigest() != short.checksum):
                            raise YouTubeError("The preview changed. Prepare and review the Short again.")
                size = file.seek(0, 2)
                url = video_session(client, meta, size)
                result = transfer(client, url, file, size, lambda pct: save(progress=pct))
            video_id = result["id"]
            visibility = result.get("status", {}).get("privacyStatus", "unknown")
            save(video_id=video_id, privacy=visibility, progress=100)
            warnings = []
            if visibility != meta.privacy:
                warnings.append("Check visibility in YouTube Studio. It differs from your selection.")
            if meta.playlist_id and visibility == meta.privacy:
                try:
                    client.post(f"{DATA}/playlistItems", params={"part": "snippet"}, json={"snippet": {
                        "playlistId": meta.playlist_id, "resourceId": {"kind": "youtube#video", "videoId": video_id},
                    }}).raise_for_status()
                except httpx.HTTPError:
                    warnings.append("Video uploaded. Check playlist membership in YouTube Studio.")
            elif meta.playlist_id:
                warnings.append("Playlist skipped until you review visibility.")
            if thumbnail:
                try:
                    mime, data = thumbnail
                    client.post(f"{UPLOAD}/thumbnails/set", params={"videoId": video_id, "uploadType": "media"},
                                headers={"Content-Type": mime}, content=data).raise_for_status()
                except httpx.HTTPError:
                    warnings.append("Video uploaded. Set the thumbnail manually in YouTube Studio.")
            save(status="completed", message=" ".join(warnings) or None)
    except YouTubeError as exc:
        save(status="failed", message=str(exc))
    except Exception:
        # HTTP exceptions may contain a private session URL.
        save(status="failed", message=UNCERTAIN)
