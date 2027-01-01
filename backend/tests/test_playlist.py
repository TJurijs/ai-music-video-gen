"""Playlist import is read-only on external services. Simulate references and receipts."""

import json
from pathlib import Path
import subprocess

from fastapi import HTTPException
import httpx
import pytest
from sqlmodel import Session, select

from app.config import settings
from app.models import GenerationJob, SocialPost, SocialVideo, YouTubeShort, YouTubeUpload
from app.routers import connections, projects
from app.services import playlist_library as library, playlist_scan as scan, youtube_auth, youtube_shorts, zernio
from app.services import social_status
from test_connections import ui as ui, prepared as prepared, CHANNEL

CHANNEL_ID = CHANNEL["id"]
FULL = "full_song01"
SHORT = "short_song1"
PLAYLIST = {"id": "PLmusic", "name": "AI Music videos"}
ACCOUNT = {"platform": "tiktok", "id": "tt", "username": "artist", "reconnect": False}
SONG = dict(id=FULL, title="Письма — автор", duration=8, filename="original.mp4", privacy="public")
CLIP = dict(id=SHORT, title="Письма", duration=3, filename="", privacy="public", method="link", parent=FULL)


@pytest.fixture
def catalog(prepared, monkeypatch):
    monkeypatch.setattr(scan, "scan", lambda owner: (PLAYLIST, [SONG, CLIP], 0))
    monkeypatch.setattr(scan, "history", lambda *args: [dict(ACCOUNT, matches={}, count=0, error=False)])
    return prepared


def test_import_matches_without_changing_original_and_refresh_is_idempotent(catalog, test_engine, monkeypatch):
    monkeypatch.setattr(scan, "scan", lambda owner: (PLAYLIST, [dict(SONG, filename="final.mp4")], 0))
    monkeypatch.setattr(youtube_shorts, "source_info", lambda p: (7310, 800, 450))
    assert catalog.get("/playlist").json() is None
    item = catalog.post("/playlist/refresh").json()["items"][0]
    assert item["assembly"] != 1 and item["url"].endswith(".mp4")
    export, = catalog.get("/social-sources").json()["files"]
    assert export["video_id"] == FULL and not export["standalone"]
    assert catalog.post("/playlist/refresh").json()["items"][0]["assembly"] == item["assembly"]
    with Session(test_engine) as db:
        assert not db.get(YouTubeUpload, 1)
        assert [p["id"] for p in projects.list_projects(db)] == [1]
        assert connections.export_path(db, item["assembly"]).read_bytes() == b"video"
        assert len(db.exec(select(GenerationJob)).all()) == 2
    monkeypatch.setattr(scan, "scan", lambda owner: (_ for _ in ()).throw(youtube_auth.YouTubeError("offline")))
    assert catalog.post("/playlist/refresh").status_code == 400
    assert catalog.get("/playlist").json()["items"] == [item]


def test_playlist_identifies_failed_covers_without_marking_the_videos_failed(catalog, test_engine, monkeypatch):
    monkeypatch.setattr(scan, "scan", lambda owner: (PLAYLIST, [dict(SONG, filename="final.mp4")], 0))
    monkeypatch.setattr(youtube_shorts, "source_info", lambda p: (7310, 800, 450))
    assembly = catalog.post("/playlist/refresh").json()["items"][0]["assembly"]
    with Session(test_engine) as db:
        db.get(YouTubeUpload, assembly).thumbnail_error = "Limit"
        db.add(YouTubeShort(id="clip", assembly_id=assembly, source_video_id=FULL, channel_id=CHANNEL_ID,
                           video_id=SHORT, status="completed", start_ms=0, end_ms=3000, focus=50, thumbnail_error="Limit"))
        db.commit()
    item = catalog.get("/playlist").json()["items"][0]
    assert item["thumbnail_errors"] == ["full", "short"]
    assert item["shorts"][0]["id"] == SHORT and item["assembly"] == assembly
    with Session(test_engine) as db:
        db.get(YouTubeUpload, assembly).thumbnail_error = None
        db.get(YouTubeShort, "clip").thumbnail_error = None
        db.commit()
    assert not catalog.get("/playlist").json()["items"][0].get("thumbnail_errors")


