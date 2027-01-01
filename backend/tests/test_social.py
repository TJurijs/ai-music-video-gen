"""Simulated Zernio responses. Video tests use real local MP4s and silent audio."""
import asyncio
from datetime import datetime, timedelta, timezone
from pathlib import Path
import shutil
import subprocess

from fastapi import BackgroundTasks, HTTPException
import httpx
import pytest
from sqlmodel import Session

from app.config import settings
from app.models import GenerationJob, SocialPost, SocialVideo
from app.routers import generation, projects
from app.services import social_status, social_video, youtube_shorts, zernio
from test_connections import ui as ui, prepared as prepared

BASE = "/social/1"
INPUT = {"account_id": "tt", "platform": "tiktok", "username": "artist", "privacy": "SELF_ONLY",
         "caption": "Video", "previewed": True, "confirmed": True}
KEY = "sk_" + "a" * 64


@pytest.fixture
def platform(prepared, monkeypatch):
    calls = []

    def request(method, url, *, headers, **options):
        assert headers["Authorization"] == "Bearer " + KEY
        assert url.startswith(zernio.API + "/") and not options["follow_redirects"]
        path = url[len(zernio.API):]
        calls.append((method, path, options.get("json")))
        if path == "/accounts":
            result = {"data": [{"id": i, "username": "artist", "platform": p, "status": "connected",
                                "irrelevant": "secret", "isActive": True}
                               for i, p in [("tt", "tiktok"), ("ig", "instagram"), ("other", "youtube")]]}
        elif path == "/accounts/tt/publishing-limits":
            result = {"platform": "tiktok", "canPostMore": True,
                      "creator": {"nickname": "Creator"}, "privacyLevels": [{"value": "SELF_ONLY", "label": "Only me"}],
                      "postingLimits": {"maxVideoDurationSec": 60, "interactionSettings": {"allow_comment": {"enabled": True}}}}
        elif path == "/accounts/ig/publishing-limits":
            result = {"platform": "instagram", "canPostMore": True, "quotaTotal": 50, "quotaUsage": 17}
        elif path == "/accounts/tt/daily-post-usage":
            result = {"limit": 15, "remaining": 10}
        elif path == "/posts" and method == "GET":
            # Keep the submission log separate from limit checks.
            calls.pop()
            result = {"data": [], "pagination": {"hasMore": False}}
        elif path == "/media/uploads":
            assert headers["Idempotency-Key"]
            result = {"id": "test", "uploadUrl": "https://bucket.r2.cloudflarestorage.com/temp/video?signature=secret"}
        elif path == "/media/uploads/test/complete":
            result = {"status": "completed", "url": "https://media.zernio.com/temp/video.mp4"}
        elif path == "/posts":
            assert headers["Idempotency-Key"]
            result = {"id": "post", "status": "scheduled"}
        elif path == "/jobs/job_post_post":
            result = {"status": "succeeded"}
        elif path == "/posts/post":
            result = {"id": "post", "status": "published", "platforms": [{"platform": "tiktok", "accountId": "tt",
                      "status": "published", "platformPostUrl": "https://www.tiktok.com/@artist/video/10"}]}
        else:
            pytest.fail(path)
        return httpx.Response(200, json=result, request=httpx.Request(method, url))

    def put(url, *, headers, content, **kw):
        assert "Authorization" not in headers and not kw["follow_redirects"]
        assert content.read() == b"reviewed" and headers["Content-Length"] == "8"
        assert headers["Content-Type"] == "video/mp4"
        return httpx.Response(200, request=httpx.Request("PUT", url))

    monkeypatch.setattr(zernio.httpx, "request", request)
    monkeypatch.setattr(zernio.httpx, "put", put)
    assert prepared.get("/zernio/accounts").status_code == 400
    assert prepared.put("/keys/zernio", json={"key": KEY}).status_code == 204
    return calls


