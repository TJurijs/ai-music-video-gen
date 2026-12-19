from pydantic_settings import BaseSettings, SettingsConfigDict
import os
from datetime import date, datetime, timezone

# Resolve project root: .../musicvideo/  (one level up from backend/)
_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
_BACKEND_DIR = os.path.dirname(_THIS_DIR)
_PROJECT_ROOT = os.path.dirname(_BACKEND_DIR)


class Settings(BaseSettings):
    openrouter_api_key: str = ""
    suno_source: str = "sunoapi.org"
    suno_api_key: str = ""
    suno_api_base: str = "https://api.sunoapi.org"
    fal_api_key: str = ""
    heygen_api_key: str = ""
    storage_dir: str = os.path.join(_BACKEND_DIR, "storage")
    frontend_url: str = "http://localhost:3000"
    # Public base URL where the backend (and therefore /storage/*) is reachable
    # by the frontend / browser. Used to construct the absolute URLs we hand
    # back in API responses. Set via env var when deploying behind a proxy.
    public_base_url: str = "http://localhost:8010"
    default_video_model: str = "wan-3.0"
    default_image_model: str = "gemini-3.1-flash-image"
    default_llm_model: str = "google/gemini-3-flash-preview"

    # Look for .env in: project root first, then backend/  (project root wins)
    model_config = SettingsConfigDict(
        env_file=(
            os.path.join(_PROJECT_ROOT, ".env"),
            os.path.join(_BACKEND_DIR, ".env"),
        ),
        env_file_encoding="utf-8",
        extra="ignore",
    )


settings = Settings()

MODEL_CATALOG_VERIFIED_AT = "2026-12-18"
DIRECTOR_MAX_SECONDS = 900

