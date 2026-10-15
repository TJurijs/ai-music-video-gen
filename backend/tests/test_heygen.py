import asyncio
import json
from datetime import date, datetime, timedelta
from pathlib import Path

import httpx
import pytest
from fastapi import HTTPException
from sqlmodel import Session, select

from app.config import VIDEO_MODELS, heygen_prices, settings
from app.main import provider_keys
from app.models import Character, GenerationJob, Project, Scene, SceneAsset, Song
from app.routers.scenes import _ensure_scene_idle
from app.services import generation_service as gen, heygen, pricing
from app.services.provider_io import RemoteJobFailedError


def scene_with_portrait(db, tmp_path, **values):
    project = Project(name="Who are you?", aspect_ratio="16:9")
    db.add(project); db.commit(); db.refresh(project)
    for name in ("helga.jpg", "scene.jpg", "song.wav"):
        (tmp_path / name).write_bytes(b"reference")
    db.add(Character(project_id=project.id, name="Helga", description="Lead singer", reference_image_path=str(tmp_path / "helga.jpg")))
    db.add(Song(project_id=project.id, title="Who are you?", file_path=str(tmp_path / "song.wav")))
    scene = Scene(project_id=project.id, order=1, audio_start=16, audio_end=23,
                  video_model="heygen-video-1", resolution="768p", description="Helga sings",
                  reference_image_path=str(tmp_path / "scene.jpg"), **values)
    db.add(scene); db.commit(); db.refresh(scene)
    return scene


def test_promotion_expires_and_reference_mode_costs_more(monkeypatch):
    promo = heygen_prices(date(2026, 10, 31))
    standard = heygen_prices(date(2026, 11, 1))
    assert promo["reference_pricing"]["768p"] == 0.03
    assert standard["reference_pricing"]["768p"] == 0.06
    assert standard["pricing"]["480p"]["without_audio"] == 0.02
    monkeypatch.setattr(pricing, "heygen_prices", lambda: promo)
    assert pricing.video_cost_heygen(7, "768p", reference=True)[0] == 0.21
    assert pricing.video_cost("heygen-video-1", 7, "480p")[0] == 0.07


@pytest.mark.asyncio
async def test_key_status_is_presence_only(monkeypatch):
    monkeypatch.setattr(settings, "openrouter_api_key", "secret-openrouter")
    monkeypatch.setattr(settings, "heygen_api_key", "secret-heygen")
    monkeypatch.setattr(settings, "fal_api_key", " ")
    result = await provider_keys()
    assert result == {"openrouter": True, "heygen": True, "fal": False}
    assert "secret" not in json.dumps(result)


def test_portraits_anchor_identity_and_audio_does_not_need_fal(test_engine, tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "heygen_api_key", "test")
    monkeypatch.setattr(settings, "fal_api_key", "")
    with Session(test_engine) as db:
        scene = scene_with_portrait(db, tmp_path, audio_sync_enabled=True)
        mode, paths, prompt = gen._heygen_inputs(scene, db)
        assert mode == "reference_to_video"
        assert paths == [str(tmp_path / "helga.jpg"), str(tmp_path / "scene.jpg")]
        assert "<Picture 1> is the authoritative portrait of Helga" in prompt
        assert "<Picture 2> guides the setting" in prompt
        assert "<Audio 1>" in prompt and "instrumental pauses" in prompt
        report = gen.scene_generation_preflight(scene, db, phase="video")
        assert report["ready"], report["errors"]
        assert report["provider"] == "heygen"
        assert report["route"] == "heygen-reference-audio"
        assert not report["will_generate_image"]
        scene.resolution = "1080p"
        assert not gen.scene_generation_preflight(scene, db, phase="video")["ready"]
        scene.resolution = "480p"; scene.audio_end = 32
        assert not gen.scene_generation_preflight(scene, db, phase="video")["ready"]