@pytest.fixture
def video(prepared, test_engine):
    identifier = "a" * 32
    path = social_video.path_for(Path(settings.storage_dir) / "1/final.mp4", identifier)
    path.parent.mkdir()
    path.write_bytes(b"reviewed")
    with Session(test_engine) as db:
        db.add(SocialVideo(id=identifier, assembly_id=1, source="full", status="ready", duration_ms=4400,
                           size=8, width=1280, height=720, checksum=social_video.checksum(path)))
        db.commit()
    return path


def test_key_and_account_data_private(prepared, platform):
    status = prepared.get("/")
    assert KEY not in status.text and status.json()["providers"]["zernio"]["source"] == "local"
    result = prepared.get("/zernio/accounts")
    assert result.status_code == 200 and "secret" not in result.text
    assert len(result.json()) == 2
    assert prepared.get("/zernio/accounts", headers={"Origin": "https://other.invalid"}).status_code == 403
    assert prepared.delete("/keys/zernio").status_code == 204
    assert prepared.get("/zernio/accounts").status_code == 400


@pytest.mark.parametrize("change", [{"confirmed":False}, {"previewed":False}, {"username":"wrong"},
    {"platform":"youtube"}, {"account_id":"other"}, {"platform":"instagram"}, {"caption":" "},
    {"privacy":"PUBLIC_TO_EVERYONE"}, {"duet":True}, {"commercial":"brand_content"}, {"path":"/tmp/test"}])
def test_reject_wrong_post_before_transfer(prepared, video, platform, change):
    result = prepared.post(BASE + "/publish/" + video.stem, json={**INPUT, **change})
    assert result.status_code >= 400
    assert not any(method == "POST" for method, _, _ in platform)


def test_tiktok_confirmed_only_once_and_poll(prepared, platform, video):
    path = BASE + "/publish/" + video.stem
    assert prepared.post(path, json=INPUT).status_code == 202
    assert prepared.post(path, json=INPUT).status_code == 409
    posts = [body for _, url, body in platform if url == "/posts"]
    assert len(posts) == 1
    assert posts[0]["publishNow"] and posts[0]["mediaItems"][0]["url"].startswith("https://media.zernio.com/")
    options = posts[0]["platforms"][0]["platformOptions"]
    assert options["privacyLevel"] == "SELF_ONLY" and options["contentPreviewConfirmed"] and options["expressConsentGiven"]
    assert options["videoMadeWithAi"] and not options["allowDuet"]
    saved = prepared.get(BASE)
    assert KEY not in saved.text and "signature" not in saved.text and "checksum" not in saved.text
    post, = saved.json()["posts"]
    assert post["status"] == "processing"
    check = prepared.post(BASE + "/check/" + post["id"]).json()
    assert check["status"] == "published" and check["url"].endswith("/10")
    assert prepared.get(BASE).json()["posts"][0]["url"] == check["url"]


def test_background_check_retries_without_submitting_again(prepared, platform, video, test_engine, monkeypatch):
    identifier = prepared.post(BASE + "/publish/" + video.stem, json=INPUT).json()["id"]
    platform.clear()
    retry = {}
    with monkeypatch.context() as patch:
        def offline(key, post):
            raise zernio.ZernioError("Offline")
        patch.setattr(zernio, "check", offline)
        social_status.poll_pending(test_engine, KEY, retry)
    assert identifier in retry
    social_status.poll_pending(test_engine, KEY, retry)
    assert not platform
    assert prepared.get(BASE).json()["posts"][0]["status"] == "processing"
    retry[identifier] = (0, 30)
    social_status.poll_pending(test_engine, KEY, retry)
    assert not retry
    assert prepared.get(BASE).json()["posts"][0]["status"] == "published"
    social_status.poll_pending(test_engine, KEY, retry)
    assert platform == [("GET", "/jobs/job_post_post", None), ("GET", "/posts/post", None)]


