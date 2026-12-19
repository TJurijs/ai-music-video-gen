"""Offline contracts for paid reference generation and explicit attachment."""
import asyncio
import json
from pathlib import Path
from uuid import uuid4

import httpx
import pytest
from fastapi import BackgroundTasks, HTTPException
from sqlmodel import Session, select

from app.config import settings
from app.models import Character, CharacterAsset, GenerationJob, Scene, SceneReference
from app.routers import reference_generation as router, visual_inputs
from app.services import openrouter
from app.services.visual_references import VisualInputRequest, resolve_visual_source
from test_visual_inputs import png_bytes, seed


@pytest.fixture
def setup(test_engine, tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "storage_dir", str(tmp_path))
    monkeypatch.setattr(settings, "openrouter_api_key", "offline-test-only")
    monkeypatch.setattr(router, "engine", test_engine)
    with Session(test_engine) as db:
        source, target, other, assets = seed(db, tmp_path)
        yield db, source, target, other, assets


def request(**changes):
    return router.ReferenceGenerationRequest(request_id=uuid4(), prompt="Same person in profile", label="Visitor",
        image_model="gemini-3.1-flash-image", **changes)


@pytest.mark.asyncio
async def test_pins_guides_submits_once_and_only_attaches_on_explicit_save(setup, monkeypatch):
    db, _, target, _, assets = setup
    calls = []
    async def fake(prompt, **kwargs):
        calls.append((prompt, kwargs))
        assert Path(kwargs["reference_image_paths"][0]).read_bytes() != Path(assets[0].file_path).read_bytes()
        return openrouter.ImageGenerationResult(png_bytes(), .123, "gen-offline", {"cost": .123})
    monkeypatch.setattr(openrouter, "generate_image", fake)
    before = db.get(Scene, target.id).model_dump()
    data = request(guides=[router.ReferenceGuide(source=VisualInputRequest(source_kind="scene_image", source_asset_id=assets[0].id))])
    queued = await router.generate_reference_image(target.id, data, BackgroundTasks(), db)
    Path(assets[0].file_path).write_bytes(png_bytes(red=3))
    repeated = await router.generate_reference_image(target.id, data, BackgroundTasks(), db)
    assert repeated["id"] == queued["id"]
    await asyncio.gather(router.run_reference_image(queued["id"]), router.run_reference_image(queued["id"]))
    assert len(calls) == 1 and calls[0][1]["allow_text_retry"] is False
    assert "Image 1: Scene" in calls[0][0]
    db.expire_all()
    assert db.get(Scene, target.id).model_dump() == before
    assert db.exec(select(SceneReference)).all() == []
    saved = router.list_reference_images(target.id, db)[0]
    assert saved["status"] == "completed" and saved["cost_usd"] == .123 and saved["url"]
    assert "file_path" not in saved and "request_json" not in saved
    job = db.get(GenerationJob, queued["id"])
    assert job.scene_id is None and job.external_id == "gen-offline"
    await visual_inputs.add_visual_input(target.id, VisualInputRequest(source_kind="generated_image",
        source_generation_job_id=queued["id"], role="character", label="Visitor", usage="video", view="additional"), db)
    attached = db.exec(select(SceneReference)).one()
    assert attached.source_generation_job_id == job.id and attached.view == "additional"
    assert attached.file_path != job.result_path
    assert Path(attached.file_path).is_file()
    assert db.get(Scene, target.id).reference_image_path == before["reference_image_path"]


