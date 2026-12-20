"""The chosen shot length, inputs and continuity reach the saved plan."""
import json
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException
from sqlmodel import Session, select

from app.models import Project, Scene, Song
from app.routers.scenes import (
    GenerateBatchRequest, SceneCreate, SceneTimingUpdate, SceneUpdate, create_scene,
    generate_scene_batch, update_scene, update_scene_timing,
)
from app.services import scene_planner


def setup(db, duration=15.8):
    project = Project(name="Shot length", default_video_model="happywan")
    db.add(project)
    db.commit()
    song = Song(project_id=project.id, title="Offline", duration=duration, status="ready",
                transcription_json='[{"word":"Test","start":1,"end":2}]')
    db.add(song)
    db.commit()
    return dict(project_id=project.id, song_id=song.id)


def shot(n):
    return dict(order=n, description="A subject", image_prompt="Start", video_prompt="Move")


@pytest.mark.asyncio
async def test_long_take_uses_director_limits_and_compact_context(test_engine, monkeypatch):
    chat = AsyncMock(return_value=json.dumps([shot(1)]))
    monkeypatch.setattr(scene_planner.openrouter, "chat", chat)
    with Session(test_engine) as db:
        ids = setup(db, 127.6)
        result = await generate_scene_batch(GenerateBatchRequest(
            **ids, video_model="h3-max-director", target_scene_duration=128, resolution="1080p",
        ), db)
        clip = result["batch_scenes"][0]
        assert clip["audio_end"] == 128 and clip["audio_sync_enabled"]
        prompt = chat.call_args.kwargs["messages"][1]["content"]
        assert "[DIRECTOR TIMELINE]" in prompt and "any whole number" in prompt
        edited = update_scene_timing(clip["id"], SceneTimingUpdate(duration=118), db)
        assert edited["scenes"][0]["audio_end"] == 118
        with pytest.raises(HTTPException):
            await generate_scene_batch(GenerateBatchRequest(
                **ids, video_model="h3-max-turbo", target_scene_duration=128, resolution="1080p",
            ), db)
        assert chat.await_count == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("mode,chain", [("frame", True), ("character", False)])
@pytest.mark.parametrize("timing", ["fixed", "adaptive"])
async def test_input_mode_is_preserved_in_following_batches(test_engine, monkeypatch, mode, chain, timing):
    response = [shot(1)]
    if timing == "adaptive":
        response = dict(timeline=[dict(duration=8, beat="Action")] * 2, scenes=response)
    chat = AsyncMock(side_effect=[json.dumps(response), json.dumps([shot(2)])])
    monkeypatch.setattr(scene_planner.openrouter, "chat", chat)
    with Session(test_engine) as db:
        req = dict(**setup(db), video_model="happywan", batch_size=1, timing_mode=timing,
                   video_reference_mode=mode, chain_scenes=chain, plan_token="offline")
        for index in range(2):
            await generate_scene_batch(GenerateBatchRequest(**req, start_index=index), db)
        first, second = db.exec(select(Scene).order_by(Scene.order)).all()
        assert first.video_reference_mode == second.video_reference_mode == mode
        assert not first.chain_from_prev and second.chain_from_prev == chain
        assert f'"mode": "{mode}"' in chat.call_args_list[0].kwargs["messages"][1]["content"]


@pytest.mark.asyncio
async def test_incompatible_chain_fails_before_planning(test_engine, monkeypatch):
    chat = AsyncMock()
    monkeypatch.setattr(scene_planner.openrouter, "chat", chat)
    with Session(test_engine) as db:
        with pytest.raises(HTTPException, match="first-frame"):
            await generate_scene_batch(GenerateBatchRequest(
                **setup(db), video_model="happywan", video_reference_mode="character", chain_scenes=True,
            ), db)
        chat.assert_not_awaited()


def test_manual_chain_and_lyrics_track_real_time_window(test_engine):
    with Session(test_engine) as db:
        project = setup(db)["project_id"]
        row = dict(project_id=project, order=1, audio_start=0, audio_end=8)
        with pytest.raises(HTTPException, match="previous"):
            create_scene(SceneCreate(**row, chain_from_prev=True), db)
        scene = create_scene(SceneCreate(**row), db)
        assert scene.lyrics_segment == "Test"
        changed = update_scene(scene.id, SceneUpdate(audio_start=3, audio_end=8), db)
        assert changed["lyrics_segment"] == ""
        assert create_scene(SceneCreate(project_id=project, order=2, audio_start=8, audio_end=16, chain_from_prev=True), db).chain_from_prev
