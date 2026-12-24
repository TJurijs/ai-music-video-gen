from datetime import datetime
import json

import httpx
import pytest
from fastapi import FastAPI
from sqlmodel import Session

from app.config import settings
from app.database import get_session
from app.models import GenerationJob, Project, Scene
from app.routers import generation
from app.routers.generation import get_assembly_status, router


def test_assembly_clock_marks_sqlite_times_as_utc(test_engine):
    with Session(test_engine) as db:
        project = Project(name="Clock")
        db.add(project)
        db.flush()
        job = GenerationJob(project_id=project.id, job_type="assembly", status="running",
                            created_at=datetime(2026, 12, 24, 21, 50, 21, 31039))
        db.add(job)
        db.commit()
        status = get_assembly_status(project.id, db)
        assert status["started_at"] == "2026-12-24T21:50:21.031+00:00"
        assert status["completed_at"] is None
        job.completed_at = datetime(2026, 12, 24, 21, 51, 6, 31039)
        job.status = "completed"
        db.commit()
        status = get_assembly_status(project.id, db)
        assert status["completed_at"] == "2026-12-24T21:51:06.031+00:00"


@pytest.mark.parametrize("query,expected", [("", True), ("?match_chains=false", False)])
async def test_chain_option_reaches_export_worker(test_engine, monkeypatch, query, expected):
    app = FastAPI()
    app.include_router(router)
    with Session(test_engine) as db:
        project = Project(name="Match")
        db.add(project)
        db.flush()
        db.add(Scene(project_id=project.id, order=1, audio_start=0, audio_end=5, status="done"))
        db.commit()
        pid = project.id

    def session():
        with Session(test_engine) as db:
            yield db

    calls = []

    def assemble(project_id, engine, job_id, *, match_chains):
        calls.append((project_id, job_id, match_chains))
        return "example.mp4"

    app.dependency_overrides[get_session] = session
    monkeypatch.setattr(generation, "engine", test_engine)
    monkeypatch.setattr(generation, "assemble_project", assemble)
    monkeypatch.setattr(generation, "log_provider", lambda *_: None)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        response = await client.post(f"/assemble/{pid}{query}")
    assert response.status_code == 200
    job_id = response.json()["job_id"]
    assert calls == [(pid, job_id, expected)]
    with Session(test_engine) as db:
        job = db.get(GenerationJob, job_id)
        assert job.status == "completed"
        assert json.loads(job.request_json) == {"partial": False, "match_chains": expected}


@pytest.mark.parametrize("state,status", [
    ("completed", 200), ("running", 409), ("missing", 404), ("outside", 404),
])
@pytest.mark.asyncio
async def test_download_streams_only_a_saved_completed_export(test_engine, tmp_path, monkeypatch, state, status):
    storage = tmp_path / "storage"
    storage.mkdir()
    monkeypatch.setattr(settings, "storage_dir", str(storage))
    path = (tmp_path if state == "outside" else storage) / "final.mp4"
    content = b"saved-video-bytes"
    if state != "missing":
        path.write_bytes(content)
    with Session(test_engine) as db:
        project = Project(name="My video")
        db.add(project)
        db.commit()
        project_id = project.id
        db.add(GenerationJob(project_id=project_id, job_type="assembly", provider="ffmpeg",
                             status="running" if state == "running" else "completed", result_path=str(path)))
        db.commit()

    app = FastAPI()
    app.include_router(router, prefix="/api/generation")

    def session():
        with Session(test_engine) as db:
            yield db

    app.dependency_overrides[get_session] = session
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        url = f"/api/generation/assemble/{project_id}/download"
        response = await client.get(url)
        assert response.status_code == status
        if status == 200:
            assert response.content == content
            assert response.headers["content-type"] == "video/mp4"
            assert response.headers["content-disposition"].startswith("attachment;")
            assert "My%20video.mp4" in response.headers["content-disposition"]
            assert response.headers["cache-control"] == "no-store"
            partial = await client.get(url, headers={"Range": "bytes=0-4"})
            assert partial.status_code == 206
            assert partial.content == content[:5]
