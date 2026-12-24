"""Pinned visuals retain their source pixels and never alter a running render."""
import json
import sqlite3
import struct
import subprocess
import zlib
from datetime import datetime
from io import BytesIO
from pathlib import Path

import pytest
from fastapi import HTTPException, UploadFile
from pydantic import ValidationError
from sqlmodel import Session, select

from app.config import settings
from app.models import Character, CharacterAsset, GenerationJob, Project, Scene, SceneAsset, SceneReference
from app.routers import scenes
from app.routers import visual_inputs as router
from app.services.media_files import probe_media
from app.services.visual_references import (
    NormalizedCrop, VisualInputRequest, VisualSource, create_visual_snapshot, resolve_visual_source, visual_reference_to_dict,
)


def png_bytes(red=20, green=60, blue=200, width=16, height=12):
    def chunk(kind, data):
        return struct.pack("!I", len(data)) + kind + data + struct.pack("!I", zlib.crc32(kind + data))
    return (
        b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack("!2I5B", width, height, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress((b"\0" + bytes([red, green, blue]) * width) * height))
        + chunk(b"IEND", b"")
    )


def seed(db, tmp_path):
    project, foreign = Project(name="References"), Project(name="Unrelated")
    db.add_all([project, foreign]); db.flush()
    source = Scene(project_id=project.id, order=1, audio_start=0, audio_end=5)
    target = Scene(project_id=project.id, order=2, audio_start=5, audio_end=10,
                   video_model="happywan", chain_from_prev=True)
    other = Scene(project_id=foreign.id, order=1, audio_start=0, audio_end=5)
    db.add_all([source, target, other]); db.flush()
    assets = []
    for scene, name in [(source, "old"), (source, "new"), (other, "foreign")]:
        path = tmp_path / f"{name}.png"
        path.write_bytes(png_bytes(red=210 if name == "old" else 10))
        asset = SceneAsset(scene_id=scene.id, asset_type="image", file_path=str(path), is_active=name != "old")
        db.add(asset); db.flush()
        if asset.is_active:
            scene.reference_image_path = str(path)
            db.add(scene)
        assets.append(asset)
    db.commit()
    return source, target, other, assets


def request(asset, **changes):
    return VisualInputRequest(source_kind="scene_image", source_asset_id=asset.id, label="The alley", **changes)


def test_saved_ending_is_not_an_opening_or_a_foreign_source(test_engine, tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "storage_dir", str(tmp_path))
    with Session(test_engine) as db:
        source, target, foreign, assets = seed(db, tmp_path)
        source.target_end_frame_path = assets[0].file_path
        data = VisualInputRequest(source_kind="scene_end", source_scene_id=source.id)
        assert resolve_visual_source(db, target, data).file_path == assets[0].file_path
        assert resolve_visual_source(db, source, data).file_path != source.reference_image_path
        with pytest.raises(HTTPException, match="project"):
            resolve_visual_source(db, foreign, data)
        with pytest.raises(ValidationError):
            VisualInputRequest(source_kind="scene_end", source_scene_id=source.id, source_asset_id=assets[0].id)


def state(db):
    return (
        [row.model_dump() for row in db.exec(select(Scene).order_by(Scene.id)).all()],
        [row.model_dump() for row in db.exec(select(SceneAsset).order_by(SceneAsset.id)).all()],
        [row.model_dump() for row in db.exec(select(SceneReference).order_by(SceneReference.id)).all()],
    )


@pytest.mark.asyncio
async def test_reference_pins_selected_inactive_version_and_survives_source_deletion(test_engine, tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "storage_dir", str(tmp_path))
    with Session(test_engine) as db:
        source, target, _, assets = seed(db, tmp_path)
        target_image = target.reference_image_path
        await router.add_visual_input(target.id, request(assets[0], usage="both"), db)
        reference = db.exec(select(SceneReference)).one()
        pinned = Path(reference.file_path)
        before = pinned.read_bytes()
        assert reference.source_asset_id == assets[0].id and reference.source_scene_id == source.id
        assert reference.usage == "both" and reference.label == "The alley"
        assert target.reference_image_path == target_image and target.chain_from_prev
        assert reference.file_path != assets[0].file_path
        Path(assets[0].file_path).write_bytes(png_bytes(red=30))
        db.delete(source); db.commit()
        assert pinned.read_bytes() == before
        assert db.exec(select(SceneReference)).one().id == reference.id
        public = visual_reference_to_dict(reference)
        assert public["url"] and "file_path" not in public


