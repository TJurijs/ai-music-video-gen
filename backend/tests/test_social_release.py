"""A single review can authorize up to six posts. No external requests."""
import json
from pathlib import Path

import httpx
import pytest
from sqlmodel import Session

from app.config import settings
from app.models import SocialVideo, YouTubeShort, YouTubeUpload
from app.services import local_credentials as vault, social_release, social_video, youtube_shorts, youtube_upload, zernio
from test_connections import ui as ui, prepared as prepared, CHANNEL, META
from test_social import BASE, INPUT, platform as platform, video as video


@pytest.fixture
def release(prepared, test_engine, video, monkeypatch):
    vault.write(vault.GRANT, {"channel": CHANNEL, "refresh_token": "private-token", "playlist_access": True})
    monkeypatch.setattr(youtube_upload, "playlists", lambda channel: [{"id": "music"}])
    export = Path(settings.storage_dir) / "1/final.mp4"
    clip_id = "c" * 32
    clip = youtube_shorts.preview_path(export, clip_id)
    clip.parent.mkdir()
    clip.write_bytes(b"short")
    vertical = social_video.path_for(export, "b" * 32)
    vertical.write_bytes(b"reviewed")
    with Session(test_engine) as db:
        db.add(YouTubeShort(id=clip_id, assembly_id=1, start_ms=200, end_ms=4300, focus=50, channel_id="",
                            source_video_id="", status="ready", checksum=social_video.checksum(clip)))
        db.add(SocialVideo(id=vertical.stem, assembly_id=1, source=clip_id, status="ready", duration_ms=4100,
                           size=8, checksum=social_video.checksum(vertical)))
        db.commit()
    posts = [{**INPUT, "video_id": path.stem, "format": fmt, "version": social_video.checksum(path)[:16],
              "caption": "Video" if fmt == "full" else "Clip\nFull video {youtube}",
              "platform": platform, "account_id": account}
             for platform, account in [("tiktok", "tt"), ("instagram", "ig")]
             for fmt, path in [("full", video), ("short", vertical)]]
    return {"full": {**META, "privacy": "public", "playlist_id": "music"}, "clip_id": clip_id,
            "short": {"channel_id": CHANNEL["id"], "title": "Short", "playlist_id": "music", "confirmed": True},
            "posts": posts, "confirmed": True, "previewed": True}


@pytest.fixture
def google(monkeypatch):
    sent = []

    def upload(engine, assembly_id, path, meta, thumbnail, short_id=None):
        sent.append((meta, thumbnail))
        with Session(engine) as db:
            row = db.get(YouTubeShort, short_id) if short_id else db.get(YouTubeUpload, assembly_id)
            assert row.status == "running" and path.is_file()
            if short_id:
                assert row.source_video_id == "yt-full"
            row.status, row.video_id, row.progress = "completed", ("yt-short" if short_id else "yt-full"), 100
            row.privacy = meta.privacy
            db.commit()

    monkeypatch.setattr(youtube_upload, "upload", upload)
    return sent


def submit(client, data, **kw):
    return client.post(BASE + "/release", data={"metadata": json.dumps(data)}, **kw)


def test_release_six_posts_once(prepared, release, platform, google):
    img = b"\xff\xd8\xfftest"
    result = submit(prepared, release, files={"thumbnail": ("thumb.jpg", img)})
    assert result.status_code == 202 and result.json()["count"] == 6
    link = "Full video https://www.youtube.com/watch?v=yt-full"
    assert google[0][1] == ("image/jpeg", img) and google[1][1] is None
    assert google[1][0].description == "Full video on my channel\nhttps://www.youtube.com/watch?v=yt-full"
    assert google[1][0].playlist_id == "music"
    assert submit(prepared, release).status_code == 409
    assert len(google) == 2
    assert [b["content"] for _, path, b in platform if path == "/posts"] == ["Video"] * 2 + ["Clip\n" + link] * 2
    for _, path, body in platform:
        if path == "/posts":
            target, = body["platforms"]
            options = target["platformOptions"]
            if target["platform"] == "instagram":
                assert options == {"shareToFeed": body["content"] == "Video", "isAiGenerated": True}
            else:
                assert options["videoMadeWithAi"] is True and "isAiGenerated" not in options
                assert "shareToFeed" not in options
    assert all(p["status"] == "processing" for p in prepared.get(BASE).json()["posts"])