@pytest.mark.asyncio
async def test_idempotency_rejects_different_payload_and_other_active_job(setup):
    db, _, target, _, _ = setup
    data = request()
    queued = await router.generate_reference_image(target.id, data, BackgroundTasks(), db)
    with pytest.raises(HTTPException) as changed:
        await router.generate_reference_image(target.id, data.model_copy(update={"prompt": "Different request"}), BackgroundTasks(), db)
    assert changed.value.status_code == 409
    with pytest.raises(HTTPException) as busy:
        await router.generate_reference_image(target.id, request(), BackgroundTasks(), db)
    assert busy.value.status_code == 409
    assert len(db.exec(select(GenerationJob)).all()) == 1
    # Even a failed job remains terminal for its original idempotency key.
    job = db.get(GenerationJob, queued["id"]); job.status = "failed"; db.add(job); db.commit()
    replay = BackgroundTasks()
    assert (await router.generate_reference_image(target.id, data, replay, db))["status"] == "failed"
    assert not replay.tasks


@pytest.mark.asyncio
async def test_foreign_or_missing_guides_never_enqueue(setup):
    db, _, target, _, assets = setup
    for guide in [router.ReferenceGuide(source=VisualInputRequest(source_kind="scene_image", source_asset_id=assets[2].id)), router.ReferenceGuide(reference_id=99999), router.ReferenceGuide()]:
        with pytest.raises(HTTPException):
            await router.generate_reference_image(target.id, request(guides=[guide]), BackgroundTasks(), db)
    assert not db.exec(select(GenerationJob)).all()


@pytest.mark.asyncio
async def test_pending_foreign_and_non_reference_jobs_cannot_be_selected(setup):
    db, _, target, foreign, _ = setup
    queued = await router.generate_reference_image(target.id, request(), BackgroundTasks(), db)
    source = VisualInputRequest(source_kind="generated_image", source_generation_job_id=queued["id"])
    with pytest.raises(HTTPException):
        resolve_visual_source(db, target, source)
    with pytest.raises(HTTPException):
        resolve_visual_source(db, foreign, source)
    job = db.get(GenerationJob, queued["id"])
    job.status = "completed"; job.request_json = "{}"; db.add(job); db.commit()
    with pytest.raises(HTTPException):
        resolve_visual_source(db, target, source)


@pytest.mark.asyncio
async def test_failed_paid_output_retains_billing_and_is_not_retried(setup, monkeypatch):
    db, _, target, _, _ = setup
    calls = []
    async def refuse(*args, **kwargs):
        calls.append(1)
        raise openrouter.ImageGenerationError("Returned text", cost_usd=.025, generation_id="gen-refused", usage={"cost": .025})
    monkeypatch.setattr(openrouter, "generate_image", refuse)
    queued = await router.generate_reference_image(target.id, request(), BackgroundTasks(), db)
    await router.run_reference_image(queued["id"])
    await router.run_reference_image(queued["id"])
    db.expire_all()
    job = db.get(GenerationJob, queued["id"])
    assert len(calls) == 1 and job.status == "failed" and job.cost_usd == .025
    assert job.external_id == "gen-refused" and "No automatic retry" in job.error
    assert json.loads(job.request_json)["usage"] == {"cost": .025}


@pytest.mark.asyncio
async def test_bad_image_bytes_keep_provider_billing(setup, monkeypatch):
    db, _, target, _, _ = setup
    async def broken(*args, **kwargs):
        return openrouter.ImageGenerationResult(b"not an image", .095, "gen-invalid", {"cost": .095})
    monkeypatch.setattr(openrouter, "generate_image", broken)
    queued = await router.generate_reference_image(target.id, request(), BackgroundTasks(), db)
    await router.run_reference_image(queued["id"])
    db.expire_all()
    job = db.get(GenerationJob, queued["id"])
    assert job.status == "failed" and job.cost_usd == .095 and job.external_id == "gen-invalid"
    assert Path(job.result_path).read_bytes() == b"not an image"