@pytest.mark.asyncio
async def test_pinned_reference_metadata_can_change_without_recapture(test_engine, tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "storage_dir", str(tmp_path))
    with Session(test_engine) as db:
        _, target, _, assets = seed(db, tmp_path)
        await router.add_visual_input(target.id, request(assets[0]), db)
        reference = db.exec(select(SceneReference)).one()
        before = reference.model_dump()
        router.update_visual_reference(target.id, reference.id,
            router.VisualReferenceUpdate(usage="both", role="character", label="Anna", view="additional"), db)
        assert reference.usage == "both" and reference.role == "character" and reference.view == "additional"
        assert reference.file_path == before["file_path"] and reference.source_asset_id == before["source_asset_id"]
        with pytest.raises(HTTPException):
            router.update_visual_reference(target.id, reference.id, router.VisualReferenceUpdate(role="location"), db)
        assert reference.role == "character"
        pinned = Path(reference.file_path)
        router.delete_visual_reference(target.id, reference.id, db)
        assert not db.exec(select(SceneReference)).all() and pinned.is_file()


@pytest.mark.asyncio
async def test_first_frame_adds_active_variant_without_changing_existing_video(test_engine, tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "storage_dir", str(tmp_path))
    with Session(test_engine) as db:
        _, target, _, assets = seed(db, tmp_path)
        target.video_path = str(tmp_path / "old-video.mp4"); target.status = "done"
        target.video_reference_mode = "frame"
        old = SceneAsset(scene_id=target.id, asset_type="image", file_path=assets[1].file_path)
        db.add_all([target, old]); db.commit()
        await router.add_visual_input(target.id, request(assets[0], purpose="first_frame"), db)
        active = db.exec(select(SceneAsset).where(SceneAsset.scene_id == target.id, SceneAsset.is_active == True)).one()
        assert active.id != old.id and not old.is_active
        assert target.reference_image_path == active.file_path and not target.chain_from_prev
        assert target.video_reference_mode == "frame" and target.status == "done"
        assert target.video_path == str(tmp_path / "old-video.mp4")
        assert not db.exec(select(SceneReference)).all()


@pytest.mark.asyncio
@pytest.mark.parametrize("model,mode,audio", [
    ("happywan", "character", False), ("happywan", "frame", True),
    ("seedance-2.6", "character", False),
])
async def test_first_frame_rejects_reference_only_mode_before_capture(test_engine, tmp_path, monkeypatch, model, mode, audio):
    monkeypatch.setattr(settings, "storage_dir", str(tmp_path))
    with Session(test_engine) as db:
        _, target, _, assets = seed(db, tmp_path)
        target.video_model, target.video_reference_mode, target.audio_sync_enabled = model, mode, audio
        db.add(target); db.commit()
        before = state(db)
        def unexpected_capture(*args):
            pytest.fail("Unsupported first-frame mode must reject before decoding or copying media")
        monkeypatch.setattr(router, "create_visual_snapshot", unexpected_capture)
        with pytest.raises(HTTPException) as error:
            await router.add_visual_input(target.id, request(assets[0], purpose="first_frame"), db)
        assert error.value.status_code == 400 and "exact first frame" in error.value.detail
        assert state(db) == before


@pytest.mark.asyncio
async def test_first_frame_rechecks_selected_mode_after_capture(test_engine, tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "storage_dir", str(tmp_path))
    with Session(test_engine) as db:
        _, target, _, assets = seed(db, tmp_path)
        target_id = target.id
        def capture_with_mode_change(source, destination, crop):
            Path(destination).write_bytes(png_bytes())
            with Session(test_engine) as concurrent:
                scene = concurrent.get(Scene, target_id)
                scene.video_reference_mode = "character"
                concurrent.add(scene); concurrent.commit()
        monkeypatch.setattr(router, "create_visual_snapshot", capture_with_mode_change)
        with pytest.raises(HTTPException) as error:
            await router.add_visual_input(target.id, request(assets[0], purpose="first_frame"), db)
        assert error.value.status_code == 400
        db.refresh(target)
        assert target.video_reference_mode == "character" and target.reference_image_path is None
        assert not db.exec(select(SceneAsset).where(SceneAsset.scene_id == target_id)).all()
        assert not list((tmp_path / str(target.project_id) / "references").glob("*.png"))


