import pytest
from datetime import datetime
from fastapi import HTTPException
from sqlmodel import Session

from app.models import Project, Scene
from app.routers.projects import ProjectUpdate, update_project
from app.routers.scenes import SceneCreate, SceneUpdate, create_scene, update_scene


def test_default_inheritance_override_and_reset(test_engine):
    with Session(test_engine) as db:
        project = Project(name="Image defaults")
        db.add(project); db.commit(); db.refresh(project)
        first = create_scene(SceneCreate(project_id=project.id, order=1, audio_start=0, audio_end=8), db)
        second = create_scene(SceneCreate(project_id=project.id, order=2, audio_start=8, audio_end=16), db)
        update_scene(second.id, SceneUpdate(image_model="flux-3.1-image"), db)
        update_project(project.id, ProjectUpdate(default_image_model="gpt-image-2.6-sunburst"), db)
        db.refresh(first); db.refresh(second)
        assert first.image_model == "gpt-image-2.6-sunburst" and not first.image_model_override
        assert second.image_model == "flux-3.1-image" and second.image_model_override
        new = create_scene(SceneCreate(project_id=project.id, order=3, audio_start=16, audio_end=24), db)
        assert new.image_model == "gpt-image-2.6-sunburst"
        update_scene(second.id, SceneUpdate(image_model_override=False), db)
        db.refresh(second)
        assert second.image_model == "gpt-image-2.6-sunburst" and not second.image_model_override


def test_default_change_is_atomic_and_blocks_running_scenes(test_engine):
    with Session(test_engine) as db:
        project = Project(name="Busy scenes")
        db.add(project); db.commit(); db.refresh(project)
        scene = Scene(project_id=project.id, order=1, audio_start=0, audio_end=8, status="generating_image", generation_run_id="active", generation_requested_at=datetime.utcnow())
        db.add(scene); db.commit()
        with pytest.raises(HTTPException) as error:
            update_project(project.id, ProjectUpdate(default_image_model="gpt-image-2.6-sunburst"), db)
        assert error.value.status_code == 409
        db.refresh(project); db.refresh(scene)
        assert project.default_image_model == scene.image_model == "nano-banana-3"
        with pytest.raises(HTTPException) as error:
            update_project(project.id, ProjectUpdate(default_image_model="missing-model"), db)
        assert error.value.status_code == 400
