"""Offline coverage for the brief-first planner and actual image handoffs.

These tests check requests and persistence, not creative quality from a stubbed
model. No provider requests or user project/media writes are made.
"""

import base64
import json
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException
from sqlmodel import Session, select

from app.models import GenerationJob, Project, Scene, ScenePromptVersion, Song
from app.routers import scenes as scene_routes
from app.routers.scenes import _save_prompt_version, expand_prompts
from app.services import scene_planner


BRIEF = (
    "One continuous zoom out, no cuts. 1 eye-face; 2 face-body; 3 body-street; "
    "4 street-block; 5 block-city; 6 city-country; 7 country-continent; "
    "8 continent-Earth; 9 Earth-solar system; 10 solar system-galaxy; "
    "11 galaxy-iris; 12 iris-eye+face. Return to Lyra only in scene 11."
)


def _batch_args(**overrides):
    return {
        "title": "Silence", "artist": "", "style": "Mustard and teal, 35mm",
        "aspect_ratio": "16:9", "bpm": 100, "key": "C", "sections": [],
        "beats": [], "words": [], "characters": [{"name": "Lyra", "description": "Brown hair"}],
        "target_scene_duration": 15, "duration": 180, "llm_model": "mock-model",
        "story_seed": BRIEF,
        "theme_analysis": {"narrative": "A singer returns home."},
        "full_lyrics": "I walk through fire", "previous_scenes": [],
        "batch_windows": [(90, 105), (105, 120)], "batch_start_index": 6,
        "total_scenes": 12, **overrides,
    }


def _scene(order):
    return {
        "order": order,
        "description": "The camera pulls back to reveal the next scale.",
        "image_prompt": "[STYLE] 35mm\n[SCENE] Aerial terrain fills the frame.",
        "video_prompt": "[STYLE] 35mm\n[SCENE] Pull back steadily toward the curved horizon.",
    }


@pytest.mark.asyncio
async def test_batch_keeps_numbered_brief_and_fixed_timeline(monkeypatch):
    reply = [_scene(7), _scene(8)]
    reply[0].update(audio_start=0, audio_end=99, lyrics_segment="invented lyric")
    chat = AsyncMock(return_value=json.dumps({"scenes": reply}))
    monkeypatch.setattr(scene_planner.openrouter, "chat", chat)

    result = await scene_planner.plan_scene_batch(**_batch_args())

    assert [(s["order"], s["audio_start"], s["audio_end"]) for s in result] == [
        (7, 90, 105), (8, 105, 120),
    ]
    assert result[0]["lyrics_segment"] == ""
    request = chat.call_args.kwargs
    system, user = request["messages"]
    assert BRIEF in user["content"]
    assert "#7–#8" in user["content"] and "Total plan size: 12" in user["content"]
    # The old system forced shot variation/hard cuts and early resolution.
    assert "execute only the current numbered beat" in system["content"]
    assert "Repeat the same camera direction when" in system["content"]
    assert "generated song analysis support the brief; they never replace" in system["content"]
    assert "photo-real" not in user["content"]
    assert request["model"] == "mock-model" and request["json_mode"] is True
    chat.assert_awaited_once()


@pytest.mark.parametrize("reply", [
    [_scene(7)],
    [_scene(7), _scene(8), _scene(9)],
    [_scene(8), _scene(7)],
    [_scene(7), dict(_scene(8), video_prompt=[])],
    [_scene(7), dict(_scene(8), image_prompt=" ")],
    [_scene(7), "not a scene"],
])
@pytest.mark.asyncio
async def test_incomplete_or_reordered_batch_is_rejected_without_retry(monkeypatch, reply):
    chat = AsyncMock(return_value=json.dumps(reply))
    monkeypatch.setattr(scene_planner.openrouter, "chat", chat)
    with pytest.raises(ValueError, match="Scene planner returned"):
        await scene_planner.plan_scene_batch(**_batch_args())
    chat.assert_awaited_once()