def test_title_match_requires_review_and_decision_persists(catalog, monkeypatch):
    monkeypatch.setattr(scan, "scan", lambda owner: (PLAYLIST, [SONG, dict(CLIP, method="title")], 0))
    catalog.post("/playlist/refresh")
    route = f"/playlist/{SHORT}/decision"
    assert catalog.post(route, json={"slot": "pair", "value": "another"}).status_code == 409
    assert catalog.post(route, json={"slot": "pair", "value": FULL}).status_code == 200
    assert catalog.post("/playlist/refresh").json()["items"][0]["shorts"][0]["method"] == "confirmed"
    assert len(catalog.post(route, json={"slot": "pair", "value": "full"}).json()["items"]) == 2


@pytest.mark.asyncio
async def test_overview_follows_background_uploads_without_opening_a_song(catalog, test_engine, monkeypatch):
    import asyncio
    from contextlib import suppress

    monkeypatch.setattr(scan, "scan", lambda owner: (PLAYLIST, [dict(SONG, filename="final.mp4")], 0))
    monkeypatch.setattr(youtube_shorts, "source_info", lambda p: (8000, 800, 450))
    assembly = catalog.post("/playlist/refresh").json()["items"][0]["assembly"]
    with Session(test_engine) as db:
        db.add(YouTubeShort(id="c"*32, assembly_id=assembly, start_ms=0, end_ms=3000, focus=50,
                            channel_id=CHANNEL_ID, source_video_id=FULL, status="running"))
        db.add(SocialVideo(id="d"*32, assembly_id=assembly, source="full", status="ready"))
        db.flush()
        db.add(SocialPost(id="pending", video_id="d"*32, platform="tiktok", account_id="tt",
                          username="artist", caption="Video", status="processing", remote_id="original"))
        db.commit()
    song, = catalog.get("/playlist").json()["items"]
    assert song["short_activity"] == "running" and not song["shorts"]
    assert song["accounts"][0]["full"] == "processing"

    def request(key, method, path, **kwargs):
        assert method == "GET" and key == "key"
        if path == "/jobs/job_post_original":
            return {"status": "succeeded"}
        assert path == "/posts/original"
        return {"id": "original", "platforms":[{"accountId":"tt","platform":"tiktok","status":"published"}]}

    monkeypatch.setattr(zernio, "_request", request)
    worker = asyncio.create_task(social_status.follow_uploads(test_engine, lambda: "key"))
    try:
        with Session(test_engine) as db:
            cut = db.get(YouTubeShort, "c"*32)
            cut.status, cut.video_id = "completed", SHORT
            db.commit()
        for _ in range(50):
            await asyncio.sleep(.02)
            song, = catalog.get("/playlist").json()["items"]
            if song["accounts"][0]["full"] == "published":
                break
        assert song["accounts"][0]["full"] == "published"
        assert song["short_activity"] is None and song["shorts"][0]["id"] == SHORT
    finally:
        worker.cancel()
        with suppress(asyncio.CancelledError):
            await worker


def test_mark_is_per_account_and_format_and_blocks_duplicate(catalog, test_engine):
    catalog.post("/playlist/refresh")
    mark = {"slot": "short", "account_id": "tt", "value": "posted"}
    route = f"/playlist/{FULL}/decision"
    assert catalog.post(route, json=mark).status_code == 200
    account = catalog.post("/playlist/refresh").json()["items"][0]["accounts"][0]
    assert account["short"] == "posted" and account["full"] == "unmatched"
    with Session(test_engine) as db:
        parent = YouTubeUpload(channel_id=CHANNEL_ID, video_id=FULL)
        with pytest.raises(HTTPException, match="already"):
            library.guard(db, parent, "tt", "short")
        library.guard(db, parent, "tt", "full")
        library.guard(db, parent, "other", "short")
    assert (
        catalog.post(route, json={**mark, "value": "reset"}).json()["items"][0]["accounts"][0]["short"]
        == "unmatched"
    )


