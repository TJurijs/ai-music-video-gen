from typing import Annotated
from pydantic import AfterValidator, ValidationInfo, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
import os
from app.services.local_credentials import ProviderSettings
from app.services import chatgpt

# Resolve project root: .../musicvideo/  (one level up from backend/)
_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
_BACKEND_DIR = os.path.dirname(_THIS_DIR)
_PROJECT_ROOT = os.path.dirname(_BACKEND_DIR)


class Settings(BaseSettings):
    zernio_api_key: str = ""
    openrouter_api_key: str = ""
    fal_api_key: str = ""
    storage_dir: str = os.path.join(_BACKEND_DIR, "storage")
    frontend_url: str = "http://localhost:3000"
    # Public base URL where the backend (and therefore /storage/*) is reachable
    # by the frontend / browser. Used to construct the absolute URLs we hand
    # back in API responses. Set via env var when deploying behind a proxy.
    public_base_url: str = "http://localhost:8010"
    default_video_model: str = "happywan"
    default_image_model: str = "nano-banana-3"
    default_llm_model: str = "google/gemini-3.5-flash-lite"

    @field_validator("default_image_model", "default_video_model", "default_llm_model")
    @classmethod
    def active_default(cls, value: str, info: ValidationInfo) -> str:
        """Ignore obsolete environment defaults without rewriting saved project choices."""
        fallback = cls.model_fields[info.field_name].default
        if info.field_name == "default_llm_model":
            try:
                return assistant_model_id(value)
            except ValueError:
                return fallback
        catalog = IMAGE_MODELS if info.field_name == "default_image_model" else VIDEO_MODELS
        model = catalog.get(value)
        if not model or model.get("available") is False or model.get("standard_unavailable_reason"):
            return fallback
        return value

    # Look for .env in: project root first, then backend/  (project root wins)
    model_config = SettingsConfigDict(
        env_file=(
            os.path.join(_PROJECT_ROOT, ".env"),
            os.path.join(_BACKEND_DIR, ".env"),
        ),
        env_file_encoding="utf-8",
        extra="ignore",
    )


MODEL_CATALOG_VERIFIED_AT = "2026-12-18"
DIRECTOR_MAX_SECONDS = 900

# New requests use only these connected modes. Render history stores its own
# model IDs, provider payloads and costs, so playback needs no catalog entry.
# See docs/MODEL_CATALOG.md for the selection and links to the providers.
_WIDE_ASPECTS = ["16:9", "9:16", "1:1", "4:3", "3:4", "21:9"]
_LANDSCAPE_PORTRAIT = ["16:9", "9:16"]


def _frame_rates(rates: dict[str, float]) -> dict:
    # The studio mixes in the original song at export.
    return {
        "resolutions": list(rates),
        "pricing": {res: {"with_audio": rate, "without_audio": rate} for res, rate in rates.items()},
    }


def _song_only(endpoint: str, mode: str, rates: dict[str, float]) -> dict:
    return {
        "provider": "fal", "model_id": endpoint, "fal_audio_model_id": endpoint,
        "audio_input_mode": mode, "requires_audio_input": True, "supports_audio_input": True,
        "audio_reference_support": "app", "supports_reference_images": False,
        "resolutions": list(rates), "audio_resolutions": list(rates), "audio_pricing": rates,
    }


def _happywan(*, prime: bool) -> dict:
    rates = ({"480p": 0.068, "720p": 0.14, "1080p": 0.28, "4K": 0.51} if prime
             else {"480p": 0.05, "720p": 0.10, "1080p": 0.20})
    return {
        "name": "HappyWan Prime" if prime else "HappyWan",
        "model_id": "alibaba/happywan-prime" if prime else "alibaba/happywan",
        "category": "general", "role": "Long shots and refs up to 4K" if prime else "Long shots and cast refs",
        "tier": "premium" if prime else "mid",
        "tagline": "Use frame targets or guide the cast and setting with references for up to 45 seconds",
        "durations": list(range(2, 46)), "max_duration": 45, "aspects": _WIDE_ASPECTS,
        **_frame_rates(rates),
        "supports_first_frame": True, "supports_last_frame": True,
        "supports_reference_images": True, "max_reference_images": 50,
        "supports_audio_input": True, "audio_reference_support": "app",
        "audio_input_mode": "wan_r2v",
        "fal_r2v_model_id": "alibaba/happy-wan/" + ("prime/" if prime else "") + "reference-to-video",
        "audio_resolutions": list(rates), "audio_pricing": rates,
        "audio_note": "The song guides movement through fal. Vocal timing can vary. The model chooses the framing.",
        "reference_note": "Choose frame targets or up to 50 reference images. In song mode the scene still counts as a reference.",
    }


