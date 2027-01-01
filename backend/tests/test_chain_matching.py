"""Verify linked cuts on real decoded frames, without requesting any renders."""

import json
import shutil
import subprocess
from pathlib import Path

import numpy as np
import pytest
from scipy.ndimage import gaussian_filter, map_coordinates
from sqlmodel import Session

from app.config import settings
from app.models import Project, Scene, SceneAsset
from app.services import assembly, chain_matching
from app.services.end_frame import extract_anchor
from app.services.generation_service import _extract_last_frame
from app.services.scene_preview import prepare_autoplay
from app.services.scene_timing import chain_frame_count

media = pytest.mark.skipif(
    not shutil.which("ffmpeg") or not shutil.which("ffprobe"), reason="ffmpeg required"
)


def _texture():
    noise = np.random.default_rng(42).standard_normal((180, 320))
    return np.clip(100 + gaussian_filter(noise, 1.4) * 125, 30, 210).astype(np.float32)


def _zoom(frame, x, y):
    center = (np.array(frame.shape)[:, None, None] - 1) / 2
    offset = np.indices(frame.shape) - center
    return map_coordinates(
        frame, center + offset / np.array([y, x])[:, None, None], mode="nearest"
    )


def test_dont_match_unrelated_flat_or_extreme_changes():
    a = _texture()
    for b in (a[::-1], a + 15, _zoom(a, 1.05, 1.05), np.zeros_like(a)):
        assert chain_matching._align(a, b[None]) is None


def test_already_matched_frames_and_subthreshold_noise_need_no_correction():
    a = _texture()
    for b in [a, a + 0.4]:
        out_crop, in_crop, before, after = chain_matching._align(a, b[None])
        assert not out_crop.any() and not in_crop.any()
        assert (
            chain_matching._brightness(before, after, 24, 24, high_precision=True) == []
        )


def test_fast_brightness_recovery_does_not_create_a_second_flash():
    a = _texture()
    for offset in (-3, 3):
        _, _, before, after = chain_matching._align(
            a, np.stack([a + offset, a, a, a + offset])
        )
        filters = chain_matching._brightness(
            before, after, 48, 24, high_precision=False
        )
        assert len(filters) == 1
        assert "between(n,0,0)" in filters[0]


def _clip(path, frames):
    y = np.asarray(frames, dtype=np.uint8)
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-f",
            "rawvideo",
            "-pixel_format",
            "gray",
            "-video_size",
            "320x180",
            "-framerate",
            "24",
            "-i",
            "-",
            "-c:v",
            "libx264",
            "-crf",
            "0",
            "-pix_fmt",
            "yuv420p",
            str(path),
        ],
        input=y.tobytes(),
        check=True,
        capture_output=True,
        timeout=20,
    )


def _read(path):
    raw = subprocess.check_output(
        [
            "ffmpeg",
            "-v",
            "error",
            "-i",
            str(path),
            "-an",
            "-vf",
            "format=gray",
            "-f",
            "rawvideo",
            "-",
        ],
        timeout=20,
    )
    return np.frombuffer(raw, np.uint8).reshape(-1, 180, 320).astype(np.float32)


@media
def test_cache_and_export_sample_the_same_planned_frame(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "storage_dir", str(tmp_path))
    clip = tmp_path / "long.mp4"
    black, white = np.zeros((180, 320)), np.full((180, 320), 255)
    _clip(clip, [white] * 23 + [black, white])
    for count, light in [(24, False), (30, True)]:
        jpeg, png = tmp_path / "chain.jpg", tmp_path / "chain.png"
        assert _extract_last_frame(str(clip), str(jpeg), count)
        extract_anchor(str(clip), str(png), last=True, frame_count=count)
        sample = chain_matching._sample(str(clip), count, (320, 180), 24, tail=True)
        for pixels in [_read(jpeg), _read(png), sample]:
            assert (pixels.mean() > 128) == light


def test_anchor_rounds_on_the_same_clock_as_assembly(test_engine):
    with Session(test_engine) as db:
        project = Project(name="Fractional")
        db.add(project)
        db.flush()
        scenes = [
            Scene(
                project_id=project.id,
                order=i + 1,
                audio_start=5 + i * 1.1,
                audio_end=5 + (i + 1) * 1.1,
            )
            for i in range(5)
        ]
        db.add_all(scenes)
        db.commit()
        assert [chain_frame_count(s) for s in scenes] == assembly._scene_frame_counts(
            scenes, 24
        )