@pytest.mark.asyncio
@pytest.mark.parametrize("model", ["h3-max-turbo", "ltx-2.5-fast"])
async def test_first_frame_allows_supported_audio_routes_without_switching_settings(test_engine, tmp_path, monkeypatch, model):
    monkeypatch.setattr(settings, "storage_dir", str(tmp_path))
    with Session(test_engine) as db:
        _, target, _, assets = seed(db, tmp_path)
        target.video_model, target.audio_sync_enabled = model, True
        db.add(target); db.commit()
        await router.add_visual_input(target.id, request(assets[0], purpose="first_frame"), db)
        assert target.video_model == model and target.audio_sync_enabled
        assert target.reference_image_path and target.video_reference_mode == "frame"


@pytest.mark.parametrize("operation", ["delete", "update"])
def test_reference_mutation_holds_write_lock_before_idle_check(test_engine, tmp_path, monkeypatch, operation):
    with Session(test_engine) as db:
        _, target, _, assets = seed(db, tmp_path)
        reference = SceneReference(scene_id=target.id, label="Location", file_path=assets[0].file_path, source_kind="scene_image")
        db.add(reference); db.commit()
        target_id, ref_id = target.id, reference.id
        original = router._editable_scene
        checked = []
        def competing_claim(scene_id, session):
            scene = original(scene_id, session)
            # A real second SQLite writer cannot claim generation between the
            # idle check and this mutation's commit.
            with sqlite3.connect(test_engine.url.database, timeout=0) as concurrent:
                with pytest.raises(sqlite3.OperationalError, match="locked"):
                    concurrent.execute("UPDATE scene SET generation_run_id = ? WHERE id = ?", ("competing-render", scene_id))
            checked.append(scene_id)
            return scene
        monkeypatch.setattr(router, "_editable_scene", competing_claim)
        if operation == "delete":
            router.delete_visual_reference(target_id, ref_id, db)
        else:
            router.update_visual_reference(target_id, ref_id, router.VisualReferenceUpdate(label="New location"), db)
        assert checked == [target_id]
        assert db.get(Scene, target_id).generation_run_id is None


@pytest.mark.asyncio
async def test_last_frame_accepts_any_saved_image_and_preserves_scene_still(test_engine, tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "storage_dir", str(tmp_path))
    with Session(test_engine) as db:
        source, target, _, assets = seed(db, tmp_path)
        await router.add_visual_input(target.id, request(assets[0], purpose="last_frame"), db)
        assert target.target_end_frame_source_scene_id == source.id
        assert Path(target.target_end_frame_path).is_file()
        assert target.reference_image_path is None and not db.exec(select(SceneReference)).all()
        target.video_reference_mode = "character"; db.add(target); db.commit()
        old_target = target.target_end_frame_path
        with pytest.raises(HTTPException) as error:
            await router.add_visual_input(target.id, request(assets[0], purpose="last_frame"), db)
        assert error.value.status_code == 400 and target.target_end_frame_path == old_target


@pytest.mark.asyncio
@pytest.mark.parametrize("invalid", ["foreign", "wrong-scene", "wrong-kind", "deleted-version", "unsafe-path"])
async def test_invalid_source_rejected_without_mutations(test_engine, tmp_path, monkeypatch, invalid):
    monkeypatch.setattr(settings, "storage_dir", str(tmp_path))
    with Session(test_engine) as db:
        source, target, other, assets = seed(db, tmp_path)
        payload = request(assets[0])
        if invalid == "foreign":
            payload = request(assets[2])
        elif invalid == "wrong-scene":
            payload = request(assets[0], source_scene_id=other.id)
        elif invalid == "wrong-kind":
            payload = VisualInputRequest(source_kind="video_frame", source_asset_id=assets[0].id, timestamp_seconds=0)
        elif invalid == "deleted-version":
            payload = VisualInputRequest(source_kind="scene_image", source_asset_id=99999)
        else:
            assets[0].file_path = str(tmp_path.parent / "outside.png")
            db.add(assets[0]); db.commit()
        before = state(db)
        files = {path for path in tmp_path.rglob("*") if path.is_file()}
        with pytest.raises(HTTPException):
            await router.add_visual_input(target.id, payload, db)
        assert state(db) == before
        assert {path for path in tmp_path.rglob("*") if path.is_file()} == files