def test_instagram_feed_overrides_are_independent(prepared, release, platform, google):
    full, short = release["posts"][2:]
    full["share_to_feed"], short["share_to_feed"] = False, True
    release["posts"] = [short, full]
    assert submit(prepared, release).status_code == 202
    feed = {body["content"]: body["platforms"][0]["platformOptions"]["shareToFeed"]
            for _, path, body in platform if path == "/posts"}
    assert feed == {"Video": False, "Clip\nFull video https://www.youtube.com/watch?v=yt-full": True}


def test_last_slot_is_reserved_before_upload_and_pair_never_queues(prepared, release, platform, google, monkeypatch):
    original = zernio.limits
    def one_left(*args):
        return {**original(*args), "remaining": 1}
    monkeypatch.setattr(zernio,"limits",one_left)
    full, short = release["posts"][:2]
    short["caption"] = "Clip"
    assert submit(prepared, release).status_code >= 400
    assert not google and not any(m=="POST" for m,_,_ in platform)
    data = {"confirmed":True, "previewed":True, "clip_id":release["clip_id"], "posts":[full]}
    assert submit(prepared, data).status_code == 202
    assert prepared.get("/zernio/accounts/tt/limits?platform=tiktok").json()["remaining"] == 0
    assert submit(prepared, {**data,"posts":[short]}).status_code >= 400
    assert [b["content"] for m,path,b in platform if m=="POST" and path=="/posts"] == ["Video"]


def test_manual_retry_only_submits_the_failed_short(prepared, release, platform, google, monkeypatch):
    original = zernio.publish
    def fail_short(key, request_id, caption, destination, media_url):
        if destination["platform"]=="tiktok" and caption.startswith("Clip"):
            raise zernio.Rejected("Rate limited")
        return original(key, request_id, caption, destination, media_url)
    with monkeypatch.context() as patch:
        patch.setattr(zernio,"publish",fail_short)
        assert submit(prepared,release).status_code == 202
    saved = prepared.get(BASE).json()["posts"]
    assert [p["status"] for p in saved].count("failed") == 1
    platform.clear()
    retry = {"confirmed": True, "previewed": True, "parent_id":"yt-full", "clip_id":release["clip_id"],
             "posts":[release["posts"][1]]}
    assert submit(prepared,retry).status_code == 202
    assert submit(prepared,retry).status_code == 409
    assert len(google) == 2
    sent = [b for m,path,b in platform if m=="POST" and path=="/posts"]
    assert len(sent)==1 and sent[0]["content"].startswith("Clip")
    assert sent[0]["platforms"][0]["accountId"]=="tt"


def test_frames_propagate_to_all_six_including_deferred_shorts(prepared, release, platform, google, monkeypatch):
    monkeypatch.setattr(zernio, "check", lambda key, row: setattr(row, "status", "published"))
    for post in release["posts"]:
        if post["format"] == "short":
            post["caption"] = "Full video on my profile"
    full, short = b"\xff\xd8\xffwide", b"\x89PNG\r\n\x1a\nvertical"
    result = submit(prepared, release, files={
        "full_thumbnail": ("full.jpg", full), "full_frame_ms": (None, "3021"),
        "short_thumbnail": ("short.png", short), "short_frame_ms": (None, "0"),
    })
    assert result.status_code == 202
    assert [item[1] for item in google] == [("image/jpeg", full), ("image/png", short)]
    sent = [b["platforms"][0] for _, path, b in platform if path == "/posts"]
    assert len(sent) == 4
    for dest, offset in zip(sent, [3021, 3021, 0, 0]):
        opts = dest["platformOptions"]
        field = "thumbOffset" if dest["platform"] == "instagram" else "videoCoverTimestampMs"
        assert opts[field] == offset and "thumbnailUrl" not in opts
    assert [b["contentType"] for _, path, b in platform if path == "/media/uploads"] == ["video/mp4"] * 4


def test_social_only_image_is_shared_without_youtube(prepared, release, platform, google, monkeypatch):
    image = b"\xff\xd8\xffcover"
    release = {"previewed": True, "confirmed": True, "posts": [release["posts"][i] for i in [0, 2]]}
    uploads = []
    def put(url, *, headers, content, **kwargs):
        assert "Authorization" not in headers and not kwargs["follow_redirects"]
        uploads.append((headers["Content-Type"], content if isinstance(content, bytes) else content.read()))
        return httpx.Response(200, request=httpx.Request("PUT", url))
    monkeypatch.setattr(zernio.httpx, "put", put)
    assert submit(prepared, release, files={"full_thumbnail": ("anything.jpg", image)}).status_code == 202
    assert uploads == [("image/jpeg", image), ("video/mp4", b"reviewed"), ("video/mp4", b"reviewed")]
    opts = [b["platforms"][0]["platformOptions"] for _, path, b in platform if path == "/posts"]
    assert len(opts) == 2 and all(o["thumbnailUrl"] == "https://media.zernio.com/temp/video.mp4" for o in opts)
    assert not google