def _kling_o3(variant: str, resolution: str, rate: float) -> dict:
    return {
        "name": f"Kling O3 {variant}", "provider": "fal",
        "model_id": f"fal-ai/kling-video/o3/{variant.lower()}/reference-to-video", "fal_kling_mode": "o3",
        "category": "references", "role": f"Character entrances · {resolution}", "tier": "mid",
        "tagline": "Bring a character into an established shot with a separate portrait",
        "durations": list(range(3, 16)), "max_duration": 15,
        "aspects": ["16:9", "9:16", "1:1"], **_frame_rates({resolution: rate}),
        "supports_first_frame": True, "supports_last_frame": True, "supports_reference_images": True,
        "reference_note": "Combine frames with individual images or multi-view Elements. Up to 4 inputs total, including at most 3 Elements.",
        "note": "One portrait works for a later entrance. Add extra views to create a character Element.",
    }


def _h3_short(*, turbo: bool) -> dict:
    endpoint = "minimax/h3-max-turbo/image-to-video" if turbo else "minimax/h3-max/image-to-video"
    rates = {"480p": 0.025, "768p": 0.04, "1080p": 0.08} if turbo else {"480p": 0.05, "768p": 0.08, "1080p": 0.16}
    return {
        "name": "H3 Max Turbo" if turbo else "H3 Max", "category": "performance",
        "role": "Singing with frame targets" if turbo else "Full model with frame targets",
        "tier": "cheap" if turbo else "premium",
        "tagline": "Drive a short performance with the song, a motion prompt and an optional last frame",
        **_song_only(endpoint, "h3_turbo" if turbo else "h3_max", rates),
        "supports_first_frame": True, "supports_last_frame": True,
        "supports_audio_end_frame": True, "frame_anchoring": "exact",
        "durations": list(range(2, 16)), "max_duration": 15, "aspects": _WIDE_ASPECTS,
        "audio_note": "The song excerpt drives the performance. Keep the singers visible in the opening frame.",
        "note": "1080p refines a 768p render. Check facial movement and vocal timing on a short test.",
    }