@pytest.mark.asyncio
async def test_context_keeps_all_beats_and_latest_endpoint_without_old_prompt_noise(monkeypatch):
    earlier = [dict(_scene(i), audio_start=(i - 1) * 15, audio_end=i * 15) for i in range(1, 7)]
    earlier[0]["video_prompt"] = "OLD_PROMPT_SHOULD_NOT_DOMINATE"
    earlier[-1]["video_prompt"] = "Continue moving outward. " * 30 + "ENDPOINT_CURVED_HORIZON"
    chat = AsyncMock(return_value=json.dumps([_scene(7), _scene(8)]))
    monkeypatch.setattr(scene_planner.openrouter, "chat", chat)
    await scene_planner.plan_scene_batch(**_batch_args(previous_scenes=earlier))
    prompt = chat.call_args.kwargs["messages"][1]["content"]
    assert "Scene #1 (0-15s)" in prompt
    assert "OLD_PROMPT_SHOULD_NOT_DOMINATE" not in prompt
    assert "ENDPOINT_CURVED_HORIZON" in prompt


def _frame(tmp_path, name, data):
    path = tmp_path / name
    path.write_bytes(data)
    return str(path)


@pytest.mark.asyncio
async def test_continuation_sends_distinct_opening_and_end_images_and_scene_number(monkeypatch, tmp_path):
    first = _frame(tmp_path, "galaxy.png", b"galaxy pixels")
    last = _frame(tmp_path, "eyes.png", b"eyes pixels")
    chat = AsyncMock(return_value=json.dumps({
        "video_prompt": "Pull back from the galaxy into the hazel iris, ending on both eyes.",
        "description": "The galaxy resolves into Lyra's iris.",
        "image_prompt": "This extra field must not become a new first frame.",
    }))
    monkeypatch.setattr(scene_planner.openrouter, "chat", chat)
    result = await scene_planner.generate_continuation_prompts(
        last_frame_path=first, style="35mm", characters=[], lyrics="Come home",
        duration_seconds=15, story_seed=BRIEF, scene_order=11,
        this_description="Galaxy to iris, then both eyes.",
        prev_video_prompt="Keep pulling outward through the galaxy.",
        all_prev_scenes=[{"order": 10, "description": "Solar system to galaxy."}],
        audio_position_pct=0.95, total_scenes_estimate=12, target_end_frame_path=last,
    )
    messages = chat.call_args.kwargs["messages"]
    content = messages[1]["content"]
    assert '"number": 11' in content[0]["text"]
    assert BRIEF in content[0]["text"]
    assert "RESOLUTION" not in content[0]["text"]
    assert content[1]["text"].startswith("OPENING FRAME")
    assert content[3]["text"].startswith("TARGET END FRAME")
    assert base64.b64decode(content[2]["image_url"]["url"].split(",", 1)[1]) == b"galaxy pixels"
    assert base64.b64decode(content[4]["image_url"]["url"].split(",", 1)[1]) == b"eyes pixels"
    assert set(result) == {"video_prompt", "description"}
    chat.assert_awaited_once()


@pytest.mark.asyncio
async def test_expand_versions_both_prompts_with_actual_selected_frame_and_next_beat(
    test_engine, monkeypatch, tmp_path,
):
    first = _frame(tmp_path, "opening.png", b"full body street")
    end = _frame(tmp_path, "ending.png", b"street wide")
    chat = AsyncMock(return_value=json.dumps({
        "image_prompt": "Lyra stands full-body in the street.",
        "video_prompt": "Pull back slowly to street-wide scale.",
    }))
    monkeypatch.setattr(scene_planner.openrouter, "chat", chat)
    monkeypatch.setattr(scene_planner.openrouter, "consume_chat_billing", lambda cost, detail: (cost, detail, None, None))
    with Session(test_engine) as db:
        project = Project(name="Zoom", story_seed=BRIEF)
        db.add(project)
        db.commit()
        scene = Scene(
            project_id=project.id, order=3, audio_start=30, audio_end=45,
            description="Body to street", reference_image_path=first, target_end_frame_path=end,
        )
        db.add(scene)
        db.add(Scene(project_id=project.id, order=4, audio_start=45, audio_end=60, description="Street to block"))
        db.commit()
        _save_prompt_version(db, scene, "image", "Original still prompt", source="manual")
        _save_prompt_version(db, scene, "video", "Original motion prompt", source="manual")
        db.commit()

        await expand_prompts(scene.id, db=db)

        content = chat.call_args.kwargs["messages"][1]["content"]
        assert '"number": 3' in content[0]["text"]
        assert '"duration_seconds": 15' in content[0]["text"]
        assert "Street to block" in content[0]["text"]
        assert content[1]["text"].startswith("OPENING FRAME")
        assert content[3]["text"].startswith("TARGET END FRAME")
        versions = db.exec(select(ScenePromptVersion).where(ScenePromptVersion.scene_id == scene.id)).all()
        assert len(versions) == 4
        assert len([v for v in versions if v.is_active]) == 2
        assert scene.video_prompt == "Pull back slowly to street-wide scale."
        assert (scene.audio_start, scene.audio_end) == (30, 45)


