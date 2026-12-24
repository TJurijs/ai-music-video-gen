"""Isolated UI credentials and fake Google. Never contacts an external service."""
import base64
import hashlib
from io import BytesIO
import json
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

from fastapi import FastAPI
from fastapi.testclient import TestClient
import httpx
import pytest
from sqlmodel import Session

from app.config import settings
from app.database import get_session
from app.models import GenerationJob, Project, Scene, YouTubeUpload
from app.routers import connections
from app.services import local_credentials as vault, youtube_auth as auth, youtube_upload as yt


ORIGIN = "http://127.0.0.1:3000"
HEADERS = {"Origin": ORIGIN, "X-Studio-UI": "connections"}
CLIENT = {"installed": {"client_id": "test.apps.googleusercontent.com", "client_secret": "local-secret",
                        "token_uri": "https://invalid.example/steal"}}
CHANNEL = {"id": "test-channel", "name": "Channel name"}
META = {"channel_id": CHANNEL["id"], "title": "My video", "confirmed": True,
        "made_for_kids": False, "synthetic": True}


@pytest.fixture
def ui(test_engine, monkeypatch, tmp_path):
    monkeypatch.setattr(vault, "ROOT", tmp_path / "per-user")
    monkeypatch.setattr(settings, "storage_dir", str(tmp_path / "storage"))
    config = SimpleNamespace(openrouter_api_key="inherited-secret", fal_api_key="")
    monkeypatch.setattr(connections, "provider_settings", vault.ProviderSettings(config))
    app = FastAPI()
    app.include_router(connections.router, prefix="/api/connections")

    def db():
        with Session(test_engine) as session:
            yield session

    app.dependency_overrides[get_session] = db
    with TestClient(app, base_url=ORIGIN + "/api/connections", headers=HEADERS, client=("127.0.0.1", 32100)) as client:
        yield client
    auth.disconnect(remove_client=True)


def test_chatgpt_connection_only_manages_local_studio_preference(ui, monkeypatch):
    from app.services import chatgpt

    async def connect():
        vault.write(chatgpt.PREFERENCE, {"models": {"codex/demo": {"name": "Demo"}}})

    monkeypatch.setattr(chatgpt, "connect", connect)
    assert ui.put("/chatgpt", headers={"Origin": "https://example.org"}).status_code == 403
    assert ui.get("/").json()["chatgpt"]["connected"] is False
    assert ui.put("/chatgpt").status_code == 204
    assert ui.get("/").json()["chatgpt"]["models"] == ["Demo"]
    assert ui.delete("/chatgpt").status_code == 204
    assert not chatgpt.saved()


def test_keys_are_private_and_revert_without_restarting(ui):
    assert ui.get("/").json()["providers"]["openrouter"]["source"] == "environment"
    response = ui.put("/keys/openrouter", json={"key": "new-secret"})
    assert response.status_code == 204 and not response.content
    assert connections.provider_settings.settings.openrouter_api_key == "new-secret"
    response = ui.get("/")
    assert response.headers["cache-control"] == "no-store"
    assert "secret" not in response.text
    assert response.json()["providers"]["openrouter"] == {"source": "local", "fallback": True}
    config = SimpleNamespace(openrouter_api_key="", fal_api_key="")
    vault.ProviderSettings(config)
    assert config.openrouter_api_key == "new-secret"
    assert ui.delete("/keys/openrouter").status_code == 204
    assert connections.provider_settings.settings.openrouter_api_key == "inherited-secret"
    assert ui.put("/keys/fal", json={"key": "fal-secret"}).status_code == 204
    assert connections.provider_settings.settings.fal_api_key == "fal-secret"
    assert ui.delete("/keys/fal").status_code == 204
    assert not connections.provider_settings.settings.fal_api_key


def test_key_errors_never_echo_credentials_or_accept_foreign_origins(ui):
    for headers in ({"Origin": "https://example.org"}, {"X-Studio-UI": ""}, {"Host": "example.org"}):
        assert ui.put("/keys/fal", json={"key": "valid-secret"}, headers=headers).status_code == 403
    for data in (b"secret!", b'{"key":"secret key"}', b'{"key":{"secret":true}}'):
        response = ui.put("/keys/fal", content=data)
        assert response.status_code == 400
        assert "secret" not in response.text
    assert not vault.read("fal.json")
    assert ui.put("/keys/unknown", json={"key": "valid-secret"}).status_code == 404