@pytest.mark.asyncio
async def test_missing_pinned_guide_fails_before_provider_submission(setup, monkeypatch):
    db, _, target, _, assets = setup
    data = request(guides=[router.ReferenceGuide(source=VisualInputRequest(source_kind="scene_image", source_asset_id=assets[1].id))])
    queued = await router.generate_reference_image(target.id, data, BackgroundTasks(), db)
    job = db.get(GenerationJob, queued["id"])
    Path(json.loads(job.request_json)["guides"][0]["file_path"]).unlink()
    async def unexpected(*args, **kwargs):
        pytest.fail("Missing guides must fail before any paid request")
    monkeypatch.setattr(openrouter, "generate_image", unexpected)
    await router.run_reference_image(job.id)
    db.expire_all()
    assert db.get(GenerationJob, job.id).status == "failed"
    assert "No provider request was made" in db.get(GenerationJob, job.id).error


@pytest.mark.asyncio
async def test_image_client_does_not_retry_text_for_reference_generation(monkeypatch):
    calls = []
    def respond(request):
        calls.append(json.loads(request.content))
        return httpx.Response(200, json={"id": "gen-text", "usage": {"cost": .03}, "choices": [{"message": {"content": "No image"}}]})
    client = httpx.AsyncClient
    monkeypatch.setattr(openrouter.httpx, "AsyncClient", lambda **kwargs: client(transport=httpx.MockTransport(respond)))
    with pytest.raises(openrouter.ImageGenerationError) as error:
        await openrouter.generate_image("One reference view", model="gemini-3.1-flash-image", allow_text_retry=False)
    assert len(calls) == 1 and error.value.cost_usd == .03 and error.value.generation_id == "gen-text"


@pytest.mark.asyncio
async def test_malformed_billed_response_preserves_reported_zero_cost(monkeypatch):
    client = httpx.AsyncClient
    monkeypatch.setattr(openrouter.httpx, "AsyncClient", lambda **kwargs: client(transport=httpx.MockTransport(
        lambda request: httpx.Response(200, json={"id": "gen-empty", "usage": {"cost": 0}, "choices": []}))))
    with pytest.raises(openrouter.ImageGenerationError) as error:
        await openrouter.generate_image("One view", model="gemini-3.1-flash-image", allow_text_retry=False)
    assert error.value.cost_usd == 0 and error.value.generation_id == "gen-empty"


def test_guide_catalog_pins_saved_assets_and_excludes_foreign_images(setup):
    db, _, target, _, assets = setup
    guides = router.list_reference_guides(target.id, db)
    assert any(guide["guide"]["source"].get("source_asset_id") == assets[1].id for guide in guides)
    assert not any(guide["guide"]["source"].get("source_asset_id") in (assets[0].id, assets[2].id) for guide in guides)


def test_guide_catalog_merges_attached_portrait_copies_but_keeps_other_views_and_crops(setup):
    db, _, target, _, assets = setup
    character = Character(project_id=target.project_id, name="Visitor", description="Test person")
    db.add(character); db.flush()
    portrait = CharacterAsset(character_id=character.id, file_path=assets[1].file_path)
    other_view = CharacterAsset(character_id=character.id, file_path=assets[0].file_path, is_active=False)
    db.add_all([portrait, other_view]); db.flush()
    refs = []
    for source, crop in [(portrait, None), (portrait, None), (portrait, '{"x":0,"y":0,"width":0.5,"height":1}'), (other_view, None)]:
        ref = SceneReference(scene_id=target.id, role="character", label="Visitor", file_path=source.file_path,
            source_kind="portrait", source_portrait_asset_id=source.id, crop_json=crop)
        db.add(ref); db.flush(); refs.append(ref)
    db.commit()
    visitors = [guide for guide in router.list_reference_guides(target.id, db) if guide["label"] == "Visitor"]
    assert len(visitors) == 3
    canonical = next(guide for guide in visitors if guide["key"] == f"portrait-{portrait.id}")
    assert canonical["aliases"] == [f"reference-{refs[0].id}", f"reference-{refs[1].id}"]
    assert {guide["key"] for guide in visitors} == {f"portrait-{portrait.id}", f"reference-{refs[2].id}", f"reference-{refs[3].id}"}
