import asyncio
import io
import wave
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from fastapi import BackgroundTasks, HTTPException, UploadFile
from sqlalchemy import text
from sqlmodel import Session, select

from app.models import GenerationJob, Project, Scene, SceneAsset, Song
from app.config import settings
from app.routers.generation import trigger_assembly
from app.routers.scenes import GenerateBatchRequest, generate_scene_batch
from app.routers import songs as songs_router
from app.services import scene_planner
from app.services.versioning import make_active


def _scene(project_id: int, order: int, status: str) -> Scene:
    return Scene(
        project_id=project_id,
        order=order,
        audio_start=float(order - 1),
        audio_end=float(order),
        description=f"Scene {order}",
        image_prompt=f"Image {order}",
        video_prompt=f"Video {order}",
        status=status,
    )


def test_project_accepts_only_one_song(test_engine):
    with Session(test_engine) as db:
        project = Project(name="One song")
        db.add(project)
        db.commit()
        db.refresh(project)
        db.add(Song(project_id=project.id, title="Existing", status="ready"))
        db.commit()

        with pytest.raises(HTTPException) as caught:
            songs_router._ensure_song_slot_available(db, project.id)

        assert caught.value.status_code == 409
        assert "already has a song" in caught.value.detail


def test_switching_active_asset_respects_partial_unique_index(test_engine):
    with test_engine.begin() as connection:
        connection.execute(text(
            "CREATE UNIQUE INDEX uq_test_sceneasset_active "
            "ON sceneasset(scene_id, asset_type) WHERE is_active = 1"
        ))

    with Session(test_engine) as db:
        project = Project(name="Variants")
        db.add(project)
        db.commit()
        db.refresh(project)
        scene = _scene(project.id, 1, "done")
        db.add(scene)
        db.commit()
        db.refresh(scene)
        old = SceneAsset(
            scene_id=scene.id,
            asset_type="video",
            file_path="old.mp4",
            is_active=True,
        )
        replacement = SceneAsset(
            scene_id=scene.id,
            asset_type="video",
            file_path="replacement.mp4",
            is_active=False,
        )
        db.add(old)
        db.add(replacement)
        db.commit()
        db.refresh(replacement)

        make_active(
            db,
            target=replacement,
            siblings_filter=[
                SceneAsset.scene_id == scene.id,
                SceneAsset.asset_type == "video",
            ],
        )
        db.commit()

        active = db.exec(select(SceneAsset).where(
            SceneAsset.scene_id == scene.id,
            SceneAsset.asset_type == "video",
            SceneAsset.is_active == True,  # noqa: E712
        )).all()
        assert [asset.id for asset in active] == [replacement.id]


@pytest.mark.asyncio
async def test_assembly_rejects_completed_scenes_after_a_gap(test_engine):
    with Session(test_engine) as db:
        project = Project(name="Assembly")
        db.add(project)
        db.commit()
        db.refresh(project)
        scenes = [
            _scene(project.id, 1, "done"),
            _scene(project.id, 2, "pending"),
            _scene(project.id, 3, "done"),
        ]
        db.add_all(scenes)
        db.commit()

        with pytest.raises(HTTPException) as caught:
            await trigger_assembly(project.id, BackgroundTasks(), db)
        assert caught.value.status_code == 400
        assert "contiguous" in caught.value.detail
        assert not db.exec(select(GenerationJob)).all()

        scenes[2].status = "pending"
        db.add(scenes[2])
        db.commit()
        tasks = BackgroundTasks()
        result = await trigger_assembly(project.id, tasks, db)
        assert result["message"] == "Assembling 1 scenes"
        assert len(tasks.tasks) == 1


@pytest.mark.asyncio
async def test_failed_replan_preserves_existing_plan(
    test_engine, monkeypatch,
):
    with Session(test_engine) as db:
        project = Project(name="Plan", story_seed="old seed")
        db.add(project)
        db.commit()
        db.refresh(project)
        song = Song(
            project_id=project.id,
            title="Track",
            duration=10,
            status="ready",
        )
        existing = _scene(project.id, 1, "pending")
        existing.description = "Keep me"
        db.add(song)
        db.add(existing)
        db.commit()
        db.refresh(song)

        async def provider_failure(**_kwargs):
            raise RuntimeError("provider unavailable")

        monkeypatch.setattr(scene_planner, "plan_scene_batch", provider_failure)
        request = GenerateBatchRequest(
            project_id=project.id,
            song_id=song.id,
            target_scene_duration=5,
            start_index=0,
            batch_size=2,
            story_seed="new seed",
        )
        with pytest.raises(HTTPException) as caught:
            await generate_scene_batch(request, db)
        assert caught.value.status_code == 500

    with Session(test_engine) as verify:
        scenes = verify.exec(select(Scene)).all()
        # Rollback expires ORM instances; use the request's stable ID after
        # closing the session rather than reloading a detached project object.
        saved_project = verify.get(Project, request.project_id)
        assert len(scenes) == 1
        assert scenes[0].description == "Keep me"
        assert saved_project.story_seed == "old seed"


