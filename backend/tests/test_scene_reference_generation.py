"""Pinned uploads/captures in actual provider payloads; no paid or network calls."""
import json
import subprocess
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlmodel import Session, select

from app.config import VIDEO_MODELS, settings
from app.models import GenerationJob, SceneAsset, SceneReference
from app.services import generation_service as gen
from app.services.kling_elements import resolve_elements
from test_audio_video_workflows import make_scene
from test_fal_kling import cast_views


def attach(db, scene, tmp_path, *, label="Alley", role="location", usage="both", view="front", path=None):
    if path is None:
        path = tmp_path / f"reference-{len(db.exec(select(SceneReference)).all())}.png"
        path.write_bytes(f"{label}:{view}:{path.name}".encode())
    ref = SceneReference(scene_id=scene.id, role=role, usage=usage, label=label,
                         view=view, file_path=str(path), source_kind="video_frame",
                         source_scene_id=scene.id, source_asset_id=75, timestamp_seconds=7.2)
    db.add(ref); db.commit(); db.refresh(ref)
    return ref


@pytest.fixture(autouse=True)
def storage(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "storage_dir", str(tmp_path))
    monkeypatch.setattr(settings, "fal_api_key", "offline")
    monkeypatch.setattr(settings, "openrouter_api_key", "offline")
    monkeypatch.setattr(settings, "heygen_api_key", "offline")


@pytest.mark.asyncio
async def test_image_payload_roles_scope_replaced_portrait_and_provenance(test_engine, tmp_path, monkeypatch):
    generated = AsyncMock(return_value=SimpleNamespace(data=b"mock image", cost_usd=0.1, generation_id="image-1", usage={}))
    monkeypatch.setattr(gen.openrouter, "generate_image", generated)
    monkeypatch.setattr(gen, "validate_media", lambda *args: {})
    with Session(test_engine) as db:
        scene = make_scene(db, tmp_path, "wan-3.0")
        alley = attach(db, scene, tmp_path)
        person = attach(db, scene, tmp_path, label="  aLeX  ", role="character")
        video_only = attach(db, scene, tmp_path, label="Video only", usage="video")
        duplicate = attach(db, scene, tmp_path, label="Same alley", path=Path(alley.file_path))
        await gen._generate_image(scene, db)
        payload = generated.call_args
        assert payload.kwargs["reference_image_paths"] == [alley.file_path, person.file_path]
        assert video_only.file_path not in payload.kwargs["reference_image_paths"]
        assert "LOCATION / APPEARANCE reference 'Alley'" in payload.args[0]
        assert "Image 2: CHARACTER reference 'aLeX'" in payload.args[0]
        asset = db.exec(select(SceneAsset)).one()
        metadata = json.loads(asset.metadata_json)
        assert [r["id"] for r in metadata["visual_references"]] == [alley.id, person.id, duplicate.id]
        assert metadata["visual_references"][0]["timestamp_seconds"] == 7.2
        assert metadata["reference_image_paths"] == payload.kwargs["reference_image_paths"]
        job = db.exec(select(GenerationJob)).one()
        assert json.loads(job.request_json)["visual_references"] == metadata["visual_references"]


@pytest.mark.parametrize("model", ["wan-3.0", "wan-2.7", "ltx-2.5-fast", "heygen-video-1", "kling-v3-standard-fal"])
@pytest.mark.asyncio
async def test_unsupported_video_attachment_blocks_before_image_or_upload(test_engine, tmp_path, monkeypatch, model):
    still, submit, upload = AsyncMock(), AsyncMock(), AsyncMock()
    monkeypatch.setattr(gen, "_generate_image", still)
    monkeypatch.setattr(gen.fal_client, "submit", submit)
    monkeypatch.setattr(gen.fal_client, "upload_file", upload)
    with Session(test_engine) as db:
        scene = make_scene(db, tmp_path, model)
        attach(db, scene, tmp_path, usage="video")
        report = gen.scene_generation_preflight(scene, db, phase="all", force=True)
        assert not report["ready"]
        assert any("reference" in error.lower() for error in report["errors"])
        with pytest.raises(RuntimeError, match="reference"):
            await gen._run_pipeline(scene, db, test_engine, phase="all", force=True)
        assert not still.called and not submit.called and not upload.called
        assert not db.exec(select(GenerationJob)).all()


