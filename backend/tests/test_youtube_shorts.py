"""Use real local clips and a fake YouTube endpoint. No external uploads."""

import hashlib
from datetime import datetime, timezone
import json
from pathlib import Path
import shutil
import subprocess

from fastapi import BackgroundTasks, HTTPException
import httpx
import pytest
from sqlmodel import Session

from app.config import settings
from app.models import GenerationJob, PendingShortThumbnail, YouTubeShort, YouTubeUpload
from app.routers.generation import trigger_assembly
from app.routers.projects import delete_project
from app.services import (
    local_credentials as vault,
    youtube_shorts,
    youtube_thumbnails,
    youtube_upload as yt,
)
from test_connections import ui as ui, prepared as prepared, CHANNEL


BASE = "/youtube/exports/1/shorts"
CUT = {"start_ms": 400, "end_ms": 1500, "focus": 30}
PUBLISH = {
    "title": "Песня",
    "playlist_id": "PLmusic",
    "confirmed": True,
    "channel_id": CHANNEL["id"],
    "tags": ["AI music", "song"],
}


@pytest.mark.parametrize("privacy", ["public", "unlisted", "private"])
def test_only_public_originals_are_advertised_on_the_channel(privacy, monkeypatch):
    from app.routers import connections

    monkeypatch.setattr(connections.youtube_auth, "status", lambda: {
        "channel": CHANNEL, "issue": None, "playlist_access": True,
    })
    parent = YouTubeUpload(assembly_id=1, channel_id=CHANNEL["id"], video_id="full-id",
                           privacy=privacy, status="completed")
    meta = connections.short_metadata(parent, youtube_shorts.PublishShort(**PUBLISH))
    expected = "Full video on my channel\nhttps://www.youtube.com/watch?v=full-id"
    assert meta.description == (expected if privacy == "public" else "")
    tags = "#AIMusic #MusicVideo #Поэзия #Песня #Jazz"
    tagged = connections.short_metadata(parent, youtube_shorts.PublishShort(**PUBLISH, hashtags=tags))
    assert tagged.description == (expected + "\n\n" + tags if privacy == "public" else tags)
    assert tagged.tags == PUBLISH["tags"]


@pytest.mark.parametrize("line", ["#a #b #c #d #e #f", "#tag\nhttps://example.com", "#bad!"])
def test_short_hashtags_reject_extra_tags_and_non_tags(line):
    with pytest.raises(ValueError):
        youtube_shorts.PublishShort(**PUBLISH, hashtags=line)


@pytest.fixture
def uploaded(prepared, test_engine):
    with Session(test_engine) as db:
        db.add(
            YouTubeUpload(
                assembly_id=1,
                channel_id=CHANNEL["id"],
                status="completed",
                progress=100,
                privacy="public",
                video_id="full-id",
            )
        )
        db.commit()
    return prepared


@pytest.fixture
def source(uploaded):
    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        pytest.skip("ffmpeg required")
    file = Path(settings.storage_dir) / "1/final.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=s=640x360:r=24:d=3",
            "-f",
            "lavfi",
            "-i",
            "anullsrc=r=44100:cl=stereo:d=3",
            "-c:v",
            "libx264",
            "-c:a",
            "aac",
            str(file),
        ],
        capture_output=True,
        check=True,
        timeout=30,
    )
    return file


def permission():
    vault.write(
        vault.GRANT,
        {"channel": CHANNEL, "refresh_token": "fake", "playlist_access": True},
    )


def test_requires_published_current_full_video(prepared, test_engine):
    assert prepared.post(BASE, json=CUT).status_code == 400
    with Session(test_engine) as db:
        db.add(
            YouTubeUpload(
                assembly_id=1,
                channel_id=CHANNEL["id"],
                status="completed",
                privacy="public",
                video_id="full-id",
            )
        )
        db.add(GenerationJob(id=2, project_id=1, job_type="assembly", status="running"))
        db.commit()
    assert prepared.post(BASE, json=CUT).status_code == 409