# ---------------------------------------------------------------------------
# Video models — OpenRouter video models spanning price tiers.
# IDs and capabilities verified against GET /api/v1/videos/models on 2026-12-18.
# Sources and adapter limitations are recorded in docs/MODEL_CATALOG.md.
# Pricing comes from OpenRouter's pricing_skus and depends on resolution.
# The OpenRouter adapter sets `generate_audio=False` because the original
# song is muxed at assembly, so pricing.video_cost() uses without_audio.
# ---------------------------------------------------------------------------
VIDEO_MODELS = {
    "heygen-video-1": {
        "name": "HeyGen Video 1",
        "model_id": "heygen-video-1",
        "provider": "heygen",
        "tier": "cheap",
        "tagline": "Short takes with the original prompt, a first frame or a cast and song",
        "durations": list(range(5, 16)),
        "resolutions": ["480p", "768p"],
        "aspects": ["21:9", "16:9", "4:3", "1:1", "3:4", "9:16"],
        "supports_first_frame": True,
        "supports_last_frame": False,
        "supports_reference_images": True,
        "supports_audio_input": True,
        "audio_input_mode": "heygen_r2v",
        "audio_resolutions": ["480p", "768p"],
        "audio_reference_support": "app",
        "pricing": {
            "480p": {"with_audio": 0.02, "without_audio": 0.02},
            "768p": {"with_audio": 0.03, "without_audio": 0.03},
        },
        "reference_pricing": {"480p": 0.04, "768p": 0.06},
        "audio_pricing": {"480p": 0.04, "768p": 0.06},
        "max_duration": 15,
        "audio_note": "Sends the scene song slice and named characters' active portraits directly to HeyGen. Singing/lip-sync timing is experimental; assembly keeps the original song.",
        "reference_note": "First-frame mode uses the scene/chained image exactly. Character mode sends active portraits. Song mode sends portraits plus a scene image for composition, without an exact first-frame anchor.",
        "note": "This app disables prompt rewriting for control over the performance. That mode is limited to 15 seconds. Image and audio references add no input charge.",
    },
    "ltx-2.5-fast": {
        "name": "LTX 2.5 Fast",
        "provider": "fal",
        "model_id": "lightricks/ltx-2.5/audio-to-video/fast",
        "fal_audio_model_id": "lightricks/ltx-2.5/audio-to-video/fast",
        "audio_input_mode": "ltx_a2v",
        "requires_audio_input": True,
        "supports_audio_input": True,
        "tier": "mid",
        "tagline": "Song-driven scenes with first-frame continuity, up to 20 seconds",
        "durations": list(range(2, 21)),
        "audio_durations": list(range(2, 21)),
        # The fal A2V schema has no resolution selector: this endpoint is 1080p.
        "resolutions": ["1080p"],
        "audio_resolutions": ["1080p"],
        "aspects": ["16:9", "9:16"],
        "supports_first_frame": True,
        "supports_last_frame": False,
        "supports_reference_images": False,
        "pricing": {"1080p": {"with_audio": 0.13, "without_audio": 0.13}},
        "audio_pricing": {"1080p": 0.13},
        "max_duration": 20,
        "audio_reference_support": "app",
        "audio_note": "Always uses your scene's song segment through fal. Audio length sets video length; $0.13 per input-audio second at 1080p.",
        "reference_note": "Uses the scene still or previous clip's final frame as its first frame. Character identity comes from that image; separate portraits and target end frames are not accepted by this fal audio endpoint.",
        "note": "Audio is required. Supports landscape and portrait output. The app pads the final song segment with silence to preserve your chosen scene length.",
    },
    "h3-max": {
        "name": "H3 Max",
        "provider": "fal",
        "model_id": "minimax/h3-max/image-to-video",
        "fal_audio_model_id": "minimax/h3-max/image-to-video",
        "audio_input_mode": "h3_max",
        "requires_audio_input": True,
        "supports_audio_input": True,
        "supports_first_frame": True,
        "supports_last_frame": True,
        "supports_audio_end_frame": True,
        "frame_anchoring": "exact",
        "audio_reference_support": "app",
        "tier": "premium",
        "tagline": "Frame anchors with the scene's original song",
        "durations": list(range(2, 16)),
        "max_duration": 15,
        "resolutions": ["480p", "768p", "1080p"],
        "audio_resolutions": ["480p", "768p", "1080p"],
        "aspects": ["16:9", "9:16", "1:1", "4:3", "3:4", "21:9"],
        "audio_pricing": {"480p": 0.05, "768p": 0.08, "1080p": 0.16},
        "audio_note": "Sends the original song excerpt as target audio. Review singing sync and the closing frame after generation.",
    },
    "h3-max-director": {
        "name": "H3 Max Director",
        "provider": "fal",
        "model_id": "minimax/h3-max/director",
        "fal_audio_model_id": "minimax/h3-max/director",
        "audio_input_mode": "h3_director",
        "requires_audio_input": True,
        "supports_audio_input": True,
        "supports_first_frame": True,
        "supports_last_frame": True,
        "supports_audio_end_frame": True,
        "frame_anchoring": "exact",
        "audio_reference_support": "app",
        "tier": "premium",
        "tagline": "Streaming video with timed frame anchors and the original song",
        "durations": list(range(5, DIRECTOR_MAX_SECONDS + 1)),
        "max_duration": DIRECTOR_MAX_SECONDS,
        "resolutions": ["480p", "768p", "1080p"],
        "audio_resolutions": ["480p", "768p", "1080p"],
        "aspects": ["16:9", "9:16", "1:1"],
        "audio_pricing": {"480p": 0.08, "768p": 0.08, "1080p": 0.16},
        "minimum_billable_seconds": 60,
        "audio_note": "Streams the clip with the original song. fal bills at least 60 seconds per session.",
    },
    "seedance-2.5-fal": {
        "name": "Seedance 2.5 (fal)",
        "provider": "fal",
        "model_id": "bytedance/seedance-2.5/reference-to-video",
        "fal_audio_model_id": "bytedance/seedance-2.5/reference-to-video",
        "audio_input_mode": "seedance_25_frames",
        "requires_audio_input": True,
        "supports_audio_input": True,
        "supports_first_frame": True,
        "supports_last_frame": True,
        "supports_audio_end_frame": True,
        "frame_anchoring": "guided",
        "frame_max_mb": 30,
        "audio_reference_support": "app",
        "tier": "premium",
        "tagline": "Song reference with opening and closing stills as visual guidance",
        "durations": list(range(4, 31)),
        "max_duration": 30,
        "resolutions": ["480p", "720p", "1080p", "4k"],
        "audio_resolutions": ["480p", "720p", "1080p", "4k"],
        "aspects": ["16:9", "9:16", "1:1", "4:3", "3:4", "21:9"],
        # Published per-second estimates. fal bills generated video tokens.
        "audio_pricing": {"480p": 0.2205, "720p": 0.473, "1080p": 1.164, "4k": 1.84},
        "audio_note": "Sends the song excerpt and both available stills as references. The stills guide composition; the rendered joins can vary. Price depends on output tokens.",
    },
    "wan-3.0": {
        "name": "Wan 3.0",
        "model_id": "alibaba/wan-3.0",
        "supports_audio_input": True,
        "audio_input_mode": "wan_r2v",
        "fal_r2v_model_id": "alibaba/wan-3.0/reference-to-video",
        # The app sends the complete scene song slice; fal caps all reference
        # audio combined at 15s even though standard output can reach 30s.
        "audio_durations": list(range(2, 16)),
        "audio_resolutions": ["480p", "720p", "1080p"],
        "audio_aspects": ["16:9", "4:3", "1:1", "3:4", "9:16"],
        "audio_pricing": {"480p": 0.05, "720p": 0.10, "1080p": 0.20},
        "tier": "mid",
        "tagline": "Frame pairs or cast references up to 30s, song guidance up to 15s",
        "durations": list(range(2, 31)),
        "resolutions": ["480p", "720p", "1080p"],
        "aspects": ["16:9", "4:3", "1:1", "3:4", "9:16", "21:9"],
        "supports_first_frame": True,
        "supports_last_frame": True,
        "supports_reference_images": True,
        "pricing": {
            "480p": {"with_audio": 0.05, "without_audio": 0.05},
            "720p": {"with_audio": 0.10, "without_audio": 0.10},
            "1080p": {"with_audio": 0.20, "without_audio": 0.20},
        },
        "max_duration": 30,
        "audio_reference_support": "app",
        "audio_note": "Audio reference uses your scene's song segment through fal, with scene and character images as references. Supports 2–15s scenes in this mode. Precise singing/lip sync has not been tested live. Standard generation uses OpenRouter and supports 2–30s.",
        "reference_note": "OpenRouter accepts a first frame and optional last frame, or separate character images. The fal song route uses the scene still and cast as visual references.",
        "note": "Released August 2026. Use when a scene needs more than 15 seconds. Song audio is added during assembly.",
    },
    "seedance-2.5": {
        "name": "Seedance 2.5",
        "model_id": "bytedance/seedance-2.5",
        "tier": "premium",
        "tagline": "Longer 4–30 second scenes with first-frame or character guidance",
        "durations": list(range(4, 31)),
        "resolutions": ["480p", "720p", "1080p"],
        "aspects": ["16:9", "4:3", "1:1", "3:4", "9:16", "21:9"],
        "supports_first_frame": True,
        "supports_last_frame": True,
        "supports_reference_images": True,
        # $0.0000107/video token; estimated per second at 24 fps, 16:9.
        "pricing": {
            "480p": {"with_audio": 0.10280025, "without_audio": 0.10280025},
            "720p": {"with_audio": 0.23112, "without_audio": 0.23112},
            "1080p": {"with_audio": 0.56862, "without_audio": 0.56862},
        },
        "max_duration": 30,
        "audio_reference_support": "provider",
        "audio_note": "To send the song excerpt with guided opening and closing stills, choose Seedance 2.5 (fal).",
        "reference_note": "Choose frame continuity or separate character references. Frame inputs take priority when both are present.",
        "note": "Released August 2026. Longer clips through OpenRouter; the audio-sync toggle remains limited to the existing verified fal routes.",
    },
    "seedance-2.0-mini": {
        "name": "Seedance 2.0 Mini",
        "model_id": "bytedance/seedance-2.0-mini",
        "tier": "cheap",
        "tagline": "Lower-cost 480p and 720p Seedance drafts",
        "durations": list(range(4, 16)),
        "resolutions": ["480p", "720p"],
        "aspects": ["1:1", "3:4", "9:16", "4:3", "16:9", "21:9", "9:21"],
        "supports_first_frame": True,
        "supports_last_frame": True,
        "supports_reference_images": True,
        # $0.0000035/video token; estimated per second at 24 fps, 16:9.
        "pricing": {
            "480p": {"with_audio": 0.03362625, "without_audio": 0.03362625},
            "720p": {"with_audio": 0.0756, "without_audio": 0.0756},
        },
        "max_duration": 15,
        "audio_reference_support": "provider",
        "audio_note": "The provider accepts audio references, but this app has not connected that route for Mini.",
        "reference_note": "Choose frame continuity or separate character references. Frame inputs take priority when both are present.",
        "note": "Released August 2026. A lower-cost draft route than Seedance 2.0 Fast, with up to 15-second clips.",
    },
    "hailuo-3-max": {
        "name": "MiniMax H3 Max",
        "model_id": "minimax/hailuo-3-max",
        "tier": "cheap",
        "tagline": "Silent 5–15 second scenes at 480p or 768p",
        "durations": list(range(5, 16)),
        "resolutions": ["480p", "768p"],
        "aspects": ["21:9", "16:9", "4:3", "1:1", "3:4", "9:16"],
        "supports_first_frame": True,
        "supports_last_frame": True,
        "supports_reference_images": False,
        "pricing": {
            "480p": {"with_audio": 0.05, "without_audio": 0.05},
            "768p": {"with_audio": 0.08, "without_audio": 0.08},
        },
        "max_duration": 15,
        "audio_reference_support": "none",
        "audio_note": "Silent video; the original song is added during assembly.",
        "reference_note": "Use a first frame and optional last frame. Include visible characters in the stills.",
        "note": "Released September 2026. This route uses 768p, not 720p, for its higher-resolution output.",
    },
    "runway-gen-4.5": {
        "name": "Runway Gen-4.5",
        "model_id": "runway/gen-4.5",
        "tier": "mid",
        "tagline": "Short cinematic shots with a first-frame anchor",
        "durations": list(range(2, 11)),
        "resolutions": ["720p"],
        "aspects": ["16:9", "9:16"],
        "supports_first_frame": True,
        "supports_last_frame": False,
        "supports_reference_images": False,
        "pricing": {
            "720p": {"with_audio": 0.12, "without_audio": 0.12},
        },
        "max_duration": 10,
        "audio_reference_support": "none",
        "audio_note": "Silent video; the original song is added during assembly.",
        "reference_note": "First-frame animation only. Last-frame targets and separate character references are unavailable.",
        "note": "Added to OpenRouter July 2026. Landscape or portrait clips from 2 to 10 seconds.",
    },
    "seedance-1.5-pro": {
        "available": False,
        "unavailable_reason": "Seedance 1.5 Pro is no longer listed by OpenRouter. Choose Seedance 2.0 Mini to draft a new version.",
        "name": "Seedance 1.5 Pro (Debug)",
        "model_id": "bytedance/seedance-1-5-pro",
        # Retained only to identify saved shots and billed jobs.
        "tier": "debug",
        "tagline": "Pipeline testing — pennies per clip",
        "durations": list(range(4, 13)),  # 4 through 12
        "resolutions": ["480p", "720p", "1080p"],
        "aspects": ["1:1", "3:4", "9:16", "9:21", "4:3", "16:9", "21:9"],
        "supports_first_frame": True,
        "supports_last_frame": True,
        "supports_reference_images": True,
        # Token-priced at $0.0000024/token (audio included in token count).
        # Formula: (height × width × duration × 24) / 1024 tokens.
        # 480p(854×480)=9607.5 t/s, 720p(1280×720)=21600 t/s, 1080p(1920×1080)=48600 t/s.
        "pricing": {
            "480p":  {"with_audio": 0.023, "without_audio": 0.012},
            "720p":  {"with_audio": 0.052, "without_audio": 0.026},
            "1080p": {"with_audio": 0.117, "without_audio": 0.058},
        },
        "max_duration": 12,
        "audio_reference_support": "none",
        "audio_note": "Generates synchronized dialogue/audio, but cannot follow an uploaded song segment.",
        "face_guardrail": "high",
        "face_guardrail_note": "Photoreal portrait inputs are frequently rejected in this app.",
        "reference_note": "Character refs are supported, but frame mode and character-reference mode cannot be combined.",
        "note": "Budget draft option. Use 480p × 4s for pipeline tests (~$0.05/clip). Portrait references remain subject to provider moderation.",
    },
    "veo-3.1-lite": {
        "name": "Veo 3.1 Lite",
        "model_id": "google/veo-3.1-lite",
        "tier": "cheap",
        "tagline": "Best for drafting and iteration",
        "durations": [4, 6, 8],
        "resolutions": ["720p", "1080p"],
        "aspects": ["16:9", "9:16"],
        "supports_first_frame": True,
        "supports_last_frame": True,
        # Veo enforces a hard choice: `first_frame` OR `input_references`,
        # not both. Our pipeline always sends `first_frame` (the scene's
        # planned still or chained last frame), so refs get silently
        # dropped. Identity must come from `first_frame` alone.
        "supports_reference_images": False,
        # Resolution × audio price matrix ($/s)
        "pricing": {
            "720p":  {"with_audio": 0.05, "without_audio": 0.03},
            "1080p": {"with_audio": 0.08, "without_audio": 0.05},
        },
        "max_duration": 8,
        "audio_reference_support": "none",
        "audio_note": "Can generate native audio, but does not accept uploaded reference audio.",
        "face_guardrail": "high",
        "face_guardrail_note": "Explicit adult-only person generation; children and some recognizable people are restricted.",
        "reference_note": "Stable route uses exact frame conditioning; separate character references are unavailable.",
        "note": "Veo quality at draft pricing. Use to iterate before paying for the full model.",
    },
    "seedance-2.0": {
        "name": "Seedance 2.0",
        "model_id": "bytedance/seedance-2.0",
        # fal app slug — note the path uses `/fast/` and `/reference-to-video`
        # as SEPARATE segments after the app id. Don't collapse to
        # `seedance-2.0-fast/...` (that 404s with "Application not found").
        "fal_r2v_model_id": "bytedance/seedance-2.0/reference-to-video",
        # fal R2V has no 9:21 option (unlike the OpenRouter frame route).
        "audio_aspects": ["21:9", "16:9", "4:3", "1:1", "3:4", "9:16"],
        # When True, the user can flip audio_sync_enabled on this scene to
        # route video gen through fal's reference-to-video endpoint (with
        # the scene's audio slice + character refs, no first_frame).
        "supports_audio_input": True,
        "tier": "cheap",
        "tagline": "Strong character consistency, all 7 aspect ratios",
        "durations": list(range(4, 16)),  # 4 through 15
        "resolutions": ["480p", "720p", "1080p", "4K"],
        # The fal reference-audio route is billed separately. Its API spells 4K as 4k.
        "audio_resolutions": ["480p", "720p", "1080p", "4K"],
        "audio_pricing": {
            "480p": 0.134505,
            "720p": 0.3024,
            "1080p": 0.6804,
            "4K": 1.5552,
        },
        "aspects": ["1:1", "3:4", "9:16", "4:3", "16:9", "21:9", "9:21"],
        "supports_first_frame": True,
        "supports_last_frame": True,
        "supports_reference_images": True,
        # Resolution-specific token rates verified 2026-09-17; estimates use 16:9.
        # Formula: (height × width × duration × 24) / 1024 tokens.
        # 1080p now costs $0.0000077/token; 4K costs $0.000004/token.
        "pricing": {
            "480p":  {"with_audio": 0.0672525, "without_audio": 0.0672525},
            "720p":  {"with_audio": 0.1512, "without_audio": 0.1512},
            "1080p": {"with_audio": 0.37422, "without_audio": 0.37422},
            "4K":    {"with_audio": 0.7776, "without_audio": 0.7776},
        },
        "max_duration": 15,
        "audio_reference_support": "app",
        "audio_note": "App can route through fal with the scene audio plus character references; exact frame anchors are skipped.",
        "face_guardrail": "high",
        "face_guardrail_note": "Strict with recognizable photoreal portrait references.",
        "reference_note": "Choose frame continuity or character references. OpenRouter gives frame images priority when both are sent.",
        "note": "The provider may reject photorealistic portraits. Review one test scene before batching.",
    },
    "seedance-2.0-fast": {
        "name": "Seedance 2.0 Fast",
        "model_id": "bytedance/seedance-2.0-fast",
        # fal slug: the model lives under the 2.0 app namespace with /fast/
        # as a sub-segment, NOT as `seedance-2.0-fast` (that 404s).
        "fal_r2v_model_id": "bytedance/seedance-2.0/fast/reference-to-video",
        "audio_aspects": ["21:9", "16:9", "4:3", "1:1", "3:4", "9:16"],
        "supports_audio_input": True,
        "tier": "cheap",
        "tagline": "Lower-cost Seedance drafts up to 15 seconds",
        "durations": list(range(4, 16)),  # 4 through 15
        "resolutions": ["480p", "720p"],
        "audio_resolutions": ["480p", "720p"],
        "audio_pricing": {
            "480p": 0.107604,
            "720p": 0.24192,
        },
        "aspects": ["1:1", "3:4", "9:16", "4:3", "16:9", "21:9", "9:21"],
        "supports_first_frame": True,
        "supports_last_frame": True,
        "supports_reference_images": True,
        # Token-priced at $0.0000056/token (verified 2026-12-18).
        # Formula: (height × width × duration × 24) / 1024 tokens.
        "pricing": {
            "480p": {"with_audio": 0.053802, "without_audio": 0.053802},
            "720p": {"with_audio": 0.12096, "without_audio": 0.12096},
        },
        "max_duration": 15,
        "audio_reference_support": "app",
        "audio_note": "App can route through fal with the scene audio plus character references; exact frame anchors are skipped.",
        "face_guardrail": "high",
        "face_guardrail_note": "Strict with recognizable photoreal portrait references.",
        "reference_note": "Choose frame continuity or character references. OpenRouter gives frame images priority when both are sent.",
        "note": "Faster, cheaper Seedance 2.0 variant. Up to 720p / 15s. Use for iteration; choose full Seedance 2.0 for higher-resolution finals.",
    },
    "kling-v3.0-pro": {
        "available": False,
        "unavailable_reason": "OpenRouter no longer lists Kling 3.0 Pro. Choose Kling 3.0 Pro on fal or Wan 3.0 on OpenRouter.",
        "name": "Kling 3.0 Pro",
        "model_id": "kwaivgi/kling-v3.0-pro",
        "tier": "mid",
        "tagline": "Flexible 3–15 second scenes with frame continuity",
        "durations": list(range(3, 16)),  # 3 through 15
        "resolutions": ["720p"],
        "aspects": ["16:9", "9:16", "1:1"],
        "supports_first_frame": True,
        "supports_last_frame": True,
        # Kling has a "Bind Subject" feature in its native UI, but OpenRouter
        # does NOT forward `input_references` to Kling — they're silently
        # dropped. So on the OpenRouter route, character identity must come
        # ENTIRELY from `first_frame`. If face isn't visible there, Kling
        # improvises.
        "supports_reference_images": False,
        "pricing": {
            "720p": {"with_audio": 0.168, "without_audio": 0.112},
        },
        "max_duration": 15,
        "audio_reference_support": "none",
        "audio_note": "Can generate native audio, but cannot follow an uploaded song segment through OpenRouter.",
        "face_guardrail": "low",
        "face_guardrail_note": "Comparatively permissive with adult photoreal faces in this app; normal safety policy still applies.",
        "reference_note": "OpenRouter supports exact first/last frames but does not forward Kling's separate subject binding.",
        "note": "Flexible 3–15s scenes with exact first/last frame guidance. Character identity comes from the scene still; portrait inputs remain subject to provider moderation.",
    },
    "veo-3.1": {
        "name": "Veo 3.1 (Premium)",
        "model_id": "google/veo-3.1",
        "tier": "premium",
        "tagline": "Hero shots — 4K available",
        "durations": [4, 6, 8],
        "resolutions": ["720p", "1080p", "4K"],
        "aspects": ["16:9", "9:16"],
        "supports_first_frame": True,
        "supports_last_frame": True,
        # Same Veo constraint as the Lite variant: `first_frame` xor
        # `input_references`. We always send first_frame so refs get
        # dropped on this route. Identity = first_frame alone.
        "supports_reference_images": False,
        "pricing": {
            "720p":  {"with_audio": 0.40, "without_audio": 0.20},
            "1080p": {"with_audio": 0.40, "without_audio": 0.20},
            "4K":    {"with_audio": 0.60, "without_audio": 0.40},
        },
        "max_duration": 8,
        "audio_reference_support": "none",
        "audio_note": "Can generate native audio, but does not accept uploaded reference audio.",
        "face_guardrail": "high",
        "face_guardrail_note": "Explicit adult-only person generation; children and some recognizable people are restricted.",
        "reference_note": "Stable route uses exact frame conditioning; separate character references are unavailable.",
        "note": "Use for high-resolution short shots. The provider reviews portrait inputs and can reject a request.",
    },
    "kling-v3.0-std": {
        "available": False,
        "unavailable_reason": "OpenRouter no longer lists Kling 3.0 Standard. Choose Kling 3.0 Standard on fal or Wan 3.0 on OpenRouter.",
        "name": "Kling 3.0 Standard",
        "model_id": "kwaivgi/kling-v3.0-std",
        "tier": "cheap",
        "tagline": "Lower-cost Kling scenes with frame continuity",
        "durations": list(range(3, 16)),  # 3 through 15
        "resolutions": ["720p"],
        "aspects": ["16:9", "9:16", "1:1"],
        "supports_first_frame": True,
        "supports_last_frame": True,
        # Same as Kling Pro: OpenRouter doesn't forward `input_references`
        # to the Kling API. Identity comes from `first_frame` only.
        "supports_reference_images": False,
        # OpenRouter verified 2026-06-19: $0.084/s without audio, $0.126/s with audio.
        "pricing": {
            "720p": {"with_audio": 0.126, "without_audio": 0.084},
        },
        "max_duration": 15,
        "audio_reference_support": "none",
        "audio_note": "Can generate native audio, but cannot follow an uploaded song segment through OpenRouter.",
        "face_guardrail": "low",
        "face_guardrail_note": "Comparatively permissive with adult photoreal faces in this app; normal safety policy still applies.",
        "reference_note": "OpenRouter supports exact first/last frames but does not forward Kling's separate subject binding.",
        "note": "Lower-cost Kling with exact first/last frame guidance. Character identity comes from the scene still; portrait inputs remain subject to provider moderation.",
    },
    "grok-imagine-video-1.5": {
        "name": "Grok Imagine Video 1.5",
        "model_id": "x-ai/grok-imagine-video-1.5",
        "tier": "mid",
        "tagline": "Short transitions with two frames or separate image references",
        "durations": list(range(1, 16)),
        "resolutions": ["480p", "720p", "1080p"],
        "aspects": ["16:9", "9:16", "1:1", "4:3", "3:4", "3:2", "2:3", "21:9", "5:2"],
        "supports_first_frame": True,
        "supports_last_frame": True,
        "supports_reference_images": True,
        "max_reference_images": 14,
        "input_image_price": 0.01,
        "pricing": {
            "480p":  {"with_audio": 0.080, "without_audio": 0.080},
            "720p":  {"with_audio": 0.140, "without_audio": 0.140},
            "1080p": {"with_audio": 0.250, "without_audio": 0.250},
        },
        "max_duration": 15,
        "audio_reference_support": "none",
        "audio_note": "Can create synchronized sound, but 1.5 does not accept uploaded reference audio.",
        "face_guardrail": "medium",
        "face_guardrail_note": "Realistic people are supported with active safety moderation and mandatory provenance watermarking.",
        "reference_note": "Choose a first frame and optional last frame, or guide the shot with up to 14 separate reference images.",
        "note": "OpenRouter uses either frames or reference images. Each input image adds $0.01.",
    },
    "wan-2.7": {
        # Keep the original key for saved scenes. Changing it into an audio-only
        # default would silently upload a song for a legacy silent scene.
        "standard_unavailable_reason": "OpenRouter no longer lists Wan 2.7. Choose Wan 3.0 for silent video or select Wan 2.7 on fal with a song.",
        "name": "Wan 2.7",
        "model_id": "alibaba/wan-2.7",
        # fal's Wan I2V endpoint accepts an exact first frame plus a driving
        # audio_url. Retain the former OpenRouter limits for saved settings.
        "fal_audio_model_id": "fal-ai/wan/v2.7/image-to-video",
        "audio_input_mode": "wan_i2v",
        "supports_audio_end_frame": True,
        "audio_durations": list(range(2, 16)),
        "supports_audio_input": True,
        "tier": "mid",
        "tagline": "Multimodal all-rounder with character and audio guidance",
        "durations": list(range(2, 11)),
        "resolutions": ["720p", "1080p"],
        "audio_resolutions": ["720p", "1080p"],
        "audio_pricing": {
            "720p": 0.10,
            "1080p": 0.15,
        },
        "aspects": ["16:9", "9:16", "1:1", "4:3", "3:4"],
        "supports_first_frame": True,
        "supports_last_frame": True,
        "supports_reference_images": True,
        "pricing": {
            "720p":  {"with_audio": 0.100, "without_audio": 0.100},
            "1080p": {"with_audio": 0.100, "without_audio": 0.100},
        },
        "max_duration": 10,
        "audio_reference_support": "app",
        "audio_note": "Song sync through fal supports 2–15 seconds with the scene song excerpt, an exact first frame and an optional last-frame target. $0.10/s at 720p or $0.15/s at 1080p. The standard OpenRouter route supports 2–10 seconds.",
        "face_guardrail": "medium",
        "face_guardrail_note": "Realistic people are supported; identity/deepfake moderation should still be expected.",
        "reference_note": "Supports multiple character references or exact first/last frames, but OpenRouter treats them as mutually exclusive modes.",
        "note": "Audio mode uses fal Wan I2V. Character-reference mode remains a separate OpenRouter route and cannot be combined with driving audio.",
    },
    "veo-3.1-fast": {
        "name": "Veo 3.1 Fast",
        "model_id": "google/veo-3.1-fast",
        "tier": "mid",
        "tagline": "Veo quality at a practical production price",
        "durations": [4, 6, 8],
        "resolutions": ["720p", "1080p", "4K"],
        "aspects": ["16:9", "9:16"],
        "supports_first_frame": True,
        "supports_last_frame": True,
        "supports_reference_images": False,
        "pricing": {
            "720p":  {"with_audio": 0.100, "without_audio": 0.080},
            "1080p": {"with_audio": 0.120, "without_audio": 0.100},
            "4K":    {"with_audio": 0.300, "without_audio": 0.250},
        },
        "max_duration": 8,
        "audio_reference_support": "none",
        "audio_note": "Can generate native audio, but does not accept uploaded reference audio.",
        "face_guardrail": "high",
        "face_guardrail_note": "Explicit adult-only person generation; children and some recognizable people are restricted.",
        "reference_note": "Supports exact first/last frames; separate character-reference mode is unavailable on the stable route.",
        "note": "Strong default for polished shots when Veo Lite is not enough and full Veo is too expensive.",
    },
    "hailuo-2.3": {
        "name": "Hailuo 2.3",
        "model_id": "minimax/hailuo-2.3",
        "tier": "cheap",
        "tagline": "Affordable 1080p motion and facial expression specialist",
        "durations": [6, 10],
        "resolutions": ["1080p"],
        "aspects": ["16:9"],
        "supports_first_frame": True,
        "supports_last_frame": False,
        "supports_reference_images": False,
        "pricing": {
            "1080p": {"with_audio": 0.0817, "without_audio": 0.0817},
        },
        "max_duration": 10,
        "audio_reference_support": "none",
        "audio_note": "This OpenRouter model produces silent video and accepts no reference audio.",
        "face_guardrail": "medium",
        "face_guardrail_note": "People are supported, but MiniMax does not publish a detailed real-face acceptance matrix.",
        "reference_note": "OpenRouter exposes first-frame animation only for this model; no last-frame or separate character refs.",
        "note": "OpenRouter advertises 6s and 10s at 1080p; validate 10s before a large batch.",
    },
}


