import hashlib
import json
import math
import shutil
import struct
import subprocess
import wave
from pathlib import Path

import numpy as np
import pytest
from fastapi import HTTPException
from sqlmodel import Session

from app.config import settings
from app.models import Project, Scene, SceneAsset, Song
from app.routers.scenes import autoplay_scene_video, preview_scene_video
from app.services import scene_preview
from app.services.scene_preview import (
    prepare_autoplay,
    prepare_scene_preview,
    preview_window,
)
from app.services.urls import to_storage_url


def test_preview_uses_original_variant_window_and_rejects_unknown_stale_timing():
    scene = Scene(project_id=1, order=1, audio_start=10, audio_end=15)
    asset = SceneAsset(scene_id=1, asset_type="video", file_path="clip.mp4",
                       metadata_json=json.dumps({"audio_start": 2, "audio_end": 4}))
    assert preview_window(scene, asset) == (2, 4)
    assert preview_window(scene, None) == (10, 15)
    asset.metadata_json = '{"audio_start":2}'
    with pytest.raises(HTTPException) as exc:
        preview_window(scene, asset)
    assert exc.value.status_code == 409


@pytest.mark.skipif(not shutil.which("ffmpeg") or not shutil.which("ffprobe"), reason="ffmpeg required")
def test_single_clock_preview_copies_picture_and_contains_only_correct_song_excerpt(test_engine, tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "storage_dir", str(tmp_path))
    clip = tmp_path / "clip.mp4"
    song_file = tmp_path / "song.wav"
    subprocess.run([
        "ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=64x64:r=24:d=2",
        "-f", "lavfi", "-i", "sine=frequency=1000:duration=2",
        "-c:v", "libx264", "-c:a", "aac", "-shortest", str(clip),
    ], capture_output=True, check=True, timeout=30)
    # The desired window is 2..4 seconds (440 Hz), not 0..2 (220 Hz).
    sample_rate = 16000
    with wave.open(str(song_file), "wb") as output:
        output.setparams((1, 2, sample_rate, 0, "NONE", "not compressed"))
        output.writeframes(b"".join(struct.pack("<h", int(12000 * math.sin(
            2 * math.pi * (220 if i < 2 * sample_rate else 440) * i / sample_rate,
        ))) for i in range(4 * sample_rate)))
    original_hash = hashlib.sha256(clip.read_bytes()).hexdigest()
    with Session(test_engine) as db:
        project = Project(name="Preview")
        db.add(project); db.flush()
        db.add(Song(project_id=project.id, title="Song", file_path=str(song_file)))
        scene = Scene(project_id=project.id, order=2, audio_start=10, audio_end=12, video_path=str(clip))
        db.add(scene); db.flush()
        db.add(SceneAsset(scene_id=scene.id, asset_type="video", file_path=str(clip), is_active=True,
                          metadata_json='{"audio_start":2,"audio_end":4}'))
        db.commit()
        preview = Path(prepare_scene_preview(scene, db))
        stat = preview.stat()
        assert prepare_scene_preview(scene, db) == str(preview)
        assert preview.stat().st_mtime_ns == stat.st_mtime_ns
        response = preview_scene_video(scene.id, db)
        assert response.status_code == 307
        assert "/storage/" in response.headers["location"]
        assert response.headers["cache-control"] == "no-store"

        probe = subprocess.run([
            "ffprobe", "-v", "error", "-show_entries", "stream=codec_type,start_time,duration",
            "-of", "json", str(preview),
        ], check=True, capture_output=True, text=True, timeout=30)
        streams = json.loads(probe.stdout)["streams"]
        assert [s["codec_type"] for s in streams] == ["video", "audio"]
        assert all(abs(float(s["start_time"])) < 0.001 for s in streams)
        assert abs(float(streams[0]["duration"]) - 2) < 0.001
        decoded = subprocess.run([
            "ffmpeg", "-v", "error", "-i", str(preview), "-map", "0:a:0", "-ac", "1",
            "-ar", str(sample_rate), "-f", "s16le", "-",
        ], check=True, capture_output=True, timeout=30).stdout
        samples = np.frombuffer(decoded, dtype="<i2").astype(float)[sample_rate // 2:sample_rate * 3 // 2]
        spectrum = abs(np.fft.rfft(samples))
        frequencies = np.fft.rfftfreq(len(samples), 1 / sample_rate)
        assert frequencies[np.argmax(spectrum)] == pytest.approx(440, abs=1)
        assert spectrum[np.argmin(abs(frequencies - 1000))] < spectrum.max() * 0.01
        # Picture packets are unchanged, not another model render or encode.
        def picture_hash(path):
            return subprocess.run([
                "ffmpeg", "-v", "error", "-i", str(path), "-map", "0:v:0",
                "-c:v", "copy", "-f", "hash", "-hash", "sha256", "-",
            ], check=True, capture_output=True, timeout=30).stdout
        assert picture_hash(clip) == picture_hash(preview)
        assert hashlib.sha256(clip.read_bytes()).hexdigest() == original_hash
        # Replacing the song under the same path must invalidate the cache.
        song_file.touch()
        assert prepare_scene_preview(scene, db) != str(preview)


def test_preview_missing_scene_returns_404(test_engine):
    with Session(test_engine) as db:
        with pytest.raises(HTTPException) as exc:
            preview_scene_video(999, db)
        assert exc.value.status_code == 404


def test_autoplay_rejects_replaced_sources_and_skips_stale_neighbors(test_engine, tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "storage_dir", str(tmp_path))

    def unexpected(*args):
        pytest.fail("unlinked or stale cuts must not trigger matching")

    monkeypatch.setattr(scene_preview, "_join_corrections", unexpected)
    with Session(test_engine) as db:
        project = Project(name="Changing takes")
        db.add(project)
        db.flush()
        clip = tmp_path / "take.mp4"
        clip.touch()
        first = Scene(project_id=project.id, order=1, audio_start=0, audio_end=1,
                      video_path=str(clip), status="done")
        second = Scene(project_id=project.id, order=2, audio_start=1, audio_end=2,
                       video_path=str(clip), status="done", chain_from_prev=True)
        db.add_all([first, second])
        db.flush()
        variant = SceneAsset(scene_id=second.id, asset_type="video", file_path=str(clip),
                             metadata_json='{"chained_from":null}')
        db.add(variant)
        db.commit()
        url = to_storage_url(str(clip))
        response = autoplay_scene_video(first.id, db, source=url)
        assert response.status_code == 307
        assert response.headers["location"] == url
        assert response.headers["cache-control"] == "no-store"
        with pytest.raises(HTTPException) as stale:
            autoplay_scene_video(first.id, db, source="old.mp4")
        assert stale.value.status_code == 409
        variant.metadata_json = '{"audio_start":0,"audio_end":1}'
        db.commit()
        assert prepare_autoplay(first, db) == str(clip)
        with pytest.raises(HTTPException) as timing:
            prepare_autoplay(second, db)
        assert timing.value.status_code == 409
        variant.metadata_json = None
        first.video_path = None
        db.commit()
        assert prepare_autoplay(second, db) == str(clip)


def test_autoplay_combines_both_joins_and_falls_back_on_failure(test_engine, tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "storage_dir", str(tmp_path))
    monkeypatch.setattr(scene_preview, "_dimensions", lambda source: (320, 180, 24))
    sampled = []

    def corrections(left, right, counts, size, fps):
        sampled.append((Path(left[0]).stem, Path(right[0]).stem, counts))
        return [["outgoing"], ["incoming"]]

    monkeypatch.setattr(scene_preview, "_join_corrections", corrections)
    filters = []

    def encode(scene, identity, args):
        filters.append(args[args.index("-vf") + 1])
        assert "-an" in args
        raise subprocess.TimeoutExpired("ffmpeg", 120)

    monkeypatch.setattr(scene_preview, "_encode_preview", encode)
    with Session(test_engine) as db:
        project = Project(name="Rolling chain")
        db.add(project)
        db.flush()
        scenes = []
        for i in range(3):
            path = tmp_path / f"{i}.mp4"
            path.touch()
            scenes.append(Scene(
                project_id=project.id, order=i + 1, audio_start=5 + i * 1.1, audio_end=5 + (i + 1) * 1.1,
                chain_from_prev=i > 0, video_path=str(path), status="done",
            ))
        db.add_all(scenes)
        db.commit()
        assert prepare_autoplay(scenes[1], db) == scenes[1].video_path
        assert sampled == [("0", "1", (26, 27)), ("1", "2", (27, 26))]
        assert filters[0].endswith("trim=end_frame=27,incoming,outgoing")
