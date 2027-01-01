from datetime import datetime, timezone
import asyncio
import json
import os
import uuid
from fastapi import APIRouter, Depends, HTTPException, BackgroundTasks
from fastapi.responses import FileResponse
from sqlmodel import Session, select
from sqlalchemy import update
from sqlalchemy.exc import IntegrityError
from pydantic import BaseModel, Field
from typing import List, Optional

from app.database import get_session, engine
from app.models import Scene, GenerationJob, Project, YouTubeUpload
from app.services.generation_service import generate_scene, scene_generation_preflight
from app.services.generation_state import (
    release_stale_project_claims,
    release_stale_scene_claim,
)
from app.services.assembly import assemble_project
from app.services import social_video
from app.services.generation_service import _job_snapshot
from app.services.youtube_shorts import active_short
from app.services.provider_io import log_provider
from app.services.media_files import storage_path_is_safe

router = APIRouter()


def _claim_scene_run(db: Session, scene_id: int, phase: str, *, commit: bool = True) -> str | None:
    """Atomically claim a scene so retries cannot queue duplicate paid work."""
    run_id = uuid.uuid4().hex
    result = db.exec(
        update(Scene)
        .where(
            Scene.id == scene_id,
            Scene.generation_run_id.is_(None),
        )
        .values(
            generation_run_id=run_id,
            generation_phase=phase,
            generation_requested_at=datetime.utcnow(),
            status="pending",
            error_message=None,
            cancel_requested=False,
        )
    )
    if result.rowcount != 1:
        db.rollback()
        return None
    if commit:
        db.commit()
    return run_id


class GenerateSceneRequest(BaseModel):
    scene_id: int
    force: bool = False  # re-generate even if already done
    phase: str = "all"   # "image" | "video" | "all"


class GenerateBatchRequest(BaseModel):
    project_id: int
    scene_ids: Optional[List[int]] = None  # None = all pending scenes
    max_estimated_usd: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    force: bool = False
    phase: str = "all"   # "image" | "video" | "all"


def _batch_scenes(db: Session, req: GenerateBatchRequest) -> list[Scene]:
    if req.scene_ids is not None:
        requested = set(req.scene_ids)
        if not requested:
            return []
        scenes = db.exec(
            select(Scene).where(
                Scene.project_id == req.project_id,
                Scene.id.in_(requested),
            )
        ).all()
    elif req.force:
        scenes = db.exec(
            select(Scene).where(Scene.project_id == req.project_id)
        ).all()
    elif req.phase == "image":
        scenes = db.exec(
            select(Scene).where(
                Scene.project_id == req.project_id,
                Scene.reference_image_path.is_(None),
                Scene.generation_run_id.is_(None),
            )
        ).all()
    else:
        scenes = db.exec(
            select(Scene).where(
                Scene.project_id == req.project_id,
                Scene.status.in_(["pending", "error", "image_ready", "cancelled"]),
            )
        ).all()
    return sorted(scenes, key=lambda scene: (scene.order, scene.id or 0))


@router.post("/preflight")
def preflight_batch_generation(
    req: GenerateBatchRequest,
    db: Session = Depends(get_session),
):
    if req.phase not in ("image", "video", "all"):
        raise HTTPException(400, "phase must be one of: image, video, all")
    if not db.get(Project, req.project_id):
        raise HTTPException(404, "Project not found")
    # Preview is also used by read-only clients. Recover claims only when queuing work.
    reports = [
        scene_generation_preflight(
            scene,
            db,
            phase=req.phase,
            force=req.force,
        )
        for scene in _batch_scenes(db, req)
    ]
    return {
        "phase": req.phase,
        "scene_count": len(reports),
        "ready_count": sum(1 for report in reports if report["ready"]),
        "estimated_cost": round(
            sum(report["estimated_cost"] for report in reports), 4,
        ),
        "scenes": reports,
    }


@router.post("/scene/{scene_id}/cancel")
async def cancel_scene_generation(scene_id: int, db: Session = Depends(get_session)):
    """Soft-cancel a running scene generation.

    Sets a flag the pipeline checks between phases and poll iterations. fal
    jobs are cancelled through their queue-provided cancellation URL.
    OpenRouter jobs retain their provider ID and can be resumed without a
    duplicate submission because this integration has no upstream cancel API.
    """
    scene = db.get(Scene, scene_id)
    if not scene:
        raise HTTPException(404, "Scene not found")
    if release_stale_scene_claim(scene, db):
        return {
            "message": "Abandoned queued generation was released.",
            "scene_id": scene_id,
        }
    if not scene.generation_run_id and scene.status not in ("generating_image", "generating_video"):
        return {"message": f"Scene not running (status={scene.status}); nothing to cancel.", "scene_id": scene_id}
    scene.cancel_requested = True
    db.add(scene); db.commit()
    return {
        "message": (
            "Cancel requested. fal jobs will be cancelled upstream; "
            "OpenRouter polling will stop and the saved job will remain available to resume."
        ),
        "scene_id": scene_id,
    }