@pytest.mark.parametrize("audio,character_mode", [(True, False), (False, True), (False, False)])
@pytest.mark.asyncio
async def test_payload_modes_save_exact_request_before_submit(test_engine, tmp_path, monkeypatch, audio, character_mode):
    monkeypatch.setattr(settings, "storage_dir", str(tmp_path))
    uploads, submissions = [], []

    async def upload(path, key):
        uploads.append((path, key)); return f"asset-{len(uploads)}"

    async def excerpt(scene, db, **options):
        assert options == {"max_duration": 7, "lossless": True}
        assert (scene.audio_start, scene.audio_end) == (16, 23)
        return str(tmp_path / "song.wav")

    async def submit(payload, key):
        with Session(test_engine) as check:
            job = check.exec(select(GenerationJob)).one()
            saved = json.loads(job.request_json)
            assert saved["payload"] == payload and saved["idempotency_key"] == key
            assert job.status == "running"
        submissions.append(payload); return "paid-task"

    async def poll(*args, **kwargs):
        return "https://example.invalid/result.mp4"

    async def download(url, destination):
        Path(destination).write_bytes(b"mock video")

    async def prepare(*args):
        pass

    monkeypatch.setattr(heygen, "upload_file", upload)
    monkeypatch.setattr(heygen, "submit_video", submit)
    monkeypatch.setattr(heygen, "poll_video_job", poll)
    monkeypatch.setattr(heygen, "download_file", download)
    monkeypatch.setattr(gen, "_extract_audio_segment", excerpt)
    monkeypatch.setattr(gen, "_prepare_generated_video", prepare)
    with Session(test_engine) as db:
        scene = scene_with_portrait(db, tmp_path, audio_sync_enabled=audio,
                                   video_reference_mode="character" if character_mode else "frame")
        await gen._generate_video_heygen(scene, db, VIDEO_MODELS[scene.video_model])
        payload = submissions[0]
        assert payload["duration"] == 7 and payload["resolution"] == "768p"
        assert payload["prompt_enhancement"] == "disabled"
        if audio or character_mode:
            assert "image" not in payload
            assert payload["reference_images"][0]["asset_id"] == "asset-1"
            assert uploads[0][0].endswith("helga.jpg")
            assert len(payload["reference_images"]) == (2 if audio else 1)
        else:
            assert "reference_images" not in payload
            assert uploads[0][0].endswith("scene.jpg")
            assert payload["image"]["asset_id"] == "asset-1"
        assert ("reference_audio" in payload) == audio
        assert db.exec(select(GenerationJob)).one().status == "completed"
        assert db.exec(select(SceneAsset)).one().is_active


@pytest.mark.asyncio
async def test_ambiguous_submit_replays_same_key_and_guards_inputs(test_engine, tmp_path, monkeypatch):
    calls = []

    async def submit(payload, key):
        calls.append((payload, key))
        raise httpx.ReadError("Accepted but response lost")

    monkeypatch.setattr(heygen, "submit_video", submit)
    with Session(test_engine) as db:
        scene = scene_with_portrait(db, tmp_path)
        job = GenerationJob(scene_id=scene.id, project_id=scene.project_id, job_type="video",
                            provider="heygen", status="running", request_json=json.dumps({
                                "idempotency_key": "saved-key", "payload": {"model": "heygen-video-1"},
                            }))
        db.add(job); db.commit(); db.refresh(job)
        for _ in range(2):
            with pytest.raises(httpx.ReadError):
                await gen._resume_heygen_video_job(scene, db, job)
            assert job.status == "running" and job.external_id is None
            assert gen._find_resumable_video_job(db, scene).id == job.id
        with pytest.raises(HTTPException) as error:
            _ensure_scene_idle(scene, db)
        assert error.value.status_code == 409
        assert calls[0] == calls[1]
        job.created_at = datetime.utcnow() - timedelta(hours=25)
        db.add(job); db.commit()
        with pytest.raises(heygen.RemoteJobPendingError, match="24-hour"):
            await gen._resume_heygen_video_job(scene, db, job)
        assert len(calls) == 2 and job.status == "running"


