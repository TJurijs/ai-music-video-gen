"""Offline Images API, preflight, and usage contracts. No paid submissions."""

import base64
import json
from pathlib import Path
from uuid import uuid4

import httpx
import pytest
from fastapi import BackgroundTasks, HTTPException
from sqlmodel import Session, select

from app.config import IMAGE_MODELS, settings
from app.models import Character, GenerationJob, Project
from app.routers import projects, reference_generation
from app.services import generation_service as generation, openrouter, pricing
from test_audio_video_workflows import make_scene
from test_scene_reference_generation import attach
from test_visual_inputs import png_bytes


@pytest.fixture(autouse=True)
def offline(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "storage_dir", str(tmp_path))
    monkeypatch.setattr(settings, "openrouter_api_key", "offline")
    client = httpx.AsyncClient
    requests = []
    provider = {"id": "img-fixture", "usage": {"cost": .027}, "data": [
        {"b64_json": base64.b64encode(png_bytes()).decode(), "media_type": "image/png"}
    ]}

    def handle(request):
        requests.append((request.url.path, json.loads(request.content)))
        return httpx.Response(200, json=provider)

    monkeypatch.setattr(openrouter.httpx, "AsyncClient",
                        lambda **kw: client(transport=httpx.MockTransport(handle), **kw))
    return requests, provider


@pytest.mark.asyncio
@pytest.mark.parametrize("model", [key for key, model in IMAGE_MODELS.items() if model.get("route") == "images"])
async def test_image_api_sends_exact_tier_aspect_and_ordered_references(offline, tmp_path, model):
    requests, _ = offline
    image = tmp_path / "legacy.jpg"  # Earlier versions saved PNG as JPG.
    raster = png_bytes(width=256, height=256)
    image.write_bytes(raster)
    second = tmp_path / "guide.png"
    second.write_bytes(png_bytes(red=31, width=256, height=256))
    result = await openrouter.generate_image("One shot", model, [str(image), str(second)], "16:9")
    config = IMAGE_MODELS[model]
    assert len(requests) == 1
    endpoint, payload = requests[0]
    assert endpoint == "/api/v1/images"
    assert payload == {
        "model": config["model_id"], "prompt": "One shot", "aspect_ratio": "16:9", "n": 1,
        **{field: config[field] for field in ("resolution", "quality") if field in config},
        "input_references": [
            {"type": "image_url", "image_url": {"url": "data:image/png;base64," +
                                                  base64.b64encode(path.read_bytes()).decode()}}
            for path in (image, second)
        ],
    }
    assert result.data == png_bytes()
    assert result.generation_id == "img-fixture" and result.cost_usd == .027

    await openrouter.generate_image("Square portrait", model, aspect_ratio="1:1")
    assert "input_references" not in requests[1][1]
    assert requests[1][1]["aspect_ratio"] == "1:1"


@pytest.mark.asyncio
async def test_removed_models_cannot_trigger_requests_or_fall_back_to_defaults(offline):
    requests, _ = offline
    for model in ("gemini-3-pro-image", "gemini-3.1-flash-image", "seedream-5.5", "gpt-image-1", ""):
        with pytest.raises(ValueError, match="unavailable"):
            await openrouter.generate_image("Square portrait", model, aspect_ratio="1:1")
    for model in ("google/gemini-3-flash-preview", "gemini-4-neon", "unknown", ""):
        with pytest.raises(ValueError, match="unavailable"):
            await openrouter.chat([], model=model)
    assert requests == []


@pytest.mark.asyncio
async def test_retired_image_model_keeps_the_saved_still_usable_for_video(test_engine, tmp_path, offline):
    requests, _ = offline
    with Session(test_engine) as db:
        scene = make_scene(db, tmp_path, "happywan")
        scene.image_model = "gemini-3.1-flash-image"
        project = db.get(Project, scene.project_id)
        project.default_image_model = scene.image_model
        db.add_all([scene, project])
        db.commit()
        stored = projects.get_project(project.id, db)["scenes"][0]
        assert stored["image_model"] == "gemini-3.1-flash-image"
        assert stored["reference_image_url"].endswith("/storage/still.jpg")
        video = generation.scene_generation_preflight(scene, db, phase="video")
        assert video["ready"] and not video["will_generate_image"]
        assert not generation.scene_generation_preflight(scene, db, phase="image")["ready"]
        with pytest.raises(RuntimeError, match="unavailable"):
            await generation._generate_image(scene, db)
        assert not requests and not db.exec(select(GenerationJob)).all()
        assert Path(scene.reference_image_path).read_bytes() == b"planned frame"


@pytest.mark.parametrize("status,expected", [(402, "balance"), (413, "smaller"), (429, "rate limited")])
def test_provider_diagnostics_exclude_request_echoes(status, expected):
    response = httpx.Response(status, json={"error": {"message": "data:image/jpeg;base64,private"}})
    error = openrouter._image_http_error(response, "Model")
    assert expected in str(error)
    assert "private" not in str(error)


