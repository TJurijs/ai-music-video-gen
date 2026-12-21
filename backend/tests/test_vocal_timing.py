import json
from unittest.mock import AsyncMock

import pytest
from fastapi import BackgroundTasks, HTTPException
from sqlmodel import Session, select

from app.config import settings
from app.models import GenerationJob, Project, Scene, Song
from app.routers import songs
from app.services import audio_analysis, fal_client, pricing, vocal_timing
from app.services.lyrics import align_lyrics, vocal_cues, words_in_range


def cue(word, start, end):
    return {"word": word, "start": start, "end": end}


def test_vocal_entrances_are_local_and_caption_uses_onset_once():
    words = [cue("быть", 66.9, 67.12), {**cue("по-другому.", 69.18, 69.84), "speaker": "Voice 1"}]
    assert words_in_range(words, 63, 67) == "быть"
    assert words_in_range(words, 67, 71) == "по-другому."
    assert vocal_cues(words, 63, 67) == [{"from": 3.9, "to": 4, "text": "быть", "continues": True}]
    assert vocal_cues(words, 67, 71) == [
        {"from": 0, "to": 0.12, "text": "быть", "already_singing": True},
        {"from": 2.18, "to": 2.84, "text": "по-другому.", "voice": "Voice 1"},
    ]


def test_fix_split_merge_and_punctuation_without_moving_other_cues():
    original = [
        {**cue("Худ", 16.98, 17.42), "speaker": "Voice 1"},
        cue("бесед", 17.42, 18.34), cue("бьёт", 30.16, 30.86),
        cue("быть", 66.66, 67.02), cue("по", 67.02, 69.2), cue("-другому", 69.2, 69.76),
        cue("ни", 80.75, 81.13), cue("насытной", 81.13, 82.17), cue("волчица", 82.67, 84.93),
    ]
    words = align_lyrics(original, "худ и сед,\nбьет быть по-другому.\nненасытной, волчица –")
    assert words[0] == {**original[0], "word": "худ"}
    assert words[1]["start"] == 17.42 and words[2]["end"] == 18.34
    assert words[1]["end"] == words[2]["start"] and words[1]["timing_source"] == "estimated"
    assert words[3] == cue("бьет", 30.16, 30.86)
    assert words_in_range(words, 63, 67) == "быть"
    assert words_in_range(words, 67, 71) == "по-другому."
    assert words_in_range(words, 78, 86) == "ненасытной, волчица –"
    assert words[-2]["start"] == 80.75 and words[-2]["end"] == 82.17
    assert words[-1]["end"] == 84.93


def test_insertion_does_not_span_silence_or_duplicate_repeats():
    original = [cue("да", 12, 13), cue("нет", 13, 14), cue("да", 40, 41), cue("нет", 41, 42)]
    words = align_lyrics(original, "ну да нет ещё да нет")
    assert [w["word"] for w in words] == "ну да нет ещё да нет".split()
    assert words[0]["start"] == 12 and words[3]["end"] == 14
    assert words[-2:] == original[-2:]
    assert all(x["end"] <= y["start"] for x, y in zip(words, words[1:]))
    with pytest.raises(ValueError):
        align_lyrics(original, "some other song")


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["scribe", "vocals"])
async def test_timing_uses_full_track_and_filters_sound_events(monkeypatch, mode):
    monkeypatch.setattr(settings, "fal_api_key", "offline")
    upload = AsyncMock(return_value="https://example.org/song")
    submit = AsyncMock(return_value={"request_id": "test"})
    result = {"words": [
        {"type": "audio_event", "text": "music", "start": 0, "end": 10},
        {"type": "word", "text": "Имя", "speaker_id": "speaker_2", "start": 13.14, "end": 13.6},
        {"type": "spacing", "text": " ", "start": 13.6, "end": 13.7},
        {"type": "word", "text": "твоё", "speaker_id": "speaker_3", "start": 15, "end": 16},
        {"type": "word", "text": "invalid", "start": None, "end": None},
    ]}
    poll = AsyncMock(side_effect=([{"vocals": {"url": "https://example.org/vocals"}}] if mode == "vocals" else []) + [result])
    monkeypatch.setattr(fal_client, "upload_file", upload)
    monkeypatch.setattr(fal_client, "submit", submit)
    monkeypatch.setattr(fal_client, "poll", poll)
    words, text, method = await audio_analysis._transcribe("original.mp3", 100, mode)
    assert method == mode
    assert text == "Имя\nтвоё"
    assert [w["speaker"] for w in words] == ["Voice 1", "Voice 2"]
    assert [w["start"] for w in words] == [13.14, 15]
    assert "confidence" not in words[0]
    upload.assert_awaited_once_with("original.mp3")
    endpoint, payload = submit.await_args.args
    assert endpoint == vocal_timing.SCRIBE
    assert payload["audio_url"].endswith("vocals" if mode == "vocals" else "song")
    assert payload["diarize"] and not payload["tag_audio_events"]
    if mode == "vocals":
        assert submit.await_args_list[0].args[1]["stems"] == ["vocals"]
    assert pricing.transcription_cost(60, method)[0] == (0.05 if mode == "vocals" else 0.008)