@pytest.mark.parametrize("reply", [
    {"image_prompt": "new image", "video_prompt": None},
    {"image_prompt": "new image", "video_prompt": ["wrong type"]},
    {"image_prompt": "", "video_prompt": "new video"},
])
@pytest.mark.asyncio
async def test_invalid_expand_preserves_both_existing_versions(test_engine, monkeypatch, reply):
    chat = AsyncMock(return_value=json.dumps(reply))
    monkeypatch.setattr(scene_planner.openrouter, "chat", chat)
    with Session(test_engine) as db:
        project = Project(name="Existing project")
        db.add(project)
        db.commit()
        scene = Scene(project_id=project.id, order=1, audio_start=0, audio_end=15, description="Original beat")
        db.add(scene)
        db.commit()
        _save_prompt_version(db, scene, "image", "Keep image", source="manual")
        _save_prompt_version(db, scene, "video", "Keep video", source="manual")
        db.commit()
        with pytest.raises(HTTPException) as error:
            await expand_prompts(scene.id, db=db)
        assert error.value.status_code == 502
        assert "existing prompts were preserved" in error.value.detail
        assert scene.image_prompt == "Keep image" and scene.video_prompt == "Keep video"
        assert len(db.exec(select(ScenePromptVersion)).all()) == 2
        assert not db.exec(select(GenerationJob)).all()
    chat.assert_awaited_once()


@pytest.mark.parametrize("raw", [
    '```json\n[{"name": "Ada"}]\n```',
    '{"scenes": [{"name": "Ada"}]}',
    '{"characters": [{"name": "Ada"}]}',
])
def test_shared_array_parser_retains_existing_wrapped_character_and_scene_formats(raw):
    assert scene_planner._parse_json_scenes(raw) == [{"name": "Ada"}]


@pytest.mark.parametrize("candidates,expected", [
    (("New brief", "Old brief", "Project description"), "New brief"),
    ((None, "Saved brief", "Project description"), "Saved brief"),
    ((None, None, " Project description "), "Project description"),
    (("  ", "Old saved brief", "Project description"), None),
    ((None, "", "Project description"), None),
    ((None, "", None), None),
])
def test_brief_precedence_and_description_fallback(candidates, expected):
    assert scene_planner.resolve_story_brief(*candidates) == expected