def _per_second_rates(rates: dict[str, float]) -> dict[str, dict[str, float]]:
    """Rates for video SKUs with no optional audio surcharge."""
    return {res: {"with_audio": rate, "without_audio": rate} for res, rate in rates.items()}


# HappyWan uses the OpenRouter frame/reference transport and fal's separate
# song-reference endpoint. We send no input video and never request HDR.
for _prime in (False, True):
    _key = "happywan-prime" if _prime else "happywan"
    _rates = ({"480p": 0.068, "720p": 0.14, "1080p": 0.28, "4K": 0.51} if _prime
              else {"480p": 0.05, "720p": 0.10, "1080p": 0.20})
    VIDEO_MODELS[_key] = {
        "name": "HappyWan Prime" if _prime else "HappyWan",
        "model_id": f"alibaba/{_key}",
        "tier": "premium" if _prime else "mid",
        "tagline": ("Faster long takes up to 45s with 4K output" if _prime
                    else "Long takes up to 45s with frames or a cast and song"),
        "durations": list(range(2, 46)), "max_duration": 45,
        "aspects": ["16:9", "9:16", "1:1", "4:3", "3:4", "21:9"],
        "resolutions": list(_rates), "pricing": _per_second_rates(_rates),
        "supports_first_frame": True, "supports_last_frame": True,
        "supports_reference_images": True, "max_reference_images": 50,
        "supports_audio_input": True, "audio_reference_support": "app",
        "audio_input_mode": "wan_r2v",
        "fal_r2v_model_id": "alibaba/happy-wan/" + ("prime/" if _prime else "") + "reference-to-video",
        "audio_resolutions": list(_rates), "audio_pricing": _rates,
        "audio_note": "fal takes one song excerpt up to 45 seconds. The scene image and cast guide composition and appearance. Vocal timing can vary.",
        "reference_note": "Choose first and last frames or up to 50 image references. The song route counts the scene still as one of those references.",
        "note": "The price estimate uses published standard rates before temporary discounts.",
    }

