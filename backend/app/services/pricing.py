"""Cost estimates per operation, in USD.

Pulled from VIDEO_MODELS / IMAGE_MODELS configs where possible; fixed defaults
for other operations. These are *estimates* applied at job-creation time —
actual provider invoices may vary slightly.
"""

from app.config import VIDEO_MODELS, IMAGE_MODELS


# Flat-rate operations
WHISPER_USD_PER_MIN = 0.006
SCRIBE_USD_PER_MIN = 0.008
DEMUCS_USD_PER_SEC = 0.0007
LLM_PLAN_FLAT_USD = 0.06            # Planning fallback; actual usage replaces this
LLM_EXPAND_FLAT_USD = 0.005         # Per-scene prompt expansion


def image_cost(model_key: str, reference_count: int = 0) -> tuple[float, str]:
    cfg = IMAGE_MODELS.get(model_key, {})
    price = cfg.get("price_per_image", 0.04) + reference_count * cfg.get("price_per_reference", 0.0)
    detail = f"{cfg.get('name', model_key)} · 1 image"
    if reference_count:
        detail += f" + {reference_count} image ref(s)"
    if cfg.get("billing") == "plan":
        return 0.0, f"{detail} · ChatGPT plan"
    return round(price, 6), f"{detail} (estimate)"


def video_cost(
    model_key: str,
    duration_seconds: int,
    resolution: str = "720p",
    with_audio: bool = False,
    *,
    input_images: int = 1,
) -> tuple[float, str]:
    cfg = VIDEO_MODELS.get(model_key, {})
    if cfg.get("requires_audio_input"):
        return video_cost_fal_frame_audio(model_key, duration_seconds, resolution)
    pricing = cfg.get("pricing") or {}
    res_pricing = pricing.get(resolution) or pricing.get("720p") or {}
    audio_key = "with_audio" if with_audio else "without_audio"
    rate = res_pricing.get(audio_key) or next(iter(res_pricing.values()), 0.05)
    per_image = cfg.get("input_image_price", 0)
    total = round(rate * duration_seconds + per_image * input_images, 4)
    name = cfg.get("name", model_key)
    suffix = " +audio" if with_audio else ""
    if per_image:
        suffix += f" + {input_images} input image(s) × ${per_image}"
    return total, f"{name} · {duration_seconds}s × ${rate}/s @ {resolution}{suffix} (estimate)"


def video_cost_fal_reference(
    model_key: str,
    duration_seconds: int,
    resolution: str = "720p",
) -> tuple[float, str]:
    """Estimate the fal song and image reference route at its own rate."""
    cfg = VIDEO_MODELS[model_key]
    table = cfg["audio_pricing"]
    rate = table.get(resolution) or next(iter(table.values()))
    total = round(rate * duration_seconds, 4)
    name = cfg.get("name", model_key)
    return total, f"{name} R2V (fal) · {duration_seconds}s × ${rate}/s @ {resolution} +audio (estimate)"


def video_cost_fal_frame_audio(
    model_key: str,
    duration_seconds: int,
    resolution: str = "720p",
) -> tuple[float, str]:
    """Cost for first-frame generation driven by a supplied song segment."""
    cfg = VIDEO_MODELS.get(model_key, {})
    table = cfg.get("audio_pricing") or {"720p": 0.10, "1080p": 0.15}
    rate = table.get(resolution) or next(iter(table.values()))
    if cfg.get("long_clip_after") and duration_seconds > cfg["long_clip_after"]:
        rate = round(rate * cfg["long_clip_multiplier"], 8)
    billed_seconds = max(duration_seconds, cfg.get("minimum_billable_seconds", 0))
    total = round(rate * billed_seconds, 4)
    name = cfg.get("name", model_key)
    minimum = " session minimum" if billed_seconds > duration_seconds else ""
    return total, f"{name} song sync (fal) · {billed_seconds}s{minimum} × ${rate}/s @ {resolution} (estimate)"


# Retained for callers of the previously Wan-only rate helper.
video_cost_fal_wan_audio = video_cost_fal_frame_audio


def transcription_cost(duration_seconds: float, method: str = "whisper") -> tuple[float, str]:
    minutes = duration_seconds / 60.0
    if method in ("scribe", "vocals"):
        cost = SCRIBE_USD_PER_MIN * minutes
        if method == "vocals":
            cost += DEMUCS_USD_PER_SEC * duration_seconds
        name = "Demucs + Scribe v2" if method == "vocals" else "Scribe v2"
        return round(cost, 4), f"{name} · {minutes:.2f} min (estimate)"
    if method == "openrouter":
        return round(WHISPER_USD_PER_MIN * minutes, 4), f"OpenRouter · {minutes:.2f} min (estimate)"
    total = round(WHISPER_USD_PER_MIN * minutes, 4)
    return total, f"Whisper Large V3 Turbo · {minutes:.1f}min × ${WHISPER_USD_PER_MIN}/min"


def llm_plan_cost() -> tuple[float, str]:
    return LLM_PLAN_FLAT_USD, "Scene plan (estimate; actual cost depends on selected model)"


def llm_expand_cost() -> tuple[float, str]:
    return LLM_EXPAND_FLAT_USD, "Prompt expansion (estimate; actual cost depends on selected model)"


LLM_THEME_FLAT_USD = 0.02       # Theme analysis ~3K total tokens
LLM_CHAR_SUGGEST_FLAT_USD = 0.04  # Character suggestion, count-dependent estimate


def theme_analysis_cost() -> tuple[float, str]:
    return LLM_THEME_FLAT_USD, "Song theme analysis (estimate)"


def character_suggest_cost(count: int = 3) -> tuple[float, str]:
    cost = round(LLM_CHAR_SUGGEST_FLAT_USD + 0.01 * count, 4)
    return cost, f"{count} character suggestions (estimate)"