@pytest.mark.asyncio
async def test_fal_cancellation_keeps_remote_handle_when_unconfirmed(monkeypatch):
    from app.services import fal_client

    submission = {
        "request_id": "request-1",
        "status_url": "https://example.invalid/status",
        "response_url": "https://example.invalid/result",
        "cancel_url": "https://example.invalid/cancel",
    }

    async def cancelled(_submission):
        return True

    monkeypatch.setattr(fal_client, "cancel_submission", cancelled)
    with pytest.raises(asyncio.CancelledError):
        await fal_client.poll(submission, is_cancelled=lambda: True)

    async def not_cancelled(_submission):
        return False

    monkeypatch.setattr(fal_client, "cancel_submission", not_cancelled)
    with pytest.raises(fal_client.RemoteJobPendingError, match="preserved"):
        await fal_client.poll(submission, is_cancelled=lambda: True)


def test_only_upload_and_analysis_can_start_song_work():
    routes = {route.path for route in songs_router.router.routes if "POST" in route.methods}
    assert routes == {"/upload", "/{song_id}/analyze"}


@pytest.mark.asyncio
async def test_song_upload_preserves_audio_and_queues_analysis_once(test_engine, tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "storage_dir", str(tmp_path))
    analysis = AsyncMock()
    monkeypatch.setattr(songs_router, "_analyze_song_bg", analysis)
    audio = io.BytesIO()
    with wave.open(audio, "wb") as track:
        track.setparams((1, 2, 8000, 0, "NONE", "not compressed"))
        track.writeframes(b"\x00\x00" * 8000)
    original = audio.getvalue()
    audio.seek(0)
    with Session(test_engine) as db:
        project = Project(name="New upload")
        db.add(project)
        db.commit()
        tasks = BackgroundTasks()
        result = await songs_router.upload_song(
            project.id, "Track", tasks, UploadFile(audio, filename="track.wav"),
            artist="Artist", db=db, llm_model="test-writer",
        )
        assert result["source"] == "upload" and result["status"] == "pending"
        assert Path(result["file_path"]).read_bytes() == original
        assert result["file_url"]
        await tasks()
        analysis.assert_awaited_once_with(result["id"], "test-writer", "scribe")
        assert not db.exec(select(GenerationJob)).all()


@pytest.mark.asyncio
async def test_existing_song_can_be_played_and_reanalyzed(test_engine, tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "storage_dir", str(tmp_path))
    track = tmp_path / "old-track.mp3"
    track.write_bytes(b"existing song")
    analysis = AsyncMock()
    monkeypatch.setattr(songs_router, "_analyze_song_bg", analysis)
    with Session(test_engine) as db:
        project = Project(name="Existing project")
        db.add(project)
        db.commit()
        song = Song(
            project_id=project.id, title="Saved song", source="legacy",
            status="ready", file_path=str(track), lyrics="Original lyrics",
        )
        db.add(song)
        db.commit()
        saved = songs_router.get_song(song.id, db)
        assert "/storage/old-track.mp3" in saved["file_url"]
        assert saved["lyrics"] == "Original lyrics"
        tasks = BackgroundTasks()
        result = await songs_router.retry_song_analysis(song.id, tasks, db, llm_model="test-writer")
        assert result["song"]["status"] == "pending"
        await tasks()
        analysis.assert_awaited_once_with(song.id, "test-writer", "scribe")
        assert not db.exec(select(GenerationJob)).all()


@pytest.mark.asyncio
async def test_missing_track_does_not_queue_provider_work(test_engine, tmp_path):
    with Session(test_engine) as db:
        project = Project(name="Missing audio")
        db.add(project)
        db.commit()
        song = Song(
            project_id=project.id, title="Old song", source="legacy",
            status="error", file_path=str(tmp_path / "missing.mp3"),
        )
        db.add(song)
        db.commit()
        tasks = BackgroundTasks()
        with pytest.raises(HTTPException) as error:
            await songs_router.retry_song_analysis(song.id, tasks, db)
        assert error.value.status_code == 400
        assert "upload a saved copy" in error.value.detail
        assert song.status == "error"
        assert not tasks.tasks
        assert not db.exec(select(GenerationJob)).all()