def test_cover_upload_failure_does_not_send_uncovered_post(prepared, release, platform, google, monkeypatch):
    def fail(*args):
        raise zernio.ZernioError("Offline")
    monkeypatch.setattr(zernio, "upload", fail)
    release = {"previewed": True, "confirmed": True, "posts": [release["posts"][0]]}
    assert submit(prepared, release, files={"full_thumbnail": ("file.jpg", b"\xff\xd8\xffcover")}).status_code == 202
    row, = prepared.get(BASE).json()["posts"]
    assert row["status"] == "failed" and "Thumbnail" in row["message"]
    assert not any(path == "/posts" for _, path, _ in platform)


@pytest.mark.parametrize("field,value", [
    ("short_thumbnail", ("data", b"bad")), ("full_frame_ms", (None, "9000")),
    ("short_frame_ms", (None, "-1")), ("full_thumbnail", ("image.jpg", b"x" * (2 * 1024 * 1024 + 1))),
])
def test_bad_thumbnail_fails_before_upload(prepared, release, platform, google, field, value):
    files = {"full_thumbnail": ("image.jpg", b"\xff\xd8\xffok"), field: value}
    assert submit(prepared, release, files=files).status_code in (400, 413, 422)
    assert not google and not any(method == "POST" for method, _, _ in platform)
    assert not prepared.get(BASE).json()["posts"]


@pytest.mark.parametrize("index, expected", [(2, True), (3, False)])
def test_individual_instagram_feed_default_uses_saved_video(prepared, release, platform, index, expected):
    post = release["posts"][index]
    metadata = {**INPUT, "platform": "instagram", "account_id": "ig"}
    assert prepared.post(BASE + "/publish/" + post["video_id"], json=metadata).status_code == 202
    options = platform[-1][2]["platforms"][0]["platformOptions"]
    assert options == {"shareToFeed": expected, "isAiGenerated": True}


def test_shared_hashtags_survive_late_link_insertion(prepared, release, platform, google):
    line = "#AIMusic #MusicVideo #Поэзия #Песня #Jazz"
    release["full"]["description"] = "Credits\n\n" + line
    release["short"]["hashtags"] = line
    for post in release["posts"]:
        post["caption"] += "\n\n" + line
    assert submit(prepared, release).status_code == 202
    assert google[0][0].description == "Credits\n\n" + line
    assert google[1][0].description == "Full video on my channel\nhttps://www.youtube.com/watch?v=yt-full\n\n" + line
    captions = [b["content"] for _, path, b in platform if path == "/posts"]
    assert len(captions) == 4 and all(c.endswith(line) and c.count(line) == 1 for c in captions)


def test_open_mp4_cut_prepare_and_publish_once(prepared, release, platform, google, monkeypatch, tmp_path):
    """The standalone path also uses the exact local clip selected in the editor."""
    from test_playlist import sample

    def render(source, target, *, full):
        assert source.is_file()
        target.parent.mkdir(exist_ok=True)
        target.write_bytes(b"reviewed")
        width, height = (320, 180) if full else (1080, 1920)
        return 4000, 8, social_video.checksum(target), width, height

    monkeypatch.setattr(social_video, "render", render)
    mp4 = sample(tmp_path / "song.mp4", "320x180", 6)
    title = "A" * 100 + " (Artist)"
    opened = prepared.post("/social-sources", files={"file": (title + ".mp4", mp4)}).json()
    assert opened["id"] != 1
    sources = prepared.get("/social-sources").json()["files"]
    assert next(item["title"] for item in sources if item["id"] == opened["id"]) == title
    route = f"/social/{opened['id']}"
    cut = prepared.post(route + "/shorts", json={"start_ms": 1000, "end_ms": 5000, "focus": 40})
    short_id = cut.json()["id"]
    for source in ("full", short_id):
        assert prepared.post(route + "/prepare/" + source).status_code == 202
    status = prepared.get(route).json()
    assert not status["posts"] and not google and not platform
    previews = {v["source"]: v for v in status["videos"]}
    release["clip_id"] = short_id
    for post in release["posts"]:
        item = previews["full" if post["format"] == "full" else short_id]
        post.update(video_id=item["id"], version=item["version"])
    response = prepared.post(route + "/release", data={"metadata": json.dumps(release)})
    assert response.status_code == 202 and response.json()["count"] == 6
    assert len(google) == 2 and len([path for _, path, _ in platform if path == "/posts"]) == 4
    reopened = prepared.post("/social-sources", files={"file": ("renamed.mp4", mp4)}).json()
    assert reopened["id"] == opened["id"] and reopened["video_id"] == "yt-full"
    assert prepared.post(route + "/release", data={"metadata": json.dumps(release)}).status_code == 409
    assert len(google) == 2 and len([path for _, path, _ in platform if path == "/posts"]) == 4