def sample(path, size, duration):
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            f"testsrc2=s={size}:r=12:d={duration}",
            "-f",
            "lavfi",
            "-i",
            f"anullsrc=r=44100:d={duration}",
            "-c:v",
            "libx264",
            "-c:a",
            "aac",
            str(path),
        ],
        check=True,
        timeout=30,
    )
    return path.read_bytes()


def test_open_local_video_without_youtube_reuses_clip_and_keeps_projects_clean(ui, tmp_path, test_engine):
    route = "/social-sources"
    assert ui.get(route).json()["files"] == []
    video = sample(tmp_path / "song.mp4", "320x180", 5)
    assert ui.post(route, files={"file": ("bad.mov", video)}).status_code == 400
    assert ui.post(route, files={"file": ("bad.mp4", b"invalid")}).status_code == 400
    opened = ui.post(route, files={"file": ("../../My song.mp4", video)}).json()
    item, = ui.get(route).json()["files"]
    assert item["title"] == "My song" and item["standalone"] and item["id"] == opened["id"]
    clips = f"/social/{item['id']}/shorts"
    assert ui.post(clips, json={"start_ms": 1000, "end_ms": 3000, "focus": 40}).status_code == 202
    assert ui.post(route, files={"file": ("renamed.mp4", video)}).json()["id"] == item["id"]
    assert ui.get(clips).json()[0]["status"] == "ready"
    with Session(test_engine) as db:
        assert projects.list_projects(db) == []
        assert not db.exec(select(YouTubeUpload)).all()
        source = connections.export_path(db, item["id"])
        assert source.read_bytes() == video
        source.unlink()
    assert ui.get(route).json()["files"] == []
    assert ui.get(clips).status_code == 409


def test_import_mp4_and_published_short(catalog, tmp_path, monkeypatch):
    item = catalog.post("/playlist/refresh").json()["items"][0]
    assert not item["url"]
    url = f"/playlist/{FULL}/media"
    full, clip = sample(tmp_path / "full.mp4", "320x180", 8), sample(tmp_path / "short.mp4", "180x320", 3)

    def attach(file, suffix=""):
        return catalog.post(url + suffix, files={"file": ("../../name.mp4", file)})

    assert attach(b"not video").status_code == 400
    assert attach(clip).status_code == 400
    assert attach(clip, "?clip=" + SHORT).status_code == 409
    result = attach(full).json()["items"][0]
    assert result["url"] and not result["has_clip"]
    opened = catalog.post("/social-sources", files={"file": ("original.mp4", full)}).json()
    assert opened["id"] == result["assembly"] and opened["video_id"] == FULL
    assert attach(full).status_code == 409
    assert attach(full, "?clip=" + SHORT).status_code == 400
    assert attach(clip, "?clip=" + SHORT).json()["items"][0]["shorts"][0]["local"]
    assert attach(clip, "?clip=" + SHORT).status_code == 409
    cut = catalog.get(f"/social/{result['assembly']}/shorts").json()[0]
    assert cut["imported"] and cut["video_id"] == SHORT and cut["status"] == "completed"
    assert cut["url"] and not (Path(settings.storage_dir) / "name.mp4").exists()
    # No public URL and no similar title. The saved source ID still pairs them.
    renamed = dict(id=SHORT, duration=3, title="Different teaser", privacy="public", filename="")
    monkeypatch.setattr(scan, "scan", lambda owner: (PLAYLIST, [SONG, renamed], 0))
    refreshed, = catalog.post("/playlist/refresh").json()["items"]
    assert refreshed["id"] == FULL and refreshed["shorts"][0]["id"] == SHORT
    assert refreshed["shorts"][0]["method"] == "receipt"