@router.post("/scene")
async def trigger_scene_generation(
    req: GenerateSceneRequest,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_session),
):
    scene = db.get(Scene, req.scene_id)
    if not scene:
        raise HTTPException(404, "Scene not found")
    release_stale_scene_claim(scene, db)
    if req.phase not in ("image", "video", "all"):
        raise HTTPException(400, "phase must be one of: image, video, all")
    # Image gen is ADDITIVE on a done scene — it creates a new still variant
    # without overwriting the video. Only video-phase regeneration on a done
    # scene requires explicit force, because that replaces the rendered clip.
    report = scene_generation_preflight(
        scene,
        db,
        phase=req.phase,
        force=req.force,
    )
    if scene.status == "done" and not req.force and req.phase != "image" and not report["resuming"]:
        raise HTTPException(400, "Scene already done. Use force=true to regenerate.")
    if not report["ready"]:
        raise HTTPException(
            400,
            "; ".join(report["errors"]),
        )
    run_id = _claim_scene_run(db, scene.id, req.phase)
    if not run_id:
        raise HTTPException(409, "Scene generation is already queued or running")

    background_tasks.add_task(
        generate_scene, scene.id, engine, req.phase, run_id, req.force,
    )
    return {
        "message": f"Generation started ({req.phase})",
        "scene_id": scene.id,
        "phase": req.phase,
        "run_id": run_id,
    }


@router.post("/batch")
async def trigger_batch_generation(
    req: GenerateBatchRequest,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_session),
):
    if req.phase not in ("image", "video", "all"):
        raise HTTPException(400, "phase must be one of: image, video, all")
    if not db.get(Project, req.project_id):
        raise HTTPException(404, "Project not found")
    release_stale_project_claims(req.project_id, db)
    try:
        if req.max_estimated_usd is not None:
            # SQLite normally waits for the first UPDATE to lock writers. Reserve
            # the writer before pricing so concurrent edits cannot change the bill.
            db.connection().exec_driver_sql("BEGIN IMMEDIATE")
            db.expire_all()
        runs = _prepare_batch(db, req)
        db.commit()
    except Exception:
        db.rollback()
        raise

    if runs:
        background_tasks.add_task(_run_generation_batch, runs, req.phase, req.force)
    return {"message": f"Queued {len(runs)} scenes ({req.phase})",
            "scene_ids": [scene_id for scene_id, _, _ in runs], "phase": req.phase}


def _prepare_batch(db: Session, req: GenerateBatchRequest) -> list[tuple[int, str, int | None]]:
    """Validate and claim the entire selection before any worker is scheduled."""
    scenes = _batch_scenes(db, req)
    reports = [
        scene_generation_preflight(
            scene,
            db,
            phase=req.phase,
            force=req.force,
        )
        for scene in scenes
    ]
    blocked = [report for report in reports if not report["ready"]]
    if req.max_estimated_usd is not None:
        # Recheck just before claiming scenes, including changes since the client preview.
        if req.scene_ids is not None and len(scenes) != len(set(req.scene_ids)):
            raise HTTPException(409, "Scene selection changed. Run preflight again.")
        if not req.force:
            for scene, report in zip(scenes, reports):
                if report["resuming"]:
                    continue
                exists = bool(scene.reference_image_path) if req.phase == "image" else scene.status == "done"
                if exists:
                    raise HTTPException(409, f"Scene {scene.order} already has a result. Use force for a replacement.")
        estimate = round(sum(report["estimated_cost"] for report in reports), 4)
        if estimate > req.max_estimated_usd:
            raise HTTPException(409, f"Current estimate of USD {estimate} exceeds the approved estimate. Run preflight again.")
    if blocked:
        summary = " | ".join(
            f"Scene {report['scene_order']}: {', '.join(report['errors'])}"
            for report in blocked[:5]
        )
        if len(blocked) > 5:
            summary += f" | plus {len(blocked) - 5} more blocked scene(s)"
        raise HTTPException(400, f"Generation preflight failed. {summary}")

    runs = []
    previous_by_order: dict[int, int] = {}
    resuming_ids = {report["scene_id"] for report in reports if report["resuming"]}
    for scene in scenes:
        run_id = _claim_scene_run(db, scene.id, req.phase, commit=False)
        if not run_id:
            raise HTTPException(409, "Another request claimed a selected scene. Nothing queued. Run preflight again.")
        dependency = (
            previous_by_order.get(scene.order - 1)
            if scene.chain_from_prev and req.phase != "image" and scene.id not in resuming_ids
            else None
        )
        runs.append((scene.id, run_id, dependency))
        previous_by_order[scene.order] = scene.id
    return runs