@pytest.mark.parametrize(
    "changes",
    [
        {"start_ms": -1},
        {"end_ms": 300},
        {"end_ms": 180401},
        {"focus": 101},
        {"aspect_ratio": "16:9"},
        {"aspect_ratio": "9:16,scale=1:1"},
        {"path": "/tmp/file"},
        {"start_ms": 20.25},
        {"end_ms": 400},
    ],
)
def test_bad_trim_is_rejected(uploaded, changes):
    assert uploaded.post(BASE, json={**CUT, **changes}).status_code == 422
    assert uploaded.get(BASE).json() == []


def test_current_video_title_for_legacy_upload(uploaded, monkeypatch):
    title = "Песня — Artist | Official video"
    snippet = {"channelId": CHANNEL["id"], "title": title}

    def get(url, *, params, **kwargs):
        assert url == yt.DATA + "/videos" and params["id"] == "full-id"
        return httpx.Response(200, request=httpx.Request("GET", url),
                              json={"items": [{"id": "full-id", "snippet": snippet}]})

    monkeypatch.setattr(yt, "upload_token", lambda _: "fake")
    monkeypatch.setattr(yt.httpx, "get", get)
    path = "/youtube/exports/1/title"
    assert uploaded.get(path).json() == {"title": title}
    snippet.update(tags=["English poetry", "jazz"], defaultAudioLanguage="en-GB",
                   description="First line\nPoem by: Jane Doe\nMore text")
    assert uploaded.get(path).json() == {
        "title": title, "topics": ["English poetry", "jazz"], "language": "en-GB",
        "credit": "Poem by: Jane Doe",
    }
    snippet["channelId"] = "different"
    assert uploaded.get(path).status_code == 400


@pytest.mark.parametrize("ratio,height", [("3:4", 1440), ("4:5", 1350), ("1:1", 1080)])
def test_framing_applies_to_preview_and_reopens(uploaded, source, ratio, height):
    cut = {**CUT, "aspect_ratio": ratio, "focus": 90}
    assert uploaded.post(BASE, json=cut).status_code == 202
    (row,) = uploaded.get(BASE).json()
    assert all(row[k] == v for k, v in cut.items())
    assert youtube_shorts.source_info(youtube_shorts.preview_path(source, row["id"]))[1:] == (1080, height)


def test_direct_upload_checks_confirmation_channel_playlist_and_duplicate(uploaded, source, monkeypatch):
    url = BASE + "/publish"
    cut = {**CUT, "aspect_ratio": "4:5", "focus": 70}
    payload = {"cut": cut, "data": PUBLISH}
    assert uploaded.post(url, json=payload).status_code == 409
    permission()
    for fields, code in [({"confirmed": False}, 422), ({"channel_id": "wrong"}, 409),
                         ({"playlist_id": ""}, 422), ({"tags": [","]}, 400)]:
        assert uploaded.post(url, json={**payload, "data": {**PUBLISH, **fields}}).status_code == code
    assert uploaded.get(BASE).json() == []
    sent = []

    def respond(request):
        if request.url.path.endswith("/playlists"):
            return httpx.Response(200, json={"items": [
                {"id": "PLmusic", "snippet": {"channelId": CHANNEL["id"]}}
            ]})
        if request.url.path.endswith("/videos"):
            snippet = json.loads(request.content)["snippet"]
            assert snippet["title"] == PUBLISH["title"]
            assert snippet["description"] == "Full video on my channel\nhttps://www.youtube.com/watch?v=full-id"
            return httpx.Response(200, headers={"Location": yt.UPLOAD + "/session"})
        if request.url.path.endswith("/session"):
            sent.append(request.content)
            return httpx.Response(201, json={"id": "short-id", "status": {"privacyStatus": "public"}})
        assert request.url.path.endswith("/playlistItems")
        return httpx.Response(200)

    client = httpx.Client
    monkeypatch.setattr(yt, "upload_token", lambda _: "fake")
    monkeypatch.setattr(yt.httpx, "Client", lambda **kw: client(transport=httpx.MockTransport(respond), **kw))
    result = uploaded.post(url, json=payload)
    assert result.status_code == 202
    (row,) = uploaded.get(BASE).json()
    assert row["id"] == result.json()["id"] and row["status"] == "completed"
    assert row["title"] == PUBLISH["title"] and row["video_id"] == "short-id"
    file = youtube_shorts.preview_path(source, row["id"])
    assert youtube_shorts.source_info(file)[1:] == (1080, 1350)
    assert uploaded.post(url, json=payload).status_code == 409
    assert sent == [file.read_bytes()]
    assert len(uploaded.get(BASE).json()) == 1