@pytest.mark.asyncio
async def test_portrait_snapshot_pins_explicit_variant_and_checks_project(test_engine, tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "storage_dir", str(tmp_path))
    with Session(test_engine) as db:
        source, target, foreign, assets = seed(db, tmp_path)
        character = Character(project_id=target.project_id, name="Anna", description="A performer")
        other = Character(project_id=foreign.project_id, name="Other", description="Elsewhere")
        db.add_all([character, other]); db.flush()
        portrait = CharacterAsset(character_id=character.id, file_path=assets[0].file_path, is_active=False)
        db.add(portrait); db.commit()
        await router.add_visual_input(target.id, VisualInputRequest(source_kind="portrait",
            portrait_asset_id=portrait.id, role="character"), db)
        reference = db.exec(select(SceneReference)).one()
        assert reference.source_portrait_asset_id == portrait.id and reference.source_character_id == character.id
        assert reference.label == "Anna"
        with pytest.raises(HTTPException):
            await router.add_visual_input(target.id, VisualInputRequest(source_kind="portrait",
                portrait_asset_id=portrait.id, source_character_id=other.id), db)


@pytest.mark.asyncio
@pytest.mark.parametrize("operation", ["add", "upload", "delete", "update"])
@pytest.mark.parametrize("busy", ["running", "saved-job"])
async def test_all_mutations_block_while_generation_active(test_engine, tmp_path, monkeypatch, operation, busy):
    monkeypatch.setattr(settings, "storage_dir", str(tmp_path))
    with Session(test_engine) as db:
        _, target, _, assets = seed(db, tmp_path)
        reference = SceneReference(scene_id=target.id, label="Location", file_path=assets[0].file_path, source_kind="scene_image")
        db.add(reference)
        if busy == "running":
            target.generation_run_id = "active-run"
            target.generation_phase = "video"
            target.generation_requested_at = datetime.utcnow()
            target.status = "generating_video"
            db.add(target)
        else:
            db.add(GenerationJob(project_id=target.project_id, scene_id=target.id, job_type="video",
                                 provider="fal", status="running", request_json='{"submission_attempted": true}'))
        db.commit()
        before = state(db)
        with pytest.raises(HTTPException) as error:
            if operation == "add":
                await router.add_visual_input(target.id, request(assets[0]), db)
            elif operation == "upload":
                await router.upload_visual_input(target.id, UploadFile(filename="test.png", file=BytesIO(png_bytes())), "{}", db)
            elif operation == "delete":
                router.delete_visual_reference(target.id, reference.id, db)
            else:
                router.update_visual_reference(target.id, reference.id, router.VisualReferenceUpdate(usage="both"), db)
        assert error.value.status_code == 409 and state(db) == before


@pytest.mark.asyncio
async def test_capture_rechecks_busy_scene_after_worker_returns(test_engine, tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "storage_dir", str(tmp_path))
    with Session(test_engine) as db:
        _, target, _, assets = seed(db, tmp_path)
        target_id = target.id
        def capture_with_new_generation(source, destination, crop):
            Path(destination).write_bytes(png_bytes())
            with Session(test_engine) as concurrent:
                scene = concurrent.get(Scene, target_id)
                scene.status = "generating_image"
                scene.generation_run_id = "started-during-capture"
                scene.generation_phase = "image"
                scene.generation_requested_at = datetime.utcnow()
                concurrent.add(scene); concurrent.commit()
        monkeypatch.setattr(router, "create_visual_snapshot", capture_with_new_generation)
        with pytest.raises(HTTPException) as error:
            await router.add_visual_input(target.id, request(assets[0]), db)
        assert error.value.status_code == 409
        assert not db.exec(select(SceneReference)).all()
        assert not list((tmp_path / str(target.project_id) / "references").glob("*.png"))


