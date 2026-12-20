"""Project defaults change future requests without rewriting successful renders."""
from datetime import datetime

import pytest
from fastapi import HTTPException
from sqlmodel import Session, select

from app.config import settings
from app.models import GenerationJob, Project, Scene, SceneAsset
from app.routers.projects import ProjectUpdate, update_project
from app.routers.scenes import SceneCreate, SceneUpdate, SceneTimingUpdate, create_scene, update_scene, update_scene_timing


def setup_project(db, tmp_path, *, duration=8):
    project = Project(name="Defaults", default_video_model="happywan", default_video_resolution="720p")
    db.add(project); db.flush()
    scenes = []
    for index, override in enumerate((False, True)):
        video = tmp_path / f"original-{index}.mp4"
        video.write_bytes(f"original {index}".encode())
        scene = Scene(project_id=project.id, order=index + 1, audio_start=index * duration, audio_end=(index + 1) * duration,
                      video_model="happywan", resolution="720p", video_model_override=override,
                      status="done", video_path=str(video), video_prompt="Keep this original motion")
        db.add(scene); db.flush()
        db.add(SceneAsset(scene_id=scene.id, asset_type="video", file_path=str(video), model_used="happywan",
                          metadata_json='{"resolution":"720p","source":"original"}'))
        scenes.append(scene)
    db.commit()
    return project, scenes


def persisted_state(db):
    return {
        "projects": [row.model_dump() for row in db.exec(select(Project).order_by(Project.id)).all()],
        "scenes": [row.model_dump() for row in db.exec(select(Scene).order_by(Scene.id)).all()],
        "assets": [row.model_dump() for row in db.exec(select(SceneAsset).order_by(SceneAsset.id)).all()],
    }


def test_create_inherits_defaults_and_explicit_choice_becomes_override(test_engine):
    with Session(test_engine) as db:
        project = Project(name="New shots", default_video_model="happywan", default_video_resolution="1080p")
        db.add(project); db.commit()
        inherited = create_scene(SceneCreate(project_id=project.id, order=1, audio_start=0, audio_end=15), db)
        assert (inherited.video_model, inherited.resolution, inherited.video_model_override) == ("happywan", "1080p", False)
        explicit = create_scene(SceneCreate(project_id=project.id, order=2, audio_start=15, audio_end=30,
                                            video_model="seedance-2.6", resolution="720p"), db)
        assert (explicit.video_model, explicit.video_model_override) == ("seedance-2.6", True)


def test_new_scene_partial_quality_override_keeps_project_video_model(test_engine):
    with Session(test_engine) as db:
        project = Project(name="Partial settings", default_video_model="happywan", default_video_resolution="720p")
        db.add(project); db.commit()
        scene = create_scene(SceneCreate(project_id=project.id, order=1, audio_start=0, audio_end=15,
                                        resolution="1080p"), db)
        assert (scene.video_model, scene.resolution, scene.video_model_override) == ("happywan", "1080p", True)
        assert (project.default_video_model, project.default_video_resolution) == ("happywan", "720p")


def test_default_changes_preserve_overrides_and_all_existing_variants(test_engine, tmp_path):
    with Session(test_engine) as db:
        project, (inherited, override) = setup_project(db, tmp_path)
        before = persisted_state(db)
        update_project(project.id, ProjectUpdate(default_video_model="ltx-2.5-fast", default_video_resolution="1080p"), db)
        assert (inherited.video_model, inherited.resolution, inherited.audio_sync_enabled, inherited.video_model_override) == ("ltx-2.5-fast", "1080p", True, False)
        assert (override.video_model, override.resolution, override.audio_sync_enabled, override.video_model_override) == ("happywan", "720p", False, True)
        assert persisted_state(db)["assets"] == before["assets"]
        for index, scene in enumerate((inherited, override)):
            assert scene.status == "done" and scene.video_prompt == "Keep this original motion"
            assert scene.video_path == str(tmp_path / f"original-{index}.mp4")
            assert (tmp_path / f"original-{index}.mp4").read_bytes() == f"original {index}".encode()


@pytest.mark.parametrize("external_id", [None, "provider-job"])
def test_retired_provider_keeps_history_without_offering_a_retry(test_engine, tmp_path, monkeypatch, external_id):
    from app import database
    from app.main import _reset_zombie_scenes
    from app.routers.generation import get_project_costs
    from app.services.generation_service import scene_generation_preflight

    monkeypatch.setattr(database, "engine", test_engine)
    with Session(test_engine) as db:
        project, (scene, _) = setup_project(db, tmp_path)
        scene.video_model = "retired-video"
        scene.status = "generating_video"
        db.add(scene)
        job = GenerationJob(project_id=project.id, scene_id=scene.id, job_type="video",
                            provider="retired", status="running", external_id=external_id,
                            request_json='{"payload":{}}', cost_usd=1.50)
        db.add(job)
        db.commit()
        before = get_project_costs(project.id, db)
        _reset_zombie_scenes()
        db.refresh(scene)
        db.refresh(job)
        assert job.status == "failed" and job.external_id == external_id
        assert scene.status == "error" and "retired" in scene.error_message
        assert get_project_costs(project.id, db) == before
        assert scene.video_path == str(tmp_path / "original-0.mp4")
        report = scene_generation_preflight(scene, db, phase="video")
        assert not report["ready"] and not report["resuming"]
        assert any("Unknown video model" in error for error in report["errors"])