@pytest.mark.parametrize("model,tag", [("wan-3.0", "@Image1"), ("wan-3.0", "@Element1"), ("kling-v3-standard-fal", "@Image1")])
@pytest.mark.asyncio
async def test_foreign_prompt_notation_blocks_all_paid_work_even_without_attachments(test_engine, tmp_path, monkeypatch, model, tag):
    still, submit, upload = AsyncMock(), AsyncMock(), AsyncMock()
    monkeypatch.setattr(gen, "_generate_image", still)
    monkeypatch.setattr(gen.openrouter, "submit_video_job", submit)
    monkeypatch.setattr(gen.fal_client, "upload_file", upload)
    with Session(test_engine) as db:
        scene = make_scene(db, tmp_path, model)
        scene.video_prompt = f"{tag} exits the car."
        db.add(scene); db.commit()
        report = gen.scene_generation_preflight(scene, db, phase="all", force=True)
        assert not report["ready"] and any("notation" in error for error in report["errors"])
        with pytest.raises(RuntimeError, match="notation"):
            await gen._run_pipeline(scene, db, test_engine, phase="all", force=True)
        assert not still.called and not submit.called and not upload.called
        assert not db.exec(select(GenerationJob)).all()


@pytest.mark.asyncio
async def test_location_only_openrouter_reference_payload_and_resume_snapshot(test_engine, tmp_path, monkeypatch):
    submit = AsyncMock(return_value="paid-1")
    monkeypatch.setattr(gen.openrouter, "submit_video_job", submit)
    monkeypatch.setattr(gen.openrouter, "poll_video_job", AsyncMock(side_effect=gen.openrouter.RemoteJobPendingError("paused")))
    monkeypatch.setattr(gen, "_prepare_generated_video", AsyncMock())
    with Session(test_engine) as db:
        scene = make_scene(db, tmp_path, "wan-3.0")
        scene.video_reference_mode = "character"
        scene.video_prompt = "An empty alley in winter."
        db.add(scene); db.commit()
        ref = attach(db, scene, tmp_path, usage="video")
        assert gen.scene_generation_preflight(scene, db, phase="video")["ready"]
        with pytest.raises(gen.openrouter.RemoteJobPendingError):
            await gen._run_pipeline(scene, db, test_engine, phase="video")
        assert submit.call_args.kwargs["reference_image_paths"] == [ref.file_path]
        assert submit.call_args.kwargs["first_frame_path"] is None
        assert "LOCATION / APPEARANCE" in submit.call_args.kwargs["prompt"]
        job = db.exec(select(GenerationJob)).one()
        snapshot = json.loads(job.request_json)
        original_id = ref.id
        db.delete(ref); scene.video_model = "gone"; db.add(scene); db.commit()
        monkeypatch.setattr(gen.openrouter, "poll_video_job", AsyncMock(return_value="https://media.invalid/done.mp4"))
        monkeypatch.setattr(gen.openrouter, "download_file", AsyncMock())
        assert gen.scene_generation_preflight(scene, db, phase="video")["resuming"]
        await gen._run_pipeline(scene, db, test_engine, phase="video")
        assert submit.await_count == 1
        metadata = json.loads(db.exec(select(SceneAsset)).one().metadata_json)
        assert metadata["visual_references"] == snapshot["visual_references"]
        assert metadata["visual_references"][0]["id"] == original_id


def test_kling_groups_captured_views_with_legacy_elements_and_rejects_conflicts(test_engine, tmp_path):
    with Session(test_engine) as db:
        scene = make_scene(db, tmp_path, "kling-o3-standard-fal")
        binding = cast_views(db, scene, tmp_path)
        scene.kling_elements_json = json.dumps([binding])
        db.add(scene); db.commit()
        front = attach(db, scene, tmp_path, label="Bea", role="character", usage="video")
        side = attach(db, scene, tmp_path, label="  BEA ", role="character", usage="video", view="additional")
        duration, aspect, prompt, elements = gen._kling_request_settings(scene, db, VIDEO_MODELS[scene.video_model])
        assert elements[1]["paths"] == [front.file_path, side.file_path]
        assert elements[1]["scene_reference_ids"] == [front.id, side.id]
        assert "@Element1 = Alex" in prompt and "@Element2 = Bea" in prompt
        Path(side.file_path).write_bytes(Path(front.file_path).read_bytes())
        with pytest.raises(RuntimeError, match="different reference"):
            resolve_elements(scene, db)
        db.delete(side); db.commit()
        # Removing the extra view leaves a valid O3 individual image.
        assert len(resolve_elements(scene, db)) == 1  # Legacy Alex Element only.


