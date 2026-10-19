"""Model-aware music/lyric timing through the existing batch endpoint; offline."""
import asyncio
import json
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException
from sqlmodel import Session, select

from app.models import Project, Scene, Song
from app.routers.scenes import GenerateBatchRequest, generate_scene_batch
from app.services import scene_planner
from app.services.adaptive_planning import validate_timeline


OUTLINE = [{"duration": d, "beat": f"Visual action {i}"} for i, d in enumerate((3, 5, 7, 9), 1)]


def shot(order):
    return {"order": order, "description": f"Action {order}", "image_prompt": f"Opening {order}", "video_prompt": f"Motion {order}"}


def setup(db):
    project = Project(name="Variable plan", default_video_model="wan-3.0", default_video_resolution="720p")
    db.add(project); db.commit()
    song = Song(project_id=project.id, title="Jazz", status="ready", duration=23.8, bpm=144,
                lyrics="A phrase ends. A new verse begins.",
                transcription_json=json.dumps([{"word": "ends.", "start": 2, "end": 3}, {"word": "begins.", "start": 7, "end": 8}]),
                beats_json="[0, 0.4167, 0.8333]", sections_json='[{"start":0,"end":8,"label":"verse"},{"start":8,"end":23.8,"label":"chorus"}]')
    db.add(song); db.commit()
    return project, song


def request(project, song, **extra):
    return GenerateBatchRequest(project_id=project.id, song_id=song.id, timing_mode="adaptive", video_model="kling-o3-standard-fal",
                                resolution="720p", target_scene_duration=8, batch_size=2, plan_token="offline-run", **extra)


@pytest.mark.parametrize("outline", [
    [{"duration": 16, "beat": "too long"}], [{"duration": 8, "beat": "ends early"}],
    [{"duration": 8.0, "beat": "not integer"}], [{"duration": 8, "beat": ""}],
    [{"duration": 15, "beat": "first"}, {"duration": 15, "beat": "excessive tail"}],
])
def test_reject_unsupported_incomplete_or_excessive_timing(outline):
    with pytest.raises(ValueError):
        validate_timeline(outline, 23.8, list(range(3, 16)))


@pytest.mark.asyncio
async def test_timing_outline_and_selected_model_persist_across_batches_without_replanning(test_engine, monkeypatch):
    chat = AsyncMock(side_effect=[json.dumps({"timeline": OUTLINE, "scenes": [shot(1), shot(2)]}), json.dumps([shot(3), shot(4)])])
    monkeypatch.setattr(scene_planner.openrouter, "chat", chat)
    with Session(test_engine) as db:
        project, song = setup(db)
        first = await generate_scene_batch(request(project, song, story_seed="No singing. Keep the courtyard fictional."), db)
        assert first["total_planned"] == 4 and first["next_start_index"] == 2
        assert all(s.get("id") and s["video_model"] == "kling-o3-standard-fal" for s in first["batch_scenes"])
        saved_outline = json.loads(project.scene_timing_plan_json)
        assert saved_outline["outline"] == OUTLINE
        result = await generate_scene_batch(request(project, song, start_index=2), db)
        assert not result["has_more"] and result["scenes_so_far"] == 4
        scenes = db.exec(select(Scene).order_by(Scene.order)).all()
        assert [(s.audio_start, s.audio_end) for s in scenes] == [(0, 3), (3, 8), (8, 15), (15, 24)]
        assert all(s.video_model == "kling-o3-standard-fal" and s.resolution == "720p" and not s.video_model_override for s in scenes)
        assert project.default_video_model == "kling-o3-standard-fal" and project.scene_length_mode == "adaptive"
        assert project.scene_plan_claim is None
        opening_prompt = chat.call_args_list[0].kwargs["messages"][1]["content"]
        assert '"bpm": 144' in opening_prompt and '"word": "ends."' in opening_prompt and '"label": "chorus"' in opening_prompt
        assert "No singing" in opening_prompt and '"lastFrame": true' in opening_prompt
        continuation = chat.call_args_list[1].kwargs["messages"][1]["content"]
        assert "FULL-SONG TIMING OUTLINE" in continuation and "Visual action 4" in continuation
        assert "8-15s, 7s long" in continuation and "Every clip must be exactly 8s" not in continuation
        # Replaying both first and last completed batches retrieves saved work.
        await generate_scene_batch(request(project, song), db)
        await generate_scene_batch(request(project, song, start_index=2), db)
        assert chat.await_count == 2


