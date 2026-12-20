"""Image inputs remain versioned, validated, and isolated from running renders."""
from datetime import datetime
from io import BytesIO
from pathlib import Path
import struct
import zlib

import pytest
from fastapi import HTTPException, UploadFile
from sqlmodel import Session, select

from app.config import settings
from app.models import GenerationJob, Project, Scene, SceneAsset
from app.routers import scenes as router


def image_file(filename="input.png", content=None):
    if content is None:
        def chunk(kind, data):
            return struct.pack("!I", len(data)) + kind + data + struct.pack("!I", zlib.crc32(kind + data))
        content = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack("!2I5B", 2, 2, 8, 2, 0, 0, 0))
        content += chunk(b"IDAT", zlib.compress((b"\0" + b"\x11\x88\xee" * 2) * 2)) + chunk(b"IEND", b"")
    return UploadFile(filename=filename, file=BytesIO(content))


def setup_scene(db, tmp_path, *, model="happywan"):
    project = Project(name="Uploads")
    db.add(project); db.flush()
    still = tmp_path / "previous.png"
    still.write_bytes(b"previous image bytes")
    video = tmp_path / "render.mp4"
    video.write_bytes(b"successful video bytes")
    target = tmp_path / "prior-target.png"
    target.write_bytes(b"prior end target bytes")
    scene = Scene(project_id=project.id, order=2, audio_start=8, audio_end=16, video_model=model, resolution="720p",
                  reference_image_path=str(still), video_path=str(video), target_end_frame_path=str(target),
                  target_end_frame_source_scene_id=123, status="done", chain_from_prev=True)
    db.add(scene); db.flush()
    db.add_all([SceneAsset(scene_id=scene.id, asset_type="image", file_path=str(still), model_used="original-image"),
                SceneAsset(scene_id=scene.id, asset_type="video", file_path=str(video), model_used=model)])
    db.commit()
    return scene


def state(db):
    return ([row.model_dump() for row in db.exec(select(Scene).order_by(Scene.id)).all()],
            [row.model_dump() for row in db.exec(select(SceneAsset).order_by(SceneAsset.id)).all()])


@pytest.mark.asyncio
async def test_upload_first_frame_adds_version_and_preserves_render_and_old_image(test_engine, tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "storage_dir", str(tmp_path))
    with Session(test_engine) as db:
        scene = setup_scene(db, tmp_path)
        scene.video_reference_mode = "character"
        db.add(scene); db.commit()
        original_video = db.exec(select(SceneAsset).where(SceneAsset.asset_type == "video")).one().model_dump()
        result = await router.upload_scene_image(scene.id, image_file("../../outside.png"), db)
        images = db.exec(select(SceneAsset).where(SceneAsset.asset_type == "image").order_by(SceneAsset.id)).all()
        assert len(images) == 2 and not images[0].is_active and images[1].is_active
        assert images[1].file_path == scene.reference_image_path
        assert Path(scene.reference_image_path).resolve().is_relative_to(tmp_path.resolve())
        assert images[1].model_used == "uploaded" and images[1].cost_usd == 0
        assert result["reference_image_url"] and scene.video_reference_mode == "frame" and not scene.chain_from_prev
        assert db.exec(select(SceneAsset).where(SceneAsset.asset_type == "video")).one().model_dump() == original_video
        assert scene.status == "done" and scene.video_path == str(tmp_path / "render.mp4")
        assert (tmp_path / "previous.png").read_bytes() == b"previous image bytes"
        assert (tmp_path / "render.mp4").read_bytes() == b"successful video bytes"


@pytest.mark.asyncio
@pytest.mark.parametrize("end_frame", [False, True])
@pytest.mark.parametrize("failure", ["invalid-image", "bad-extension", "too-large"])
async def test_failed_upload_leaves_no_files_or_database_changes(test_engine, tmp_path, monkeypatch, end_frame, failure):
    monkeypatch.setattr(settings, "storage_dir", str(tmp_path))
    with Session(test_engine) as db:
        scene = setup_scene(db, tmp_path)
        before, before_files = state(db), set(tmp_path.rglob("*"))
        if failure == "invalid-image":
            file = image_file(content=b"not an image")
        elif failure == "bad-extension":
            file = image_file("file.exe")
        else:
            monkeypatch.setattr(router, "MAX_IMAGE_UPLOAD_BYTES", 5)
            file = image_file()
        upload = router.upload_scene_end_frame if end_frame else router.upload_scene_image
        with pytest.raises(HTTPException) as rejected:
            await upload(scene.id, file, db)
        assert rejected.value.status_code == 400
        assert state(db) == before
        assert {path for path in tmp_path.rglob("*") if path.is_file()} == {path for path in before_files if path.is_file()}