def test_lyrics_are_local_to_plan_and_leave_media_intact(test_engine):
    with Session(test_engine) as db:
        db.add_all([Project(id=1, name="V1"), Project(id=2, name="V2", plan_version_root_id=1)])
        db.commit()
        song = Song(id=1, project_id=2, title="Example", status="ready", lyrics="нет там",
                    transcription_json=json.dumps([cue("нет", 1, 2), cue("там", 3, 4)]))
        db.add(song)
        for project_id in (1, 2):
            db.add(Scene(project_id=project_id, order=1, audio_start=0, audio_end=5,
                         lyrics_segment="нет там", status="done", video_prompt="unchanged", video_path="original.mp4"))
        db.commit()
        change = songs.LyricsUpdate(lyrics="нет\r\nтут", previous_lyrics=song.lyrics)
        saved = songs.update_lyrics(1, change, db)
        assert saved["lyrics"] == "нет\nтут"
        assert json.loads(saved["transcription_json"])[1] == cue("тут", 3, 4)
        first, second = db.exec(select(Scene).order_by(Scene.project_id)).all()
        assert (first.lyrics_segment, second.lyrics_segment) == ("нет там", "нет тут")
        assert (second.status, second.video_prompt, second.video_path) == ("done", "unchanged", "original.mp4")
        with pytest.raises(HTTPException) as stale:
            songs.update_lyrics(1, change, db)
        assert stale.value.status_code == 409
        assert not db.exec(select(GenerationJob)).all()


@pytest.mark.asyncio
@pytest.mark.parametrize("outcome", ["new", "retain", "failed"])
async def test_detect_again_changes_only_lyrics_and_timing(test_engine, monkeypatch, tmp_path, outcome):
    monkeypatch.setattr(songs, "engine", test_engine)
    monkeypatch.setattr(settings, "fal_api_key", "offline")
    audio = tmp_path / "song.mp3"
    audio.write_bytes(b"test")
    detect = AsyncMock(return_value=([cue("раз", 2, 3), cue("два", 4, 5)], "раз два", "scribe"))
    if outcome == "failed":
        detect.side_effect = fal_client.RemoteJobPendingError("offline")
    monkeypatch.setattr(audio_analysis, "_transcribe", detect)
    with Session(test_engine) as db:
        db.add(Project(id=1, name="V1"))
        db.commit()
        db.add(Song(id=1, project_id=1, title="Example", status="ready", lyrics="раз три",
                    transcription_json=json.dumps([cue("раз", 0, 1), cue("три", 1, 2)]),
                    duration=10, bpm=90, file_path=str(audio), theme_analysis="saved"))
        db.commit()
        tasks = BackgroundTasks()
        await songs.retry_song_analysis(1, tasks, db, vocals_only=True, keep_lyrics=outcome == "retain")
        await tasks()
        db.expire_all()
        song = db.get(Song, 1)
        assert song.status == "ready" and song.bpm == 90 and song.theme_analysis == "saved"
        assert song.lyrics == ("раз два" if outcome == "new" else "раз три")
        assert json.loads(song.transcription_json)[0]["start"] == (0 if outcome == "failed" else 2)
        assert bool(song.error_message) == (outcome == "failed")
        assert len(db.exec(select(GenerationJob)).all()) == (0 if outcome == "failed" else 1)
        assert detect.await_count == 1