def test_rolling_limit_crosses_midnight_and_counts_only_account_videos(prepared, platform, video, monkeypatch):
    now = datetime.now(timezone.utc)
    original = zernio._request
    def item(i, minutes, account="tt", kind="video"):
        return {"id": str(i), "mediaItems": [{"type": kind}], "platforms": [{
            "accountId": account, "platform": "tiktok", "status": "published",
            "publishedAt": (now - timedelta(minutes=minutes)).isoformat(),
        }]}
    def request(key, method, path, **kw):
        if path != "/posts" or method != "GET":
            return original(key, method, path, **kw)
        if not kw["params"].get("cursor"):
            return {"data": [item(i, i+120) for i in range(14)], "pagination": {"hasMore": True, "nextCursor":"p"}}
        return {"data": [item(14, 1439), item(15, 1441), item(16, 5, "other"), item(17, 7, kind="image"),
                         item(0,120)], "pagination": {"hasMore": False}}
    monkeypatch.setattr(zernio,"_request",request)
    info = prepared.get("/zernio/accounts/tt/limits?platform=tiktok").json()
    assert not info["allowed"] and info["total"] == 15 and info["remaining"] == 0
    assert datetime.fromisoformat(info["next_at"]) == now + timedelta(minutes=1)
    assert datetime.fromisoformat(info["pair_at"]) == now + timedelta(minutes=1440-133)
    assert not any(k.startswith("_") for k in info)
    assert prepared.post(BASE + "/publish/" + video.stem, json=INPUT).status_code >= 400
    assert not any(method == "POST" for method, _, _ in platform)
    ig = prepared.get("/zernio/accounts/ig/limits?platform=instagram").json()
    assert ig["remaining"] == 33 and ig["total"] == 50 and ig["allowed"]
    assert prepared.post(BASE + "/publish/" + video.stem, json={
        **INPUT, "platform": "instagram", "account_id": "ig"
    }).status_code == 202


@pytest.mark.parametrize("case", ["held", "other", "published", "attempted", "unconfirmed", "normal"])
def test_only_cancel_a_verified_unsent_daily_hold(prepared, platform, video, monkeypatch, case):
    identifier = prepared.post(BASE + "/publish/" + video.stem, json=INPUT).json()["id"]
    until = (datetime.now(timezone.utc) + timedelta(hours=5)).isoformat()
    deletes = []
    def request(key, method, path, **kw):
        if path.startswith("/jobs/"):
            return {"status":"queued", "heldUntil":[] if case=="normal" else [{"platform":"tiktok", "until":until}]}
        assert path == "/posts/post"
        if method == "GET":
            return {"id":"post", "content":"Video", "status":"scheduled", "platforms":[{
                "status":"pending", "platform":"tiktok", "username":"artist",
                "platformPostId":"123" if case=="published" else None,
                "accountId":"other" if case=="other" else "tt", "publishAttempts": int(case=="attempted"),
                "deferral":{"reason":"tiktok_daily_cap", "estimatedPublishAt":until}
            }]}
        assert method=="DELETE"
        deletes.append(path)
        return {"deleted": case!="unconfirmed"}
    monkeypatch.setattr(zernio, "_request", request)
    receipt = prepared.post(BASE + "/check/" + identifier).json()
    assert len(deletes) == int(case in ("held","unconfirmed"))
    assert receipt["status"] == {"held":"failed","unconfirmed":"unknown"}.get(case,"processing")
    if case=="held":
        assert "Retry manually" in receipt["message"]
    else:
        assert prepared.post(BASE + "/check/" + identifier).status_code == (409 if case=="unconfirmed" else 200)


def test_background_check_respects_pause_and_concurrent_changes(prepared, platform, video, test_engine, monkeypatch):
    identifier = prepared.post(BASE + "/publish/" + video.stem, json=INPUT).json()["id"]
    platform.clear()
    retry = {}
    assert prepared.put("/zernio/tiktok-pause?paused=true").is_success
    social_status.poll_pending(test_engine, KEY, retry)
    assert not platform
    assert prepared.put("/zernio/tiktok-pause?paused=false").is_success

    def stale(key, post):
        # A newer check and a manual removal finish before this network request.
        with Session(test_engine) as other:
            row = other.get(SocialPost, identifier)
            row.status = "removed"
            other.commit()
        post.status = "published"

    monkeypatch.setattr(zernio, "check", stale)
    social_status.poll_pending(test_engine, KEY, retry)
    assert prepared.get(BASE).json()["posts"][0]["status"] == "removed"
    assert not retry


