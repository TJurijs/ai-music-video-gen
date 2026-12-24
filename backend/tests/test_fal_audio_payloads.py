"""Verify fal generation requests without submitting any paid job."""
from unittest.mock import AsyncMock

import pytest

from app.services import fal_client


@pytest.mark.asyncio
@pytest.mark.parametrize("model_id", ["minimax/h3-max/image-to-video", "minimax/h3-max-turbo/image-to-video"])
async def test_h3_max_sends_exact_frame_fields_and_target_song(monkeypatch, model_id):
    submit = AsyncMock(return_value={"request_id": "h3"})
    monkeypatch.setattr(fal_client, "submit", submit)

    assert await fal_client.submit_h3_max_video(
        model_id, "A duet", "opening", "song", 8.5, "1080p", end_image_url="closing",
    ) == {"request_id": "h3"}
    submit.assert_awaited_once_with(model_id, {
        "prompt": "A duet",
        "image_url": "opening",
        "end_image_url": "closing",
        "target_audio_url": "song",
        "duration": 8.5,
        "resolution": "1080P",
        "prompt_expansion_mode": "disabled",
        "enable_safety_checker": True,
    })


@pytest.mark.asyncio
@pytest.mark.parametrize("duration", [1, 16])
async def test_invalid_fal_audio_duration_fails_before_submit(monkeypatch, duration):
    submit = AsyncMock()
    monkeypatch.setattr(fal_client, "submit", submit)
    with pytest.raises(ValueError, match="duration"):
        await fal_client.submit_h3_max_video("unused", "Prompt", "opening", "song", duration)
    submit.assert_not_awaited()