def test_prepare_new_short_from_library_and_attach_handmade(catalog, tmp_path, monkeypatch):
    monkeypatch.setattr(scan, "scan", lambda owner: (PLAYLIST, [SONG], 0))
    catalog.post("/playlist/refresh")
    url = f"/playlist/{FULL}/media"
    full = sample(tmp_path / "full.mp4", "320x180", 8)
    clip = sample(tmp_path / "short.mp4", "180x320", 3)
    item = catalog.post(url, files={"file": ("a.mp4", full)}).json()["items"][0]
    assert catalog.post(url + "?clip=new", files={"file": ("b.mp4", clip)}).status_code == 200
    route = f"/social/{item['assembly']}/shorts"
    assert catalog.post(route, json={"start_ms": 1500, "end_ms": 2900, "focus": 40}).status_code == 202
    cuts = catalog.get(route).json()
    assert len(cuts) == 2 and all(r["url"] and r["status"] == "ready" and not r["video_id"] for r in cuts)
    assert cuts[0]["start_ms"] == 1500 and cuts[1]["imported"]


def test_removed_post_survives_cached_match_and_new_post_blocks_duplicates(catalog, tmp_path, monkeypatch, test_engine):
    monkeypatch.setattr(scan, "history", lambda *args: [dict(ACCOUNT, matches={FULL: "old"}, count=1, error=False)])
    catalog.post("/playlist/refresh")
    media = sample(tmp_path / "full.mp4", "320x180", 8)
    item = catalog.post(f"/playlist/{FULL}/media", files={"file": ("full.mp4", media)}).json()["items"][0]
    assembly = item["assembly"]
    video_id = "c" * 32
    with Session(test_engine) as db:
        db.add(SocialVideo(id=video_id, assembly_id=assembly, source="full", status="ready"))
        db.flush()
        db.add(SocialPost(id="old", video_id=video_id, platform="tiktok", account_id="tt",
                          username="artist", caption="Video", status="published"))
        db.commit()
    assert catalog.get("/playlist").json()["items"][0]["accounts"][0]["full"] == "published"
    assert catalog.post(f"/social/{assembly}/removed/old").status_code == 204
    history = catalog.post("/playlist/refresh").json()["items"][0]["accounts"][0]
    assert history["full"] == "missing" and history["short"] == "review"
    with Session(test_engine) as db:
        parent = db.get(YouTubeUpload, assembly)
        library.guard(db, parent, "tt", "full", playlist=True)
        db.add(SocialPost(id="new", video_id=video_id, platform="tiktok", account_id="tt",
                          username="artist", caption="Video", status="published"))
        db.commit()
        with pytest.raises(HTTPException, match="Already submitted"):
            library.guard(db, parent, "tt", "full", playlist=True)
    assert catalog.get("/playlist").json()["items"][0]["accounts"][0]["full"] == "published"


def test_read_all_pages_skip_foreign_and_match_only_with_evidence(monkeypatch):
    monkeypatch.setattr(scan.youtube_upload, "playlists", lambda owner: [PLAYLIST])
    monkeypatch.setattr(youtube_auth, "upload_token", lambda owner: "mock")

    def get(self, url, params):
        if url.endswith("/playlistItems"):
            if not params.get("pageToken"):
                result = {"nextPageToken": "two", "items": [{"contentDetails": {"videoId": FULL}}]}
            else:
                result = {
                    "items": [{"contentDetails": {"videoId": i}} for i in [SHORT, "otherOwner1", "song_short2"]]
                }
        else:
            assert set(params["id"].split(",")) == {FULL, SHORT, "otherOwner1", "song_short2"}

            def video(vid, title, seconds, description="", owner=CHANNEL_ID):
                return {
                    "id": vid,
                    "snippet": {"channelId": owner, "title": title, "description": description},
                    "contentDetails": {"duration": seconds},
                    "status": {"privacyStatus": "public"},
                }

            result = {
                "items": [
                    video(FULL, "Song", "PT3M14S"),
                    video(SHORT, "Music", "PT39S", f"https://youtu.be/{FULL}"),
                    video("otherOwner1", "Foreign", "PT2M", owner="other"),
                    video("song_short2", "Unrelated", "PT25S"),
                ]
            }
        return httpx.Response(200, json=result, request=httpx.Request("GET", url))

    monkeypatch.setattr(httpx.Client, "get", get)
    _, items, skipped = scan.scan(CHANNEL_ID)
    assert skipped == 1 and items[1]["parent"] == FULL and items[1]["method"] == "link"
    assert "parent" not in items[2] and items[0]["duration"] == 194
    inferred = scan.pair([dict(SONG, links=[]), dict(id=SHORT, title="Письма", duration=3, links=[])])
    assert inferred[1]["method"] == "title"
    assert scan.LINK.findall(f"https://www.youtube.com/watch?x=y&v={FULL}&t=20") == [FULL]


