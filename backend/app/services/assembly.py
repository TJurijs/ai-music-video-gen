"""Final video assembly: concatenate scene clips + add audio track via ffmpeg.

Uses raw subprocess calls instead of ffmpeg-python for reliability — the
latter mishandles multi-input stream mapping for the audio mux step on
some Windows builds and was producing 1-frame outputs.

Each cut lands on its planned song boundary. Preserve the opening frame
and playback speed, trimming or holding only the tail of each clip.
The song caps the final duration via `-shortest`.

Concat path: ffmpeg's concat FILTER (not the demuxer). Different video
models render at different resolutions / fps / SAR / pixel formats —
e.g. scene N might be 864×496 from Seedance R2V and scene N+1 might be
1284×716 from Seedance I2V. The concat DEMUXER requires identical specs
across inputs and produces visible FREEZES on mismatched seams (the
decoder holds the last good frame until timestamps re-align). The
concat FILTER decodes each input and lets us scale+pad+fps-force each
one to a common target spec before concatenating — slower but robust.
"""

import json
import os
import subprocess
import tempfile
from pathlib import Path
from typing import Optional
from sqlmodel import Session, select
from app.config import settings
from app.models import Project, Scene, SceneAsset, Song
from app.services.scene_timing import EXPORT_FPS, active_video_asset, cut_frame_count, video_timing_matches


def _run_ffmpeg(cmd: list[str]) -> None:
    """Run ffmpeg, raising with stderr on failure so callers see real errors."""
    # A sequence of many matched joins can exceed the OS command line limit.
    if "-filter_complex" in cmd and sum(map(len, cmd)) > 24000:
        index = cmd.index("-filter_complex")
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir, "assembly.txt")
            path.write_text(cmd[index + 1], encoding="utf-8")
            _run_ffmpeg([*cmd[:index], "-filter_complex_script", str(path), *cmd[index + 2:]])
        return
    proc = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=1800,
    )
    if proc.returncode != 0:
        # Last 1.5KB of stderr usually carries the actionable error
        tail = (proc.stderr or "")[-1500:]
        raise RuntimeError(f"ffmpeg failed (exit {proc.returncode}): ...{tail}")


def _probe_video_dims(path: str) -> Optional[tuple[int, int, float]]:
    """ffprobe one .mp4 → (width, height, fps).

    Returns None if ffprobe isn't available or the file is unreadable; the
    caller substitutes a fallback target. Cheap (single-file metadata read,
    no decode), fine to call N times during assembly setup."""
    try:
        proc = subprocess.run(
            [
                "ffprobe", "-v", "error",
                "-select_streams", "v:0",
                "-show_entries", "stream=width,height,r_frame_rate",
                "-of", "default=noprint_wrappers=1",
                path,
            ],
            capture_output=True, text=True, timeout=10,
        )
        if proc.returncode != 0:
            return None
        kv: dict = {}
        for line in proc.stdout.strip().splitlines():
            if "=" in line:
                k, v = line.split("=", 1)
                kv[k.strip()] = v.strip()
        w = int(kv["width"]); h = int(kv["height"])
        rf = kv.get("r_frame_rate", "24/1")
        if "/" in rf:
            num, den = rf.split("/")
            fps = float(num) / float(den) if float(den) > 0 else 24.0
        else:
            fps = float(rf)
        return (w, h, fps)
    except Exception:
        return None


def _pick_common_dims(
    dims: list[tuple[int, int, float]],
) -> tuple[int, int, int]:
    """From a list of (width, height, fps) per clip, pick the target spec
    every clip will be normalized to.

    Strategy: take the MINIMUM width and MINIMUM height across all clips.
    That's the "lowest common quality" — every clip scales down or stays
    the same; nothing has to upscale (which would look worse than the
    sharpest clip's native quality anyway). Normalize mixed frame rates
    to one 24 fps timeline before measuring the cuts.

    Returns (target_w, target_h, target_fps). Both dimensions are rounded
    DOWN to the nearest even number — libx264 + yuv420p requires even
    pixel dimensions, otherwise the encode 422s.
    """
    target_w = min(d[0] for d in dims)
    target_h = min(d[1] for d in dims)
    target_w -= target_w % 2
    target_h -= target_h % 2
    return (target_w, target_h, EXPORT_FPS)


