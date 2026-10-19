"""One paid planning request at a time per project, across browser tabs."""
from contextlib import contextmanager
from uuid import uuid4
from sqlalchemy import update
from fastapi import HTTPException
from app.models import Project


@contextmanager
def planning_admission(db, project_id):
    token = uuid4().hex
    result = db.exec(update(Project).where(Project.id == project_id, Project.scene_plan_claim.is_(None))
                     .values(scene_plan_claim=token))
    if not result.rowcount:
        db.rollback()
        if not db.get(Project, project_id):
            raise HTTPException(404, "Project not found")
        raise HTTPException(409, "Scene planning is already running in this project. Wait for its saved result before starting another request.")
    db.commit()
    try:
        yield
    finally:
        db.rollback()
        db.exec(update(Project).where(Project.id == project_id, Project.scene_plan_claim == token).values(scene_plan_claim=None))
        db.commit()