@pytest.mark.parametrize("state", ["published", "failed"])
def test_profile_teaser_needs_published_video_but_no_permalink(prepared, release, platform, google, monkeypatch, state):
    monkeypatch.setattr(zernio, "limits", lambda *a: {
        "allowed": True, "seconds": 300, "privacy": [{"value": zernio.PUBLIC}],
    })
    monkeypatch.setattr(social_release, "LINK_CHECKS", 1)

    def check(key, row):
        row.status = state if row.platform == "tiktok" else "published"
        row.url = None

    monkeypatch.setattr(zernio, "check", check)
    for post in release["posts"]:
        post["privacy"] = zernio.PUBLIC
        if post["format"] == "short":
            post["caption"] = "Элегия\n\nFull video on my profile"
    assert submit(prepared, release).json()["count"] == 6
    sent = [(b["platforms"][0]["platform"], b["content"]) for _, path, b in platform if path == "/posts"]
    assert sent[:2] == [("tiktok", "Video"), ("instagram", "Video")]
    expected = ["tiktok", "instagram"] if state == "published" else ["instagram"]
    assert sent[2:] == [(name, "Элегия\n\nFull video on my profile") for name in expected]


@pytest.mark.parametrize("tiktok", ["delayed", "missing", "wrong_account", "failed"])
def test_six_posts_use_their_own_full_video(prepared, release, platform, google, monkeypatch, tiktok):
    """The TikTok publish job can succeed before a permalink is assigned."""
    for post in release["posts"]:
        post["privacy"] = zernio.PUBLIC
        if post["format"] == "short":
            post["caption"] = "Элегия\n\nFull video on my profile\n{fullPost}"
    release["posts"].reverse()
    monkeypatch.setattr(zernio, "limits", lambda *a: {
        "allowed": True, "seconds": 300, "privacy": [{"value": zernio.PUBLIC}],
    })
    monkeypatch.setattr(social_release, "LINK_CHECKS", 2)
    monkeypatch.setattr(social_release, "time", type("T", (), {"sleep": lambda seconds: None}))
    urls = {"tiktok": "https://www.tiktok.com/@artist/video/10", "instagram": "https://www.instagram.com/reel/xyz/"}
    checks = []

    def check(key, row):
        checks.append(row.platform)
        row.status = "published"
        row.url = urls[row.platform] + "?utm_source=test"
        if row.platform == "tiktok":
            if tiktok == "missing" or checks.count("tiktok") == 1:
                row.url = None
            if tiktok == "wrong_account":
                row.url = "https://www.tiktok.com/@other/video/10"
            if tiktok == "failed":
                row.status = "failed"

    monkeypatch.setattr(zernio, "check", check)
    assert submit(prepared, release).json()["count"] == 6
    assert google[1][0].description == "Full video on my channel\nhttps://www.youtube.com/watch?v=yt-full"
    sent = [(b["platforms"][0]["platform"], b["content"]) for _, path, b in platform if path == "/posts"]
    assert sent[:2] == [("instagram", "Video"), ("tiktok", "Video")]
    expected = ["instagram", "tiktok"] if tiktok == "delayed" else ["instagram"]
    assert sent[2:] == [(name, "Элегия\n\nFull video on my profile\n" + urls[name]) for name in expected]
    saved = prepared.get(BASE).json()["posts"]
    assert all(row["status"] != "uploading" for row in saved)
    assert any(p["share_url"] == urls["instagram"] for p in saved)
    if tiktok != "delayed":
        assert any(p["status"] == "failed" and "Short not sent" in (p["message"] or "") for p in saved)