def test_history_does_not_confirm_a_caption_or_leak_raw_data(monkeypatch):
    monkeypatch.setattr(zernio, "accounts", lambda key: [ACCOUNT])

    def request(key, method, path, params):
        assert method == "GET"
        if path == "/accounts/tt/posts":
            return {"data": [dict(id="post", platform="tiktok", message="")]}
        if path == "/posts":
            return {"data": []}
        if "cursor" not in params:
            return {"data": [], "pagination": {"hasMore": True, "nextCursor": "p2"}}
        return {
            "data": [
                dict(
                    id="post",
                    accountId="tt",
                    platform="tiktok",
                    content=SONG["title"] + " private words",
                    platformPostUrl="https://evil.example/",
                )
            ]
        }

    monkeypatch.setattr(zernio, "_request", request)
    result = scan.history("key", [SONG], [])
    assert result[0]["matches"] == {FULL: ""} and result[0]["count"] == 1
    assert "private words" not in json.dumps(result)


def test_caption_with_author_omitted_or_original_file_title():
    item = dict(SONG, filename="Pilgrims.mp4")
    assert scan.caption_matches(item, "письма ai", [])
    assert scan.caption_matches(item, "pilgrims ai", [])
    assert not scan.caption_matches(item, "love song", [])


def test_live_history_includes_uncached_posts_and_deduplicates(monkeypatch):
    monkeypatch.setattr(zernio, "accounts", lambda key: [ACCOUNT])
    url = "https://www.tiktok.com/@artist/video/103"

    def request(key, method, path, params):
        if path == "/accounts/tt/posts":
            assert params == {"limit": 100}
            return {"data": [dict(id="103", platform="tiktok", message="Письма", permalink=url+"?utm_source=x"),
                             dict(id="102", platform="tiktok", message="other", permalink=url+"2")]}
        if path == "/external-posts":
            return {"data": [dict(platformPostId="102", accountId="tt", platform="tiktok", content="other")]}
        return {"data": []}

    monkeypatch.setattr(zernio, "_request", request)
    history, = scan.history("key", [SONG], [])
    assert history["matches"] == {FULL: url} and history["count"] == 2 and not history["error"]


def test_revalidate_library_at_submission(catalog, test_engine):
    catalog.post("/playlist/refresh")
    with Session(test_engine) as db:
        parent = YouTubeUpload(assembly_id=1, channel_id=CHANNEL_ID, video_id=FULL)
        with pytest.raises(HTTPException, match="already has a YouTube Short"):
            library.guard(db, parent, None, "short", playlist=True)
        with pytest.raises(HTTPException, match="refresh"):
            library.guard(db, parent, "other-account", "short", playlist=True)
        library.guard(db, parent, "tt", "short", playlist=True)


def test_matching_filename_requires_matching_size_when_available(catalog, monkeypatch):
    monkeypatch.setattr(scan, "scan", lambda owner: (PLAYLIST, [dict(SONG, filename="final.mp4", size=999)], 0))
    monkeypatch.setattr(youtube_shorts, "source_info", lambda p: (8000, 800, 450))
    assert not catalog.post("/playlist/refresh").json()["items"][0]["url"]