def test_desktop_client_scope_and_loopback(ui, monkeypatch):
    assert ui.put("/youtube/client", json={"web": CLIENT["installed"]}).status_code == 400
    assert ui.put("/youtube/client", json=CLIENT).status_code == 204
    assert "token_uri" not in auth.desktop()
    assert ui.get("/").json()["youtube"]["configured"]
    assert "secret" not in ui.get("/").text
    response = ui.post("/youtube/connect")
    assert response.status_code == 200 and "secret" not in response.text
    url = urlsplit(response.json()["url"])
    assert url.hostname == "accounts.google.com"
    params = parse_qs(url.query)
    assert params["scope"] == [auth.SCOPES]
    callback = params["redirect_uri"][0]
    assert callback.startswith("http://127.0.0.1:")

    def exchange(client, **fields):
        assert fields["redirect_uri"] == callback
        digest = hashlib.sha256(fields["code_verifier"].encode()).digest()
        assert base64.urlsafe_b64encode(digest).decode().rstrip("=") == params["code_challenge"][0]
        return {"scope": auth.SCOPES, "access_token": "temporary", "refresh_token": "private-token"}

    monkeypatch.setattr(auth, "exchange", exchange)
    monkeypatch.setattr(auth, "identify", lambda _: CHANNEL)
    with httpx.Client(trust_env=False) as local:
        assert local.get(callback, params={"state": "forged", "code": "bogus"}).status_code == 400
        assert vault.read(vault.GRANT) is None
        result = local.get(callback, params={"state": params["state"][0], "code": "test"})
    assert result.status_code == 303
    assert result.headers["location"] == ORIGIN + "/connections?youtube=connected"
    status = ui.get("/")
    assert status.json()["youtube"]["channel"] == CHANNEL
    assert "private-token" not in status.text and "temporary" not in status.text
    assert ui.put("/youtube/client", json=CLIENT).status_code == 400
    assert ui.delete("/youtube/channel").status_code == 204
    assert vault.read(vault.GRANT) is None and auth.desktop()
    assert ui.delete("/youtube/client").status_code == 204
    assert not ui.get("/").json()["youtube"]["configured"]


def test_switch_preserves_original_until_google_confirms(ui, monkeypatch):
    auth.import_client(CLIENT)
    original = auth.desktop()
    grant = {"channel": CHANNEL, "refresh_token": "private-token"}
    vault.write(vault.GRANT, grant)
    replacement = {"installed": {"client_id": "new.apps.googleusercontent.com", "client_secret": "new-secret"}}
    path = "/youtube/client?stage=true"
    assert ui.put(path, json=replacement).status_code == 204
    status = ui.get("/")
    assert status.json()["youtube"]["switch_pending"]
    assert status.json()["youtube"]["channel"] == CHANNEL
    assert "secret" not in status.text and "private-token" not in status.text

    def exchange(client, **fields):
        if fields["grant_type"] == "refresh_token":
            assert client == original and fields["refresh_token"] == grant["refresh_token"]
            return {"access_token": "original-access"}
        assert client == replacement["installed"]
        return {"access_token": "new-access", "refresh_token": "new-token", "scope": auth.SCOPES}

    monkeypatch.setattr(auth, "exchange", exchange)
    monkeypatch.setattr(auth, "identify", lambda _: CHANNEL)
    assert auth.upload_token(CHANNEL["id"]) == "original-access"
    assert ui.delete("/youtube/replacement").status_code == 204
    assert auth.desktop() == original and vault.read(vault.GRANT) == grant
    assert not auth.status()["switch_pending"]
    assert ui.delete("/youtube/replacement").status_code == 400
    assert ui.put(path, json=replacement).status_code == 204

    def callback(**query):
        url = ui.post("/youtube/connect").json()["url"]
        params = parse_qs(urlsplit(url).query)
        assert params["client_id"] == [replacement["installed"]["client_id"]]
        with httpx.Client(trust_env=False) as local:
            response = local.get(params["redirect_uri"][0], params={"state": params["state"][0], **query})
        assert response.status_code == 303
        return response.headers["location"]

    assert callback(error="access_denied").endswith("youtube=cancelled")
    assert auth.status()["switch_pending"]
    assert auth.upload_token(CHANNEL["id"]) == "original-access"
    assert callback(code="valid").endswith("youtube=connected")
    assert not auth.status()["switch_pending"]
    assert auth.desktop() == replacement["installed"]
    assert vault.read(vault.GRANT) == {"channel": CHANNEL, "refresh_token": "new-token"}