@pytest.mark.asyncio
async def test_failed_portrait_keeps_billing_and_existing_portrait(test_engine, tmp_path, monkeypatch, offline):
    requests, provider = offline
    provider.update(data=[], usage={"cost": .012})
    monkeypatch.setattr(projects, "engine", test_engine)
    with Session(test_engine) as db:
        make_scene(db, tmp_path, "happywan")
        char = db.exec(select(Character)).one()
        old_image = char.reference_image_path
        await projects._generate_portrait_bg(char.id, "nano-banana-3")
        db.refresh(char)
        assert len(requests) == 1
        assert char.reference_image_path == old_image and char.portrait_status == "error"
        job = db.exec(select(GenerationJob)).one()
        assert job.cost_usd == .012 and job.status == "failed"


@pytest.mark.asyncio
async def test_missing_oversized_count_and_small_crop_never_sent(tmp_path, offline):
    requests, _ = offline
    path = tmp_path / "guide.png"
    with pytest.raises(ValueError, match="missing"):
        await openrouter.generate_image("One shot", "flux-3.1-image", [str(path)])
    path.write_bytes(png_bytes())
    with pytest.raises(ValueError, match="up to 10"):
        await openrouter.generate_image("One shot", "flux-3.1-image", [str(path)] * 11)
    with pytest.raises(ValueError, match="256 px"):
        await openrouter.generate_image("One shot", "flux-3.1-image", [str(path)])
    assert not requests


@pytest.mark.asyncio
async def test_scene_preflight_counts_cast_and_attachments_together(test_engine, tmp_path, offline):
    requests, _ = offline
    with Session(test_engine) as db:
        scene = make_scene(db, tmp_path, "happywan")
        for i in range(10):
            attach(db, scene, tmp_path, label=f"Place {i}", usage="image")
        scene.image_model = "flux-3.1-image"
        report = generation.scene_generation_preflight(scene, db, phase="image")
        assert not report["ready"] and "You have 11" in " ".join(report["errors"])
        with pytest.raises(ValueError, match="up to 10"):
            await generation._generate_image(scene, db)
        assert not requests and not db.exec(select(GenerationJob)).all()
        scene.image_model = "nano-banana-3"
        report = generation.scene_generation_preflight(scene, db, phase="image")
        assert report["ready"] and report["route"] == "openrouter-images"
        assert report["estimated_cost"] == .04
        await generation._generate_image(scene, db)
        db.refresh(scene)
        assert Path(scene.reference_image_path).suffix == ".png"
        job = db.exec(select(GenerationJob)).one()
        assert job.cost_usd == .027 and job.status == "completed"
        assert len(requests[0][1]["input_references"]) == 11
        assert pricing.image_cost("flux-3.1-image", 4)[0] == .0225
        assert pricing.image_cost("nano-banana-3", 11)[0] == .04


@pytest.mark.asyncio
async def test_missing_direct_output_retains_billed_usage_and_active_still(test_engine, tmp_path, offline):
    requests, provider = offline
    provider.update(data=[{"b64_json": "??"}], usage={"cost": 0.038})
    with Session(test_engine) as db:
        scene = make_scene(db, tmp_path, "happywan")
        scene.image_model = "nano-banana-3"
        old = scene.reference_image_path
        with pytest.raises(openrouter.ImageGenerationError, match="no usable image"):
            await generation._generate_image(scene, db)
        job = db.exec(select(GenerationJob)).one()
        assert len(requests) == 1 and job.cost_usd == .038 and job.external_id == "img-fixture"
        assert job.status == "failed" and scene.reference_image_path == old


@pytest.mark.asyncio
async def test_reference_model_limit_rejects_before_pinning_and_billing(test_engine, tmp_path, offline):
    requests, _ = offline
    with Session(test_engine) as db:
        scene = make_scene(db, tmp_path, "happywan")
        req = reference_generation.ReferenceGenerationRequest(
            request_id=uuid4(), image_model="flux-3.1-image", prompt="One place",
            guides=[reference_generation.ReferenceGuide(reference_id=i) for i in range(1, 12)],
        )
        with pytest.raises(HTTPException) as error:
            await reference_generation.generate_reference_image(scene.id, req, BackgroundTasks(), db)
        assert "up to 10" in error.value.detail
        assert not requests and not db.exec(select(GenerationJob)).all()


@pytest.mark.asyncio
async def test_portrait_inherits_project_model_and_rejects_retired_id(test_engine, tmp_path):
    with Session(test_engine) as db:
        scene = make_scene(db, tmp_path, "happywan")
        project = db.get(Project, scene.project_id)
        project.default_image_model = "nano-banana-3"
        char = db.exec(select(Character)).one()
        background = BackgroundTasks()
        with pytest.raises(HTTPException) as error:
            await projects.generate_character_portrait(project.id, char.id,
                projects.GeneratePortraitRequest(image_model="gpt-image-1"), background, db)
        assert error.value.status_code == 400
        assert not background.tasks
        await projects.generate_character_portrait(project.id, char.id, projects.GeneratePortraitRequest(), background, db)
        assert background.tasks[0].args == (char.id, "nano-banana-3")