# At 16:9 and 24 fps the Seedance estimates use 9,607.5, 21,600,
# 48,600 and 194,400 tokens/second for 480p through 4K respectively.
for _key, _name, _rates in (
    ("seedance-2.5-flash", "Seedance 2.5 Flash", {"480p": 0.0672525, "720p": 0.1512}),
    ("seedance-2.6", "Seedance 2.6", {"720p": 0.25272, "1080p": 0.62208, "4K": 1.01088}),
):
    VIDEO_MODELS[_key] = {
        "name": _name, "model_id": f"bytedance/{_key}",
        "tier": "premium" if "4K" in _rates else "cheap",
        "tagline": ("High-resolution takes up to 30s with frame pairs or cast references"
                    if "4K" in _rates else "Draft 4–30s takes with frame pairs or cast references"),
        "durations": list(range(4, 31)), "max_duration": 30,
        "aspects": ["16:9", "9:16", "1:1", "4:3", "3:4", "21:9"],
        "resolutions": list(_rates), "pricing": _per_second_rates(_rates),
        "supports_first_frame": True, "supports_last_frame": True,
        "supports_reference_images": True, "audio_reference_support": "provider",
        "audio_note": "The app adds the song at assembly. Choose a song-enabled route to guide movement with audio.",
        "reference_note": "Choose separate image references or a first frame with an optional last frame.",
        "note": "Token-based estimate for 16:9 at 24 fps. Exact dimensions and usage affect cost.",
    }