def test_google_channel_must_match_before_sending(ui, monkeypatch):
    auth.import_client(CLIENT)
    vault.write(vault.GRANT, {"channel": CHANNEL, "refresh_token": "private-token"})
    monkeypatch.setattr(auth, "exchange", lambda *a, **k: {"access_token": "new"})
    monkeypatch.setattr(auth, "identify", lambda token: {"id": "other"})
    with pytest.raises(auth.YouTubeError, match="mismatch"):
        auth.upload_token(CHANNEL["id"])


@pytest.fixture
def prepared(ui, test_engine, tmp_path):
    auth.import_client(CLIENT)
    vault.write(vault.GRANT, {"channel": CHANNEL, "refresh_token": "private-token"})
    path = tmp_path / "storage" / "1" / "final.mp4"
    path.parent.mkdir(parents=True)
    path.write_bytes(b"video")
    with Session(test_engine) as db:
        db.add(Project(id=1, name="Test"))
        db.commit()
        db.add(Scene(project_id=1, order=1, audio_start=0, audio_end=5, status="done"))
        db.add(GenerationJob(id=1, project_id=1, job_type="assembly", status="completed", result_path=str(path)))
        db.commit()
    return ui


def test_upload_requires_consent_correct_channel_complete_current_export(prepared, test_engine):
    send = lambda **changes: prepared.post("/youtube/exports/1", data={"metadata": json.dumps({**META, **changes})})
    assert send(confirmed=False).status_code == 400
    assert send(channel_id="other").status_code == 409
    assert send(title="   ").status_code == 400
    assert send(privacy="invalid").status_code == 400
    assert send(description="Ж" * 2501).status_code == 400
    with Session(test_engine) as db:
        job = db.get(GenerationJob, 1)
        job.request_json = '{"partial":true}'
        db.commit()
        assert send().status_code == 409
        job.request_json = None
        job.result_path = __file__
        db.commit()
        assert send().status_code == 409
        db.add(GenerationJob(id=2, project_id=1, job_type="assembly", status="running"))
        db.commit()
        assert send().status_code == 409
        assert db.get(YouTubeUpload, 1) is None


def test_upload_private_once_and_keep_link_on_thumbnail_failure(prepared, monkeypatch):
    requests = []

    def respond(request):
        requests.append(request)
        assert request.headers["authorization"] == "Bearer mock"
        if request.url.path.endswith("/videos"):
            payload = json.loads(request.content)
            assert payload["status"] == {"privacyStatus": "private", "containsSyntheticMedia": True,
                                         "selfDeclaredMadeForKids": False}
            return httpx.Response(200, headers={"Location": yt.UPLOAD + "/session"})
        if request.url.path.endswith("/session"):
            assert request.content == b"video"
            return httpx.Response(201, json={"id": "video-id", "status": {"privacyStatus": "private"}})
        assert request.url.path.endswith("/thumbnails/set")
        return httpx.Response(403)

    http_client = httpx.Client
    monkeypatch.setattr(yt, "upload_token", lambda _: "mock")
    monkeypatch.setattr(yt.httpx, "Client", lambda **kw: http_client(transport=httpx.MockTransport(respond), **kw))
    info = {"metadata": json.dumps(META)}
    path = "/youtube/exports/1"
    assert prepared.post(path, data=info, files={"thumbnail": ("fake.png", b"no")}).status_code == 400
    result = prepared.post(path, data=info, files={"thumbnail": ("t.jpg", b"\xff\xd8\xfftest")})
    assert result.status_code == 202
    status = prepared.get(path).json()
    assert status["video_id"] == "video-id" and status["status"] == "completed"
    assert status["title"] == META["title"]
    assert status["progress"] == 100 and "thumbnail" in status["message"]
    assert prepared.post(path, data=info).status_code == 409
    assert len(requests) == 3