@pytest.mark.parametrize("operation", ["plan", "expand", "continue"])
@pytest.mark.asyncio
async def test_rejected_provider_response_records_actual_cost_without_replacing_saved_work(
    test_engine, monkeypatch, tmp_path, operation,
):
    monkeypatch.setattr(scene_routes, "engine", test_engine)

    async def billed_invalid_reply(**kwargs):
        scene_planner.openrouter._last_chat_billing.set({
            "generation_id": "test-paid-response", "usage": {"cost": 0.0023},
            "model": "mock-planner",
        })
        return "{}"

    chat = AsyncMock(side_effect=billed_invalid_reply)
    monkeypatch.setattr(scene_planner.openrouter, "chat", chat)
    with Session(test_engine) as db:
        project = Project(name="Keep work", description="Only a landscape, no people.")
        db.add(project)
        db.commit()
        song = Song(project_id=project.id, title="Test", duration=30, status="ready")
        prev = Scene(
            project_id=project.id, order=1, audio_start=0, audio_end=15,
            description="Terrain", extracted_last_frame_path=_frame(tmp_path, "previous.png", b"terrain"),
        )
        scene = Scene(project_id=project.id, order=2, audio_start=15, audio_end=30, description="Land to horizon")
        db.add_all([song, prev, scene])
        db.commit()
        _save_prompt_version(db, scene, "image", "Keep image", source="manual")
        _save_prompt_version(db, scene, "video", "Keep video", source="manual")
        db.commit()

        with pytest.raises(HTTPException) as error:
            if operation == "plan":
                await scene_routes.generate_scene_batch(scene_routes.GenerateBatchRequest(
                    project_id=project.id, song_id=song.id, target_scene_duration=15,
                ), db)
            elif operation == "expand":
                await expand_prompts(scene.id, db=db)
            else:
                await scene_routes.generate_continuation_prompt(scene.id, db=db)

        assert error.value.status_code == 502
        db.refresh(scene)
        assert scene.image_prompt == "Keep image" and scene.video_prompt == "Keep video"
        assert len(db.exec(select(Scene)).all()) == 2
        assert len(db.exec(select(ScenePromptVersion)).all()) == 2
        billed = db.exec(select(GenerationJob)).one()
        assert billed.status == "failed"
        assert billed.cost_usd == 0.0023
        assert billed.external_id == "test-paid-response"
        if operation != "plan":
            assert billed.scene_id == scene.id
        request_text = str(chat.call_args.kwargs["messages"])
        assert "Only a landscape, no people." in request_text
    chat.assert_awaited_once()


@pytest.mark.asyncio
async def test_style_expansion_retains_user_medium_palette_and_camera_without_mandatory_extras(monkeypatch):
    brief = "Monochrome charcoal animation, fixed 50mm lens, no film grain or neon."
    chat = AsyncMock(return_value=json.dumps({"expanded": brief}))
    monkeypatch.setattr(scene_planner.openrouter, "chat", chat)
    assert await scene_planner.expand_style_description(brief) == {"expanded": brief}
    system, user = chat.call_args.kwargs["messages"]
    assert json.loads(user["content"])["user_style_brief"] == brief
    assert "Preserve every explicit medium, palette" in system["content"]
    assert "Do not automatically add film stock" in system["content"]
    assert "every category need\nnot be filled" in system["content"]


@pytest.mark.asyncio
async def test_character_expansion_keeps_identity_ahead_of_other_cast_or_previous_attempt(monkeypatch):
    identity = "Early 30s woman, brown skin, stocky build, short grey hair, hazel eyes, mustard coat."
    other = [{"name": "Mira", "description": identity}]
    previous = "Tall pale woman, red hair and blue jacket."
    chat = AsyncMock(return_value=json.dumps({"description": identity, "trigger_word": " lyra "}))
    monkeypatch.setattr(scene_planner.openrouter, "chat", chat)
    result = await scene_planner.expand_character_description(
        name="Lyra", current_description=identity, style="Charcoal animation",
        other_characters=other, previous_description=previous,
        theme_analysis={"mood": "melancholy"},
    )
    assert result == {"description": identity, "trigger_word": "lyra"}
    system, user = chat.call_args.kwargs["messages"]
    context = json.loads(user["content"])
    assert context["current_description"] == identity
    assert context["other_cast_context"] == other
    assert context["previous_generated_alternative_context"] == previous
    assert "Fill only unspecified details" in system["content"]
    assert "no mandatory age gap or different" in system["content"]
    assert "takes priority over\nsong analysis, style, other cast members" in system["content"]


@pytest.mark.parametrize("bpm", [65, 95, 125, 150, 190])
def test_music_tempo_does_not_force_cuts_or_new_camera_moves(bpm):
    prompt = scene_planner._format_tempo_line(bpm, "D minor")
    assert str(bpm) in prompt
    assert "cuts" not in prompt and "handheld" not in prompt
    assert "preserve the brief's camera and shot design" in prompt


