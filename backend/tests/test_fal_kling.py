"""fal Kling provider contract and recovery. No provider/network calls."""
import json
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi import HTTPException
from sqlmodel import Session, select

from app.config import VIDEO_MODELS, settings
from app.models import Character, CharacterAsset, GenerationJob
from app.routers.scenes import SceneUpdate, update_scene
from app.services import generation_service as gen
from app.services.kling_elements import build_payload, element_prompt, resolve_elements
from app.services.video_capabilities import video_capability_routes
from app.services.pricing import video_cost
from test_audio_video_workflows import make_scene

KEYS = [f"kling-{family}-{tier}-fal" for family in ("v3", "o3") for tier in ("standard", "pro")]


@pytest.mark.parametrize("key", KEYS)
@pytest.mark.asyncio
async def test_catalog_combination_prices_and_payload(key, test_engine, monkeypatch):
    from app import database
    from app.main import list_models
    monkeypatch.setattr(database, "engine", test_engine)
    config = VIDEO_MODELS[key]
    route, = video_capability_routes(config)
    assert route["firstFrame"] and route["lastFrame"] and route["characterReferences"]
    assert not route["audioReference"] and route["maxCharacters"] == 3
    views = [{"frontal_image_url": "front", "reference_image_urls": ["side"]}]
    payload = build_payload(config, "@Element1 enters", 8, "start", "end", views)
    assert payload == {"prompt": "@Element1 enters", "duration": "8", "start_image_url": "start", "end_image_url": "end", "elements": views, "generate_audio": False, "enable_safety_checker": True, "shot_type": "customize"}
    assert video_cost(key, 60, config["resolutions"][0])[0] == (5.04 if "standard" in key else 6.72)
    published = (await list_models())["video"][key]
    assert config["provider"] == published["provider"] == "fal"
    assert published["routes"] == [route]


def cast_views(db, scene, tmp_path):
    char = Character(project_id=scene.project_id, name="Alex", description="Lead")
    db.add(char); db.commit()
    ids = []
    for name in ("front", "side"):
        path = tmp_path / f"{name}.jpg"
        path.write_bytes(name.encode())
        asset = CharacterAsset(character_id=char.id, file_path=str(path))
        db.add(asset); db.commit(); ids.append(asset.id)
    return {"character_id": char.id, "frontal_asset_id": ids[0], "reference_asset_ids": ids[1:]}


def test_elements_are_explicit_pinned_and_project_scoped(test_engine, tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "storage_dir", str(tmp_path))
    with Session(test_engine) as db:
        scene = make_scene(db, tmp_path, KEYS[0])
        assert resolve_elements(scene, db) == []  # named cast are not implicitly sent
        binding = cast_views(db, scene, tmp_path)
        resolved = resolve_elements(scene, db, [binding])
        assert resolved[0]["paths"] == [str(tmp_path / "front.jpg"), str(tmp_path / "side.jpg")]
        assert "@Element1 enters" in element_prompt("Alex enters through the arch.", resolved)
        (tmp_path / "side.jpg").write_bytes((tmp_path / "front.jpg").read_bytes())
        with pytest.raises(RuntimeError, match="different reference images"):
            resolve_elements(scene, db, [binding])
        (tmp_path / "side.jpg").write_bytes(b"side")
        bad = {**binding, "reference_asset_ids": [binding["frontal_asset_id"]]}
        with pytest.raises(RuntimeError, match="distinct"):
            resolve_elements(scene, db, [bad])
        scene.project_id += 100
        with pytest.raises(RuntimeError, match="project"):
            resolve_elements(scene, db, [binding])


def test_scene_api_saves_views_and_rejects_invalid_without_mutation(test_engine, tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "storage_dir", str(tmp_path))
    with Session(test_engine) as db:
        scene = make_scene(db, tmp_path, KEYS[0])
        binding = cast_views(db, scene, tmp_path)
        result = update_scene(scene.id, SceneUpdate(kling_elements=[binding]), db)
        assert result["kling_elements"] == [binding]
        with pytest.raises(HTTPException):
            update_scene(scene.id, SceneUpdate(kling_elements=[{**binding, "frontal_asset_id": 99999}]), db)
        db.refresh(scene)
        assert json.loads(scene.kling_elements_json) == [binding]