@pytest.mark.parametrize("case", ["private", "other_account", "missing", "full", "too_long"])
def test_reject_invalid_native_link(prepared, release, platform, google, case):
    full, clip = release["posts"][2:]
    clip["caption"] = "Full video {fullPost}"
    if case == "private":
        release["posts"][1]["caption"] = clip["caption"]
    if case == "other_account":
        full["account_id"] = "other"
    if case == "missing":
        release["posts"].remove(full)
    if case == "full":
        full["caption"] = clip["caption"]
    if case == "too_long":
        clip["caption"] += "A" * 2100
    assert submit(prepared, release).status_code == 400
    assert not platform and not google


@pytest.mark.parametrize("case", ["changed", "wrong_source", "no_consent", "no_audience", "unlisted",
                                  "wrong_channel", "missing_playlist", "stale_clip", "duplicate", "no_preview",
                                  "changed_username", "changed_account"])
def test_invalid_release_uploads_nothing(prepared, release, platform, google, case):
    if case == "changed":
        release["posts"][3]["version"] = "0"*16
    if case == "wrong_source":
        release["posts"][1]["video_id"] = "a"*32
    if case == "no_consent":
        release["confirmed"] = False
    if case == "no_preview":
        release["posts"][1]["previewed"] = False
    if case == "no_audience":
        release["posts"][0]["privacy"] = ""
    if case == "unlisted":
        release["full"]["privacy"] = "unlisted"
    if case == "changed_username":
        release["posts"][2]["username"] = "previous-profile"
    if case == "changed_account":
        release["posts"][2]["account_id"] = "previous-account"
    if case == "wrong_channel":
        release["full"]["channel_id"] = "different"
    if case == "missing_playlist":
        release["short"]["playlist_id"] = "gone"
    if case == "stale_clip":
        release["clip_id"] = "f"*32
    if case == "duplicate":
        release["posts"][1] = release["posts"][0]
    assert submit(prepared, release).status_code in (400,409)
    assert prepared.get("/youtube/exports/1").json() is None
    assert prepared.get(BASE + "/shorts").json()[0]["status"] == "ready"
    assert not google and not any(method == "POST" for method, _, _ in platform)
    assert prepared.get(BASE).json()["posts"] == []


def test_private_result_blocks_linked_posts_only(prepared, release, platform, google, monkeypatch):
    upload = youtube_upload.upload

    def restricted(engine, assembly_id, path, meta, image):
        upload(engine, assembly_id, path, meta.model_copy(update={"privacy": "private"}), image)
    monkeypatch.setattr(youtube_upload, "upload", restricted)
    assert submit(prepared, release).status_code == 202
    assert len(google) == 1
    assert prepared.get(BASE + "/shorts").json()[0]["status"] == "failed"
    assert [b["content"] for _, path, b in platform if path == "/posts"] == ["Video"]*2
    assert sorted(p["status"] for p in prepared.get(BASE).json()["posts"]) == ["failed"]*2 + ["processing"]*2


def test_existing_parent_and_only_selected_destinations(prepared, release, platform, google):
    assert submit(prepared, {"previewed": True, "confirmed": True, "full": release.pop("full")}).status_code == 202
    release.update(parent_id="yt-full", posts=[release["posts"][3]])
    assert submit(prepared, release).status_code == 202
    assert len(google) == 2
    assert [b["platforms"][0]["platform"] for _, path, b in platform if path == "/posts"] == ["instagram"]
    assert prepared.get(BASE + "/shorts").json()[0]["video_id"] == "yt-short"
    assert google[1][0].description == "Full video on my channel\nhttps://www.youtube.com/watch?v=yt-full"


def test_tiktok_pause_blocks_stale_selections_but_allows_instagram(prepared, release, platform, google):
    pause = "/zernio/tiktok-pause?paused="
    assert prepared.put(pause + "true").status_code == 204
    assert prepared.get("/").json()["tiktok_paused"]
    assert submit(prepared, release).status_code == 400
    assert prepared.post(BASE + "/publish/" + release["posts"][0]["video_id"], json=INPUT).status_code == 400
    assert not google and not platform
    release["posts"] = release["posts"][2:]
    assert submit(prepared, release).json()["count"] == 4
    assert not any("tt/" in path for _, path, _ in platform)
    assert prepared.put(pause + "false").status_code == 204
    assert not prepared.get("/").json()["tiktok_paused"]