@pytest.mark.asyncio
@pytest.mark.parametrize("end_frame", [False, True])
async def test_response_failure_rolls_back_upload_without_orphaning_active_file(test_engine, tmp_path, monkeypatch, end_frame):
    monkeypatch.setattr(settings, "storage_dir", str(tmp_path))
    with Session(test_engine) as db:
        scene = setup_scene(db, tmp_path)
        before, before_files = state(db), {path for path in tmp_path.rglob("*") if path.is_file()}

        def fail_response(*args, **kwargs):
            raise ValueError("response serialization failed")

        monkeypatch.setattr(router, "_scene_with_urls", fail_response)
        upload = router.upload_scene_end_frame if end_frame else router.upload_scene_image
        with pytest.raises(HTTPException) as rejected:
            await upload(scene.id, image_file(), db)
        assert rejected.value.status_code == 500
        assert state(db) == before
        assert {path for path in tmp_path.rglob("*") if path.is_file()} == before_files


@pytest.mark.asyncio
async def test_upload_end_frame_pins_new_file_preserves_original_and_never_adds_scene_still(test_engine, tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "storage_dir", str(tmp_path))
    with Session(test_engine) as db:
        scene = setup_scene(db, tmp_path)
        old_still = scene.reference_image_path
        before_assets = state(db)[1]
        result = await router.upload_scene_end_frame(scene.id, image_file(), db)
        assert scene.target_end_frame_path != str(tmp_path / "prior-target.png")
        assert Path(scene.target_end_frame_path).is_file()
        assert scene.target_end_frame_source_scene_id is None and result["target_end_frame_url"]
        assert scene.reference_image_path == old_still and state(db)[1] == before_assets
        assert (tmp_path / "prior-target.png").read_bytes() == b"prior end target bytes"


@pytest.mark.asyncio
@pytest.mark.parametrize("patch", [{"video_model": "grok-imagine-video-1.5-lite"}, {"audio_sync_enabled": True}, {"video_reference_mode": "character"}])
async def test_end_frame_upload_rejects_incompatible_route_without_replacing_target(test_engine, tmp_path, monkeypatch, patch):
    monkeypatch.setattr(settings, "storage_dir", str(tmp_path))
    with Session(test_engine) as db:
        scene = setup_scene(db, tmp_path)
        for key, value in patch.items():
            setattr(scene, key, value)
        db.add(scene); db.commit()
        before, before_files = state(db), {path for path in tmp_path.rglob("*") if path.is_file()}
        with pytest.raises(HTTPException) as rejected:
            await router.upload_scene_end_frame(scene.id, image_file(), db)
        assert rejected.value.status_code == 400
        assert state(db) == before and {path for path in tmp_path.rglob("*") if path.is_file()} == before_files


@pytest.mark.asyncio
@pytest.mark.parametrize("end_frame", [False, True])
@pytest.mark.parametrize("busy", ["local", "remote"])
async def test_uploads_block_during_generation_or_recoverable_provider_job(test_engine, tmp_path, monkeypatch, end_frame, busy):
    monkeypatch.setattr(settings, "storage_dir", str(tmp_path))
    with Session(test_engine) as db:
        scene = setup_scene(db, tmp_path)
        if busy == "local":
            scene.generation_run_id = "current-run"
            scene.generation_phase = "video"
            scene.generation_requested_at = datetime.utcnow()
            scene.status = "generating_video"
            db.add(scene)
        else:
            db.add(GenerationJob(project_id=scene.project_id, scene_id=scene.id, job_type="video",
                                 provider="openrouter", status="running", external_id="saved-provider-job"))
        db.commit()
        before = state(db)
        upload = router.upload_scene_end_frame if end_frame else router.upload_scene_image
        with pytest.raises(HTTPException) as rejected:
            await upload(scene.id, image_file(), db)
        assert rejected.value.status_code == 409 and state(db) == before
