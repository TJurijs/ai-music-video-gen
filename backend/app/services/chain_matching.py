"""Conservative correction of small jumps at linked cuts in autoplay and export."""

import logging
import math
import subprocess

import numpy as np
from scipy.ndimage import gaussian_filter, map_coordinates
from scipy.optimize import minimize

log = logging.getLogger(__name__)


def _sample(path, count, size, fps, *, tail):
    """Sample the actual cut on the export clock, including surplus and held frames."""
    w, h = size
    ratio = min(1, 480 / max(size))
    width, height = (2 * round(n * ratio / 2) for n in size)
    start, stop = (count - 1, count) if tail else (0, min(count, 6))
    # Trim before resizing. Seeking to EOF would pick the wrong frame for
    # overlong clips, and input seeking can change the phase of fps conversion.
    vf = (
        f"setpts=PTS-STARTPTS,fps={fps},tpad=stop_mode=clone:stop={count},"
        f"trim=start_frame={start}:end_frame={stop},"
        f"scale={w}:{h}:force_original_aspect_ratio=decrease,"
        f"pad={w}:{h}:(ow-iw)/2:(oh-ih)/2:black,setsar=1,format=yuv420p,"
        f"scale={width}:{height}:flags=area,format=yuv420p,extractplanes=y"
    )
    raw = subprocess.check_output(
        [
            "ffmpeg",
            "-nostdin",
            "-v",
            "error",
            "-threads",
            "3",
            "-i",
            path,
            "-map",
            "0:v:0",
            "-an",
            "-vf",
            vf,
            "-vsync",
            "0",
            "-f",
            "rawvideo",
            "-",
        ],
        stderr=subprocess.PIPE,
        timeout=15,
    )
    return (
        np.frombuffer(raw, np.uint8)
        .reshape(stop - start, height, width)
        .astype(np.float32)
    )


def _align(last, opening):
    """Fit only small, centered changes in scale. Never warp a face or blend shots."""
    # Match edges independently of exposure. Sample halfway between the two
    # scales so interpolation doesn't favor one side of the cut.
    edges = [
        gaussian_filter(y, 0.8) - gaussian_filter(y, 4) for y in (last, opening[0])
    ]
    if min(edge.std() for edge in edges) < 2:
        return None
    h, w = last.shape
    center = (np.array([h, w])[:, None] - 1) / 2
    grid = np.mgrid[8 : h - 8 : 3, 8 : w - 8 : 3].reshape(2, -1) - center

    def sample(image, scale):
        return map_coordinates(image, center + grid * scale[:, None], order=1)

    def error(zoom):
        scale = np.sqrt(1 + zoom)
        a, b = sample(edges[0], 1 / scale), sample(edges[1], scale)
        return float(np.mean((a - b) ** 2) / (np.mean(a**2 + b**2) + 1e-6))

    zero = np.zeros(2)
    initial = error(zero)
    fit = minimize(
        error,
        zero,
        method="Powell",
        bounds=[(-0.035, 0.035)] * 2,
        options={"xtol": 0.00005, "maxiter": 5},
    )
    # Search wider than the permitted correction so a large move cannot
    # masquerade as a small crop pinned against the search boundary.
    if np.max(np.abs(fit.x)) > 0.025:
        return None
    zoom = np.where(np.abs(fit.x) >= 0.0015, fit.x, zero)
    if error(zoom) > initial * 0.75:
        zoom = zero
    if error(zoom) > 0.04:
        return None

    # Crop the wider view on each axis. These are also the exact coordinates
    # used to measure luma differences, so a change of framing can't bias them.
    out_crop = 1 - 1 / (1 + np.maximum(zoom, 0))
    in_crop = np.maximum(-zoom, 0)
    before = sample(last, 1 - out_crop)
    after = np.array([sample(frame, 1 - in_crop) for frame in opening])
    delta = before - after[0]
    if abs(delta.mean()) > 7 or np.mean(abs(delta - delta.mean())) > 3.5:
        return None
    return out_crop, in_crop, before, after