@pytest.mark.asyncio
async def test_submit_payload_and_resume_after_scene_settings_change(test_engine, tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "storage_dir", str(tmp_path))
    monkeypatch.setattr(settings, "fal_api_key", "offline")
    monkeypatch.setattr(gen, "validate_media", lambda *args: {})
    upload = AsyncMock(side_effect=lambda path: "https://media.invalid/" + path.rsplit("/", 1)[-1])
    submit = AsyncMock(return_value={"request_id": "existing", "status_url": "https://queue.invalid/status", "response_url": "https://queue.invalid/result"})
    monkeypatch.setattr(gen.fal_client, "upload_file", upload)
    monkeypatch.setattr(gen.fal_client, "submit", submit)
    poll = AsyncMock(side_effect=gen.fal_client.RemoteJobPendingError("offline interruption"))
    monkeypatch.setattr(gen.fal_client, "poll", poll)
    with Session(test_engine) as db:
        scene = make_scene(db, tmp_path, KEYS[0])
        binding = cast_views(db, scene, tmp_path)
        scene.kling_elements_json = json.dumps([binding]); db.add(scene); db.commit()
        report = gen.scene_generation_preflight(scene, db, phase="video")
        assert report["ready"] and report["provider"] == "fal" and report["route"] == "kling-elements"
        with pytest.raises(gen.fal_client.RemoteJobPendingError):
            await gen._run_pipeline(scene, db, test_engine, phase="video")
        assert submit.await_count == 1
        payload = submit.call_args.args[1]
        assert payload["start_image_url"] and payload["elements"][0]["reference_image_urls"]
        assert "@Element1" in payload["prompt"] and "resolution" not in payload and "audio_url" not in payload
        job = db.exec(select(GenerationJob).where(GenerationJob.external_id == "existing")).one()
        scene.video_model = "no-longer-available"; scene.kling_elements_json = "[]"; db.add(scene); db.commit()
        assert gen.scene_generation_preflight(scene, db, phase="video")["resuming"]
        monkeypatch.setattr(gen.fal_client, "poll", AsyncMock(return_value={"video": {"url": "https://media.invalid/video.mp4"}}))
        monkeypatch.setattr(gen.fal_client, "download_file", AsyncMock())
        monkeypatch.setattr(gen, "_prepare_generated_video", AsyncMock())
        monkeypatch.setattr(gen, "_probe_duration", lambda *args: 15)
        save = lambda *args, **kwargs: captured.append(kwargs)
        captured = []
        monkeypatch.setattr(gen, "_save_asset", save)
        await gen._run_pipeline(scene, db, test_engine, phase="video")
        assert submit.await_count == 1 and job.status == "completed"
        assert captured[0]["model_used"] == KEYS[0]
        assert captured[0]["metadata"]["audio_reference_used"] is False
        assert captured[0]["metadata"]["elements"][0]["character_id"] == binding["character_id"]


@pytest.mark.asyncio
async def test_invalid_views_block_before_still_upload_or_paid_submit(test_engine, tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "fal_api_key", "offline")
    upload, submit, image = AsyncMock(), AsyncMock(), AsyncMock()
    monkeypatch.setattr(gen.fal_client, "upload_file", upload)
    monkeypatch.setattr(gen.fal_client, "submit", submit)
    monkeypatch.setattr(gen, "_generate_image", image)
    with Session(test_engine) as db:
        scene = make_scene(db, tmp_path, KEYS[0])
        scene.kling_elements_json = '[{"character_id":9999}]'
        with pytest.raises(RuntimeError):
            await gen._run_pipeline(scene, db, test_engine, phase="all", force=True)
        assert not upload.called and not submit.called and not image.called


@pytest.mark.asyncio
async def test_lost_submission_response_never_causes_another_paid_post(test_engine, tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "storage_dir", str(tmp_path))
    monkeypatch.setattr(settings, "fal_api_key", "offline")
    monkeypatch.setattr(gen, "validate_media", lambda *args: {})
    monkeypatch.setattr(gen.fal_client, "upload_file", AsyncMock(return_value="https://media.invalid/start.jpg"))
    submit = AsyncMock(side_effect=httpx.ReadTimeout("response lost"))
    monkeypatch.setattr(gen.fal_client, "submit", submit)
    with Session(test_engine) as db:
        scene = make_scene(db, tmp_path, KEYS[0])
        with pytest.raises(httpx.ReadTimeout):
            await gen._run_pipeline(scene, db, test_engine, phase="video")
        report = gen.scene_generation_preflight(scene, db, phase="video")
        assert report["resuming"] and not report["ready"]
        with pytest.raises(RuntimeError, match="queue URLs"):
            await gen._run_pipeline(scene, db, test_engine, phase="video")
        assert submit.await_count == 1


def test_fractional_scene_is_not_silently_rounded(test_engine, tmp_path):
    with Session(test_engine) as db:
        scene = make_scene(db, tmp_path, KEYS[0], duration=8.2)
        with pytest.raises(RuntimeError, match="whole-second"):
            gen._kling_request_settings(scene, db, VIDEO_MODELS[KEYS[0]])
        assert scene.audio_end == 8.2


def test_existing_face_refusal_is_counted_as_moderation_history():
    from app.services.model_inventory import _error_evidence
    assert _error_evidence("Video job failed: The output content is suspected to include real human faces.") == (True, False, True)


@pytest.mark.asyncio
async def test_wrong_length_result_does_not_activate_or_overwrite_chain_anchor(test_engine, tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "storage_dir", str(tmp_path))
    monkeypatch.setattr(gen.fal_client, "download_file", AsyncMock())
    monkeypatch.setattr(gen, "_probe_duration", lambda *args: 12)
    prepare = AsyncMock()
    monkeypatch.setattr(gen, "_prepare_generated_video", prepare)
    with Session(test_engine) as db:
        scene = make_scene(db, tmp_path, KEYS[0])
        scene.video_path = "original.mp4"; scene.extracted_last_frame_path = "original.jpg"
        job = GenerationJob(project_id=scene.project_id, scene_id=scene.id, job_type="video", provider="fal", status="running", external_id="paid-job", result_url="https://media.invalid/video.mp4", request_json=json.dumps({"route": "kling-elements", "duration": 15, "model_key": KEYS[0]}))
        db.add_all([job, scene]); db.commit()
        with pytest.raises(RuntimeError, match="active video was preserved"):
            await gen._resume_fal_video_job(scene, db, job)
        assert job.status == "running" and job.external_id == "paid-job"
        assert scene.video_path == "original.mp4" and scene.extracted_last_frame_path == "original.jpg"
        assert not prepare.called