@media
@pytest.mark.parametrize("reverse", [False, True])
def test_automatic_match_reduces_jump_without_moving_frames(
    test_engine, tmp_path, monkeypatch, reverse
):
    monkeypatch.setattr(settings, "storage_dir", str(tmp_path))
    a = _texture()
    b = _zoom(a, 1.017, 1.009) - 4
    if reverse:
        a, b = b, a
    clips = [tmp_path / "first.mp4", tmp_path / "second.mp4"]
    _clip(clips[0], [a] * 48 + [255 - a])  # an extra frame beyond the cut
    _clip(clips[1], [b] * 48)
    originals = [clip.read_bytes() for clip in clips]
    with Session(test_engine) as db:
        project = Project(name="Linked")
        db.add(project)
        db.flush()
        pid = project.id
        scenes = []
        for i, clip in enumerate(clips):
            scenes.append(
                Scene(
                    project_id=pid,
                    order=i + 1,
                    audio_start=2 * i,
                    audio_end=2 * i + 2,
                    chain_from_prev=i > 0,
                    status="done",
                    video_path=str(clip),
                )
            )
        db.add_all(scenes)
        db.commit()
        autoplay = [Path(prepare_autoplay(scene, db)) for scene in scenes]
        for scene, path in zip(scenes, autoplay):
            previous = path.stat().st_mtime_ns
            assert prepare_autoplay(scene, db) == str(path)
            assert path.stat().st_mtime_ns == previous
        # Replacing a neighbor in place invalidates both corrected clips.
        clips[1].touch()
        assert prepare_autoplay(scenes[0], db) != str(autoplay[0])

    raw = _read(assembly.assemble_project(pid, test_engine, match_chains=False))
    matched = _read(assembly.assemble_project(pid, test_engine))
    assert len(raw) == len(matched) == 96
    preview = np.concatenate([_read(path) for path in autoplay])
    assert len(preview) == 96
    assert abs(preview[47].mean() - preview[48].mean()) < 1
    assert np.abs(preview[47:49] - matched[47:49]).mean() < 2
    assert abs(raw[47].mean() - raw[48].mean()) > 2.5
    assert abs(matched[47].mean() - matched[48].mean()) < 1
    assert (
        np.abs(matched[47] - matched[48]).mean()
        < 0.45 * np.abs(raw[47] - raw[48]).mean()
    )
    assert np.abs(matched[[0, -1]] - raw[[0, -1]]).mean() < 2.0
    assert originals == [clip.read_bytes() for clip in clips]


def test_explicit_cuts_and_stale_links_bypass_sampling(
    test_engine, tmp_path, monkeypatch
):
    monkeypatch.setattr(settings, "storage_dir", str(tmp_path))
    clip = tmp_path / "clip.mp4"
    clip.touch()
    with Session(test_engine) as db:
        project = Project(name="Cuts")
        db.add(project)
        db.flush()
        pid = project.id
        for i, source in enumerate([None, 1, None, 999]):
            scene = Scene(
                project_id=pid,
                order=i + 1,
                audio_start=i,
                audio_end=i + 1,
                status="done",
                video_path=str(clip),
                chain_from_prev=i > 1,
            )
            db.add(scene)
            db.flush()
            db.add(
                SceneAsset(
                    scene_id=scene.id,
                    asset_type="video",
                    file_path=str(clip),
                    metadata_json=json.dumps({"chained_from": source}),
                )
            )
        db.commit()
    monkeypatch.setattr(assembly, "_probe_video_dims", lambda path: (320, 180, 24))
    monkeypatch.setattr(assembly, "_run_ffmpeg", lambda cmd: Path(cmd[-1]).touch())
    monkeypatch.setattr(
        chain_matching, "chain_filters", lambda *_: pytest.fail("unlinked cut")
    )
    assembly.assemble_project(pid, test_engine)


def test_unavailable_analysis_does_not_block_export(monkeypatch):
    def missing(*_, **kwargs):
        raise subprocess.TimeoutExpired("ffmpeg", 5)

    monkeypatch.setattr(subprocess, "check_output", missing)
    assert chain_matching.chain_filters(["a", "b"], [24, 24], [1], (320, 180), 24) == [
        [],
        [],
    ]