def test_recheck_live_missing_short_and_archive_only_confirmed(catalog, tmp_path, monkeypatch, test_engine):
    catalog.post("/playlist/refresh")
    full = sample(tmp_path / "full.mp4", "320x180", 8)
    clip = sample(tmp_path / "short.mp4", "180x320", 3)
    url = f"/playlist/{FULL}/media"
    item = catalog.post(url, files={"file": ("full.mp4", full)}).json()["items"][0]
    assembly = item["assembly"]
    base = f"/social/{assembly}"
    assert catalog.post(url+"?clip="+SHORT, files={"file": ("clip.mp4", clip)}).is_success
    cut = catalog.get(base+"/shorts").json()[0]
    with Session(test_engine) as db:
        for i, source in enumerate(("full", cut["id"])):
            video_id = str(i)*32
            db.add(SocialVideo(id=video_id, assembly_id=assembly, source=source, status="ready"))
            db.flush()
            db.add(SocialPost(id=f"delivery{i}", video_id=video_id, platform="tiktok", account_id="tt",
                              username="artist", caption="Video", status="published", linkable=True, remote_id=f"post{i}"))
        db.commit()

    def yt(vid, privacy="public"):
        return dict(id=vid, snippet=dict(channelId=CHANNEL_ID),
                    status=dict(privacyStatus=privacy, uploadStatus="processed"))
    youtube = [yt(FULL)]
    monkeypatch.setattr(youtube_auth, "upload_token", lambda c: "fake" if c == CHANNEL_ID else pytest.fail(c))
    monkeypatch.setattr(httpx, "get", lambda url, **kw: httpx.Response(
        200, json={"items": youtube}, request=httpx.Request("GET", url)))
    monkeypatch.setattr(connections, "publishing_key", lambda: "fake")
    monkeypatch.setattr(zernio, "accounts", lambda key: [ACCOUNT])
    monkeypatch.setattr(zernio, "tiktok_paused", lambda: False)
    posts = [dict(id="40", platform="tiktok")]
    paging = {"hasMore": False}

    def request(key, method, path, **kwargs):
        assert method == "GET"
        if path == "/accounts/tt/posts":
            return dict(data=posts, pagination=paging)
        assert path in ("/posts/post0", "/posts/post1")
        return dict(id=path.split("/")[-1], platforms=[dict(platform="tiktok", accountId="tt",
                    platformPostId="4"+path[-1], status="published")])

    monkeypatch.setattr(zernio, "_request", request)
    route = base+"/live"

    def check():
        return {r["id"]:r["status"] for r in catalog.post(route).json()}

    assert check() == {FULL:"live", SHORT:"missing", "delivery0":"live", "delivery1":"missing"}
    assert catalog.get(base+"/shorts").json()[0]["video_id"] == SHORT
    assert catalog.post(route, json={"ids":[FULL]}).status_code == 409
    youtube.append(yt(SHORT, "private"))
    assert check()[SHORT] == "private"
    confirm = {"ids":[SHORT, "delivery1"]}
    assert catalog.post(route, json=confirm).status_code == 409
    youtube.pop()
    posts.append(dict(id="41",platform="tiktok"))
    assert catalog.post(route, json=confirm).status_code == 409
    posts.pop()
    paging["hasMore"] = True  # No next cursor, so the list is incomplete.
    assert check()["delivery1"] == "unknown"
    assert catalog.post(route, json=confirm).status_code == 409
    paging["hasMore"] = False
    assert catalog.post(route, json=confirm).is_success
    assert catalog.post(route, json=confirm).status_code == 409
    assert check() == {FULL:"live", "delivery0":"live"}
    old, = catalog.get(base+"/shorts").json()
    assert old["status"] == "removed" and old["url"] and not old["video_id"] and old["removed_video_id"] == SHORT
    assert catalog.post(base+"/prepare/"+cut["id"]).status_code == 409
    # Even a stale playlist scan must not resurrect the deleted version.
    song, = catalog.post("/playlist/refresh").json()["items"]
    assert not song["shorts"] and not song["has_clip"]
    assert song["accounts"][0]["short"] == "missing" and song["accounts"][0]["full"] == "published"
    with Session(test_engine) as db:
        parent = db.get(YouTubeUpload, assembly)
        library.guard(db, parent, None, "short", playlist=True)
        library.guard(db, parent, "tt", "short", playlist=True)
        with pytest.raises(HTTPException, match="Already submitted"):
            library.guard(db, parent, "tt", "full", playlist=True)
    assert catalog.post(base+"/shorts", json={"start_ms":0,"end_ms":3000,"fit":True}).status_code == 202
    fresh, saved = catalog.get(base+"/shorts").json()
    assert fresh["status"] == "ready" and fresh["fit"] and fresh["url"] and saved["url"] == cut["url"]