@pytest.mark.parametrize("outcome", ["succeeded", "denied", "limited", "removed", "wrong_channel"])
def test_short_thumbnail_waits_for_processing_and_never_resends_video(
    uploaded, source, test_engine, monkeypatch, outcome
):
    permission()
    short_id = uploaded.post(BASE, json=CUT).json()["id"]
    calls = []
    image = b"\xff\xd8\xffselected"
    def respond(request):
        path = request.url.path.split("/")[-1]
        calls.append((request.method, path))
        if path == "playlists":
            return httpx.Response(200, json={"items": [
                {"id": "PLmusic", "snippet": {"channelId": CHANNEL["id"]}}
            ]})
        if path == "videos" and request.method == "POST":
            return httpx.Response(200, headers={"Location": yt.UPLOAD + "/session"})
        if path == "session":
            return httpx.Response(201, json={"id": "short-id", "status": {"privacyStatus": "public"}})
        if path == "playlistItems":
            return httpx.Response(200)
        assert request.url.params.get("id") == "short-id" or request.url.params.get("videoId") == "short-id"
        if path == "videos":
            assert request.url.params["part"] == "snippet,processingDetails"
            first = calls.count(("GET", "videos")) == 1
            channel = "other" if outcome == "wrong_channel" and not first else CHANNEL["id"]
            return httpx.Response(200, json={"items": [{
                "id": "short-id", "snippet": {"channelId": channel},
                "processingDetails": {"processingStatus": "processing" if first else "succeeded"},
            }]})
        assert path == "set" and request.content == image and request.headers["Content-Type"] == "image/jpeg"
        if outcome == "limited":
            return httpx.Response(429, json={"error": {"errors": [{"reason": "uploadRateLimitExceeded"}]}})
        return httpx.Response(403 if outcome == "denied" else 200)

    client = httpx.Client
    monkeypatch.setattr(yt, "upload_token", lambda _: "fake")
    monkeypatch.setattr(yt.httpx, "Client", lambda **kw: client(transport=httpx.MockTransport(respond), **kw))
    result = uploaded.post(f"{BASE}/{short_id}/publish-with-thumbnail",
                           data={"metadata": json.dumps(PUBLISH)}, files={"thumbnail": ("short.jpg", image)})
    assert result.status_code == 202
    row, = uploaded.get(BASE).json()
    assert row["thumbnail_pending"] and row["status"] == "completed" and not row["message"]
    youtube_thumbnails.poll_pending(test_engine)
    assert calls[-1] == ("GET", "videos") and ("POST", "set") not in calls
    with Session(test_engine) as db:
        db.get(PendingShortThumbnail, short_id).check_after = 0
        if outcome == "removed":
            db.get(YouTubeShort, short_id).status = "removed"
        db.commit()
    youtube_thumbnails.poll_pending(test_engine)
    youtube_thumbnails.poll_pending(test_engine)
    row, = uploaded.get(BASE).json()
    assert row["thumbnail_pending"] is False
    assert calls.count(("POST", "videos")) == 1 and calls.count(("PUT", "session")) == 1
    assert calls.count(("POST", "set")) == int(outcome in ("succeeded", "denied", "limited"))
    assert row["status"] == ("removed" if outcome == "removed" else "completed")
    assert bool(row["message"]) == (outcome in ("wrong_channel", "denied", "limited"))
    if outcome == "limited":
        assert row["thumbnail_error"] == yt.THUMBNAIL_LIMIT
        assert row["failed_thumbnail_hash"] == hashlib.sha256(image).hexdigest()
        assert uploaded.get("/youtube/exports/1").json()["thumbnail_error"] is None
        assert uploaded.get("/youtube/thumbnail-limit", params={"channel_id": CHANNEL["id"]}).json()["source"] == "estimate"


