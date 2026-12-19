"""Validate app routes against a captured, read-only upstream catalog.

These tests are offline: they never submit a paid generation request.
Refresh the fixture only after checking the documented adapter contract.
"""

import json
from pathlib import Path

import pytest

from app.config import IMAGE_MODELS, LLM_MODELS, VIDEO_MODELS
from app.services import pricing
from app.services.generation_service import _closest_supported


CATALOG = json.loads(
    (Path(__file__).parent / "fixtures/model_catalog_2026_09_17.json").read_text()
)
VIDEO_CATALOG = json.loads(
    (Path(__file__).parent / "fixtures/openrouter_video_2026_12_18.json").read_text()
)


@pytest.mark.parametrize(
    "config",
    [cfg for cfg in VIDEO_MODELS.values() if cfg.get("provider", "openrouter") == "openrouter"],
    ids=[key for key, cfg in VIDEO_MODELS.items() if cfg.get("provider", "openrouter") == "openrouter"],
)
def test_video_options_are_supported_by_provider_catalog(config):
    if config.get("available") is False or config.get("standard_unavailable_reason"):
        assert config["model_id"] not in VIDEO_CATALOG["ids"]
        return
    provider = VIDEO_CATALOG["models"][config["model_id"]]
    assert set(config["durations"]) <= set(provider["supported_durations"])
    assert set(config["resolutions"]) <= set(provider["supported_resolutions"])
    assert set(config["aspects"]) <= set(provider["supported_aspect_ratios"])
    assert config["max_duration"] == max(config["durations"])
    for frame in ("first_frame", "last_frame"):
        if config[f"supports_{frame}"]:
            assert frame in provider["supported_frame_images"]
    assert set(config["pricing"]) == set(config["resolutions"])
    skus = provider["pricing_skus"]
    for resolution, costs in config["pricing"].items():
        res = resolution.lower()
        if "video_tokens" in skus:
            rate = float(skus.get(f"video_tokens_{res}", skus["video_tokens"]))
            rate *= {"480p": 9607.5, "720p": 21600, "1080p": 48600, "4k": 194400}[res]
        elif "cents_per_image_input" in skus:
            assert config["input_image_price"] == float(skus["cents_per_image_input"]) / 100
            rate = float(skus[f"cents_per_video_output_second_{res}"]) / 100
        elif "cents_per_second_output" in skus:
            rate = float(skus["cents_per_second_output"]) / 100
        else:
            rate = next(float(skus[name]) for name in (
                f"duration_seconds_without_audio_{res}", "duration_seconds_without_audio",
                f"duration_seconds_{res}", "duration_seconds"
            ) if name in skus)
        assert costs["without_audio"] == pytest.approx(rate)


IMAGE_CATALOG = json.loads(
    (Path(__file__).parent / "fixtures/openrouter_images_2026_12_18.json").read_text()
)


@pytest.mark.parametrize("config", IMAGE_MODELS.values(), ids=IMAGE_MODELS.keys())
def test_enabled_image_models_support_their_selected_adapter(config):
    if config.get("available") is False:
        assert config.get("unavailable_reason")
        return
    assert config["provider"] == "openrouter"
    assert config["route"] in ("chat", "images")
    if config["route"] == "chat":
        provider = CATALOG["chat"][config["model_id"]]
        assert "image" in provider["architecture"]["output_modalities"]
        assert "image" in provider["architecture"]["input_modalities"]
    upstream = IMAGE_CATALOG["models"][config["model_id"]]
    assert config["contract_verified_at"] == IMAGE_CATALOG["checked"]
    assert {"16:9", "9:16", "1:1", "3:4", "4:3"} <= set(upstream["aspects"])
    refs = upstream["input_references"]
    assert config["supports_reference_images"] and refs["min"] == 0
    assert config["max_reference_images"] == refs["max"]
    assert config.get("reference_min_edge") == refs.get("min_edge")
    assert config.get("reference_max_pixels") == refs.get("max_pixels")
    if config.get("resolution"):
        assert config["resolution"] in upstream["resolutions"]
    if config.get("quality"):
        assert config["quality"] in upstream["qualities"]
    rates = upstream["pricing"]
    if config["billing"] == "tokens":
        assert any(p["billable"] == "output_image" and p["unit"] == "token" for p in rates)
    else:
        variant = f"{config['quality']}_{config['resolution'].lower()}" if config.get("quality") else None
        rate = next(p for p in rates if p["billable"] == "output_image" and p.get("variant") == variant)
        input_rate = next((p["cost_usd"] for p in rates if p["billable"] == "input_image"), 0)
        assert rate["unit"] == "image"
        assert rate["cost_usd"] == config["price_per_image"]
        assert input_rate == config.get("price_per_reference", 0)


ASSISTANTS = json.loads(
    (Path(__file__).parent / "fixtures/openrouter_assistants_2026_12_18.json").read_text()
)


@pytest.mark.parametrize("config", LLM_MODELS.values(), ids=LLM_MODELS.keys())
def test_planning_models_support_json_and_visual_continuation(config):
    provider = ASSISTANTS["models"][config["model_id"]]
    assert provider["json"] and provider["vision"] and provider["text"]
    assert config["input_per_million"] == pytest.approx(float(provider["prompt"]) * 1e6)
    assert config["output_per_million"] == pytest.approx(float(provider["completion"]) * 1e6)


@pytest.mark.parametrize("model", ["wan-3.0", "seedance-2.5"])
def test_new_long_scene_models_preserve_a_28_second_scene(model):
    assert _closest_supported(28, VIDEO_MODELS[model]["durations"]) == 28


@pytest.mark.parametrize(
    ("model", "resolution", "expected"),
    [
        ("seedance-2.0-fast", "720p", 0.6048),
        ("seedance-2.0", "1080p", 1.8711),
        ("seedance-2.0", "4K", 3.888),
        ("seedance-2.0-mini", "720p", 0.378),
        ("seedance-2.5", "720p", 1.1556),
        ("seedance-2.5", "1080p", 2.8431),
        ("seedance-2.5-flash", "720p", 0.756),
        ("seedance-2.6", "4K", 5.0544),
        ("grok-imagine-video-1.5-lite", "720p", 0.16),
        ("happywan", "720p", 0.5),
        ("happywan-prime", "4K", 2.55),
        ("wan-3.0", "1080p", 1.0),
        ("hailuo-3-max", "768p", 0.4),
        ("runway-gen-4.5", "720p", 0.6),
    ],
)
def test_five_second_cost_uses_current_sku(model, resolution, expected):
    cost, _ = pricing.video_cost(model, 5, resolution)
    assert cost == pytest.approx(expected)


def test_audio_sync_is_only_advertised_for_connected_routes():
    for config in VIDEO_MODELS.values():
        if config.get("supports_audio_input"):
            assert config.get("provider") == "heygen" or config.get("fal_audio_model_id") or config.get("fal_r2v_model_id")
            assert config["audio_reference_support"] == "app"
            assert config["audio_pricing"]
        elif config.get("audio_reference_support") == "provider":
            assert not config.get("fal_audio_model_id")
            assert not config.get("fal_r2v_model_id")


def test_legacy_incompatible_image_routes_are_not_silently_replaced():
    assert IMAGE_MODELS["gpt-image-1"]["available"] is False
    assert IMAGE_MODELS["seedream-4.5"]["available"] is False
    assert IMAGE_MODELS["gpt-image-1"]["model_id"] == "openai/gpt-image-1"
    assert IMAGE_MODELS["seedream-4.5"]["model_id"] == "bytedance/seedream-4.5"
