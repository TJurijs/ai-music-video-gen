"""Director's timed anchors and media capture, without starting a paid session."""

import asyncio
from fractions import Fraction

import av
import pytest

from app.services import fal_director


INPUTS = {
    "prompt": "The two passengers sing in one fixed shot.",
    "duration": 8, "resolution": "1080p", "aspect_ratio": "16:9",
    "image_url": "https://example.test/first.png", "end_image_url": "https://example.test/last.png",
    "audio_url": "https://example.test/duet.wav",
}


def test_director_configuration_pins_song_and_last_frame_across_chunks():
    config = fal_director.build_configuration(**{**INPUTS, "duration": 60})
    assert config["image_url"] == INPUTS["image_url"]
    assert config["script"] == [
        {"offset": 0, "audio_url": INPUTS["audio_url"]},
        {"offset": 60, "end_image_url": INPUTS["end_image_url"]},
    ]
    assert "end_image_url" not in config and "audio_url" not in config
    with pytest.raises(ValueError, match="whole-second"):
        fal_director.build_configuration(**{**INPUTS, "duration": 4})


def test_full_song_preserves_timed_directions_and_final_anchor():
    configuration = fal_director.build_configuration(**{
        **INPUTS, "duration": 128,
        "prompt": "One locked take.\n\n[DIRECTOR TIMELINE]\n0s Read quietly.\n111s Open right door.",
    })
    assert configuration["prompt"] == "One locked take."
    assert configuration["script"] == [
        {"offset": 0, "prompt": "Read quietly.", "audio_url": INPUTS["audio_url"]},
        {"offset": 111, "prompt": "Open right door."},
        {"offset": 128, "end_image_url": INPUTS["end_image_url"]},
    ]

def test_director_requires_reported_ending_on_the_song_clock():
    timeline = fal_director._Timeline(20, anchored=True)
    timeline.add({"chunk_index": 0, "playback_seconds": 10})
    timeline.add({"chunk_index": 1, "presented_frame_count": 240, "script_end_keyframe": True})
    assert timeline.final_frame == 480

    missing = fal_director._Timeline(10, anchored=True)
    with pytest.raises(RuntimeError, match="did not report the requested"):
        missing.add({"chunk_index": 0, "playback_seconds": 10})

    wrong_time = fal_director._Timeline(10, anchored=True)
    with pytest.raises(RuntimeError, match="wrong song time"):
        wrong_time.add({"chunk_index": 0, "playback_seconds": 9, "script_end_keyframe": True})


class SyntheticVideo:
    def __init__(self, *, drop_frame=False):
        self.index = 0
        self.drop_frame = drop_frame

    async def recv(self):
        frame = av.VideoFrame(32, 24, "yuv420p")
        for plane in frame.planes:
            plane.update(bytes(plane.buffer_size))
        frame.pts = 30 + self.index + int(self.drop_frame and self.index > 4)
        frame.time_base = Fraction(1, 24)
        self.index += 1
        return frame


def test_captured_director_mp4_starts_at_zero_and_ends_on_the_timed_anchor(tmp_path):
    dest = str(tmp_path / "captured.mp4")
    timeline = fal_director._Timeline(5, anchored=True)
    timeline.add({"chunk_index": 0, "presented_frame_count": 120, "script_end_keyframe": True})
    asyncio.run(fal_director._capture_video(SyntheticVideo(), timeline, dest))
    with av.open(dest) as media:
        frames = list(media.decode(video=0))
    assert len(frames) == 120
    assert frames[0].pts == 0
    assert frames[-1].time == pytest.approx(119 / 24)


def test_director_detects_dropped_video_before_sync_can_drift(tmp_path):
    timeline = fal_director._Timeline(5, anchored=False)
    timeline.add({"chunk_index": 0, "playback_seconds": 5})
    with pytest.raises(RuntimeError, match="dropped frames"):
        asyncio.run(fal_director._capture_video(
            SyntheticVideo(drop_frame=True), timeline, str(tmp_path / "bad.mp4"),
        ))


def test_director_waits_through_reported_chunk_buffering_without_extending_song(tmp_path):
    class BufferedVideo(SyntheticVideo):
        async def recv(self):
            frame = await super().recv()
            if self.index > 120:
                frame.pts += 36
            return frame

    async def record():
        timeline = fal_director._Timeline(10, anchored=True)
        timeline.add({"chunk_index": 0, "playback_seconds": 5})
        timeline.note_buffering({"chunk_index": 1})
        dest = str(tmp_path / "buffered.mp4")
        task = asyncio.create_task(fal_director._capture_video(BufferedVideo(), timeline, dest))
        await asyncio.sleep(0)
        assert not task.done()
        timeline.add({"chunk_index": 1, "playback_seconds": 5, "script_end_keyframe": True})
        await task
        with av.open(dest) as media:
            frames = list(media.decode(video=0))
        assert len(frames) == 240
        assert frames[-1].time == pytest.approx(239 / 24)

    asyncio.run(record())

def test_cancelled_session_discards_partial_output(tmp_path, monkeypatch):
    destination = tmp_path / "video.mp4"
    destination.write_bytes(b"existing render")
    active = False

    async def capture_until_cancelled(_config, _duration, _anchored, partial, _session_callback):
        nonlocal active
        with open(partial, "wb") as file:
            file.write(b"incomplete render")
        active = True
        await asyncio.Future()

    monkeypatch.setattr(fal_director, "_run_session", capture_until_cancelled)
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(fal_director.render_clip(
            **INPUTS, output_path=str(destination), is_cancelled=lambda: active,
        ))
    assert destination.read_bytes() == b"existing render"
    assert list(tmp_path.iterdir()) == [destination]