def _scene_frame_counts(scenes: list[Scene], fps: int) -> list[int]:
    """Round absolute cut positions once so fractional frames never accumulate."""
    origin = scenes[0].audio_start
    ends = [scene.audio_start for scene in scenes[1:]] + [scenes[-1].audio_end]
    counts = [cut_frame_count(scene.audio_start, end, origin, fps) for scene, end in zip(scenes, ends)]
    for scene, count in zip(scenes, counts):
        if count <= 0:
            raise RuntimeError(f"Scene {scene.order} needs at least one frame on the song timeline.")
    return counts


def linked_take(previous: Scene, current: Scene, asset: SceneAsset | None) -> bool:
    """Respect the rendered source even if the chain setting changed later."""
    if not current.chain_from_prev or current.order != previous.order + 1:
        return False
    metadata = json.loads(asset.metadata_json or "{}") if asset else {}
    return metadata.get("chained_from", previous.id) == previous.id


def clip_filter(width: int, height: int, fps: int, count: int, corrections: list[str]) -> str:
    """Use one transform and frame clock for the preview and the final cut."""
    return ",".join([
        "setpts=PTS-STARTPTS",
        f"scale={width}:{height}:force_original_aspect_ratio=decrease",
        f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:black",
        f"setsar=1,fps={fps},format=yuv420p",
        f"tpad=stop_mode=clone:stop={count},trim=end_frame={count}",
        *corrections,
    ])