@pytest.mark.parametrize("bad_reply", [
    {"timeline": [{"duration": 24, "beat": "unsupported"}], "scenes": [shot(1)]},
    {"timeline": OUTLINE, "scenes": [shot(1), {**shot(2), "video_prompt": ""}]},
    {"timeline": OUTLINE, "scenes": [shot(2), shot(1)]},
])
@pytest.mark.asyncio
async def test_invalid_replacement_preserves_prior_scenes_defaults_and_releases_admission(test_engine, monkeypatch, bad_reply):
    chat = AsyncMock(return_value=json.dumps(bad_reply))
    monkeypatch.setattr(scene_planner.openrouter, "chat", chat)
    with Session(test_engine) as db:
        project, song = setup(db)
        old = Scene(project_id=project.id, order=1, audio_start=0, audio_end=15, description="Original", video_prompt="Original prompt")
        db.add(old); db.commit(); old_id = old.id
        with pytest.raises(HTTPException) as error:
            await generate_scene_batch(request(project, song), db)
        assert error.value.status_code == 502
        assert db.get(Scene, old_id).video_prompt == "Original prompt"
        assert project.default_video_model == "wan-3.0" and project.scene_plan_claim is None
        assert not project.scene_timing_plan_json
        assert chat.await_count == 1


@pytest.mark.asyncio
async def test_song_or_timeline_changes_reject_continuation_before_paid_call(test_engine, monkeypatch):
    chat = AsyncMock(return_value=json.dumps({"timeline": OUTLINE, "scenes": [shot(1), shot(2)]}))
    monkeypatch.setattr(scene_planner.openrouter, "chat", chat)
    with Session(test_engine) as db:
        project, song = setup(db)
        await generate_scene_batch(request(project, song), db)
        song.lyrics = "Revised lyrics"; db.add(song); db.commit()
        with pytest.raises(HTTPException) as error:
            await generate_scene_batch(request(project, song, start_index=2), db)
        assert error.value.status_code == 409 and chat.await_count == 1
        song.lyrics = "A phrase ends. A new verse begins."; db.add(song); db.commit()
        first = db.exec(select(Scene).where(Scene.order == 1)).one()
        first.audio_end = 4; db.add(first); db.commit()
        with pytest.raises(HTTPException) as error:
            await generate_scene_batch(request(project, song, start_index=2), db)
        assert error.value.status_code == 409 and chat.await_count == 1


@pytest.mark.asyncio
async def test_concurrent_tabs_cannot_submit_two_planning_calls(test_engine, monkeypatch):
    started, finish = asyncio.Event(), asyncio.Event()
    calls = []
    async def chat(**kwargs):
        calls.append(kwargs); started.set(); await finish.wait()
        return json.dumps({"timeline": OUTLINE, "scenes": [shot(1), shot(2)]})
    monkeypatch.setattr(scene_planner.openrouter, "chat", chat)
    with Session(test_engine) as first_db, Session(test_engine) as second_db:
        project, song = setup(first_db)
        req = request(project, song)
        task = asyncio.create_task(generate_scene_batch(req, first_db))
        await asyncio.wait_for(started.wait(), 3)
        try:
            with pytest.raises(HTTPException) as error:
                await generate_scene_batch(req, second_db)
            assert error.value.status_code == 409 and len(calls) == 1
        finally:
            finish.set()
            await task


@pytest.mark.asyncio
async def test_fixed_plan_uses_the_model_selected_before_planning(test_engine, monkeypatch):
    monkeypatch.setattr(scene_planner, "plan_scene_batch", AsyncMock(return_value=[shot(1), shot(2)]))
    with Session(test_engine) as db:
        project, song = setup(db)
        req = GenerateBatchRequest(project_id=project.id, song_id=song.id, timing_mode="fixed", video_model="kling-o3-pro-fal", resolution="1080p", target_scene_duration=8, batch_size=2)
        result = await generate_scene_batch(req, db)
        assert [(s["audio_start"], s["audio_end"]) for s in result["batch_scenes"]] == [(0, 8), (8, 16)]
        assert all(s["video_model"] == "kling-o3-pro-fal" and s["resolution"] == "1080p" for s in result["batch_scenes"])
        assert project.default_video_model == "kling-o3-pro-fal" and project.default_video_resolution == "1080p"
        assert project.scene_length_mode == "fixed" and project.scene_plan_claim is None


@pytest.mark.asyncio
async def test_unconnected_audio_mode_is_blocked_before_planning(test_engine, monkeypatch):
    chat = AsyncMock()
    monkeypatch.setattr(scene_planner.openrouter, "chat", chat)
    with Session(test_engine) as db:
        project, song = setup(db)
        with pytest.raises(HTTPException) as error:
            await generate_scene_batch(request(project, song, audio_sync_enabled=True), db)
        assert error.value.status_code == 400 and not chat.called
        assert project.default_video_model == "wan-3.0" and project.scene_plan_claim is None