@pytest.mark.asyncio
async def test_kling_captured_character_views_reach_elements_payload(test_engine, tmp_path, monkeypatch):
    monkeypatch.setattr(gen, "validate_media", lambda *args: {})
    monkeypatch.setattr(gen.fal_client, "upload_file", AsyncMock(side_effect=lambda path: "https://media.invalid/" + Path(path).name))
    submit = AsyncMock(return_value={"request_id": "paid-1", "status_url": "status", "response_url": "response"})
    monkeypatch.setattr(gen.fal_client, "submit", submit)
    monkeypatch.setattr(gen.fal_client, "poll", AsyncMock(side_effect=gen.fal_client.RemoteJobPendingError("paused")))
    with Session(test_engine) as db:
        scene = make_scene(db, tmp_path, "kling-o3-standard-fal")
        front = attach(db, scene, tmp_path, label="Bea", role="character", usage="video")
        side = attach(db, scene, tmp_path, label="Bea", role="character", usage="video", view="additional")
        scene.video_prompt = "Bea enters the empty alley."
        db.add(scene); db.commit()
        with pytest.raises(gen.fal_client.RemoteJobPendingError):
            await gen._run_pipeline(scene, db, test_engine, phase="video")
        payload = submit.call_args.args[1]
        assert payload["start_image_url"].endswith("still.jpg")
        assert payload["elements"] == [{"frontal_image_url": "https://media.invalid/" + Path(front.file_path).name,
                                       "reference_image_urls": ["https://media.invalid/" + Path(side.file_path).name]}]
        assert payload["prompt"].startswith("@Element1 enters")
        snapshot = json.loads(db.exec(select(GenerationJob)).one().request_json)
        assert [ref["id"] for ref in snapshot["visual_references"]] == [front.id, side.id]


@pytest.mark.asyncio
async def test_o3_single_portrait_payload_and_resume_preserve_empty_start(test_engine, tmp_path, monkeypatch):
    from app.services.kling_elements import resolve_reference_images
    monkeypatch.setattr(gen, "validate_media", lambda *args: {"streams": [{"codec_type": "video", "width": 600, "height": 800}]})
    monkeypatch.setattr(gen.fal_client, "upload_file", AsyncMock(side_effect=lambda path: "https://media.invalid/" + Path(path).name))
    submit = AsyncMock(return_value={"request_id": "portrait-1", "status_url": "status", "response_url": "response"})
    monkeypatch.setattr(gen.fal_client, "submit", submit)
    monkeypatch.setattr(gen.fal_client, "poll", AsyncMock(side_effect=gen.fal_client.RemoteJobPendingError("paused")))
    with Session(test_engine) as db:
        scene = make_scene(db, tmp_path, "kling-o3-standard-fal")
        portrait = attach(db, scene, tmp_path, label="Visitor", role="character", usage="video")
        scene.description = "Empty alley, a car arrives and its passenger is abandoned."
        scene.image_prompt = "An empty alley without people or vehicles."
        scene.video_prompt = "[STYLE] Realistic. [SCENE] Visitor exits the car after it enters the empty alley."
        db.add(scene); db.commit()
        assert gen._generation_reference_paths(scene, db, "image") == []
        assert resolve_elements(scene, db) == []
        assert resolve_reference_images(scene, db)[0]["id"] == portrait.id
        assert gen.scene_generation_preflight(scene, db, phase="video")["ready"]
        with pytest.raises(gen.fal_client.RemoteJobPendingError):
            await gen._run_pipeline(scene, db, test_engine, phase="video")
        payload = submit.call_args.args[1]
        assert payload["start_image_url"].endswith("still.jpg")
        assert payload["image_urls"] == ["https://media.invalid/" + Path(portrait.file_path).name]
        assert "elements" not in payload and "@Image1 exits" in payload["prompt"]
        job = db.exec(select(GenerationJob)).one()
        snapshot = json.loads(job.request_json)
        assert snapshot["individual_reference_ids"] == [portrait.id]
        assert snapshot["reference_image_paths"] == [portrait.file_path]
        assert snapshot["char_refs"] == 1 and snapshot["image_refs"] == 1
        db.delete(portrait); scene.video_model = "removed"; db.add(scene); db.commit()
        assert gen.scene_generation_preflight(scene, db, phase="video")["resuming"]
        monkeypatch.setattr(gen.fal_client, "poll", AsyncMock(return_value={"video": {"url": "https://media.invalid/done.mp4"}}))
        monkeypatch.setattr(gen.fal_client, "download_file", AsyncMock())
        monkeypatch.setattr(gen, "_prepare_generated_video", AsyncMock())
        monkeypatch.setattr(gen, "_probe_duration", lambda *args: 15)
        saved = []
        monkeypatch.setattr(gen, "_save_asset", lambda *args, **kwargs: saved.append(kwargs))
        await gen._run_pipeline(scene, db, test_engine, phase="video")
        assert submit.await_count == 1
        assert saved[0]["metadata"]["reference_image_paths"] == snapshot["reference_image_paths"]
        assert saved[0]["metadata"]["visual_references"] == snapshot["visual_references"]


