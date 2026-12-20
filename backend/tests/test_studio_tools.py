"""CLI and MCP agree on scene identity and refuse uncertain paid work."""
import json
from pathlib import Path
import sys

import httpx
import pytest
from fastapi import BackgroundTasks, HTTPException
from mcp.client import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client
from sqlmodel import Session

from app.models import Project, Scene
from app.routers import generation
from studio import actions, cli
from studio.core import ACTIONS, Studio, StudioError, scene_selection


def test_cli_arguments_and_exact_scene_scope(monkeypatch, capsys):
    requests = []

    def respond(r):
        requests.append(r.url.path)
        if r.method == "GET":
            return httpx.Response(200, json={"id": 13, "scenes": [
                {"id": 269, "project_id": 13, "order": 14, "video_reference_mode": "frame"},
            ]})
        assert json.loads(r.content) == {"video_prompt": "Они поют", "audio_sync_enabled": False}
        return httpx.Response(200, json={"order": 14, "audio_start": 72, "audio_end": 80,
                                        "video_prompt": "Они поют", "video_reference_mode": "frame",
                                        "audio_sync_enabled": False, "chain_from_prev": False})

    monkeypatch.setattr(cli, "Studio", lambda port: Studio(port, transport=httpx.MockTransport(respond)))
    assert cli.main(["edit-scene", "13", "14", "--video-prompt", "Они поют", "--no-audio", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["video_prompt"] == "Они поют"
    assert requests == ["/api/projects/13", "/api/scenes/269"]
    assert cli.main(["scene", "13", "269"]) == 1
    assert "missing" in capsys.readouterr().err
    assert requests[-1] == "/api/projects/13"


@pytest.mark.parametrize("selection", ["", "3,4,", "0", "1-999999999", "4-2", "1,8", "ALL"])
def test_invalid_selections_never_expand_to_all(selection):
    with pytest.raises(StudioError):
        scene_selection([{"order": n} for n in range(1, 5)], selection)


def test_models_require_same_route():
    def respond(r):
        return httpx.Response(200, json={"video": {"split": {"name": "Split", "routes": [
            {"mode": "frame", "provider": "fal", "firstFrame": True, "audioReference": False},
            {"mode": "audio", "provider": "fal", "firstFrame": False, "audioReference": True},
        ]}}})
    api = Studio(transport=httpx.MockTransport(respond))
    assert actions.models(api, audio=True, first=True)["matches"] == []


def test_paid_guards_and_frozen_batch():
    sent = []
    def respond(r):
        if r.url.path == "/api/projects/13":
            return httpx.Response(200, json={"id": 13, "scenes": [
                {"order": 3, "id": 45, "status": "done"}, {"order": 4, "id": 46, "status": "image_ready"}]})
        if r.url.path.endswith("preflight"):
            ids = json.loads(r.content)["scene_ids"] or [46]
            return httpx.Response(200, json={
                "estimated_cost": 0.64, "ready_count": len(ids), "scene_count": len(ids),
                "scenes": [{"scene_id": k, "scene_order": k - 42, "ready": True, "errors": []} for k in ids],
            })
        sent.append(json.loads(r.content))
        return httpx.Response(200, json={"scene_ids": [46]})

    api = Studio(transport=httpx.MockTransport(respond))
    with pytest.raises(StudioError, match="approval"):
        actions.generate(api, 13, "pending", 1)
    with pytest.raises(StudioError, match="approval"):
        actions.upload_song(api, 13, "track.mp3", "Track")
    with pytest.raises(StudioError, match="approval"):
        actions.generate_portrait(api, 13, 1)
    with pytest.raises(StudioError, match="exceeds"):
        actions.generate(api, 13, "4", .63, confirm=True)
    with pytest.raises(StudioError, match="blocked"):
        actions.generate(api, 13, "3", 1, confirm=True)
    with pytest.raises(StudioError, match="explicitly"):
        actions.generate(api, 13, "pending", 10, confirm=True, force=True)
    assert not sent
    assert actions.generate(api, 13, "pending", .64, confirm=True)["queued"] == [4]
    assert sent == [{"scene_ids": [46], "project_id": 13, "max_estimated_usd": .64, "phase": "video", "force": False}]


async def test_batch_server_rechecks_before_claim(test_engine, monkeypatch):
    with Session(test_engine) as db:
        db.add(Project(id=1, name="Plan"))
        db.add(Scene(id=30, project_id=1, order=1, audio_start=0, audio_end=5, status="image_ready"))
        db.commit()
        monkeypatch.setattr(generation, "scene_generation_preflight",
                            lambda *args, **kw: {"ready": True, "estimated_cost": 3.0, "resuming": False})
        batch = generation.GenerateBatchRequest(project_id=1, phase="video", scene_ids=[30], max_estimated_usd=2)
        tasks = BackgroundTasks()
        with pytest.raises(HTTPException, match="estimate"):
            await generation.trigger_batch_generation(batch, tasks, db)
        batch.scene_ids = [30, 42]
        with pytest.raises(HTTPException, match="selection"):
            await generation.trigger_batch_generation(batch, tasks, db)
        batch.scene_ids = []
        assert (await generation.trigger_batch_generation(batch, tasks, db))["scene_ids"] == []
        assert not tasks.tasks and not db.get(Scene, 30).generation_run_id


def test_preflight_leaves_old_queued_claims_unchanged(test_engine):
    with Session(test_engine) as db:
        db.add(Project(id=1, name="Plan"))
        db.add(Scene(id=30, project_id=1, order=1, audio_start=0, audio_end=5,
                     generation_run_id="waiting", generation_requested_at=None, cancel_requested=True))
        db.commit()
        batch = generation.GenerateBatchRequest(project_id=1, phase="video", scene_ids=[30])
        report = generation.preflight_batch_generation(batch, db)
        assert report["ready_count"] == 0
        assert "already queued" in report["scenes"][0]["errors"][0]
        db.expire_all()
        assert db.get(Scene, 30).generation_run_id == "waiting"
        assert db.get(Scene, 30).cancel_requested


async def test_batch_claims_commit_together_or_not_at_all(test_engine, monkeypatch):
    with Session(test_engine) as db:
        db.add(Project(id=1, name="Plan"))
        for i in range(2):
            db.add(Scene(id=30+i, project_id=1, order=i+1, audio_start=i*5, audio_end=i*5+5,
                         chain_from_prev=bool(i), status="image_ready"))
        db.commit()
        monkeypatch.setattr(generation, "scene_generation_preflight",
                            lambda *args, **kw: {"ready": True, "estimated_cost": 1.0, "resuming": False})
        batch = generation.GenerateBatchRequest(project_id=1, phase="video", scene_ids=[30, 31], max_estimated_usd=2)
        tasks = BackgroundTasks()
        claim = generation._claim_scene_run
        with monkeypatch.context() as patch:
            patch.setattr(generation, "_claim_scene_run",
                          lambda db, sid, phase, **kw: None if sid == 31 else claim(db, sid, phase, **kw))
            with pytest.raises(HTTPException, match="Nothing queued"):
                await generation.trigger_batch_generation(batch, tasks, db)
        assert not tasks.tasks
        assert db.get(Scene, 30).generation_run_id is None
        assert db.get(Scene, 30).status == "image_ready"
        assert (await generation.trigger_batch_generation(batch, tasks, db))["scene_ids"] == [30, 31]
        assert len(tasks.tasks) == 1
        with Session(test_engine) as check:
            assert tasks.tasks[0].args[0] == [
                (30, check.get(Scene, 30).generation_run_id, None),
                (31, check.get(Scene, 31).generation_run_id, 30),
            ]


@pytest.mark.parametrize("read_only", [False, True])
async def test_mcp_stdio_discovery_and_invalid_call(read_only):
    # No studio needs to be running. Validation must stop before any API submission.
    params = StdioServerParameters(command=sys.executable, cwd=Path(__file__).resolve().parents[1],
                                   args=["-m", "studio", "mcp"] + (["--read-only"] if read_only else []))
    async with stdio_client(params) as streams, ClientSession(*streams, read_timeout_seconds=20) as client:
        await client.initialize()
        tools = {t.name: t for t in (await client.list_tools()).tools}
        assert set(tools) == {name for name, a in ACTIONS.items() if not read_only or a.read_only}
        assert tools["scene"].annotations.read_only_hint
        assert set(tools["scene"].input_schema["properties"]) == {"project", "scene"}
        assert tools["project"].output_schema
        if not read_only:
            assert not tools["generate"].annotations.read_only_hint
            result = await client.call_tool("generate", {"project": 3, "scenes": "2", "max_cost": 0})
            assert result.is_error and "approval" in result.content[0].text
