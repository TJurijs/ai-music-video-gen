"""No Suno login, credits or external network needed."""
import asyncio
import json
from types import SimpleNamespace

import pytest

from app.services import suno
from test_connections import ui as ui

KEY = "test-studio-request-1234"
CUSTOM = {"confirmed": True, "idempotency_key": KEY, "lyrics": "[Intro]\nFirst line",
          "style": "chamber folk", "controls": {"weirdness": 0.1, "style_influence": 0.86},
          "vocal_gender": "female", "duration": 120, "duration_strict": True}


@pytest.fixture(autouse=True)
def reset_login(monkeypatch):
    monkeypatch.setattr(suno, "_login", None)
    monkeypatch.setattr(suno, "_issue", None)


def test_local_status_never_opens_browser_or_creates_song(ui):
    assert ui.get("/suno").json() == {"connected": False, "issue": None, "pending": False, "workspace_access": False}
    assert ui.get("/suno/usage").status_code == 400
    assert ui.post("/suno/songs", json=CUSTOM).status_code == 400
    assert ui.post("/suno/connect", headers={"Origin": "https://example.org"}).status_code == 403
    assert ui.post("/suno/songs", json=CUSTOM, headers={"Origin": "https://example.org"}).status_code == 403
    assert ui.get("/suno", headers={"X-Studio-UI": ""}).status_code == 403
    assert not (suno.vault.ROOT / "Suno").exists()


def test_connect_and_cancel_use_local_callback_only(ui, monkeypatch):
    async def simulate(auth, *, open_url, timeout):
        assert auth.server_url == "https://api.suno.com/mcp"
        await open_url("http://127.0.0.1:8080/start")
        await asyncio.sleep(timeout)

    monkeypatch.setattr(suno, "authorize_in_browser", simulate)
    assert ui.post("/suno/connect").json() == {"url": "http://127.0.0.1:8080/start"}
    assert ui.get("/suno").json()["pending"]
    assert ui.post("/suno/connect").status_code == 400
    assert ui.delete("/suno").status_code == 204
    assert ui.get("/suno").json() == {"connected": False, "issue": None, "pending": False, "workspace_access": False}


def test_browser_failure_is_safe(ui, monkeypatch):
    async def simulate(*args, **kwargs):
        raise RuntimeError("sensitive provider message")

    monkeypatch.setattr(suno, "authorize_in_browser", simulate)
    response = ui.post("/suno/connect")
    assert response.status_code == 400
    assert "sensitive" not in response.text
    assert "sensitive" not in ui.get("/suno").text


@pytest.mark.parametrize("extra", [
    {"confirmed": False}, {"idempotency_key": "bad"}, {"lyrics": "  "}, {"duration": 14},
    {"duration": 361}, {"duration": None}, {"controls": {"weirdness": -1}},
    {"controls": {"style_influence": 1.1}}, {"controls": {"variety": 4.1}},
    {"controls": {"variety": 1.2}}, {"lyrics": "a" * 5001}, {"style": "b" * 1001},
    {"description": "Idea", "lyrics": None, "style": None, "negative_style": "exclude"},
    {"description": "mixing styles"}, {"instrumental": True}, {"token": "other"},
    {"server_url": "https://example.org"}, {"tool": "audio-download"},
])
def test_bad_request_never_generates(ui, monkeypatch, extra):
    monkeypatch.setattr(suno, "_call", lambda *_: pytest.fail("unexpected tool"))
    assert ui.post("/suno/songs", json={**CUSTOM, **extra}).status_code == 422