def test_o3_combined_reference_limit_and_small_crop_block_before_submission(test_engine, tmp_path, monkeypatch):
    monkeypatch.setattr(gen, "validate_media", lambda *args: {"streams": [{"codec_type": "video", "width": 200, "height": 300}]})
    with Session(test_engine) as db:
        scene = make_scene(db, tmp_path, "kling-o3-standard-fal")
        attach(db, scene, tmp_path, role="character", label="Visitor", usage="video")
        report = gen.scene_generation_preflight(scene, db, phase="video")
        assert not report["ready"] and any("300px" in error for error in report["errors"])
        for index in range(4):
            attach(db, scene, tmp_path, label=f"Location {index}", usage="video")
        report = gen.scene_generation_preflight(scene, db, phase="all", force=True)
        assert not report["ready"] and any("4 inputs" in error for error in report["errors"])
        assert not db.exec(select(GenerationJob)).all()


@pytest.mark.parametrize("model,limit", [("seedance-2.0-fast", 9), ("wan-3.0", 10), ("heygen-video-1", 9)])
def test_audio_reference_count_includes_still_portrait_and_attachments(test_engine, tmp_path, model, limit):
    with Session(test_engine) as db:
        scene = make_scene(db, tmp_path, model)
        scene.audio_sync_enabled = True
        if model == "heygen-video-1":
            scene.resolution = "768p"
        db.add(scene); db.commit()
        for index in range(limit - 1):
            attach(db, scene, tmp_path, usage="video", label=f"Location {index}")
        validate = (lambda: gen._heygen_inputs(scene, db)) if model == "heygen-video-1" else (
            (lambda: gen._wan_reference_paths(scene, db)) if model == "wan-3.0"
            else (lambda: gen._validate_seedance_reference_inputs(scene, db, VIDEO_MODELS[model]))
        )
        with pytest.raises(RuntimeError, match="at most"):
            validate()


def test_missing_reference_and_image_only_scope_in_preflight(test_engine, tmp_path):
    with Session(test_engine) as db:
        scene = make_scene(db, tmp_path, "wan-3.0")
        ref = attach(db, scene, tmp_path, usage="image")
        assert gen.scene_generation_preflight(scene, db, phase="video")["ready"]
        Path(ref.file_path).unlink()
        report = gen.scene_generation_preflight(scene, db, phase="image")
        assert not report["ready"] and any("is missing" in error for error in report["errors"])