VIDEO_MODELS["grok-imagine-video-1.5-lite"] = {
    "name": "Grok Imagine Video 1.5 Lite",
    "model_id": "x-ai/grok-imagine-video-1.5-lite",
    "tier": "cheap", "tagline": "Fast drafts from a single frame, starting at one second",
    "durations": list(range(1, 16)), "max_duration": 15,
    "aspects": ["16:9", "9:16", "1:1", "4:3", "3:4", "3:2", "2:3", "21:9", "5:2"],
    "resolutions": ["480p", "720p", "1080p"],
    "pricing": _per_second_rates({"480p": 0.02, "720p": 0.03, "1080p": 0.14}),
    "input_image_price": 0.01,
    "supports_first_frame": True, "supports_last_frame": False, "supports_reference_images": False,
    "audio_reference_support": "none",
    "audio_note": "The song is added at assembly.",
    "reference_note": "Put all visible characters in the first frame. Use full Grok 1.5 for last frames or separate image references.",
    "note": "The 1080p option upscales 720p. Each input image adds $0.01.",
}

# Keep the active fal adapter separate from the retired OpenRouter key.
# Older audio-enabled scenes can still use their original fal route.
VIDEO_MODELS["wan-2.7-fal"] = {
    "name": "Wan 2.7 · fal",
    "provider": "fal", "model_id": "fal-ai/wan/v2.7/image-to-video",
    "fal_audio_model_id": "fal-ai/wan/v2.7/image-to-video",
    "audio_input_mode": "wan_i2v", "requires_audio_input": True,
    "supports_audio_input": True, "supports_audio_end_frame": True,
    "supports_first_frame": True, "supports_last_frame": True, "supports_reference_images": False,
    "durations": list(range(2, 16)), "max_duration": 15,
    "resolutions": ["720p", "1080p"], "audio_resolutions": ["720p", "1080p"],
    "aspects": ["16:9", "9:16", "1:1", "4:3", "3:4"],
    "pricing": _per_second_rates({"720p": 0.10, "1080p": 0.15}),
    "audio_pricing": {"720p": 0.10, "1080p": 0.15}, "audio_reference_support": "app",
    "tier": "mid", "tagline": "Drive a short performance with a song and first and last frames",
    "audio_note": "The scene's song excerpt drives motion for 2–15 seconds. Check singing timing after generation.",
    "reference_note": "Begin with a still or previous final frame. Add an optional last-frame target. Include the cast in the stills.",
}