@pytest.mark.parametrize("failure", ["limited", "timeout", "denied", "invalid", "quota"])
def test_full_cover_failure_and_manual_retry(uploaded, test_engine, monkeypatch, failure):
    path = "/youtube/exports/1"
    image = b"\xff\xd8\xffselected"
    requests = []
    with Session(test_engine) as db:
        db.get(YouTubeUpload, 1).message = "Check playlist membership."
        db.commit()

    def respond(request):
        if request.method == "GET":
            return httpx.Response(200, json={"items": [{"id": "full-id", "snippet": {"channelId": CHANNEL["id"]}}]})
        assert request.url.path.endswith("/thumbnails/set") and request.url.params["videoId"] == "full-id"
        requests.append(request.content)
        if len(requests) > 1:
            return httpx.Response(200, json={})
        if failure == "timeout":
            raise httpx.ReadTimeout("private detail")
        if failure == "denied":
            return httpx.Response(403, text="private detail")
        code, reason = {"limited": (429, "uploadRateLimitExceeded"), "quota": (403, "quotaExceeded"),
                        "invalid": (400, "invalidImage")}[failure]
        return httpx.Response(code, json={"error": {"errors": [{"reason": reason}], "message": "private detail"}})

    client = httpx.Client
    monkeypatch.setattr(yt, "upload_token", lambda _: "fake")
    monkeypatch.setattr(yt.httpx, "Client", lambda **kw: client(transport=httpx.MockTransport(respond), **kw))
    data = {"video_id": "full-id", "channel_id": CHANNEL["id"]}
    files = {"thumbnail": ("thumb.jpg", image)}
    response = uploaded.post(path + "/thumbnail", data=data, files=files)
    code, detail = {"limited": (429, yt.THUMBNAIL_LIMIT), "timeout": (502, yt.THUMBNAIL_UNCONFIRMED),
                    "denied": (403, "permissions"), "invalid": (400, "JPEG"), "quota": (429, "quota")}[failure]
    assert response.status_code == code and detail in response.json()["detail"]
    row = uploaded.get(path).json()
    assert row["thumbnail_error"] == response.json()["detail"] and "private detail" not in str(row)
    assert row["status"] == "completed" and row["video_id"] == "full-id"
    assert row["failed_thumbnail_hash"] == hashlib.sha256(image).hexdigest()
    assert requests == [image]
    limits = "/youtube/thumbnail-limit?channel_id=" + CHANNEL["id"]
    hint = uploaded.get(limits).json()
    if failure == "limited":
        assert hint["source"] == "estimate"
        assert datetime.fromisoformat(hint["retry_at"]).timestamp() == pytest.approx(yt.time.time()+86400, abs=5)
        assert uploaded.get("/youtube/thumbnail-limit?channel_id=other").status_code == 409
    else:
        assert hint is None
    assert uploaded.post(path + "/thumbnail", data=data, files=files).status_code == 204
    assert uploaded.get(limits).json() is None
    row = uploaded.get(path).json()
    assert row["thumbnail_error"] is None and row["failed_thumbnail_hash"] is None
    assert row["message"] == "Check playlist membership."
    assert requests == [image, image]


def test_retry_guidance_honours_youtube_headers_and_distinguishes_channel_and_api_limits(monkeypatch):
    now = datetime(2026, 12, 28, 1, 0, tzinfo=timezone.utc).timestamp()
    monkeypatch.setattr(yt.time, "time", lambda: now)

    def failure(reason, value=""):
        return yt.thumbnail_failure(httpx.Response(429, headers={"Retry-After": value},
                                    json={"error": {"errors": [{"reason": reason}]}}))

    assert failure("uploadRateLimitExceeded", "120").retry_at == now + 120
    assert failure("rateLimitExceeded", "Mon, 28 Dec 2026 01:10:00 GMT").retry_at == now + 600
    assert failure("uploadRateLimitExceeded", "bad").retry_at == now + 86400
    assert failure("userRateLimitExceeded").retry_at is None
    assert failure("dailyLimitExceeded").retry_at == now + 7 * 3600


