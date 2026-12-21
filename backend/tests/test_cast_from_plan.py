import json
from unittest.mock import AsyncMock

import pytest
from sqlmodel import Session, select

from app.models import Character, Project, Scene
from app.routers import projects
from app.services import openrouter


@pytest.mark.asyncio
async def test_cast_uses_current_version_and_skips_unmatched_or_duplicate_names(test_engine, monkeypatch):
    chat = AsyncMock(return_value=json.dumps([
        {"name": "james", "description": "Already cast"},
        {"name": "May", "description": "Substring of Maya"},
        {"name": "Unrelated", "description": "Another version"},
        {"name": "Maya", "description": "A bob and a pendant"},
        {"name": "MAYA", "description": "Repeated"},
        {"name": "Louis", "description": "Satin jacket"},
    ]))
    monkeypatch.setattr(openrouter, "chat", chat)
    with Session(test_engine) as db:
        db.add(Project(id=1, name="Club", story_seed="A quiet date"))
        db.add(Project(id=2, name="Alternative", plan_version_root_id=1))
        db.commit()
        db.add(Character(project_id=1, name="James", description="Dark suit"))
        db.add(Scene(project_id=1, order=2, audio_start=5, audio_end=10, video_prompt="Louis sings"))
        db.add(Scene(project_id=1, order=1, audio_start=0, audio_end=5,
                     description="James arrives", image_prompt="Maya wears a pendant"))
        db.add(Scene(project_id=2, order=1, audio_start=0, audio_end=10, description="Unrelated"))
        db.commit()
        result = await projects.suggest_characters(1, projects.SuggestCharactersRequest(count=2), db)
        context = json.loads(chat.call_args.kwargs["messages"][-1]["content"])
        assert context["brief"] == "A quiet date"
        assert context["already_cast"] == ["James"]
        assert [s["scene"] for s in context["saved_scenes"]] == [1, 2]
        assert context["saved_scenes"][0]["opening"] == "Maya wears a pendant"
        assert context["saved_scenes"][1]["action"] == "Louis sings"
        assert [c["name"] for c in result["characters"]] == ["Maya", "Louis"]
        assert db.exec(select(Scene).where(Scene.project_id == 1, Scene.order == 1)).one().image_prompt == "Maya wears a pendant"
        assert all(not c["reference_image_url"] for c in result["characters"])
        chat.return_value = '{"description":"A silver pendant"}'
        await projects.expand_character(1, result["characters"][0]["id"], projects.ExpandCharacterRequest(), db)
        saved = json.loads(chat.call_args.kwargs["messages"][-1]["content"])["saved_scenes_mentioning_character"]
        assert [s["scene"] for s in saved] == [1]


@pytest.mark.asyncio
async def test_early_cast_and_no_people_plan(test_engine, monkeypatch):
    chat = AsyncMock(side_effect=['[{"name":"Kira","description":"Wool coat"}]', '[]'])
    monkeypatch.setattr(openrouter, "chat", chat)
    with Session(test_engine) as db:
        db.add(Project(id=1, name="Snow"))
        db.commit()
        req = projects.SuggestCharactersRequest(count=1)
        cast = await projects.suggest_characters(1, req, db)
        assert cast["characters"][0]["name"] == "Kira"
        db.add(Scene(project_id=1, order=1, audio_start=0, audio_end=10, description="Empty forest"))
        db.commit()
        assert not (await projects.suggest_characters(1, req, db))["characters"]
        assert db.exec(select(Character.name)).all() == ["Kira"]
