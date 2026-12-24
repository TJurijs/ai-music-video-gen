import base64
import hashlib
import json
import subprocess
from datetime import datetime
from pathlib import Path

import pytest
from fastapi import HTTPException
from sqlmodel import Session, select

from app.config import settings
from app.models import Scene, GenerationJob, SceneAsset, Project
from app.routers.scenes import set_end_frame, EndFrameUpdate, update_scene, SceneUpdate
from app.services import generation_service as generation
from app.routers import scenes as scene_router
from app.services.end_frame import extract_anchor
from test_new_model_workflows import _scene_with_portraits


def target_file(tmp_path):
    path = Path(settings.storage_dir) / "end.png"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"exact-opening-pixels")
    return str(path)


@pytest.mark.asyncio
async def test_chained_wan_sends_both_anchors_and_records_recoverable_contract(test_engine, tmp_path, submitted_payloads, monkeypatch):
    def final_anchor(source, destination, **kwargs):
        assert kwargs == {"last": True, "frame_count": 120}
        Path(destination).write_bytes(b"lossless-last-pixels")
    monkeypatch.setattr(generation, "extract_anchor", final_anchor)
    with Session(test_engine) as db:
        scene = _scene_with_portraits(db, tmp_path, "happywan", "1080p", chained=True)
        scene.target_end_frame_path = target_file(tmp_path)
        scene.target_end_frame_source_scene_id = 999
        db.add(scene)
        db.commit()
        report = generation.scene_generation_preflight(scene, db, phase="video")
        assert report["ready"], report["errors"]
        await generation._run_pipeline(scene, db, test_engine, phase="video")
        payload = submitted_payloads[0]
        assert "input_references" not in payload
        frames = payload["frame_images"]
        assert [f["frame_type"] for f in frames] == ["first_frame", "last_frame"]
        assert [base64.b64decode(f["image_url"]["url"].split(",", 1)[1]) for f in frames] == [b"lossless-last-pixels", b"exact-opening-pixels"]
        snapshot = json.loads(db.exec(select(GenerationJob)).one().request_json)
        assert snapshot["target_end_frame_source_scene_id"] == 999
        assert snapshot["end_frame_sha256"] == hashlib.sha256(b"exact-opening-pixels").hexdigest()
        assert snapshot["first_frame_sha256"] == hashlib.sha256(b"lossless-last-pixels").hexdigest()
        assert json.loads(db.exec(select(SceneAsset)).one().metadata_json)["target_end_frame_source_scene_id"] == 999


@pytest.mark.parametrize("changes,reason", [
    ({"audio_sync_enabled": True}, "Audio reference off"),
    ({"video_reference_mode": "character"}, "frame mode"),
    ({"video_model": "grok-imagine-video-1.5-lite"}, "end-frame target"),
])
def test_target_blocks_incompatible_mode_before_submission(test_engine, tmp_path, submitted_payloads, changes, reason):
    with Session(test_engine) as db:
        scene = _scene_with_portraits(db, tmp_path, "happywan", "1080p")
        scene.target_end_frame_path = target_file(tmp_path)
        db.add(scene)
        db.commit()
        with pytest.raises(HTTPException) as failure:
            update_scene(scene.id, SceneUpdate(**changes), db)
        assert failure.value.status_code == 400 and reason in str(failure.value.detail)
        assert not submitted_payloads


def test_png_anchors_capture_distinct_first_and_last_video_frames(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "storage_dir", str(tmp_path))
    video = tmp_path / "source.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=red:s=320x240:r=2:d=1", "-f", "lavfi", "-i", "color=blue:s=320x240:r=2:d=1", "-filter_complex", "[0:v][1:v]concat=n=2:v=1:a=0", "-c:v", "libx264", "-pix_fmt", "yuv420p", str(video)], check=True, capture_output=True)
    first, last = tmp_path / "first.png", tmp_path / "last.png"
    extract_anchor(str(video), str(first))
    extract_anchor(str(video), str(last), last=True)
    assert first.read_bytes().startswith(b"\x89PNG") and last.read_bytes().startswith(b"\x89PNG")
    assert first.read_bytes() != last.read_bytes()


def test_end_target_pins_source_pixels_and_can_be_removed(test_engine, tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "storage_dir", str(tmp_path))
    source_video = tmp_path / "source.mp4"
    source_video.write_bytes(b"original-source")
    def capture(source, destination):
        Path(destination).write_bytes(Path(source).read_bytes())
    monkeypatch.setattr(scene_router, "extract_anchor", capture)
    with Session(test_engine) as db:
        project, foreign = Project(name="Closing shot"), Project(name="Other project")
        db.add_all([project, foreign]); db.commit()
        source = Scene(project_id=project.id, order=1, audio_start=0, audio_end=15, video_path=str(source_video), status="done")
        target = Scene(project_id=project.id, order=11, audio_start=150, audio_end=165, video_model="happywan")
        other = Scene(project_id=foreign.id, order=1, audio_start=0, audio_end=15, video_path=str(source_video))
        db.add_all([source, target, other]); db.commit()
        with pytest.raises(HTTPException) as failure:
            set_end_frame(target.id, EndFrameUpdate(source_scene_id=other.id), db)
        assert failure.value.status_code == 404
        result = set_end_frame(target.id, EndFrameUpdate(source_scene_id=source.id), db)
        pinned = Path(result["target_end_frame_path"])
        source_video.write_bytes(b"changed-source")
        assert pinned.read_bytes() == b"original-source"
        assert result["target_end_frame_source_scene_id"] == source.id
        target.generation_run_id = "busy"
        target.generation_phase = "video"
        target.generation_requested_at = datetime.utcnow()
        db.add(target); db.commit()
        with pytest.raises(HTTPException):
            set_end_frame(target.id, EndFrameUpdate(), db)
        target.generation_run_id = None; db.add(target); db.commit()
        assert set_end_frame(target.id, EndFrameUpdate(), db)["target_end_frame_path"] is None
        assert pinned.exists()  # immutable anchors remain available for saved jobs