def test_legacy_thumbnail_hint_is_bounded_and_early_attempt_does_not_extend_it(uploaded, test_engine):
    with Session(test_engine) as db:
        row = db.get(YouTubeUpload, 1)
        row.thumbnail_error = yt.THUMBNAIL_LIMIT
        db.commit()
    now = yt.time.time()
    youtube_thumbnails.import_legacy_limits(test_engine, now-90000)
    path = "/youtube/thumbnail-limit?channel_id=" + CHANNEL["id"]
    assert uploaded.get(path).json() is None
    youtube_thumbnails.import_legacy_limits(test_engine, now-120)
    hint = uploaded.get(path).json()
    assert hint["source"] == "legacy"
    assert datetime.fromisoformat(hint["retry_at"]).timestamp() == pytest.approx(now+86400-120, abs=1)
    with Session(test_engine) as db:
        row = db.get(YouTubeUpload, 1)
        err = yt.ThumbnailError(429, yt.THUMBNAIL_LIMIT, source="estimate", retry_at=now+86400)
        yt.thumbnail_result(db, row, b"bytes", err)
        db.commit()
        assert uploaded.get(path).json() == hint
        yt.thumbnail_result(db, row, b"bytes", yt.ThumbnailError(429, "Wait", source="retry_after", retry_at=now+10))
        db.commit()
    assert uploaded.get(path).json()["source"] == "retry_after"


def test_explicit_thumbnail_change_is_scoped_to_existing_upload(uploaded, monkeypatch):
    path = "/youtube/exports/1/thumbnail"
    calls = []
    monkeypatch.setattr(yt, "replace_thumbnail", lambda *args: calls.append(args))
    data = {"video_id": "full-id", "channel_id": CHANNEL["id"]}
    files = {"thumbnail": ("thumb.jpg", b"\xff\xd8\xffchoice")}
    for changed in ({"video_id": "another"}, {"channel_id": "other"}, {"short_id": "missing"}):
        assert uploaded.post(path, data={**data, **changed}, files=files).status_code == 409
    assert not calls
    assert uploaded.post(path, data=data, files=files).status_code == 204
    assert calls == [(CHANNEL["id"], "full-id", ("image/jpeg", b"\xff\xd8\xffchoice"), False)]


def test_failed_direct_render_never_uploads(uploaded, source, monkeypatch):
    permission()
    def fail(*args):
        raise youtube_shorts.YouTubeError("Render failed")
    monkeypatch.setattr(youtube_shorts, "render", fail)
    monkeypatch.setattr(yt, "upload_token", lambda _: pytest.fail("No network on render failure"))
    assert uploaded.post(BASE + "/publish", json={"cut": CUT, "data": PUBLISH}).status_code == 202
    (row,) = uploaded.get(BASE).json()
    assert row["message"] == "Render failed" and row["status"] == "failed" and not row["video_id"]


def test_preview_is_local_and_checked_before_upload(uploaded, source, monkeypatch):
    def offline(*_):
        pytest.fail("No network calls for draft or validation")

    monkeypatch.setattr(yt, "upload_token", offline)
    assert uploaded.post(BASE, json={**CUT, "end_ms": 5000}).status_code == 400
    original = source.read_bytes()
    response = uploaded.post(BASE, json=CUT)
    assert response.status_code == 202
    identifier = response.json()["id"]
    (row,) = uploaded.get(BASE).json()
    assert (
        row["id"] == identifier
        and row["status"] == "ready"
        and row["url"].endswith(identifier + ".mp4")
    )
    assert "checksum" not in row
    file = youtube_shorts.preview_path(source, identifier)
    duration, w, h = youtube_shorts.source_info(file)
    assert (w, h) == (1080, 1920) and abs(duration - 1100) <= 50
    assert source.read_bytes() == original
    url = f"{BASE}/{identifier}/publish"
    assert uploaded.post(url, json=PUBLISH).status_code == 409  # no playlist permission
    permission()
    for change in (
        {"confirmed": False},
        {"playlist_id": ""},
        {"made_for_kids": True},
        {"title": " "},
        {"privacy": "private"},
        {"url": "https://example.org"},
    ):
        assert uploaded.post(url, json={**PUBLISH, **change}).status_code == 422
    assert (
        uploaded.post(url, json={**PUBLISH, "channel_id": "other"}).status_code == 409
    )
    assert (
        uploaded.post(
            url, json=PUBLISH, headers={"Origin": "https://other.invalid"}
        ).status_code
        == 403
    )
    assert uploaded.post(BASE, json={**CUT, "focus": 82}).status_code == 202
    assert uploaded.post(url, json=PUBLISH).status_code == 409
    assert not file.exists()
    assert source.read_bytes() == original


