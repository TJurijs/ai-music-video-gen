"""Capabilities of the payloads this app can actually submit.

Provider-level catalog flags may advertise inputs that are not connected here.
Keep mode combinations and known app limits alongside the submission adapters.
Unknown reference limits are deliberately null, never an unlimited claim.
"""
from app.config import video_durations, video_uses_audio_input


SEEDANCE_REFERENCE_LIMIT = 9
WAN_REFERENCE_LIMIT = 10
HEYGEN_REFERENCE_LIMIT = 9


def supports_end_frame_target(config: dict) -> bool:
    if config.get("provider") == "fal" and config.get("fal_kling_mode"):
        return bool(config.get("supports_last_frame"))
    return bool(
        config.get("model_id") == "alibaba/wan-3.0"
        and config.get("provider", "openrouter") == "openrouter"
        and config.get("supports_last_frame")
    )


def video_capability_routes(config: dict) -> list[dict]:
    """Describe only implemented modes; one row is one valid input combination."""
    provider = config.get("provider", "openrouter")
    routes = []

    if config.get("fal_kling_mode"):
        return [{
            "provider": "fal", "mode": "frame", "firstFrame": True,
            "lastFrame": True, "characterReferences": True, "imageReferences": True,
            "maxReferenceImages": 12, "maxCharacters": 3,
            "minImagesPerCharacter": 2, "maxImagesPerCharacter": 4,
            "charactersMayEnter": config["fal_kling_mode"] == "o3",
            "audioReference": False, "maxAudioReferences": 0,
            "durations": list(config["durations"]), "resolutions": list(config["resolutions"]),
            "aspects": list(config["aspects"]),
            "restrictions": [
                "First frame, optional last frame and up to 3 image-based Elements can be combined.",
                "Each Element needs a front view and 1–3 distinct additional views selected in scene settings.",
                "Element video inputs, loose image references and generated audio are not connected in this app.",
                "Uploaded song audio is not supported. The original song is added during assembly.",
                "Use O3 for characters entering after the first frame; V3 Elements are intended to bind subjects visible in the supplied frames.",
            ],
            "referenceNote": "Anchors the first frame and optionally guides the ending, while separate Elements guide character identity. " + ("O3 supports characters entering after the opening frame." if config["fal_kling_mode"] == "o3" else "V3 Elements bind subjects visible in the supplied frames; use O3 for characters entering later."),
        }]

    def route(mode: str, **inputs) -> dict:
        audio = mode == "audio"
        return {
            "provider": ("heygen" if provider == "heygen" else "fal") if audio else provider,
            "mode": mode,
            "firstFrame": False,
            "lastFrame": False,
            "characterReferences": False,
            "imageReferences": False,
            "maxReferenceImages": 0,
            "audioReference": audio,
            # The application sends one scene-sized slice, even where the
            # upstream schema allows multiple independent audio files.
            "maxAudioReferences": 1 if audio else 0,
            "durations": list(video_durations(config, audio)),
            "resolutions": list((config.get("audio_resolutions") if audio else None) or config.get("resolutions", [])),
            "aspects": list((config.get("audio_aspects") if audio else None) or config.get("aspects", [])),
            "restrictions": [],
            "referenceNote": "",
            **inputs,
        }

    if not config.get("requires_audio_input"):
        end_frame = supports_end_frame_target(config)
        restrictions = ["Separate character portraits are not sent in first-frame mode."]
        if config.get("supports_last_frame") and not end_frame:
            restrictions.append("Target end frames are not connected for this model in the app.")
        routes.append(route(
            "frame", firstFrame=bool(config.get("supports_first_frame")), lastFrame=end_frame,
            restrictions=restrictions,
            referenceNote="Uses one scene image or the previous video's final frame as the first frame."
                + (" An optional target end frame can guide the ending; review the rendered join." if end_frame else ""),
        ))
        if config.get("supports_reference_images"):
            limit = HEYGEN_REFERENCE_LIMIT if provider == "heygen" else None
            restrictions = ["Character references cannot be combined with first or target end frames.",
                            "Turn off previous-scene chaining to use character references."]
            if limit is None:
                restrictions.append("The reference image limit is not verified for this OpenRouter route.")
            routes.append(route(
                "character", characterReferences=True, imageReferences=True,
                maxReferenceImages=limit, restrictions=restrictions,
                referenceNote="Sends active portraits of cast members named in the scene description or prompts. The scene still is not sent.",
            ))

    if video_uses_audio_input(config, True):
        first_frame = config.get("audio_input_mode") in ("wan_i2v", "ltx_a2v")
        if first_frame:
            routes.append(route(
                "audio", firstFrame=True,
                restrictions=["Separate character references and target end frames are not accepted in this audio mode."],
                referenceNote="Sends one first frame and this scene's song segment. Character appearance comes from the first frame.",
            ))
        else:
            limit = HEYGEN_REFERENCE_LIMIT if provider == "heygen" else WAN_REFERENCE_LIMIT if config.get("audio_input_mode") == "wan_r2v" else SEEDANCE_REFERENCE_LIMIT
            routes.append(route(
                "audio", characterReferences=True, imageReferences=True, maxReferenceImages=limit,
                restrictions=["Image references guide appearance and composition; they do not fix the first frame.",
                              "The image limit includes the scene image and all named character portraits.",
                              "Target end frames cannot be combined with audio references."],
                referenceNote="Sends this scene's song segment, its scene image (or previous video's final frame), and named cast portraits as references.",
            ))
    return routes


def validate_reference_count(count: int, limit: int, model_name: str) -> None:
    if count > limit:
        raise RuntimeError(
            f"{model_name} accepts at most {limit} reference images including the scene image. "
            "Reduce the named cast references; no references will be dropped automatically."
        )