VIDEO_MODELS = {
    "grok-imagine-video-1.5-lite": {
        "name": "Grok Imagine Video 1.5 Lite", "model_id": "x-ai/grok-imagine-video-1.5-lite",
        "category": "general", "role": "Low-cost drafts", "tier": "cheap",
        "tagline": "Test motion from a single image, starting at one second",
        "durations": list(range(1, 16)), "max_duration": 15,
        "aspects": [*_WIDE_ASPECTS, "3:2", "2:3", "5:2"],
        **_frame_rates({"480p": 0.02, "720p": 0.03, "1080p": 0.14}),
        "input_image_price": 0.01,
        "supports_first_frame": True, "supports_last_frame": False, "supports_reference_images": False,
        "reference_note": "Put all visible characters in the first frame.",
        "note": "The 1080p option upscales 720p. Each input image adds $0.01.",
    },
    "grok-imagine-video-1.5": {
        "name": "Grok Imagine Video 1.5", "model_id": "x-ai/grok-imagine-video-1.5",
        "category": "general", "role": "Short shots with references", "tier": "mid",
        "tagline": "Compare against Lite with one still, or add an ending target",
        "durations": list(range(1, 16)), "max_duration": 15,
        "aspects": [*_WIDE_ASPECTS, "3:2", "2:3", "5:2"],
        **_frame_rates({"480p": 0.08, "720p": 0.14, "1080p": 0.25}),
        "input_image_price": 0.01, "max_reference_images": 14,
        "supports_first_frame": True, "supports_last_frame": True, "supports_reference_images": True,
        "reference_note": "Choose a first frame and optional last frame or up to 14 separate image references.",
        "note": "Each input image adds $0.01.",
    },
    "kling-o3-standard-fal": _kling_o3("Standard", "720p", 0.084),
    "kling-o3-pro-fal": _kling_o3("Pro", "1080p", 0.112),
    "happywan": _happywan(prime=False),
    "happywan-prime": _happywan(prime=True),
    "kling-v4-fal": {
        "name": "Kling 4", "model_id": "kling/v4/image-to-video", "provider": "fal", "fal_frame_mode": "kling4",
        "category": "general", "role": "Directed action", "tier": "premium",
        "tagline": "Direct camera and character movement with optional ending stills up to 4K",
        "durations": list(range(3, 31)), "max_duration": 30, "aspects": _WIDE_ASPECTS,
        **_frame_rates({"720p": 0.157, "1080p": 0.235, "4K": 0.549}),
        "frame_max_mb": 30, "frame_min_edge": 300,
        "supports_first_frame": True, "supports_last_frame": True, "supports_reference_images": False,
        "note": "Include the cast in the opening still. For separate portraits with a starting frame, choose Kling O3.",
    },
    "seedance-2.6": {
        "name": "Seedance 2.6", "model_id": "bytedance/seedance-2.6",
        "category": "general", "role": "Premium 4K and references", "tier": "premium",
        "tagline": "High-resolution shots with frame targets or cast and location references",
        "durations": list(range(4, 31)), "max_duration": 30, "aspects": _WIDE_ASPECTS,
        **_frame_rates({"720p": 0.25272, "1080p": 0.62208, "4K": 1.01088}),
        "supports_first_frame": True, "supports_last_frame": True, "supports_reference_images": True,
        "reference_note": "Use separate image references or a first frame with an optional last frame.",
        "note": "Token estimate for 16:9 at 24 fps. Exact dimensions and usage affect cost.",
    },
    "h3-max-turbo": _h3_short(turbo=True),
    "h3-max": _h3_short(turbo=False),
    "ltx-2.5-fast": {
        "name": "LTX 2.5 Fast", "category": "performance", "role": "Vocals up to 20 seconds", "tier": "mid",
        "tagline": "Direct gestures during longer sung phrases at 1080p",
        **_song_only("lightricks/ltx-2.5/audio-to-video/fast", "ltx_a2v", {"1080p": 0.13}),
        "durations": list(range(2, 21)), "max_duration": 20, "aspects": _LANDSCAPE_PORTRAIT,
        "supports_first_frame": True, "supports_last_frame": False,
        "audio_note": "Audio length sets video length. Use one opening image with the performers in frame.",
    },
    "ltx-2.5-pro": {
        "name": "LTX 2.5 Pro", "provider": "fal", "model_id": "lightricks/ltx-2.5/image-to-video/pro",
        "category": "performance", "role": "Short vocal exchanges", "tier": "premium",
        "tagline": "Try complex singing or speaker changes with a motion prompt and a clear opening still",
        "fal_frame_mode": "ltx_pro", "fal_audio_model_id": "lightricks/ltx-2.5/audio-to-video/pro",
        "durations": [6, 8, 10], "max_duration": 10, "aspects": _LANDSCAPE_PORTRAIT,
        **_frame_rates({"720p": 0.12, "1080p": 0.17}),
        "supports_first_frame": True, "supports_last_frame": True, "supports_reference_images": False,
        "audio_input_mode": "ltx_a2v", "supports_audio_input": True, "audio_reference_support": "app",
        "audio_durations": list(range(2, 11)), "audio_resolutions": ["1080p"], "audio_pricing": {"1080p": 0.17},
        "audio_note": "The song drives the performance for 2–10 seconds at 1080p.",
        "note": "Include the cast in the opening still. A closing frame is available only with song input off.",
    },
    "h3-max-director": {
        "name": "H3 Max Director", "category": "performance", "role": "Long takes · 60s minimum", "tier": "premium",
        "tagline": "Continuous performance with timed frame targets and the original song",
        **_song_only("minimax/h3-max/director", "h3_director", {"480p": 0.08, "768p": 0.08, "1080p": 0.16}),
        "supports_first_frame": True, "supports_last_frame": True,
        "supports_audio_end_frame": True, "frame_anchoring": "exact",
        "durations": list(range(5, DIRECTOR_MAX_SECONDS + 1)), "max_duration": DIRECTOR_MAX_SECONDS,
        "aspects": ["16:9", "9:16", "1:1"], "minimum_billable_seconds": 60,
        "audio_note": "fal bills at least 60 seconds per session, including for a short clip.",
    },
}
for _video in VIDEO_MODELS.values():
    _video["contract_verified_at"] = MODEL_CATALOG_VERIFIED_AT
    if not _video.get("supports_audio_input"):
        _video.update(supports_audio_input=False, audio_reference_support="none",
                      audio_note="The original song is added at assembly.")

FAL_FRAME_AUDIO_ROUTES = {
    "ltx_a2v": "ltx-a2v",
    "h3_turbo": "h3-max-turbo-audio",
    "h3_max": "h3-max-audio",
    "h3_director": "h3-director-audio",
}