@pytest.mark.parametrize("disclosure", [None, True, False])
def test_instagram_and_tiktok_reuse_one_preview(prepared, platform, video, disclosure):
    url = BASE + "/publish/" + video.stem
    instagram = {**INPUT, "platform": "instagram", "account_id": "ig", "share_to_feed": False}
    if disclosure is not None:
        instagram["disclose_ai"] = disclosure
    assert prepared.post(url, json=instagram).status_code == 202
    assert platform[-1][2]["platforms"] == [{"platform": "instagram", "accountId": "ig",
                                            "platformOptions": {"shareToFeed": False, "isAiGenerated": disclosure is not False}}]
    assert prepared.post(url, json=INPUT).status_code == 202
    assert len(prepared.get(BASE).json()["posts"]) == 2


def test_lost_publish_response_not_repeated(prepared, platform, video, monkeypatch):
    def timeout(*a):
        raise httpx.ReadTimeout("secret")
    monkeypatch.setattr(zernio, "publish", timeout)
    url = BASE + "/publish/" + video.stem
    assert prepared.post(url, json=INPUT).status_code == 202
    assert prepared.post(url, json=INPUT).status_code == 409
    receipt = prepared.get(BASE).json()["posts"][0]
    assert receipt["status"] == "unknown" and "secret" not in receipt["message"]


def test_changed_media_not_sent(prepared, platform, video, test_engine):
    video.write_bytes(b"modified")
    assert prepared.post(BASE + "/publish/" + video.stem, json=INPUT).status_code == 202
    assert prepared.get(BASE).json()["posts"][0]["status"] == "failed"
    assert prepared.get(BASE).json()["videos"][0]["status"] == "failed"
    assert not any(method == "POST" for method, _, _ in platform)
    with Session(test_engine) as db:
        db.add(GenerationJob(id=2, project_id=1, job_type="assembly", status="running"))
        db.commit()
    assert prepared.post(BASE + "/publish/" + video.stem, json=INPUT).status_code == 409


def test_missing_preview_preserves_receipt_and_prevents_reposting(prepared, platform, video, monkeypatch):
    def rebuild(source, target, *, full):
        assert full
        assert target == video
        target.write_bytes(b"reviewed")
        return 4400, 8, social_video.checksum(target), 1280, 720

    monkeypatch.setattr(social_video, "render", rebuild)
    url = BASE + "/publish/" + video.stem
    assert prepared.post(url, json=INPUT).status_code == 202
    video.unlink()
    assert not prepared.get(BASE).json()["videos"][0]["url"]
    assert prepared.post(url, json=INPUT).status_code == 409
    assert prepared.post(BASE + "/prepare/full").json() == {"id": video.stem}
    assert prepared.get(BASE).json()["videos"][0]["url"]
    assert prepared.post(url, json=INPUT).status_code == 409
    assert len(prepared.get(BASE).json()["posts"]) == 1
    assert sum(path == "/posts" for _, path, _ in platform) == 1


@pytest.mark.parametrize("target", [
    "https://r2.cloudflarestorage.com.example.net/video",
    "https://example.net@uploads.zernio.com/video",
    "http://uploads.zernio.com/video",
])
def test_refuse_untrusted_transfer_locations(video, monkeypatch, target):
    monkeypatch.setattr(zernio, "_request", lambda *a, **kw: {"id": "test", "uploadUrl": target})
    monkeypatch.setattr(zernio.httpx, "put", lambda *a, **kw: pytest.fail("unexpected transfer"))
    with pytest.raises(zernio.ZernioError, match="unexpected upload location"):
        zernio.upload(KEY, video)


def test_busy_preview_protects_source(prepared, test_engine):
    with Session(test_engine) as db:
        db.add(SocialVideo(id="a"*32, assembly_id=1, source="full"))
        db.commit()
        with pytest.raises(HTTPException, match="social video"):
            asyncio.run(generation.trigger_assembly(1, BackgroundTasks(), db))
        with pytest.raises(HTTPException, match="social video"):
            projects.delete_project(1,db)


