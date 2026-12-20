"""Only mocked chat transport. No credentials or external requests."""
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.routers import projects, scenes, songs
from app.services import openrouter, scene_planner


@pytest.mark.asyncio
async def test_selected_writer_reaches_theme_and_cast(monkeypatch):
    chat = AsyncMock(side_effect=['{"theme":"jealousy"}', '[{"name":"Louis"}]'])
    monkeypatch.setattr(openrouter, "chat", chat)
    model = "google/gemini-helium"
    theme = await scene_planner.analyze_song_theme("Song", "", "Lyrics", llm_model=model)
    result = await scene_planner.suggest_characters(theme, "Vintage", 1, llm_model=model)
    assert result[0]["name"] == "Louis"
    assert [call.kwargs["model"] for call in chat.await_args_list] == [model, model]
    assert all(call.kwargs["json_mode"] for call in chat.await_args_list)


def test_assistant_requests_only_accept_active_models():
    assert scenes.ExpandPromptsRequest(llm_model="gemini-3.8-flash").llm_model == "google/gemini-3.8-flash"
    assert projects.SuggestCharactersRequest(llm_model="google/gemini-helium").llm_model == "google/gemini-helium"
    for schema in [scenes.ExpandPromptsRequest, projects.SuggestCharactersRequest]:
        with pytest.raises(ValidationError, match="Planning assistant unavailable"):
            schema(llm_model="google/gemini-3-flash-preview")


def test_invalid_assistant_blocks_external_song_analysis_before_queueing():
    app = FastAPI()
    app.include_router(songs.router)
    app.dependency_overrides[songs.get_session] = lambda: None
    with TestClient(app) as client:
        response = client.post("/12/analyze", params={"llm_model": "google/gemini-4-neon"})
    assert response.status_code == 422
    assert "Planning assistant unavailable" in response.text