async def _run_generation_batch(
    runs: list[tuple[int, str, int | None]], phase: str, force: bool,
) -> None:
    """Render two independent scenes at once and isolate each scene's failure.

    Starlette runs separate BackgroundTasks serially and aborts the remaining
    callbacks on an exception. One batch callback prevents failed scenes from
    stranding later ownership claims. Chained scenes await their predecessor.
    """
    semaphore = asyncio.Semaphore(2)
    tasks: dict[int, asyncio.Task] = {}

    async def run(scene_id: int, run_id: str, dependency: int | None) -> bool:
        if dependency is not None and not await tasks[dependency]:
            with Session(engine) as db:
                scene = db.get(Scene, scene_id)
                if scene and scene.generation_run_id == run_id:
                    scene.status = "done" if scene.video_path and os.path.isfile(scene.video_path) else "error"
                    scene.error_message = "The previous scene did not finish. Resume it before generating this chained scene."
                    scene.generation_run_id = None
                    scene.generation_phase = None
                    scene.generation_requested_at = None
                    db.add(scene)
                    db.commit()
            return False
        async with semaphore:
            try:
                await generate_scene(scene_id, engine, phase, run_id, force)
                with Session(engine) as db:
                    scene = db.get(Scene, scene_id)
                    return bool(scene and not scene.error_message and scene.status in ("done", "image_ready"))
            except Exception as exc:
                log_provider(f"[batch] scene {scene_id} stopped: {str(exc)[:300]}")
                return False

    for scene_id, run_id, dependency in runs:
        tasks[scene_id] = asyncio.create_task(run(scene_id, run_id, dependency))
    await asyncio.gather(*tasks.values())


@router.post("/assemble/{project_id}")
async def trigger_assembly(
    project_id: int,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_session),
    match_chains: bool = True,
):
    project = db.get(Project, project_id)
    if not project:
        raise HTTPException(404, "Project not found")

    scenes = db.exec(
        select(Scene).where(Scene.project_id == project_id).order_by(Scene.order)
    ).all()
    done_count = 0
    if any(current.audio_start < previous.audio_end - 0.001 for previous, current in zip(scenes, scenes[1:])):
        raise HTTPException(400, "This plan contains overlapping takes. Download the preferred video from Generate Scenes.")
    while done_count < len(scenes) and scenes[done_count].status == "done":
        done_count += 1
    if done_count == 0:
        raise HTTPException(400, "Scene 1 must be complete before assembly")
    if any(scene.status == "done" for scene in scenes[done_count:]):
        raise HTTPException(
            400,
            "Partial assembly requires a contiguous completed sequence starting at scene 1",
        )

    if active_short(db, project_id):
        raise HTTPException(409, "Wait for the Short to finish before replacing this export.")
    if social_video.active(db, project_id):
        raise HTTPException(409, "Wait for the social video to finish before replacing this export.")
    if db.exec(select(YouTubeUpload).join(GenerationJob).where(
        GenerationJob.project_id == project_id, YouTubeUpload.status == "running",
    )).first():
        raise HTTPException(409, "Wait for the YouTube upload before replacing this export.")
    job = GenerationJob(
        project_id=project_id,
        job_type="assembly",
        request_json=json.dumps({"partial": done_count < len(scenes), "match_chains": match_chains}),
        provider="ffmpeg",
        status="running",
        cost_usd=0.0,
        cost_detail=f"Concatenating {done_count} scenes + muxing audio",
    )
    db.add(job)
    try:
        db.flush()
        if social_video.active(db, project_id):
            db.rollback()
            raise HTTPException(409, "Wait for the social video to finish before replacing this export.")
        if active_short(db, project_id):
            db.rollback()
            raise HTTPException(409, "Wait for the Short to finish before replacing this export.")
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        active = db.exec(
            select(GenerationJob).where(
                GenerationJob.project_id == project_id,
                GenerationJob.job_type == "assembly",
                GenerationJob.status == "running",
            )
        ).first()
        raise HTTPException(
            409,
            f"Assembly is already running (job {active.id if active else 'unknown'})",
        ) from exc
    db.refresh(job)

    background_tasks.add_task(_assemble_bg, project_id, job.id, match_chains)
    return {"message": f"Assembling {done_count} scenes", "project_id": project_id, "job_id": job.id}


def _utc_iso(value: datetime | None) -> str | None:
    # SQLite stores our UTC job timestamps without an offset. An ISO timestamp
    # with no offset is interpreted in the browser's local time zone.
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).isoformat(timespec="milliseconds")