# Additional endpoint-specific video routes. Keep all paid variants opt-in.
_WIDE_ASPECTS = ["16:9", "9:16", "1:1", "4:3", "3:4", "21:9"]

for _key, _name, _min, _max, _rates, _pair, _why in (
    ("wan-3.0-prime", "Wan 3.0 Prime", 2, 30, {"480p": 0.068, "720p": 0.14, "1080p": 0.28}, True,
     "Fast Wan variant for frame-to-frame clips up to 30s"),
    ("happyhorse-1.1", "HappyHorse 1.1", 3, 15, {"720p": 0.0988, "1080p": 0.1278}, False,
     "Animate a still or compose a short shot from reference images"),
):
    VIDEO_MODELS[_key] = {
        "name": _name, "model_id": f"alibaba/{_key}", "tier": "mid", "tagline": _why,
        "durations": list(range(_min, _max + 1)), "max_duration": _max,
        "resolutions": list(_rates), "pricing": _per_second_rates(_rates),
        "aspects": _WIDE_ASPECTS, "supports_first_frame": True, "supports_last_frame": _pair,
        "supports_reference_images": not _pair, "audio_reference_support": "none",
        "audio_note": "The studio uses the original song at assembly. This route sends no audio.",
    }

# fal image-to-video endpoints, each with a distinct schema. No Elements,
# loose images or uploaded song in these modes. Output audio is discarded.
for _key, _name, _id, _mode, _lengths, _rates, _end, _why in (
    ("kling-v4-fal", "Kling 4", "kling/v4/image-to-video", "kling4", range(3, 31),
     {"720p": 0.157, "1080p": 0.235, "4K": 0.549}, True, "First and last frames for long shots up to 30s in SDR"),
    ("kling-v4-flash-fal", "Kling 4 Flash", "kling/v4/flash/image-to-video", "kling4_flash", range(3, 21),
     {"720p": 0.094}, False, "Quick 720p motion drafts from a single still"),
    ("gemini-omni-1.2-flash", "Gemini Omni 1.2 Flash", "google/gemini-omni-flash/v1.2/image-to-video", "omni", range(3, 16),
     {"360p": 0.0273, "720p": 0.0819, "1080p": 0.1229, "4K": 0.2457}, True, "360p to 4K animation, up to 15s or 10s with a last frame"),
    ("flux-3.1-video", "FLUX 3.1 Video", "blackforestlabs/flux-3.1/image-to-video", "flux31", range(5, 21),
     {"720p": 0.12, "1080p": 0.22, "1440p": 0.28, "4K": 0.41}, False, "Animate a single still for 5–20s up to 4K"),
    ("ltx-2.5-pro", "LTX 2.5 Pro", "lightricks/ltx-2.5/image-to-video/pro", "ltx_pro", [6, 8, 10],
     {"720p": 0.12, "1080p": 0.17}, True, "Animate a first frame with the song or an optional closing frame"),
):
    VIDEO_MODELS[_key] = {
        "name": _name, "model_id": _id, "provider": "fal", "fal_frame_mode": _mode,
        "tagline": _why, "tier": "cheap" if _mode == "kling4_flash" else "mid",
        "durations": list(_lengths), "max_duration": max(_lengths),
        "resolutions": list(_rates), "pricing": _per_second_rates(_rates),
        "aspects": ["16:9", "9:16"] if _mode in ("omni", "ltx_pro") else _WIDE_ASPECTS,
        "supports_first_frame": True, "supports_last_frame": _end, "supports_reference_images": False,
        "audio_reference_support": "none", "audio_note": "No song input. The original song is used at assembly.",
        "contract_verified_at": MODEL_CATALOG_VERIFIED_AT,
    }
    if _mode in ("kling4", "kling4_flash"):
        VIDEO_MODELS[_key].update(frame_max_mb=30, frame_min_edge=300,
            note="Frame mode only. Use Kling O3 for portraits or Elements. Middle keyframes and HDR are outside this mode.")
    elif _mode == "omni":
        VIDEO_MODELS[_key].update(end_frame_max_seconds=10,
            note="Closing images require 10 seconds or less. Input tokens add $1.50 per million.")
    elif _mode == "flux31":
        VIDEO_MODELS[_key].update(frame_max_mb=20, note="Use a JPEG, PNG or WebP opening frame under 20 MB.")
    elif _mode == "ltx_pro":
        VIDEO_MODELS[_key].update(
            fal_audio_model_id="lightricks/ltx-2.5/audio-to-video/pro",
            audio_input_mode="ltx_a2v", supports_audio_input=True, audio_reference_support="app",
            audio_durations=list(range(2, 11)), audio_resolutions=["1080p"],
            audio_pricing={"1080p": _rates["1080p"]},
            audio_note="The song drives the performance for 2–10 seconds at 1080p. Use the motion prompt to direct gestures.",
            note="Include the cast in the opening still. A closing frame is available only with song input off.",
        )