def video_uses_audio_input(model_cfg: dict, audio_sync_enabled: bool = False) -> bool:
    """Whether this selection uses a connected song-driven provider route."""
    return bool(
        (audio_sync_enabled or model_cfg.get("requires_audio_input"))
        and model_cfg.get("supports_audio_input")
        and (model_cfg.get("fal_audio_model_id") or model_cfg.get("fal_r2v_model_id"))
    )


def video_durations(model_cfg: dict, audio_sync_enabled: bool = False) -> list[int]:
    """Return duration limits for the actual route, not another provider's model."""
    if video_uses_audio_input(model_cfg, audio_sync_enabled):
        return model_cfg.get("audio_durations") or model_cfg.get("durations") or []
    return model_cfg.get("durations") or []


# OpenRouter POST /images. Token prices are planning estimates.
# See tests/fixtures/openrouter_images_2026_12_18.json for provider limits.
IMAGE_MODELS = {
    "nano-banana-3": {
        "name": "Nano Banana 3",
        "model_id": "google/gemini-nano-banana-3",
        "route": "images", "resolution": "1K",
        "role": "Cast and location continuity",
        "max_reference_images": 14,
        "price_per_image": 0.04, "billing": "tokens",
        "note": "Compose a new shot from portraits and a setting. The 1K output costs $0.0336 before input and reasoning tokens.",
    },
    "flux-3.1-image": {
        "name": "FLUX 3.1 Image",
        "model_id": "black-forest-labs/flux-3-1-image",
        "route": "images", "resolution": "1K", "quality": "high",
        "role": "Fixed-price drafts",
        "max_reference_images": 10, "reference_min_edge": 256, "reference_max_pixels": 16777216,
        "price_per_image": 0.0225, "billing": "image",
        "note": "High quality at 1K. References are included. Each must be at least 256 px on both sides and at most 16,777,216 pixels.",
    },
    "gpt-image-2.6-sunburst": {
        "name": "GPT Image 2.6 Sunburst",
        "model_id": "openai/gpt-image-2.6-sunburst",
        "route": "images", "quality": "medium",
        "role": "Detailed edits and text",
        "max_reference_images": 16,
        "price_per_image": 0.04, "billing": "tokens",
        "note": "Preserve fine details across edits or include readable signs. Medium quality. Token costs vary with image dimensions and references.",
    },
}
for _image in IMAGE_MODELS.values():
    _image["provider"] = "openrouter"
    _image["supports_reference_images"] = bool(_image.get("max_reference_images"))
    _image["contract_verified_at"] = "2026-12-18"

IMAGE_MODELS[chatgpt.IMAGE_KEY] = {
    "name": "ChatGPT Images", "provider": "codex", "model_id": chatgpt.IMAGE_KEY,
    "route": "image-tool", "billing": "plan", "price_per_image": 0.0,
    "supports_reference_images": True, "max_reference_images": 8,
    "role": "Stills and portraits",
    "note": "Use your ChatGPT plan for one image with up to eight guides in Studio. "
            "The requested aspect ratio is guidance. Check the framing before animation.",
}

OPENROUTER_BASE = "https://openrouter.ai/api/v1"


# Planning, prompt expansion and song analysis. USD per million tokens.
LLM_MODELS = {
    key: {
        "name": name, "model_id": f"google/{key}", "role": role, "note": note,
        "tier": tier, "input_per_million": prompt, "output_per_million": completion,
    }
    for key, name, tier, prompt, completion, role, note in (
        ("gemini-3.5-flash-lite", "Gemini 3.5 Flash Lite", "cheap", 0.3, 2.5,
         "Quick drafts", "Low-cost first drafts, character suggestions and short revisions."),
        ("gemini-3.8-flash", "Gemini 3.8 Flash", "mid", 0.825, 4.125,
         "Scene planning", "Plan shots, refine prompts and develop visual continuations."),
        ("gemini-helium", "Gemini Helium", "premium", 1.5, 7.5,
         "Story and continuity", "Work through complex plots, timing and character continuity."),
    )
}


def assistant_model_id(value: str) -> str:
    """Accept an active catalog key or its exact provider ID for an explicit request."""
    if value.startswith("codex/"):
        chatgpt.parse_choice(value, chatgpt.saved())
        return value
    for key, model in LLM_MODELS.items():
        if value in (key, model["model_id"]):
            return model["model_id"]
    raise ValueError("Planning assistant unavailable. Choose a current assistant before continuing.")


AssistantModel = Annotated[str, AfterValidator(assistant_model_id)]

# Validate environment defaults only after all three catalogs are defined.
settings = Settings()
provider_settings = ProviderSettings(settings)