@pytest.mark.asyncio
async def test_upload_snapshot_crop_and_bad_media_cleanup(test_engine, tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "storage_dir", str(tmp_path))
    with Session(test_engine) as db:
        _, target, _, _ = seed(db, tmp_path)
        options = json.dumps({"label": "Face", "role": "character", "usage": "both",
                              "crop": {"x": 0.25, "y": 0.25, "width": 0.5, "height": 0.5}})
        await router.upload_visual_input(target.id, UploadFile(filename="../../face.png", file=BytesIO(png_bytes())), options, db)
        reference = db.exec(select(SceneReference)).one()
        stream = probe_media(reference.file_path)["streams"][0]
        assert (stream["width"], stream["height"]) == (8, 6)
        assert reference.source_kind == "upload" and json.loads(reference.crop_json)["width"] == 0.5
        assert len(list((tmp_path / str(target.project_id) / "references").iterdir())) == 1
        files_before = {p for p in tmp_path.rglob("*") if p.is_file()}
        with pytest.raises(HTTPException) as error:
            await router.upload_visual_input(target.id, UploadFile(filename="fake.png", file=BytesIO(b"not an image")), "{}", db)
        assert error.value.status_code == 400
        assert {p for p in tmp_path.rglob("*") if p.is_file()} == files_before


@pytest.mark.asyncio
async def test_response_failure_preserves_original_assets_and_removes_snapshot(test_engine, tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "storage_dir", str(tmp_path))
    with Session(test_engine) as db:
        _, target, _, assets = seed(db, tmp_path)
        before = state(db)
        files_before = {p for p in tmp_path.rglob("*") if p.is_file()}
        def fail(*args, **kwargs):
            raise RuntimeError("Cannot serialize")
        monkeypatch.setattr(scenes, "_scene_with_urls", fail)
        with pytest.raises(HTTPException):
            await router.add_visual_input(target.id, request(assets[0], purpose="first_frame"), db)
        assert state(db) == before
        assert {p for p in tmp_path.rglob("*") if p.is_file()} == files_before


def test_middle_video_frame_and_crop_are_actual_selected_pixels(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "storage_dir", str(tmp_path))
    video = tmp_path / "source.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=red:s=64x48:r=10:d=1",
                    "-f", "lavfi", "-i", "color=blue:s=64x48:r=10:d=1",
                    "-filter_complex", "[0:v][1:v]concat=n=2:v=1:a=0", "-c:v", "libx264",
                    "-pix_fmt", "yuv420p", str(video)], capture_output=True, check=True)
    first, middle = tmp_path / "first.png", tmp_path / "middle.png"
    create_visual_snapshot(VisualSource(str(video), "video_frame", "First", timestamp_seconds=0), str(first))
    create_visual_snapshot(VisualSource(str(video), "video_frame", "Middle", timestamp_seconds=1.2), str(middle),
                           NormalizedCrop(x=0.25, y=0.25, width=0.5, height=0.5))
    assert first.read_bytes() != middle.read_bytes()
    stream = probe_media(str(middle))["streams"][0]
    assert (stream["width"], stream["height"]) == (32, 24)
    with pytest.raises(ValueError, match="before the video ends"):
        create_visual_snapshot(VisualSource(str(video), "video_frame", "End", timestamp_seconds=2), str(tmp_path / "invalid.png"))


@pytest.mark.parametrize("options", [
    {"x": -0.1, "y": 0, "width": 0.5, "height": 0.5},
    {"x": 0.7, "y": 0, "width": 0.5, "height": 0.5},
    {"x": 0, "y": 0, "width": float("nan"), "height": 0.5},
])
def test_invalid_crop_rejected(options):
    with pytest.raises(ValidationError):
        NormalizedCrop(**options)


def test_video_timestamp_required_and_nonfinite_rejected():
    for value in (None, float("nan"), float("inf"), -0.1):
        with pytest.raises(ValidationError):
            VisualInputRequest(source_kind="video_frame", source_scene_id=1, timestamp_seconds=value)


@pytest.mark.asyncio
async def test_reference_limit_and_cross_scene_delete_update(test_engine, tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "storage_dir", str(tmp_path))
    with Session(test_engine) as db:
        source, target, _, assets = seed(db, tmp_path)
        for index in range(32):
            db.add(SceneReference(scene_id=target.id, label=f"Ref {index}", file_path=assets[0].file_path, source_kind="scene_image"))
        db.commit()
        reference = db.exec(select(SceneReference)).first()
        with pytest.raises(HTTPException) as error:
            await router.add_visual_input(target.id, request(assets[0]), db)
        assert error.value.status_code == 400 and "32" in error.value.detail
        with pytest.raises(HTTPException):
            router.delete_visual_reference(source.id, reference.id, db)
        with pytest.raises(HTTPException):
            router.update_visual_reference(source.id, reference.id, router.VisualReferenceUpdate(label="Other"), db)
        assert len(db.exec(select(SceneReference)).all()) == 32