# fal Seedance reference pricing per second at 16:9 and 24 fps, without video
# input. These remain separate choices so applying a default preserves song use.
for _key, _name, _path, _mode, _rates in (
    ("seedance-2.6-fal", "Seedance 2.6 · fal", "seedance-2.6", "seedance_26_frames",
     {"720p": 0.48816, "1080p": 1.20528, "4K": 1.944}),
    ("seedance-2.5-flash-fal", "Seedance 2.5 Flash · fal", "seedance-2.5/flash", "seedance_25_flash_frames",
     {"480p": 0.134505, "720p": 0.3024}),
):
    _id = f"bytedance/{_path}/reference-to-video"
    VIDEO_MODELS[_key] = {
        **VIDEO_MODELS["seedance-2.5-fal"], "name": _name, "model_id": _id, "fal_audio_model_id": _id,
        "audio_input_mode": _mode, "resolutions": list(_rates), "audio_resolutions": list(_rates),
        "audio_pricing": _rates, "note": "The song and images guide the result. Price assumes 16:9 at 24 fps.",
        "contract_verified_at": MODEL_CATALOG_VERIFIED_AT,
    }
    VIDEO_MODELS[_key.removesuffix("-fal")]["audio_note"] = f"For a song excerpt with image guidance, choose {_name}."

_turbo = "minimax/h3-max-turbo/image-to-video"
VIDEO_MODELS["h3-max-turbo"] = {
    **VIDEO_MODELS["h3-max"], "name": "H3 Max Turbo", "model_id": _turbo, "fal_audio_model_id": _turbo,
    "audio_input_mode": "h3_turbo", "tier": "mid",
    "tagline": "Lower-cost performance tests with target audio and an optional last frame",
    "audio_pricing": {"480p": 0.025, "768p": 0.04, "1080p": 0.08},
}

_lip = "minimax/h3-max/lip-sync/image-to-video"
VIDEO_MODELS["h3-max-lip-sync"] = {
    **VIDEO_MODELS["h3-max"], "name": "H3 Max Lip Sync", "model_id": _lip, "fal_audio_model_id": _lip,
    "audio_input_mode": "h3_lip_sync", "supports_last_frame": False, "supports_audio_end_frame": False,
    "accepts_video_prompt": False, "tagline": "One visible singer, animated directly from a still and the song",
    "durations": list(range(5, 901)), "max_duration": 900,
    "resolutions": ["480p", "768p", "1080p", "2K"], "audio_resolutions": ["480p", "768p", "1080p", "2K"],
    "audio_pricing": {"480p": 0.05, "768p": 0.08, "1080p": 0.16, "2K": 0.32},
    "long_clip_after": 15, "long_clip_multiplier": 1.2,
    "audio_note": "Use a clear view of one singer. Only the image and song are sent. Motion prompts and ending frames are unavailable. Clips over 15s cost 20% more for the full clip.",
    "note": "Transcription is off for music. Verify lip timing with a short vocal passage first.",
}


def heygen_prices(on_date: date | None = None) -> dict:
    """Keep the API catalog and billing estimates aligned across the promo expiry."""
    today = on_date or datetime.now(timezone.utc).date()
    discount = 0.5 if today < date(2026, 11, 1) else 1.0
    standard = {"480p": 0.02 * discount, "768p": 0.03 * discount}
    reference = {"480p": 0.04 * discount, "768p": 0.06 * discount}
    return {
        "pricing": {res: {"with_audio": rate, "without_audio": rate} for res, rate in standard.items()},
        "reference_pricing": reference,
        "audio_pricing": reference,
    }


FAL_FRAME_AUDIO_ROUTES = {
    "wan_i2v": "wan-i2v-audio",
    "ltx_a2v": "ltx-a2v",
    "h3_max": "h3-max-audio",
    "h3_turbo": "h3-max-turbo-audio",
    "h3_lip_sync": "h3-max-lip-sync",
    "seedance_26_frames": "seedance-2.6-fal-audio",
    "seedance_25_flash_frames": "seedance-2.5-flash-fal-audio",
    "h3_director": "h3-director-audio",
    "seedance_25_frames": "seedance-2.5-fal-audio",
}


def video_uses_audio_input(model_cfg: dict, audio_sync_enabled: bool = False) -> bool:
    """Whether this selection uses a connected song-driven provider route."""
    return bool(
        (audio_sync_enabled or model_cfg.get("requires_audio_input"))
        and model_cfg.get("supports_audio_input")
        and (model_cfg.get("provider") == "heygen" or model_cfg.get("fal_audio_model_id") or model_cfg.get("fal_r2v_model_id"))
    )


def video_durations(model_cfg: dict, audio_sync_enabled: bool = False) -> list[int]:
    """Return duration limits for the actual route, not another provider's model."""
    if video_uses_audio_input(model_cfg, audio_sync_enabled):
        return model_cfg.get("audio_durations") or model_cfg.get("durations") or []
    return model_cfg.get("durations") or []


# Image models — used for scene reference images
# Separate provider keys preserve OpenRouter history and its different input
# contract. fal queue schemas/prices checked 2026-10-20; audio is always off.
for _family, _mode in (("v3", "image-to-video"), ("o3", "reference-to-video")):
    for _tier, _resolution, _rate in (("standard", "720p", 0.084), ("pro", "1080p", 0.112)):
        _key = f"kling-{_family}-{_tier}-fal"
        VIDEO_MODELS[_key] = {
            "name": f"Kling {'3.0' if _family == 'v3' else 'O3'} {_tier.title()} · fal",
            "provider": "fal", "model_id": f"fal-ai/kling-video/{_family}/{_tier}/{_mode}",
            "fal_kling_mode": _family,
            "tier": "cheap" if _tier == "standard" else "mid",
            "tagline": "First and last frames with individual images or character Elements" if _family == "o3" else "First and last frames with separate character Elements",
            "durations": list(range(3, 16)), "max_duration": 15,
            "resolutions": [_resolution], "aspects": ["16:9", "9:16", "1:1"],
            "supports_first_frame": True, "supports_last_frame": True,
            "supports_reference_images": True, "supports_audio_input": False,
            "audio_reference_support": "none",
            "pricing": {_resolution: {"with_audio": _rate, "without_audio": _rate}},
            "audio_note": "No uploaded audio reference. App requests silent video and adds your original song during assembly.",
            "reference_note": "Combine first/last frames with a single portrait or location image, or multi-view Elements. Up to 4 inputs total; up to 3 Elements." if _family == "o3" else "Combine the first frame, an optional last frame and up to 3 Elements. Each needs a front view plus 1–3 additional views.",
            "note": "The selected tier fixes the resolution. Use photos for Elements. Video-based Elements and custom voices are unavailable in this app.",
            "contract_verified_at": "2026-12-18",
        }