def assemble_project(
    project_id: int, engine, job_id: int | None = None, *, match_chains: bool = True,
) -> str:
    """Concatenate all done scenes, mux with song audio. Returns output path."""
    with Session(engine) as db:
        project = db.get(Project, project_id)
        if not project:
            raise ValueError(f"Project {project_id} not found")

        scenes = db.exec(
            select(Scene)
            .where(Scene.project_id == project_id)
            .order_by(Scene.order)
        ).all()

        song = db.exec(
            select(Song).where(Song.project_id == project_id)
        ).first()

        stale_scenes = []
        links = []
        for i, scene in enumerate(scenes):
            if scene.status != "done":
                continue
            asset = active_video_asset(db, scene)
            if not video_timing_matches(scene, asset):
                stale_scenes.append(scene.order)
            elif match_chains and i and linked_take(scenes[i-1], scene, asset):
                links.append(i)
        if stale_scenes:
            numbers = ", ".join(str(order) for order in stale_scenes)
            raise RuntimeError(
                f"Scene(s) {numbers} have active videos for an earlier song window. "
                "Generate videos for their current timing before assembling."
            )

    prefix_length = 0
    while prefix_length < len(scenes) and scenes[prefix_length].status == "done":
        prefix_length += 1
    if any(scene.status == "done" for scene in scenes[prefix_length:]):
        raise RuntimeError(
            "Cannot assemble non-contiguous completed scenes; complete the gaps first"
        )
    done_scenes = scenes[:prefix_length]
    if not done_scenes:
        raise RuntimeError("No completed scenes to assemble")

    output_dir = os.path.join(settings.storage_dir, str(project_id))
    os.makedirs(output_dir, exist_ok=True)

    # Every completed scene must contribute its active clip. Silently skipping
    # a missing file shifts all later shots earlier against the original song.
    clips: list[str] = []
    missing_scenes: list[int] = []
    for scene in done_scenes:
        if not scene.video_path or not os.path.isfile(scene.video_path):
            missing_scenes.append(scene.order)
        else:
            clips.append(scene.video_path)
    if missing_scenes:
        numbers = ", ".join(str(order) for order in missing_scenes)
        raise RuntimeError(
            f"The active video file is missing for scene(s) {numbers}. "
            "Restore the file or select an available video variant before assembling."
        )

    # Probe each clip's dimensions; if any probe fails we still get a sane
    # fallback. We need this BEFORE building the filtergraph because the
    # target dims become a literal in the scale= filter.
    dims_results = [_probe_video_dims(p) for p in clips]
    valid_dims = [d for d in dims_results if d is not None]
    if not valid_dims:
        # Shouldn't happen in practice — ffprobe failing on every clip means
        # something's badly broken with the install. Fall back to 720p 16:9
        # so assembly still produces something rather than 500ing out.
        target_w, target_h, target_fps = 1280, 720, EXPORT_FPS
        print("[assembly] WARNING: couldn't probe any clip dimensions, "
              "falling back to 1280x720@24")
    else:
        target_w, target_h, target_fps = _pick_common_dims(valid_dims)
        # Log what we're normalizing to + which clips deviate, so the user
        # can see why some clips are being downscaled.
        unique = {(w, h) for (w, h, _) in valid_dims}
        if len(unique) > 1:
            print(
                f"[assembly] clip dimensions vary across scenes "
                f"({sorted(unique)}); normalizing all to {target_w}x{target_h}@{target_fps}fps "
                f"via concat filter (prevents freezing at scene boundaries)."
            )
        else:
            print(
                f"[assembly] all clips at {next(iter(unique))[0]}x{next(iter(unique))[1]}; "
                f"normalizing to {target_w}x{target_h}@{target_fps}fps."
            )

    # Build the ffmpeg command:
    #   -i <clip1> -i <clip2> ... -filter_complex "<per-clip normalize>;<concat>" -map "[out]" ...
    #
    #   - setpts resets each input to zero, preserving chained opening frames.
    #   - scale + pad with force_original_aspect_ratio=decrease: fit each
    #     clip into the target box preserving its native aspect. If a clip's
    #     aspect doesn't match the target, padding adds black bars instead
    #     of stretching. In practice all clips in a project share an aspect
    #     so padding is a no-op — this is defense-in-depth.
    #   - setsar=1: force square pixel aspect ratio. Some models emit
    #     non-square SAR (e.g. 1:1 from 1080×1080 but encoded as 1920×1080
    #     with SAR 9:16). Normalizing here prevents the concat filter from
    #     refusing to mix inputs with different SARs.
    #   - Count frames after fps conversion. Some providers include a frame
    #     at the next cut (e.g. 145 frames for 6s at 24 fps). Trim the excess
    #     or clone a short clip's final frame until its planned cut.
    inputs: list[str] = []
    filter_parts: list[str] = []
    frame_counts = _scene_frame_counts(done_scenes, target_fps)
    if links:
        from app.services.chain_matching import chain_filters
        corrections = chain_filters(clips, frame_counts, links, (target_w, target_h), target_fps)
    for i, (path, count) in enumerate(zip(clips, frame_counts)):
        inputs.extend(["-i", path])
        chain = clip_filter(target_w, target_h, target_fps, count, corrections[i] if links else [])
        filter_parts.append(f"[{i}:v]{chain}[v{i}]")
    concat_inputs = "".join(f"[v{i}]" for i in range(len(clips)))
    filter_complex = (
        ";".join(filter_parts)
        + f";{concat_inputs}concat=n={len(clips)}:v=1:a=0,fps={target_fps}[out]"
    )

    safe_name = "".join(c if c.isalnum() or c in " -_" else "_" for c in project.name)
    output_path = os.path.join(output_dir, f"{safe_name}_final.mp4")
    run_token = str(job_id or "manual")
    temporary_output = os.path.join(
        output_dir, f"{safe_name}_final_{run_token}.tmp.mp4",
    )

    has_audio = bool(song and song.file_path and os.path.exists(song.file_path))

    if has_audio:
        # Encode with the song in the same pass. Applying -shortest to a
        # second stream-copy pass can cut reordered video packets early.
        # Encoding here preserves the closing frames up to the song end,
        # including a fixed-length final clip longer than the song remainder.
        _run_ffmpeg([
            "ffmpeg", "-y", "-v", "warning",
            *inputs,
            *(["-ss", str(done_scenes[0].audio_start)] if done_scenes[0].audio_start > 0 else []),
            "-i", song.file_path,
            "-filter_complex", filter_complex,
            "-map", "[out]",
            "-map", f"{len(clips)}:a:0",
            "-c:v", "libx264", "-crf", "18", "-preset", "fast",
            "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "320k",
            "-movflags", "+faststart",
            "-shortest",
            temporary_output,
        ])
    else:
        # No audio — single-pass concat-filter with re-encode straight to output.
        _run_ffmpeg([
            "ffmpeg", "-y", "-v", "warning",
            *inputs,
            "-filter_complex", filter_complex,
            "-map", "[out]",
            "-c:v", "libx264", "-crf", "18", "-preset", "fast",
            "-pix_fmt", "yuv420p",
            "-movflags", "+faststart",
            temporary_output,
        ])

    # The canonical output is replaced only after ffmpeg closes a complete
    # file, so readers never observe a half-written render.
    os.replace(temporary_output, output_path)
    return output_path


def get_scene_video_path(scene: Scene) -> str | None:
    """Return the best available video file for a scene."""
    if scene.video_path and os.path.exists(scene.video_path):
        return scene.video_path
    return None
