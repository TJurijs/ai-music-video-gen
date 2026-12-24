"""Use real local clips and a fake YouTube endpoint. No external uploads."""

import json
from pathlib import Path
import shutil
import subprocess

from fastapi import BackgroundTasks, HTTPException
import httpx
import pytest
from sqlmodel import Session

from app.config import settings
from app.models import GenerationJob, YouTubeShort, YouTubeUpload
from app.routers.generation import trigger_assembly
from app.routers.projects import delete_project
from app.services import (
    local_credentials as vault,
    youtube_shorts,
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
            assert snippet["description"] == "full video https://www.youtube.com/watch?v=full-id"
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
                    "description": "full video https://www.youtube.com/watch?v=full-id",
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