@router.get("/assemble/{project_id}/status")
def get_assembly_status(project_id: int, db: Session = Depends(get_session)):
    """Return the latest assembly job's status + a relative URL when complete.

    Frontend polls this to know when the assembled video is ready, where it
    lives, and to render error messages on failure.
    """
    job = db.exec(
        select(GenerationJob)
        .where(
            GenerationJob.project_id == project_id,
            GenerationJob.job_type == "assembly",
        )
        .order_by(GenerationJob.id.desc())
    ).first()
    if not job:
        return {"status": "none", "url": None}

    url = None
    if job.status == "completed" and job.result_path:
        from app.services.urls import to_storage_url
        url = to_storage_url(job.result_path)

    return {
        "status": job.status,
        "url": url,
        "error": job.error,
        "started_at": _utc_iso(job.created_at),
        "completed_at": _utc_iso(job.completed_at),
        "partial": bool(_job_snapshot(job).get("partial")),
        "job_id": job.id,
    }


@router.get("/assemble/{project_id}/download")
def download_assembly(project_id: int, db: Session = Depends(get_session)):
    """Stream the saved export as an attachment through the frontend proxy."""
    project = db.get(Project, project_id)
    if not project:
        raise HTTPException(404, "Project not found")
    job = db.exec(select(GenerationJob).where(
        GenerationJob.project_id == project_id,
        GenerationJob.job_type == "assembly",
    ).order_by(GenerationJob.id.desc())).first()
    if not job or job.status != "completed":
        raise HTTPException(409, "Finish assembling the video before downloading it.")
    path = job.result_path
    if not path or not storage_path_is_safe(path) or not os.path.isfile(path):
        raise HTTPException(404, "The assembled video file is missing. Re-assemble it to create a new export.")
    name = "".join(c if c.isalnum() or c in " -_" else "_" for c in project.name).strip() or "music-video"
    return FileResponse(path, media_type="video/mp4", filename=f"{name}.mp4",
                        headers={"Cache-Control": "no-store"})


@router.get("/jobs/{project_id}")
def get_jobs(project_id: int, db: Session = Depends(get_session)):
    jobs = db.exec(
        select(GenerationJob)
        .where(GenerationJob.project_id == project_id)
        .order_by(GenerationJob.created_at.desc())
    ).all()
    return jobs


@router.get("/costs/{project_id}")
def get_project_costs(project_id: int, db: Session = Depends(get_session)):
    """Aggregate cost breakdown for a project."""
    jobs = db.exec(
        select(GenerationJob).where(GenerationJob.project_id == project_id, GenerationJob.billable())
    ).all()

    by_type: dict = {}
    by_provider: dict = {}
    by_scene: dict = {}
    total = 0.0

    for j in jobs:
        c = j.cost_usd or 0.0
        total += c
        by_type[j.job_type] = round(by_type.get(j.job_type, 0.0) + c, 4)
        by_provider[j.provider] = round(by_provider.get(j.provider, 0.0) + c, 4)
        if j.scene_id:
            by_scene[j.scene_id] = round(by_scene.get(j.scene_id, 0.0) + c, 4)

    return {
        "total_usd": round(total, 4),
        "by_type": by_type,
        "by_provider": by_provider,
        "by_scene": by_scene,
        "job_count": len(jobs),
    }


@router.get("/status/{project_id}")
def get_project_status(project_id: int, db: Session = Depends(get_session)):
    scenes = db.exec(select(Scene).where(Scene.project_id == project_id)).all()
    by_status: dict = {}
    for s in scenes:
        by_status[s.status] = by_status.get(s.status, 0) + 1
    return {
        "total": len(scenes),
        "by_status": by_status,
        "complete_pct": round(by_status.get("done", 0) / max(len(scenes), 1) * 100),
    }


async def _assemble_bg(project_id: int, job_id: int, match_chains: bool = True):
    """Run assembly + update the GenerationJob row so the frontend can
    poll for completion + retrieve the final video URL."""
    try:
        output = await asyncio.to_thread(
            assemble_project, project_id, engine, job_id, match_chains=match_chains,
        )
        log_provider(f"Assembly complete: {output}")
        with Session(engine) as db:
            job = db.get(GenerationJob, job_id)
            if job:
                job.status = "completed"
                job.result_path = output
                job.completed_at = datetime.utcnow()
                db.add(job); db.commit()
    except Exception as e:
        log_provider(f"Assembly failed: {e}")
        with Session(engine) as db:
            job = db.get(GenerationJob, job_id)
            if job:
                job.status = "failed"
                job.error = str(e)[:1000]
                job.completed_at = datetime.utcnow()
                db.add(job); db.commit()