def test_generation_and_both_takes(ui, monkeypatch):
    calls = []

    async def tool(name, args):
        calls.append((name, args))
        if name == "account-usage":
            return {"suno_account": {"plan": {"name": "Pro"}, "credits_remaining": 850},
                    "allowed_models": ["v6"], "features": ["generate.custom"]}
        if name == "audio-create":
            return {"clip_ids": ["one", "two"]}
        assert name == "audio-wait"
        return {"clips": [{"id": "two", "status": "streaming", "title": "B",
                           "song_url": "https://invalid.example", "moderation_warning": "Style changed"},
                          {"id": "one", "status": "pending", "title": "A"}]}

    monkeypatch.setattr(suno, "_call", tool)
    assert ui.get("/suno/usage").json() == {
        "credits": 850, "plan": "Pro", "models": ["v6"], "features": ["generate.custom"]}
    response = ui.post("/suno/songs", json=CUSTOM)
    assert response.json() == {"ids": ["one", "two"]}
    assert calls[1] == ("audio-create", {**{k: v for k, v in CUSTOM.items() if k != "confirmed"},
                                         "duration_guidance": True})
    result = ui.post("/suno/takes", json=response.json()).json()
    assert result[0]["id"] == "one" and not result[0]["url"]
    assert result[1]["url"] == "https://suno.com/song/two" and result[1]["warning"]
    assert calls[2] == ("audio-wait", {"ids": ["one", "two"]})
    for ids in [[], ["one", "two", "three"], ["../other"]]:
        assert ui.post("/suno/takes", json={"ids": ids}).status_code == 422
    assert len(calls) == 3


def test_target_length_explicitly_disables_default_cutoff():
    args = suno.SongRequest(**{**CUSTOM, "duration_strict": False}).arguments()
    assert args["duration_strict"] is False
    args = suno.SongRequest(**{**CUSTOM, "duration_strict": False, "duration": None}).arguments()
    assert "duration_strict" not in args and "duration_guidance" not in args


def test_mcp_transport_maps_names_and_errors(ui, monkeypatch):
    calls = []

    async def status():
        return SimpleNamespace(state="authorized")

    class Client:
        def __init__(self, server, **kwargs):
            assert server == suno.SERVER and kwargs["auth"]

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            pass

        async def list_tools(self, cursor=None):
            return SimpleNamespace(tools=[SimpleNamespace(name="audio_create")], next_cursor=None)

        async def call_tool(self, name, args):
            calls.append((name, args))
            if len(calls) == 1:
                raise TimeoutError("secret")
            return SimpleNamespace(structured_content=None, is_error=False, content=[
                SimpleNamespace(type="text", text=json.dumps({"clip_ids": ["one", "two"]}))])

    monkeypatch.setattr(suno, "Client", Client)
    monkeypatch.setattr(suno, "_auth", lambda: SimpleNamespace(status=status))
    result = ui.post("/suno/songs", json=CUSTOM)
    assert result.status_code == 400 and "secret" not in result.text
    assert len(calls) == 1
    assert ui.post("/suno/songs", json=CUSTOM).json() == {"ids": ["one", "two"]}
    assert calls[0] == calls[1]
    assert calls[0][1]["idempotency_key"] == KEY


def test_unsupported_account_and_error_payload_are_safe(ui, monkeypatch):
    async def no_plan(*args):
        return {"private": "do not show"}

    monkeypatch.setattr(suno, "_call", no_plan)
    response = ui.get("/suno/usage")
    assert response.status_code == 400 and "do not show" not in response.text
    with pytest.raises(suno.SunoError, match="No song credits"):
        suno._payload(SimpleNamespace(is_error=True, structured_content={"code": "insufficient_credits"}))


