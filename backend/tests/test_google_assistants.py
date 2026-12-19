"""Only mocked chat transport. No credentials or external requests."""
from unittest.mock import AsyncMock

import pytest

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
