"""Offline tests. Never call the developer's Codex client or use a saved login."""
import base64
from contextlib import asynccontextmanager
import json
from pathlib import Path
from uuid import uuid4

from fastapi import BackgroundTasks
import pytest
from sqlmodel import Session, select

from app.config import assistant_model_id, settings
from app.models import Character, GenerationJob, SceneAsset
from app.routers import projects, reference_generation as refs
from app.services import chatgpt as client, generation_service as generation, local_credentials, openrouter
from test_audio_video_workflows import make_scene
from test_visual_inputs import png_bytes


MODEL = {"model": "gpt-demo", "displayName": "GPT Demo", "isDefault": True,
         "inputModalities": ["text", "image"], "defaultReasoningEffort": "medium",
         "supportedReasoningEfforts": [{"reasoningEffort": "high"}]}
KEY = "codex/gpt-demo"


@pytest.fixture(autouse=True)
def isolate(tmp_path, monkeypatch):
    monkeypatch.setattr(local_credentials, "ROOT", tmp_path / "vault")
    monkeypatch.setattr(settings, "storage_dir", str(tmp_path))
    monkeypatch.setattr(settings, "openrouter_api_key", "")
    monkeypatch.setattr(client, "_executable", lambda: None)
    monkeypatch.setattr(openrouter.httpx, "AsyncClient", lambda **kw: pytest.fail("unexpected API fallback"))


@pytest.fixture
def connected():
    local_credentials.write(client.PREFERENCE, {"models": {KEY: client._model_entry(MODEL)}, "default": KEY})


@pytest.mark.asyncio
async def test_discovery_only_persists_compatible_picker_entries(monkeypatch):
    class Server(client._Server):
        async def call(self, method, **params):
            assert method == "model/list"
            if not params["cursor"]:
                return {"nextCursor": "next", "data": [dict(MODEL, model="private", hidden=True),
                                                       dict(MODEL, model="no-vision", inputModalities=["text"])]}
            return {"data": [dict(MODEL, unrelated="private-field")]}

    @asynccontextmanager
    async def session():
        yield Server(None, "empty")

    monkeypatch.setattr(client, "_session", session)
    await client.connect()
    assert client.status()["models"] == ["GPT Demo"]
    assert "private-field" not in json.dumps(client.saved())
    assert assistant_model_id(KEY + ":high") == KEY + ":high"
    for bad in (KEY + ":unsupported", KEY + ":high:high", "codex/private", "codex/no-vision"):
        with pytest.raises(ValueError):
            assistant_model_id(bad)
    client.disconnect()
    assert not client.status()["connected"]
    with pytest.raises(ValueError):
        await openrouter.chat([], KEY)


@pytest.mark.asyncio
async def test_chatgpt_plan_and_guides(connected, monkeypatch):
    calls = []

    class Server:
        async def generate(self, model, effort, instructions, inputs, image):
            calls.append((model, effort, instructions, inputs, image))
            return '{"scenes":[]}', "turn-id"

    @asynccontextmanager
    async def session(**kw):
        yield Server()

    monkeypatch.setattr(client, "_session", session)
    url = "data:image/png;base64,abc"
    messages = [{"role": "system", "content": "Plan a sequence"},
                {"role": "user", "content": [{"type": "text", "text": "Opening"},
                                             {"type": "image_url", "image_url": {"url": url}}]}]
    assert await openrouter.chat(messages, KEY + ":high", True) == '{"scenes":[]}'
    model, effort, instructions, inputs, image = calls[0]
    assert (model, effort, image) == ("gpt-demo", "high", False)
    assert "Plan a sequence" in instructions and "JSON" in instructions
    assert inputs == [{"type": "text", "text": "Opening"}, {"type": "image", "url": url}]
    cost, detail, identifier, snapshot = openrouter.consume_chat_billing(0.06, "Plan")
    assert cost == 0 and "ChatGPT plan" in detail and identifier == "turn-id"
    assert openrouter.chat_provider(snapshot) == "codex" and url not in snapshot
    assert openrouter.consume_chat_billing(0.06, "Plan")[0] == 0.06