def _framing(crop, count, fps, *, tail):
    if not crop.any():
        return []
    # Ease to the measured framing at the join and preserve the opposite
    # end of each take, even when several linked scenes follow one another.
    ramp = min(2 * fps, count - 1)
    progress = f"(on-{count - 1 - ramp})/{ramp}" if tail else f"1-on/{ramp}"
    ease = f"(0.5-0.5*cos(PI*clip({progress},0,1)))"
    x, y = f"W*{crop[1] / 2:.7f}*{ease}", f"H*{crop[0] / 2:.7f}*{ease}"
    enabled = f"gt(n,{count - 1 - ramp})" if tail else f"lt(n,{ramp})"
    return [
        f"perspective=eval=frame:interpolation=cubic:enable='{enabled}':"
        f"x0='{x}':y0='{y}':x1='W-{x}':y1='{y}':"
        f"x2='{x}':y2='H-{y}':x3='W-{x}':y3='H-{y}'"
    ]


def _brightness(before, after, count, fps, *, high_precision):
    """Match near-blacks, shadows and midtones, then let the new shot take over."""
    jump = float(np.mean(before - after[0]))
    if abs(jump) < 1 or np.sign(jump) * np.median(before - after[0]) < 0.75:
        return []
    direction = np.sign(jump)
    # A model can recover its exposure in just a couple of frames. Follow
    # that recovery, without reversing the grade or chasing later movement.
    levels = []
    limit = min(7, abs(jump) + 2)
    for frame in after:
        delta = (before - frame) * direction
        bands = (frame < 18, (frame >= 22) & (frame < 40), frame >= 45)
        values = np.array(
            [
                np.median(delta[mask]) if mask.mean() > 0.03 else np.median(delta)
                for mask in bands
            ]
        )
        values = np.clip(values, 0, limit)
        if levels:
            values = np.minimum(values, levels[0] + 1)
            values[levels[-1] == 0] = 0
        levels.append(values)

    fade = min(count - len(levels), round(1.5 * fps))
    end = levels[-1]
    for i in range(1, fade + 1):
        levels.append(end * (0.5 + 0.5 * math.cos(math.pi * i / fade)))

    # Work in quarter steps when zscale is present. Otherwise a single step
    # can produce another visible flash during the fade in a dark scene.
    unit = 4 if high_precision else 1
    filters = []
    start = 0
    rounded = np.rint(np.array(levels) * direction * unit).astype(int)
    for i, level in enumerate(rounded):
        if i + 1 < len(rounded) and np.array_equal(level, rounded[i + 1]):
            continue
        if level.any():
            a, b, c = level
            expr = (
                f"val+({a})+({b - a})*clip((val-{16 * unit})/{6 * unit},0,1)"
                f"+({c - b})*clip((val-{40 * unit})/{43 * unit},0,1)"
            )
            filters.append(
                f"lutyuv=y='clip(round({expr}),0,maxval)':enable='between(n,{start},{i})'"
            )
        start = i + 1
    if high_precision and filters:
        return [
            "zscale,format=yuv420p10le",
            *filters,
            "zscale=dither=ordered,format=yuv420p",
        ]
    return filters


def chain_filters(clips, counts, links, size, fps):
    """Return additional video filters per clip. Links are incoming clip indices."""
    filters = [[] for _ in clips]
    if not links or min(size) < 96:
        return filters
    try:
        available = subprocess.check_output(
            ["ffmpeg", "-hide_banner", "-filters"],
            stderr=subprocess.PIPE,
            timeout=5,
        )
    except (OSError, subprocess.SubprocessError):
        log.warning("Cannot check available chain filters, skipping matching")
        return filters
    for i in links:
        if min(counts[i - 1], counts[i]) < fps // 2:
            continue
        try:
            last = _sample(clips[i - 1], counts[i - 1], size, fps, tail=True)[0]
            head = _sample(clips[i], counts[i], size, fps, tail=False)
            match = _align(last, head)
            if match is None:
                continue
            outgoing, incoming, before, after = match
            if b" perspective " in available:
                filters[i - 1].extend(_framing(outgoing, counts[i - 1], fps, tail=True))
                filters[i].extend(_framing(incoming, counts[i], fps, tail=False))
            if b" lutyuv " in available:
                filters[i].extend(
                    _brightness(
                        before,
                        after,
                        counts[i],
                        fps,
                        high_precision=b" zscale " in available,
                    )
                )
        except (OSError, subprocess.SubprocessError, ValueError) as exc:
            log.warning("Skipping chain match before clip %d: %s", i + 1, exc)
    return filters