# Image models use the same OpenRouter key. Keep the existing Gemini chat
# adapter for saved scenes. New routes use POST /images, with the exact tier
# used for estimates. Token prices are planning estimates, never a quote.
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
        "role": "Multiple references at a fixed price",
        "max_reference_images": 10, "reference_min_edge": 256, "reference_max_pixels": 16777216,
        "price_per_image": 0.0225, "billing": "image",
        "note": "High quality at 1K. References are included. Each must be at least 256 px on both sides and at most 16,777,216 pixels.",
    },
    "seedream-5.5": {
        "name": "Seedream 5.5",
        "model_id": "bytedance-seed/seedream-5-5",
        "route": "images", "resolution": "1K",
        "role": "Scene drafts and edits",
        "max_reference_images": 10,
        "price_per_image": 0.02, "price_per_reference": 0.008, "billing": "image",
        "note": "Generate a 1K still from your description or combine images. Each reference adds $0.008.",
    },
    "gpt-image-2.6-flare": {
        "name": "GPT Image 2.6 Flare",
        "model_id": "openai/gpt-image-2.6-flare",
        "route": "images", "quality": "medium",
        "role": "Quick variations",
        "max_reference_images": 16,
        "price_per_image": 0.04, "billing": "tokens",
        "note": "Try different poses or camera angles at medium quality. Token costs vary with image dimensions and references.",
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
    "grok-imagine-image-2.0": {
        "name": "Grok Imagine Image 2.0",
        "model_id": "x-ai/grok-imagine-image-2.0",
        "route": "images", "resolution": "1K", "quality": "medium",
        "role": "Portrait and setting variations",
        "max_reference_images": 5,
        "price_per_image": 0.06, "price_per_reference": 0.01, "billing": "image",
        "note": "Medium quality at 1K. Each reference adds $0.01.",
    },
    "gemini-3.1-flash-lite-image": {
        "name": "Gemini 3.1 Flash Lite Image",
        "model_id": "google/gemini-3.1-flash-lite-image",
        "role": "Quick drafts",
        "max_reference_images": 14,
        "price_per_image": 0.04,
        "note": "Fast 1K drafts with character references. Token-based cost is estimated and replaced by provider usage after completion.",
    },
    "gemini-3-pro-image": {
        "name": "Gemini 3 Pro Image",
        "model_id": "google/gemini-3-pro-image",
        "role": "Detailed scene stills",
        "max_reference_images": 14,
        # OpenRouter bills this model through image-output tokens.
        # Recent real requests cost ~$0.137-$0.138; use a conservative estimate
        # for preflight and replace it with response.usage.cost after completion.
        "price_per_image": 0.14,
        "note": "Use for precise compositions or detailed portraits. Price depends on tokens and image size.",
    },
    "gemini-3.1-flash-image": {
        "name": "Gemini 3.1 Flash Image",
        "model_id": "google/gemini-3.1-flash-image",
        "role": "General scene stills",
        "max_reference_images": 14,
        "price_per_image": 0.08,
        "note": "Scene stills and character references. The 1K estimate varies with output size and references.",
    },
    "gemini-flash-image": {
        "name": "Gemini 2.5 Flash Image",
        "model_id": "google/gemini-2.5-flash-image",
        "role": "Legacy projects",
        "max_reference_images": 3,
        "price_per_image": 0.04,
        "note": "Google plans to retire this model on March 15, 2027. Choose Gemini 3.1 Flash Lite Image for new drafts.",
    },
    "gpt-image-1": {
        "name": "GPT Image 1 (unavailable)",
        "model_id": "openai/gpt-image-1",
        "price_per_image": 0.04,
        "available": False,
        "unavailable_reason": "GPT Image 1 has been retired. Choose GPT Image 2.6 Flare or Sunburst before generating.",
    },
    "seedream-4.5": {
        "name": "Seedream 4.5 (unavailable)",
        "model_id": "bytedance/seedream-4.5",
        "price_per_image": 0.04,
        "available": False,
        "unavailable_reason": "This saved Seedream model ID is unavailable. Select Seedream 5.5 to use the current route.",
    },
}
for _image in IMAGE_MODELS.values():
    _image["provider"] = "openrouter"
    _image["supports_reference_images"] = bool(_image.get("max_reference_images"))
    if _image.get("available") is not False:
        _image.setdefault("route", "chat")
        _image.setdefault("billing", "tokens")
        _image["contract_verified_at"] = "2026-12-18"

OPENROUTER_BASE = "https://openrouter.ai/api/v1"


# Lipsync models were removed when the audio-sync / post-hoc lipsync paths
# were retired. The pipeline produces purely visual scenes; the song is
# muxed in verbatim at assembly time.


# ---------------------------------------------------------------------------
# LLM models for scene planning and prompt expansion. Existing keys remain valid.
# ---------------------------------------------------------------------------
# OpenRouter text assistants, all with vision and JSON output. Base USD per
# million tokens, excluding any long-context or provider-specific premiums.
LLM_MODELS = {
    key: {
        "name": name, "model_id": f"google/{key}", "note": note,
        "tier": "cheap" if prompt < 0.5 else "mid" if prompt < 2 else "premium",
        "input_per_million": prompt, "output_per_million": completion,
    }
    for key, name, prompt, completion, note in (
        ("gemini-helium", "Gemini Helium", 1.5, 7.5, "Plan a full narrative or refine prompts with the latest general-purpose Gemini."),
        ("gemini-4-neon", "Gemini 4 Neon", 3, 15, "Develop longer stories and revise complex shot directions."),
        ("gemini-4-argon", "Gemini 4 Argon", 4, 20, "Reason through detailed timing, continuity and multi-character constraints."),
        ("gemini-4-carbon", "Gemini 4 Carbon", 4, 20, "Review complex scene plans and work from visual context."),
        ("gemini-4-hydrogen", "Gemini 4 Hydrogen", 1.5, 7.5, "Draft scenes, character descriptions and visual continuations."),
        ("gemini-3.8-flash", "Gemini 3.8 Flash", 0.825, 4.125, "Fast scene plans and prompt revisions."),
        ("gemini-3.5-flash-lite", "Gemini 3.5 Flash Lite", 0.3, 2.5, "Low-cost scene drafts and character suggestions."),
        ("gemini-3.1-flash-lite", "Gemini 3.1 Flash Lite", 0.25, 1.5, "Economical short expansions and quick iterations."),
        ("gemini-3-flash-preview", "Gemini 3 Flash (Preview)", 0.5, 3, "Balanced scene drafts and prompt expansion."),
        ("gemini-3.1-pro-preview", "Gemini 3.1 Pro (Preview)", 2, 12, "Reason through story structure and visual continuity."),
    )
}