@pytest.mark.asyncio
async def test_plan_rejects_incompatible_default_before_any_llm_call(test_engine, monkeypatch):
    plan = AsyncMock()
    monkeypatch.setattr(scene_planner, "plan_scene_batch", plan)
    with Session(test_engine) as db:
        project = Project(name="LTX project", default_video_model="ltx-2.5-pro", default_video_resolution="720p")
        db.add(project)
        db.commit()
        song = Song(project_id=project.id, title="Test", duration=30, status="ready")
        db.add(song)
        db.commit()
        old = Scene(project_id=project.id, order=1, audio_start=0, audio_end=15, description="Keep existing")
        db.add(old)
        db.commit()
        with pytest.raises(HTTPException) as error:
            await scene_routes.generate_scene_batch(scene_routes.GenerateBatchRequest(
                project_id=project.id, song_id=song.id, target_scene_duration=15,
            ), db)
        assert error.value.status_code == 400
        assert "15s" in error.value.detail
        assert db.exec(select(Scene)).one().description == "Keep existing"
    plan.assert_not_awaited()


@pytest.mark.asyncio
async def test_explicitly_empty_planning_brief_clears_saved_direction(test_engine, monkeypatch):
    plan = AsyncMock(return_value=[_scene(1)])
    monkeypatch.setattr(scene_planner, "plan_scene_batch", plan)
    with Session(test_engine) as db:
        project = Project(name="Changed direction", story_seed="Old unwanted story", description="Old project summary")
        db.add(project)
        db.commit()
        song = Song(project_id=project.id, title="Test", duration=15, status="ready")
        db.add(song)
        db.commit()
        await scene_routes.generate_scene_batch(scene_routes.GenerateBatchRequest(
            project_id=project.id, song_id=song.id, target_scene_duration=15, story_seed=" ",
        ), db)
        assert plan.call_args.kwargs["story_seed"] is None
        db.refresh(project)
        assert project.story_seed == ""
        assert scene_planner.resolve_story_brief(project.story_seed, project.description) is None


@pytest.mark.parametrize("model,audio,mode,expected_role", [
    ("happywan", False, "frame", "first_frame"),
    ("happywan", False, "character", "none"),
    ("happywan", True, "frame", "composition_reference"),
    ("seedance-2.6", False, "character", "none"),
    ("h3-max-turbo", True, "frame", "first_frame"),
    ("ltx-2.5-fast", True, "frame", "first_frame"),
])
def test_prompt_image_roles_follow_render_capability_route(model, audio, mode, expected_role):
    scene = Scene(project_id=1, order=1, audio_start=0, audio_end=15,
                  video_model=model, audio_sync_enabled=audio, video_reference_mode=mode)
    assert scene_routes._scene_prompt_image_role(scene) == expected_role


@pytest.mark.parametrize("audio,mode,expected_label", [
    (False, "character", None),
    (True, "frame", "COMPOSITION REFERENCE"),
    (False, "frame", "OPENING FRAME"),
])
@pytest.mark.asyncio
async def test_expand_only_sends_scene_image_in_its_actual_render_role(
    test_engine, monkeypatch, tmp_path, audio, mode, expected_label,
):
    chat = AsyncMock(return_value=json.dumps({"image_prompt": "A landscape.", "video_prompt": "Pull back."}))
    monkeypatch.setattr(scene_planner.openrouter, "chat", chat)
    with Session(test_engine) as db:
        project = Project(name="Input roles")
        db.add(project)
        db.commit()
        image = _frame(tmp_path, "source.png", b"scene image") if expected_label else "must-not-be-read.png"
        scene = Scene(project_id=project.id, order=1, audio_start=0, audio_end=15,
                      video_model="happywan", video_reference_mode=mode, audio_sync_enabled=audio,
                      description="Landscape", reference_image_path=image)
        db.add(scene)
        db.commit()
        await expand_prompts(scene.id, db=db)
        content = chat.call_args.kwargs["messages"][1]["content"]
        if expected_label is None:
            assert isinstance(content, str)
            assert '"scene_image_role": "none"' in content
        else:
            assert content[1]["text"].startswith(expected_label)
            assert len([item for item in content if item["type"] == "image_url"]) == 1