@pytest.mark.parametrize("failure", [asyncio.CancelledError, httpx.ReadError, RemoteJobFailedError])
@pytest.mark.asyncio
async def test_existing_id_never_resubmits_and_only_confirmed_failure_ends_job(test_engine, tmp_path, monkeypatch, failure):
    async def never_submit(*args):
        raise AssertionError("Paid task must not be submitted twice")

    async def poll(*args, **kwargs):
        raise failure("stopped")

    monkeypatch.setattr(heygen, "submit_video", never_submit)
    monkeypatch.setattr(heygen, "poll_video_job", poll)
    monkeypatch.setattr(settings, "storage_dir", str(tmp_path))
    with Session(test_engine) as db:
        scene = scene_with_portrait(db, tmp_path)
        job = GenerationJob(scene_id=scene.id, project_id=scene.project_id, job_type="video",
                            provider="heygen", status="running", external_id="paid-task")
        db.add(job); db.commit(); db.refresh(job)
        with pytest.raises(failure):
            await gen._resume_heygen_video_job(scene, db, job)
        assert job.status == ("failed" if failure is RemoteJobFailedError else "running")
        assert job.external_id == "paid-task"


@pytest.mark.asyncio
async def test_direct_http_contract_upload_submit_poll_and_redact(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "heygen_api_key", "offline-key")
    calls = []
    payload = {"model": "heygen-video-1", "mode": "image_to_video", "image": {"type": "asset_id", "asset_id": "image-asset"}}

    def capture(request):
        assert request.url.host == "api.heygen.com"
        assert request.headers["x-api-key"] == "offline-key"
        calls.append((request.method, request.url.path))
        if request.url.path == "/v3/assets":
            assert request.headers["idempotency-key"] == "upload-key"
            assert b'reference bytes' in request.content and b'name="file"' in request.content
            return httpx.Response(201, json={"data": {"asset_id": "image-asset"}})
        if request.method == "POST":
            assert request.headers["idempotency-key"] == "render-key"
            assert json.loads(request.content) == payload
            return httpx.Response(200, json={"data": {"video_id": "paid-task"}})
        return httpx.Response(200, json={"data": {"status": "completed", "video_url": "https://cdn.invalid/video.mp4"}})

    original = httpx.AsyncClient
    monkeypatch.setattr(heygen.httpx, "AsyncClient", lambda **kwargs: original(transport=httpx.MockTransport(capture), **kwargs))
    image = tmp_path / "image.jpg"; image.write_bytes(b"reference bytes")
    assert await heygen.upload_file(str(image), "upload-key") == "image-asset"
    assert await heygen.submit_video(payload, "render-key") == "paid-task"
    assert await heygen.poll_video_job("paid-task") == "https://cdn.invalid/video.mp4"
    assert calls == [("POST", "/v3/assets"), ("POST", "/v3/models/videos"), ("GET", "/v3/models/videos/paid-task")]
    response = httpx.Response(401, json={"error": {"message": "Invalid offline-key"}})
    with pytest.raises(RemoteJobFailedError) as error:
        heygen._checked(response)
    assert "offline-key" not in str(error.value)


@pytest.mark.asyncio
async def test_expired_signed_result_refreshes_without_new_submission(test_engine, tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "storage_dir", str(tmp_path))
    urls = []

    async def no_submit(*args):
        raise AssertionError("Existing paid result must not render again")

    async def poll(*args, **kwargs):
        return "https://cdn.invalid/fresh.mp4"

    async def download(url, destination):
        urls.append(url)
        if "expired" in url:
            response = httpx.Response(403, request=httpx.Request("GET", url))
            response.raise_for_status()
        Path(destination).write_bytes(b"recovered video")

    async def prepare(*args):
        pass

    monkeypatch.setattr(heygen, "submit_video", no_submit)
    monkeypatch.setattr(heygen, "poll_video_job", poll)
    monkeypatch.setattr(heygen, "download_file", download)
    monkeypatch.setattr(gen, "_prepare_generated_video", prepare)
    with Session(test_engine) as db:
        scene = scene_with_portrait(db, tmp_path)
        job = GenerationJob(scene_id=scene.id, project_id=scene.project_id, job_type="video",
                            provider="heygen", status="running", external_id="paid-task",
                            result_url="https://cdn.invalid/expired.mp4")
        db.add(job); db.commit(); db.refresh(job)
        await gen._resume_heygen_video_job(scene, db, job)
        assert job.status == "completed"
        assert job.result_url == "https://cdn.invalid/fresh.mp4"
        assert Path(scene.video_path).read_bytes() == b"recovered video"
    assert urls == ["https://cdn.invalid/expired.mp4", "https://cdn.invalid/fresh.mp4"]