@pytest.mark.parametrize("tamper", [False, True])
def test_publish_exact_reviewed_bytes_only_once_and_leave_parent_intact(
    uploaded, source, monkeypatch, tamper
):
    permission()
    identifier = uploaded.post(BASE, json=CUT).json()["id"]
    file = youtube_shorts.preview_path(source, identifier)
    original = file.read_bytes()
    if tamper:
        file.write_bytes(b"replaced")
    calls = []

    def respond(request):
        calls.append(request.url.path)
        if request.url.path.endswith("/playlists"):
            return httpx.Response(
                200,
                json={
                    "items": [
                        {"id": "PLmusic", "snippet": {"channelId": CHANNEL["id"]}}
                    ]
                },
            )
        if request.url.path.endswith("/videos"):
            assert request.url.params["notifySubscribers"] == "false"
            assert json.loads(request.content) == {
                "snippet": {
                    "title": "Песня",
                    "description": "Full video on my channel\nhttps://www.youtube.com/watch?v=full-id",
                    "tags": PUBLISH["tags"],
                    "categoryId": "10",
                },
                "status": {
                    "privacyStatus": "public",
                    "selfDeclaredMadeForKids": False,
                    "containsSyntheticMedia": True,
                },
            }
            return httpx.Response(200, headers={"Location": yt.UPLOAD + "/session"})
        if request.url.path.endswith("/session"):
            assert request.content == original
            return httpx.Response(
                201, json={"id": "short-id", "status": {"privacyStatus": "public"}}
            )
        assert request.url.path.endswith("/playlistItems")
        snippet = json.loads(request.content)["snippet"]
        assert (
            snippet["playlistId"] == "PLmusic"
            and snippet["resourceId"]["videoId"] == "short-id"
        )
        return httpx.Response(200)

    client = httpx.Client
    monkeypatch.setattr(yt, "upload_token", lambda _: "fake")
    monkeypatch.setattr(
        yt.httpx,
        "Client",
        lambda **kw: client(transport=httpx.MockTransport(respond), **kw),
    )
    url = f"{BASE}/{identifier}/publish"
    assert uploaded.post(url, json=PUBLISH).status_code == 202
    assert uploaded.get("/youtube/exports/1").json()["video_id"] == "full-id"
    (short,) = uploaded.get(BASE).json()
    if tamper:
        assert short["status"] == "failed" and "preview changed" in short["message"]
        assert len(calls) == 1 and calls[0].endswith("/playlists")
    else:
        assert (
            short["status"] == "completed"
            and short["video_id"] == "short-id"
            and not short["message"]
        )
        assert uploaded.post(url, json=PUBLISH).status_code == 409
        other = uploaded.post(BASE, json=CUT).json()["id"]
        assert uploaded.post(f"{BASE}/{other}/publish", json=PUBLISH).status_code == 409
        assert len(calls) == 4


async def test_busy_short_protects_export_and_restart_preserves_links(
    uploaded, test_engine, monkeypatch
):
    from app.main import _reset_zombie_scenes
    from app import database

    monkeypatch.setattr(database, "engine", test_engine)
    with Session(test_engine) as db:
        db.add(
            YouTubeShort(
                id="a" * 32,
                assembly_id=1,
                source_video_id="full-id",
                channel_id=CHANNEL["id"],
                status="running",
                video_id="already-transferred",
                **CUT,
            )
        )
        db.commit()
        with pytest.raises(HTTPException) as locked:
            await trigger_assembly(1, BackgroundTasks(), db)
        assert locked.value.status_code == 409
        with pytest.raises(HTTPException) as locked:
            delete_project(1, db)
        assert locked.value.status_code == 409
    _reset_zombie_scenes()
    with Session(test_engine) as db:
        row = db.get(YouTubeShort, "a" * 32)
        assert row.status == "failed" and row.video_id == "already-transferred"
        assert db.get(YouTubeUpload, 1).status == "completed"
