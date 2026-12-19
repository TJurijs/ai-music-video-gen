"""Verify fal generation requests without submitting any paid job."""
from unittest.mock import AsyncMock

import pytest

from app.services import fal_client


@pytest.mark.asyncio
async def test_h3_max_sends_exact_frame_fields_and_target_song(monkeypatch):
    submit = AsyncMock(return_value={"request_id": "h3"})
    monkeypatch.setattr(fal_client, "submit", submit)
    model_id = "minimax/h3-max/image-to-video"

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
@pytest.mark.parametrize("end_image_url", ["closing", None])
async def test_seedance_25_labels_guided_frames_and_song(monkeypatch, end_image_url):
    submit = AsyncMock(return_value={"request_id": "seedance"})
    monkeypatch.setattr(fal_client, "submit", submit)
    model_id = "bytedance/seedance-2.5/reference-to-video"

    assert await fal_client.submit_seedance_25_audio_video(
        model_id, "Only the man sings.", "opening", "song", 8, "1080p", "16:9",
        end_image_url=end_image_url,
    ) == {"request_id": "seedance"}
    assert submit.await_count == 1
    requested_model, payload = submit.call_args.args
    assert requested_model == model_id
    prompt = payload.pop("prompt")
    assert "@Image1 defines the opening frame" in prompt
    assert ("@Image2 defines the closing frame" in prompt) == bool(end_image_url)
    assert "Use @Audio1" in prompt
    assert prompt.endswith("Only the man sings.")
    assert payload == {
        "task": "reference",
        "image_urls": ["opening", "closing"] if end_image_url else ["opening"],
        "audio_urls": ["song"],
        "duration": "8",
        "resolution": "1080p",
        "aspect_ratio": "16:9",
        "generate_audio": True,
    }


@pytest.mark.asyncio
@pytest.mark.parametrize("submitter,duration", [
    (fal_client.submit_h3_max_video, 1),
    (fal_client.submit_h3_max_video, 16),
    (fal_client.submit_seedance_25_audio_video, 3),
    (fal_client.submit_seedance_25_audio_video, 8.5),
])
async def test_invalid_fal_audio_duration_fails_before_submit(monkeypatch, submitter, duration):
    submit = AsyncMock()
    monkeypatch.setattr(fal_client, "submit", submit)
    with pytest.raises(ValueError, match="duration"):
        await submitter("unused", "Prompt", "opening", "song", duration)
    submit.assert_not_awaited()