def test_kling_project_default_uses_a_frame_even_when_cast_references_are_supported(test_engine, tmp_path):
    with Session(test_engine) as db:
        project, (scene, _) = setup_project(db, tmp_path)
        scene.video_reference_mode = "character"
        db.add(scene)
        db.commit()
        update_project(project.id, ProjectUpdate(default_video_model="kling-o3-pro-fal", default_video_resolution="1080p"), db)
        assert scene.video_model == "kling-o3-pro-fal"
        assert scene.video_reference_mode == "frame"


def test_explicit_quality_detaches_then_reset_rejoins_defaults(test_engine, tmp_path):
    with Session(test_engine) as db:
        project, (scene, _) = setup_project(db, tmp_path)
        before_assets = persisted_state(db)["assets"]
        update_scene(scene.id, SceneUpdate(resolution="1080p"), db)
        assert scene.video_model_override and scene.resolution == "1080p"
        update_project(project.id, ProjectUpdate(default_video_model="seedance-2.6"), db)
        assert scene.video_model == "happywan"
        update_scene(scene.id, SceneUpdate(video_model_override=False), db)
        assert (scene.video_model, scene.resolution, scene.video_model_override) == ("seedance-2.6", "720p", False)
        assert persisted_state(db)["assets"] == before_assets
        assert scene.status == "done"


def test_bulk_defaults_reset_overrides_and_report_incompatible_scenes(test_engine, tmp_path):
    with Session(test_engine) as db:
        project, (short, override) = setup_project(db, tmp_path)
        project_id = project.id
        short.audio_end = 3
        override.image_model_override = True
        db.add_all([short, override]); db.commit()
        before = persisted_state(db)
        result = update_project(project_id, ProjectUpdate(
            default_image_model="gpt-image-2.6-sunburst",
            default_video_model="h3-max-director", default_video_resolution="1080p",
            apply_defaults_to_all_scenes=True,
        ), db)
        report = result["defaults_application"]
        assert report["image_scenes"] == 2 and report["video_scenes"] == 1
        assert [item["order"] for item in report["skipped_video"]] == [1]
        assert "3s" in report["skipped_video"][0]["reason"]
        assert short.video_model == "happywan" and short.video_model_override
        assert (override.video_model, override.resolution, override.audio_sync_enabled) == ("h3-max-director", "1080p", True)
        assert not override.video_model_override
        assert all(scene.image_model == "gpt-image-2.6-sunburst" and not scene.image_model_override
                   for scene in (short, override))
        after = persisted_state(db)
        assert after["assets"] == before["assets"]
        for old, new in zip(before["scenes"], after["scenes"]):
            for key in ("audio_start", "audio_end", "video_prompt", "video_path", "target_end_frame_path"):
                assert old[key] == new[key]


def test_incompatible_default_change_is_atomic_even_with_image_change(test_engine, tmp_path):
    with Session(test_engine) as db:
        project, (scene, _) = setup_project(db, tmp_path, duration=15)
        before = persisted_state(db)
        with pytest.raises(HTTPException) as rejected:
            update_project(project.id, ProjectUpdate(default_video_model="ltx-2.5-pro", default_image_model="gpt-image-2.6-sunburst"), db)
        assert rejected.value.status_code == 400 and "Scene 1" in str(rejected.value.detail)
        assert persisted_state(db) == before


@pytest.mark.parametrize("busy", ["local", "remote", "fal-uncertain"])
def test_default_changes_block_during_generation_or_saved_provider_job(test_engine, tmp_path, busy):
    with Session(test_engine) as db:
        project, (scene, _) = setup_project(db, tmp_path)
        if busy == "local":
            scene.generation_run_id = "current-run"
            scene.generation_phase = "video"
            scene.generation_requested_at = datetime.utcnow()
            scene.status = "generating_video"
            db.add(scene)
        else:
            db.add(GenerationJob(project_id=project.id, scene_id=scene.id, job_type="video", status="running",
                                 provider="fal" if busy == "fal-uncertain" else "openrouter",
                                 external_id=None if busy == "fal-uncertain" else "saved-provider-job",
                                 request_json='{"submission":{"request_id":"recover-me"}}' if busy == "fal-uncertain" else None))
        db.commit()
        before = persisted_state(db)
        with pytest.raises(HTTPException) as rejected:
            update_project(project.id, ProjectUpdate(default_video_resolution="1080p"), db)
        assert rejected.value.status_code == 409
        assert persisted_state(db) == before


def test_default_and_aspect_change_validate_the_new_project_format(test_engine, tmp_path):
    with Session(test_engine) as db:
        project, (scene, _) = setup_project(db, tmp_path)
        project.aspect_ratio = "1:1"
        db.add(project); db.commit()
        update_project(project.id, ProjectUpdate(aspect_ratio="16:9", default_video_model="ltx-2.5-fast", default_video_resolution="1080p"), db)
        assert project.aspect_ratio == "16:9" and scene.video_model == "ltx-2.5-fast"


@pytest.mark.parametrize("patch", [
    {"video_model": "grok-imagine-video-1.5-lite"},
    {"audio_sync_enabled": True},
    {"video_reference_mode": "character"},
])
def test_timing_endpoint_rejects_incompatible_end_target_atomically(test_engine, tmp_path, monkeypatch, patch):
    monkeypatch.setattr(settings, "storage_dir", str(tmp_path))
    with Session(test_engine) as db:
        _, (scene, _) = setup_project(db, tmp_path)
        target = tmp_path / "end.png"
        target.write_bytes(b"pinned target")
        scene.target_end_frame_path = str(target)
        db.add(scene); db.commit()
        before = persisted_state(db)
        with pytest.raises(HTTPException) as rejected:
            update_scene_timing(scene.id, SceneTimingUpdate(duration=10, **patch), db)
        assert rejected.value.status_code == 400
        assert persisted_state(db) == before