def test_versions_shared_branch_safe_and_local(ui, monkeypatch):
    monkeypatch.setattr(suno, "_call", lambda *_: pytest.fail("No network calls for drafts"))
    path = "/suno/versions"
    assert ui.get(path).json() == {"versions": []}
    first = {"base": 0, "changes": {"lyrics": "  A\n\nB\n", "style": "quiet", "weirdness": 0}}
    one = ui.post(path, json=first).json()
    two = ui.post(path, json={"base": one["id"], "changes": {"style": "louder"}, "note": "Try brass"}).json()
    three = ui.post(path, json={"base": one["id"], "changes": {"lyrics": "C"}}).json()
    assert one["draft"]["lyrics"] == two["draft"]["lyrics"] == first["changes"]["lyrics"]
    assert two["draft"]["weirdness"] == 0 and three["draft"]["style"] == "quiet"
    assert ui.get(f"{path}/{one['id']}").json() == one
    summaries = ui.get(path).json()["versions"]
    assert [s["base"] for s in summaries] == [one["id"], one["id"], None]
    assert "draft" not in summaries[0] and summaries[1]["note"] == "Try brass"
    assert ui.post(path, json={"base": 0, "changes": {"confirmed": True}}).status_code == 422
    assert ui.post(path, json={"base": 909, "changes": {}}).status_code == 404
    assert ui.post(path, json={"base": 0, "changes": {"weirdness": 101}}).status_code == 422
    assert ui.get(path, headers={"Origin": "https://other.invalid"}).status_code == 403
    ui.headers.pop("Origin")
    ui.headers["X-Studio-UI"] = "songwriter"
    assert ui.get(path).status_code == 200
    assert ui.post(path, json=first).status_code == 200
    for other in ["/suno", "/suno/connect", "/suno/songs", "/suno/workspaces"]:
        assert ui.request("GET" if other == "/suno" else "POST", other).status_code == 403
    assert ui.get(path, headers={"Origin": "http://localhost:3000"}).status_code == 403


def test_suno_version_generate_keep_and_replay(ui, monkeypatch):
    calls = []

    async def simulate(name, args):
        calls.append((name, args))
        if name == "workspaces-list":
            return {"workspaces": [{"id": "ws-" + args["query"].split()[-1], "name": args["query"], "shared": False}]}
        if name == "audio-create":
            return {"clip_ids": ["one", "two"] if args["idempotency_key"] == KEY else ["three", "four"]}
        assert name == "workspaces-update-clips"
        return {"added": args["add"], "skipped": []}

    monkeypatch.setattr(suno, "_call", simulate)
    draft = {"lyrics": "  Text  ", "style": "sparse", "exclude": "brass", "bpm": "96", "key": "C",
             "weirdness": 0, "styleInfluence": 84, "variety": 0, "duration": "140", "vocal": "female", "model": "v6"}
    a = ui.post("/suno/versions", json={"base": 0, "changes": draft}).json()["id"]
    b = ui.post("/suno/versions", json={"base": a, "changes": {"lyrics": "Changed"}}).json()["id"]
    url = f"/suno/versions/{a}"
    request = {"confirmed": True, "idempotency_key": KEY}
    assert ui.post(url + "/generate", json={"idempotency_key": KEY}).status_code == 422
    assert ui.post(url + "/generate", json={**request, "lyrics": "other"}).status_code == 422
    assert not calls
    assert ui.post(url + "/generate", json=request).json() == {"ids": ["one", "two"]}
    assert calls[-1] == ("audio-create", {"idempotency_key": KEY, "model": "v6", "style": "sparse, 96 BPM, C",
        "negative_style": "brass", "vocal_gender": "female", "duration": 140, "duration_guidance": True,
        "duration_strict": False, "controls": {"weirdness": 0, "style_influence": 0.84, "variety": 0},
        "lyrics": "Text", "workspace_id": "ws-Drafts"})
    assert ui.post(url + "/generate", json=request).json() == {"ids": ["one", "two"]}
    assert ui.post(f"/suno/versions/{b}/generate", json=request).status_code == 409
    assert ui.post(f"/suno/versions/{b}/keep/one").status_code == 404
    assert ui.post(url + "/keep/unknown").status_code == 404
    assert len(calls) == 2
    assert ui.post(url + "/keep/two").json() == {"id": "two", "kept": True}
    assert ui.post(url + "/keep/two").status_code == 200
    assert len(calls) == 4 and calls[-1] == ("workspaces-update-clips", {"id": "ws-Keepers", "add": ["two"]})
    pair = [{"id": "one", "kept": False, "number": 1}, {"id": "two", "kept": True, "number": 2}]
    assert ui.get(url).json()["takes"] == pair
    assert ui.post(url + "/generate", json={**request, "idempotency_key": KEY + "new"}).status_code == 200
    assert ui.get(url).json()["takes"] == [
        {"id": "three", "kept": False, "number": 3}, {"id": "four", "kept": False, "number": 4}, *pair]