def test_upload_resumes_from_google_offset_after_lost_reply(monkeypatch):
    monkeypatch.setattr(yt.time, "sleep", lambda _: None)
    sent = []
    def respond(request):
        sent.append(request.headers["Content-Range"])
        if len(sent) == 1:
            raise httpx.ReadTimeout("timeout")
        if len(sent) == 2:
            return httpx.Response(308, headers={"Range": "bytes=0-1"})
        assert request.content == b"cdef"
        return httpx.Response(201, json={"id": "abc"})

    with httpx.Client(transport=httpx.MockTransport(respond)) as http:
        assert yt.transfer(http, yt.UPLOAD, BytesIO(b"abcdef"), 6, lambda n: None)["id"] == "abc"
    assert sent == ["bytes 0-5/6", "bytes */6", "bytes 2-5/6"]


def test_never_forward_video_or_bearer_to_other_hosts():
    with httpx.Client(transport=httpx.MockTransport(
        lambda _: httpx.Response(200, headers={"Location": "https://example.org/"})
    )) as http, pytest.raises(auth.YouTubeError):
        yt.video_session(http, yt.Publish(**META), 123)


def test_playlist_permission_is_optional_and_upgrade_preserves_existing_channel(prepared):
    endpoint = "/youtube/exports/1"
    info = {"metadata": json.dumps({**META, "playlist_id": "PLtest"})}
    assert prepared.post(endpoint, data=info).status_code == 409
    response = prepared.post("/youtube/connect?playlists=true")
    params = parse_qs(urlsplit(response.json()["url"]).query)
    assert auth.PLAYLIST_SCOPE in params["scope"][0].split()
    assert auth.status()["channel"] == CHANNEL
    assert not auth.status()["playlist_access"]


@pytest.mark.parametrize("outcome", ["success", "denied", "wrong_channel"])
def test_playlist_is_verified_before_transfer_and_failure_does_not_repeat_video(prepared, monkeypatch, outcome):
    vault.write(vault.GRANT, {"channel": CHANNEL, "refresh_token": "private-token", "playlist_access": True})
    requests = []

    def respond(request):
        requests.append(request.url.path)
        if request.url.path.endswith("/playlists"):
            owner = "other" if outcome == "wrong_channel" else CHANNEL["id"]
            return httpx.Response(200, json={"items": [
                {"id": "PLtest", "snippet": {"title": "AI Music videos", "channelId": owner},
                 "status": {"privacyStatus": "public"}}]})
        if request.url.path.endswith("/videos"):
            return httpx.Response(200, headers={"Location": yt.UPLOAD + "/session"})
        if request.url.path.endswith("/session"):
            return httpx.Response(201, json={"id": "video-id", "status": {"privacyStatus": "public"}})
        assert request.url.path.endswith("/playlistItems")
        assert json.loads(request.content)["snippet"] == {
            "playlistId": "PLtest", "resourceId": {"kind": "youtube#video", "videoId": "video-id"}}
        return httpx.Response(403 if outcome == "denied" else 200)

    http_client = httpx.Client
    monkeypatch.setattr(yt, "upload_token", lambda _: "mock")
    monkeypatch.setattr(yt.httpx, "Client", lambda **kw: http_client(transport=httpx.MockTransport(respond), **kw))
    result = prepared.get("/youtube/playlists?channel_id=test-channel")
    assert result.json() == ([] if outcome == "wrong_channel" else [
        {"id": "PLtest", "name": "AI Music videos", "privacy": "public"}])
    path = "/youtube/exports/1"
    info = {"metadata": json.dumps({**META, "privacy": "public", "playlist_id": "PLtest"})}
    assert prepared.post(path, data=info).status_code == 202
    status = prepared.get(path).json()
    if outcome == "wrong_channel":
        assert status["status"] == "failed" and not status["video_id"]
        assert all(r.endswith("/playlists") for r in requests)
    else:
        assert status["video_id"] == "video-id" and status["status"] == "completed"
        assert ("playlist" in (status["message"] or "")) == (outcome == "denied")
        assert prepared.post(path, data=info).status_code == 409
        assert len(requests) == 5