@pytest.mark.asyncio
async def test_audio_reference_continuation_has_no_exact_opening_promise(test_engine, monkeypatch, tmp_path):
    chat = AsyncMock(return_value=json.dumps({"video_prompt": "Continue pulling away.", "description": "Terrain to horizon."}))
    monkeypatch.setattr(scene_planner.openrouter, "chat", chat)
    with Session(test_engine) as db:
        project = Project(name="Audio reference")
        db.add(project)
        db.commit()
        prev = Scene(project_id=project.id, order=1, audio_start=0, audio_end=15,
                     extracted_last_frame_path=_frame(tmp_path, "previous.png", b"previous final frame"))
        scene = Scene(project_id=project.id, order=2, audio_start=15, audio_end=30,
                      video_model="happywan", audio_sync_enabled=True, chain_from_prev=True)
        db.add_all([prev, scene])
        db.commit()
        await scene_routes.generate_continuation_prompt(scene.id, db=db)
        content = chat.call_args.kwargs["messages"][1]["content"]
        assert content[1]["text"].startswith("COMPOSITION REFERENCE")
        assert "do not promise an exact first frame or a seamless join" in content[0]["text"]
        assert "will be used as this clip's first frame" not in content[0]["text"]


@pytest.mark.asyncio
async def test_character_only_mode_rejects_continuation_before_llm(test_engine, monkeypatch):
    chat = AsyncMock()
    monkeypatch.setattr(scene_planner.openrouter, "chat", chat)
    with Session(test_engine) as db:
        project = Project(name="Portraits only")
        db.add(project)
        db.commit()
        scene = Scene(project_id=project.id, order=2, audio_start=15, audio_end=30,
                      video_model="happywan", video_reference_mode="character")
        db.add(scene)
        db.commit()
        with pytest.raises(HTTPException) as error:
            await scene_routes.generate_continuation_prompt(scene.id, db=db)
        assert error.value.status_code == 400
        assert "does not use the previous scene's image" in error.value.detail
    chat.assert_not_awaited()


@pytest.mark.parametrize("failure", ["runtime", "http"])
@pytest.mark.asyncio
async def test_plan_failure_releases_write_transaction_before_recording_billing(
    test_engine, monkeypatch, failure,
):
    """A first-batch brief is autoflushed before the provider responds.

    The billing helper uses a second session on the same file-backed SQLite DB;
    without rollback it collides with the first session's write lock.
    """
    monkeypatch.setattr(scene_routes, "engine", test_engine)

    async def billed_failure(**kwargs):
        scene_planner.openrouter._last_chat_billing.set({
            "generation_id": "test-billed-failure", "usage": {"cost": 0.0017},
            "model": "mock-planner",
        })
        if failure == "http":
            raise HTTPException(502, "The provider response could not be used.")
        raise RuntimeError("OpenRouter chat returned null content.")

    plan = AsyncMock(side_effect=billed_failure)
    monkeypatch.setattr(scene_planner, "plan_scene_batch", plan)
    with Session(test_engine) as db:
        project = Project(name="Preserve plan", story_seed="Keep the original brief")
        db.add(project)
        db.commit()
        song = Song(project_id=project.id, title="Test", duration=15, status="ready")
        old = Scene(project_id=project.id, order=1, audio_start=0, audio_end=15, description="Keep the original scene")
        db.add_all([song, old])
        db.commit()
        with pytest.raises(HTTPException) as error:
            await scene_routes.generate_scene_batch(scene_routes.GenerateBatchRequest(
                project_id=project.id, song_id=song.id, target_scene_duration=15,
                story_seed="This replacement should roll back",
            ), db)
        assert error.value.status_code == (502 if failure == "http" else 500)
        db.refresh(project)
        assert project.story_seed == "Keep the original brief"
        assert project.target_scene_duration is None
        assert db.exec(select(Scene)).one().description == "Keep the original scene"
        billed = db.exec(select(GenerationJob)).one()
        assert billed.status == "failed"
        assert billed.cost_usd == 0.0017
        assert billed.external_id == "test-billed-failure"
    plan.assert_awaited_once()