@pytest.mark.asyncio
async def test_turn_accepts_only_generated_image_item():
    picture = png_bytes()
    events = iter([
        {"method": "item/completed", "params": {"threadId": "thread", "turnId": "turn",
         "item": {"type": "agentMessage", "text": "C:/file.png"}}},
        {"method": "item/completed", "params": {"threadId": "thread", "turnId": "turn",
         "item": {"type": "imageGeneration", "id": "item", "fileId": "asset", "savedPath": "C:/file.png"}}},
        {"method": "turn/completed", "params": {"threadId": "thread", "turn": {"id": "turn", "status": "completed"}}},
    ])

    class Server(client._Server):
        async def call(self, method, **params):
            if method == "config/read":
                return {"config": {"mcp_servers": {"example": {"command": "private"}}}}
            if method == "thread/start":
                assert params["ephemeral"] and params["sandbox"] == "read-only" and params["environments"] == []
                assert params["config"]["mcp_servers"] == {"example": {"enabled": False}}
                return {"thread": {"id": "thread"}, "model": "gpt-demo", "modelProvider": "openai"}
            if method == "turn/start":
                return {"turn": {"id": "turn"}}
            assert method == "thread/images/read"
            assert params == {"threadId": "thread", "turnId": "turn", "itemId": "item", "index": 0}
            return {"result": base64.b64encode(picture).decode()}

        async def receive(self):
            return next(events)

    assert await Server(None, "empty").generate("gpt-demo", None, "Generate", [], True) == (picture, "turn")


@pytest.mark.asyncio
async def test_no_api_key_mode_or_inherited_secrets(monkeypatch):
    class Process:
        returncode = 0
        stdin = None

        def close(self):
            pass

    async def spawn(*args, **kw):
        assert not any(k in kw["env"] for k in ("OPENAI_API_KEY", "FAL_API_KEY", "CODEX_THREAD_ID"))
        assert "app-server" in args and "features.shell_tool=false" in args
        p = Process()
        p.stdin = p
        return p

    async def call(self, method, **kwargs):
        assert method in ("initialize", "account/read")
        return {"account": {"type": "apiKey"}}

    async def send(*args):
        pass

    for key in ("OPENAI_API_KEY", "FAL_API_KEY", "CODEX_THREAD_ID"):
        monkeypatch.setenv(key, "private")
    monkeypatch.setattr(client, "_executable", lambda: "codex")
    monkeypatch.setattr(client.asyncio, "create_subprocess_exec", spawn)
    monkeypatch.setattr(client._Server, "send", send)
    monkeypatch.setattr(client._Server, "call", call)
    with pytest.raises(client.ChatGPTError, match="codex login"):
        await client.connect()
    assert not client.saved()


@pytest.mark.asyncio
async def test_still_portrait_and_reference_share_chatgpt(test_engine, connected, tmp_path, monkeypatch):
    calls = []

    async def image(prompt, guides, aspect):
        calls.append((guides, aspect))
        return png_bytes(), "demo-id", {"billing": "plan"}

    monkeypatch.setattr(client, "image", image)
    monkeypatch.setattr(projects, "engine", test_engine)
    monkeypatch.setattr(refs, "engine", test_engine)
    with Session(test_engine) as db:
        scene = make_scene(db, tmp_path, "happywan")
        scene.image_model = client.IMAGE_KEY
        db.add(scene)
        db.commit()
        report = generation.scene_generation_preflight(scene, db, phase="image", force=True)
        assert report["ready"] and report["provider"] == "codex" and report["estimated_cost"] == 0
        assert "ChatGPT" in report["warnings"][0]
        await generation._generate_image(scene, db)
        asset = db.exec(select(SceneAsset).where(SceneAsset.is_active == True, SceneAsset.asset_type == "image")).one()
        assert json.loads(asset.metadata_json)["provider"] == "codex"
        assert Path(asset.file_path).read_bytes() == png_bytes()
        char = Character(project_id=scene.project_id, name="Test", description="Man at the piano")
        db.add(char)
        db.commit()
        tasks = BackgroundTasks()
        await projects.generate_character_portrait(scene.project_id, char.id,
            projects.GeneratePortraitRequest(image_model=client.IMAGE_KEY), tasks, db)
        await tasks()
        tasks = BackgroundTasks()
        req = refs.ReferenceGenerationRequest(request_id=uuid4(), image_model=client.IMAGE_KEY,
                                              aspect_ratio="3:4", prompt="Another view")
        await refs.generate_reference_image(scene.id, req, tasks, db)
        await tasks()
        db.expire_all()
        assert [aspect for _, aspect in calls] == ["16:9", "1:1", "3:4"]
        assert calls[0][0][0].startswith("data:image/")
        jobs = db.exec(select(GenerationJob)).all()
        assert len(jobs) == 3
        assert all(j.provider == "codex" and j.cost_usd == 0 and j.status == "completed" for j in jobs)
        client.disconnect()
        report = generation.scene_generation_preflight(scene, db, phase="image", force=True)
        assert not report["ready"] and "Connect ChatGPT" in report["errors"][0]
        assert Path(asset.file_path).exists()