@pytest.mark.skipif(not shutil.which("ffmpeg") or not shutil.which("ffprobe"), reason="ffmpeg needed")
def test_full_and_short_local_without_youtube(prepared):
    source = Path(settings.storage_dir) / "1/final.mp4"
    subprocess.run(["ffmpeg","-v","error","-y","-f","lavfi","-i","testsrc2=s=640x360:r=24:d=4",
                    "-f","lavfi","-i","anullsrc=r=44100:cl=stereo:d=4","-c:v","libx264","-c:a","aac",str(source)],
                    check=True, timeout=30)
    original = social_video.checksum(source)
    cut = {"start_ms": 400, "end_ms": 3500, "focus": 45, "aspect_ratio": "9:16"}
    result = prepared.post(BASE + "/shorts", json=cut)
    assert result.status_code == 202
    clip = result.json()["id"]
    assert prepared.get(BASE + "/shorts").json()[0]["url"]
    for name in ["full", clip]:
        request = BASE + "/prepare/" + name
        response = prepared.post(request)
        assert response.status_code == 202
        output = social_video.path_for(source, response.json()["id"])
        expected = (640, 360) if name == "full" else (1080, 1920)
        assert youtube_shorts.source_info(output)[1:] == expected
        item = next(v for v in prepared.get(BASE).json()["videos"] if v["source"] == name)
        assert (item["width"], item["height"]) == expected
        assert prepared.post(request).status_code == 409
    entries = prepared.get(BASE).json()["videos"]
    assert len(entries) == 2 and all(v["status"] == "ready" for v in entries)
    assert social_video.checksum(source) == original
    assert prepared.post(BASE + "/shorts", json={**cut, "focus": 42}).status_code == 202
    assert len(prepared.get(BASE + "/shorts").json()) == 2
    assert prepared.get("/youtube/exports/1").json() is None


def test_legacy_portrait_full_preview_is_replaced_before_upload(prepared, test_engine, platform, video):
    from test_playlist import sample

    source = Path(settings.storage_dir) / "1/final.mp4"
    source.unlink()
    sample(source, "640x360", 4)  # 12 fps forces the re-encode path.
    with Session(test_engine) as db:
        row = db.get(SocialVideo, video.stem)
        row.width = row.height = None
        db.commit()
    assert prepared.get(BASE).json()["videos"][0]["url"] is None
    assert prepared.post(BASE + "/publish/" + video.stem, json=INPUT).status_code == 409
    assert prepared.post(BASE + "/prepare/full").json() == {"id": video.stem}
    assert youtube_shorts.source_info(video)[1:] == (640, 360)
    assert prepared.get(BASE).json()["videos"][0]["url"]
    assert not platform


def test_removed_post_only_unlocks_that_delivery(prepared, platform, video):
    url = BASE + "/publish/" + video.stem
    instagram = {**INPUT, "platform": "instagram", "account_id": "ig"}
    assert prepared.post(url, json=instagram).status_code == 202
    post = prepared.post(url, json=INPUT).json()["id"]
    removed = BASE + "/removed/" + post
    assert prepared.post(removed).status_code == 409  # Still processing.
    assert prepared.post(BASE + "/check/" + post).json()["status"] == "published"
    calls = len(platform)
    assert prepared.post("/social/2/removed/" + post).status_code == 409
    assert prepared.post(removed).status_code == 204
    assert prepared.post(BASE + "/check/" + post).status_code == 409
    assert len(platform) == calls
    assert prepared.post(url, json=instagram).status_code == 409
    assert prepared.post(url, json=INPUT).status_code == 202
    assert prepared.post(removed).status_code == 409
    assert prepared.post(url, json=INPUT).status_code == 409
    saved = prepared.get(BASE).json()["posts"]
    assert len(saved) == 3
    original = next(row for row in saved if row["id"] == post)
    assert original["status"] == "removed" and original["url"] and original["share_url"] is None