@pytest.mark.parametrize("model,runner", [
    ("seedance-2.0-fast", "_generate_video_fal_seedance_audio"),
    ("wan-3.0", "_generate_video_fal_reference_audio"),
    ("heygen-video-1", "_generate_video_heygen"),
])
@pytest.mark.asyncio
async def test_song_with_portraits_only_skips_billable_still(test_engine, tmp_path, monkeypatch, model, runner):
    monkeypatch.setattr(gen, "_validate_wan_reference_image", lambda *args: None)
    monkeypatch.setattr(settings, "openrouter_api_key", "")
    video, still = AsyncMock(), AsyncMock()
    monkeypatch.setattr(gen, runner, video)
    monkeypatch.setattr(gen, "_generate_image", still)
    with Session(test_engine) as db:
        scene = make_scene(db, tmp_path, model)
        scene.audio_sync_enabled = True
        scene.reference_image_path = None
        if model == "heygen-video-1":
            scene.resolution = "768p"
        db.add(scene)
        db.commit()
        report = gen.scene_generation_preflight(scene, db, phase="video")
        assert report["ready"], report["errors"]
        assert not report["will_generate_image"]
        await gen._run_pipeline(scene, db, test_engine, phase="video")
        still.assert_not_awaited()
        video.assert_awaited_once()


@pytest.mark.parametrize("model,images_key", [("seedance-2.0-fast", "image_urls"), ("wan-3.0", "reference_image_urls")])
@pytest.mark.asyncio
async def test_audio_reference_payload_includes_location_and_character_capture(
    test_engine, tmp_path, monkeypatch, fal_transport, model, images_key,
):
    monkeypatch.setattr(gen, "_validate_wan_reference_image", lambda *args: None)
    with Session(test_engine) as db:
        scene = make_scene(db, tmp_path, model)
        scene.audio_sync_enabled = True
        db.add(scene); db.commit()
        alley = attach(db, scene, tmp_path, usage="video")
        captured = attach(db, scene, tmp_path, usage="video", label="Alex", role="character")
        await gen._run_pipeline(scene, db, test_engine, phase="video")
        _, payload = fal_transport["payloads"][0]
        assert payload[images_key] == [
            "https://media.invalid/still.jpg",
            "https://media.invalid/" + Path(alley.file_path).name,
            "https://media.invalid/" + Path(captured.file_path).name,
        ]
        assert "Image 2: LOCATION" in payload["prompt"]
        assert "Image 3: CHARACTER reference 'Alex'" in payload["prompt"]
        metadata = json.loads(db.exec(select(SceneAsset)).one().metadata_json)
        assert metadata["image_refs"] == 3 and metadata["char_refs"] == 1
        assert [ref["id"] for ref in metadata["visual_references"]] == [alley.id, captured.id]


def test_heygen_reference_labels_follow_payload_order_and_replace_old_identity(test_engine, tmp_path):
    with Session(test_engine) as db:
        scene = make_scene(db, tmp_path, "heygen-video-1")
        scene.video_reference_mode = "character"
        alley = attach(db, scene, tmp_path, usage="video")
        captured = attach(db, scene, tmp_path, usage="video", label="Alex", role="character")
        mode, paths, prompt = gen._heygen_inputs(scene, db)
        assert mode == "reference_to_video" and paths == [alley.file_path, captured.file_path]
        assert "<Picture 1>: LOCATION" in prompt
        assert "<Picture 2>: CHARACTER reference 'Alex'" in prompt
        assert "still.jpg" not in paths and "portrait.jpg" not in paths


def test_wan_audio_preflight_rejects_small_captured_crop(test_engine, tmp_path):
    # Use real media decoding: this crop is valid PNG but below Wan's 240px
    # minimum. The image's source and storage validity alone are insufficient.
    with Session(test_engine) as db:
        scene = make_scene(db, tmp_path, "wan-3.0")
        scene.audio_sync_enabled = True
        db.add(scene); db.commit()
        crop_path = tmp_path / "small-captured-crop.png"
        for path, size in [(scene.reference_image_path, "320x240"), (tmp_path / "portrait.jpg", "320x240"), (crop_path, "120x150")]:
            subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i",
                            f"color=c=blue:s={size}", "-frames:v", "1", str(path)],
                           check=True, capture_output=True)
        attach(db, scene, tmp_path, usage="video", label="Small crop", path=crop_path)
        report = gen.scene_generation_preflight(scene, db, phase="video")
        assert not report["ready"]
        assert any("240–8000 pixels" in error for error in report["errors"])
        assert not db.exec(select(GenerationJob)).all()