def test_suno_setup_and_guard_workspaces(ui, monkeypatch):
    workspaces = []

    async def simulate(name, args):
        if name == "workspaces-create":
            workspaces.append({"name": args["name"], "id": f"ws-{len(workspaces)}", "shared": False})
            return {}
        if name == "workspaces-list":
            return {"workspaces": workspaces}
        pytest.fail("Never silently generate outside Studio Drafts")

    monkeypatch.setattr(suno, "_call", simulate)
    version = ui.post("/suno/versions", json={"base": 0, "changes": {"lyrics": "A"}}).json()["id"]
    submit = lambda: ui.post(f"/suno/versions/{version}/generate", json={"idempotency_key": KEY, "confirmed": True})
    assert submit().status_code == 400
    assert ui.post("/suno/workspaces").json() == {"ready": True}
    assert ui.post("/suno/workspaces").json() == {"ready": True}
    assert [w["name"] for w in workspaces] == ["Studio Drafts", "Studio Keepers"]
    workspaces[0]["shared"] = True
    assert submit().status_code == 400
    workspaces[0]["shared"] = False
    workspaces.append(workspaces[0])
    assert submit().status_code == 400


def test_draft_modes_isolate_inactive_fields():
    from app.services.suno_versions import Draft
    common = {"lyrics": "hidden", "idea": "idea", "style": "quiet", "vocal": "male", "exclude": "loud"}
    assert Draft(mode="description", **common).request(KEY).arguments() == {
        "description": "idea\nquiet", "vocal_gender": "male", "idempotency_key": KEY}
    assert Draft(mode="instrumental", **common).request(KEY).arguments() == {
        "instrumental": True, "style": "quiet", "negative_style": "loud", "idempotency_key": KEY}


def test_skipped_move_is_not_a_keeper(ui, monkeypatch):
    async def simulate(name, args):
        if name == "workspaces-list":
            return {"workspaces": [{"id": "safe", "name": args["query"], "shared": False}]}
        if name == "audio-create":
            return {"clip_ids": ["one", "two"]}
        assert name == "workspaces-update-clips"
        return {"added": [], "skipped": ["two"]}

    monkeypatch.setattr(suno, "_call", simulate)
    version = ui.post("/suno/versions", json={"base": 0, "changes": {"lyrics": "A"}}).json()["id"]
    url = f"/suno/versions/{version}"
    assert ui.post(url + "/generate", json={"idempotency_key": KEY, "confirmed": True}).status_code == 200
    assert ui.post(url + "/keep/two").status_code == 400
    assert not any(t["kept"] for t in ui.get(url).json()["takes"])


def test_songwriter_tools_require_explicit_generation_and_patch_only_the_requested_fields():
    from studio import songwriter
    from studio.core import StudioError

    sent = []
    api = SimpleNamespace(_request=lambda *args, **kw: sent.append((args, kw)))
    with pytest.raises(StudioError, match="approval"):
        songwriter.generate_song_version(api, 4, KEY)
    with pytest.raises(StudioError, match="clip ID"):
        songwriter.keep_song_take(api, 4, "../bad")
    assert not sent
    songwriter.save_song_version(api, 4, '{"weirdness":0}', note="test")
    assert sent[-1][1]["json"] == {"base": 4, "changes": {"weirdness": 0}, "note": "test"}
    songwriter.generate_song_version(api, 5, KEY, confirm=True)
    assert sent[-1][0][1].endswith("versions/5/generate") and sent[-1][1]["json"]["organized"] is True
