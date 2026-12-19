"""Capabilities of the payloads this app can actually submit.

Provider-level catalog flags may advertise inputs that are not connected here.
Keep mode combinations and known app limits alongside the submission adapters.
Unknown reference limits are deliberately null, never an unlimited claim.
"""
from app.config import FAL_FRAME_AUDIO_ROUTES, video_durations, video_uses_audio_input


SEEDANCE_REFERENCE_LIMIT = 9
WAN_REFERENCE_LIMIT = 10
HEYGEN_REFERENCE_LIMIT = 9


def supports_end_frame_target(config: dict, *, audio: bool = False) -> bool:
    if config.get("available") is False:
        return False
    if audio:
        return bool(config.get("audio_input_mode") in FAL_FRAME_AUDIO_ROUTES and config.get("supports_audio_end_frame"))
    if config.get("provider") == "fal" and (config.get("fal_kling_mode") or config.get("fal_frame_mode")):
        return bool(config.get("supports_last_frame"))
    return bool(
        not config.get("standard_unavailable_reason")
        and config.get("provider", "openrouter") == "openrouter"
        and config.get("supports_first_frame")
        and config.get("supports_last_frame")
    )


def video_capability_routes(config: dict) -> list[dict]:
    """Describe only implemented modes; one row is one valid input combination."""
    provider = config.get("provider", "openrouter")
    routes = []
    if config.get("available") is False:
        return routes

    if config.get("fal_kling_mode"):
        individual_images = config["fal_kling_mode"] == "o3"
        return [{
            "provider": "fal", "mode": "frame", "firstFrame": True,
            "lastFrame": True, "characterReferences": True, "imageReferences": True,
            "maxReferenceImages": 12, "maxCharacters": 3,
            "minImagesPerCharacter": 2, "maxImagesPerCharacter": 4,
            "individualImageReferences": individual_images,
            "maxReferenceInputs": 4 if individual_images else 3,
            "charactersMayEnter": config["fal_kling_mode"] == "o3",
            "audioReference": False, "maxAudioReferences": 0, "audioRole": "none", "voiceReference": False,
            "durations": list(config["durations"]), "resolutions": list(config["resolutions"]),
            "aspects": list(config["aspects"]),
            "restrictions": [
                "Each Element groups one front view with 1–3 other views under the same name.",
                ("Mix up to 4 inputs, counting each single image and each Element once. At most 3 can be Elements."
                 if individual_images else "Use up to 3 Elements. For a single portrait or location image, choose O3."),
            ],
            "referenceNote": ("O3 can introduce a character later in the shot. Use a single portrait, a location image or a multi-view Element."
                              if individual_images else "Use Elements to keep the appearance of characters visible in your frames. Choose O3 for later entrances."),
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
            # A song excerpt can be target audio or a softer reference.
            # No connected route receives a separate voice identity or preset.
            "audioRole": ("drive" if config.get("audio_input_mode") in {"wan_i2v", "ltx_a2v", "h3_max", "h3_director", "h3_turbo", "h3_lip_sync"}
                          else "reference") if audio else "none",
            "voiceReference": False,
            # The application sends one scene-sized slice, even where the
            # upstream schema allows multiple independent audio files.
            "maxAudioReferences": 1 if audio else 0,
            "durations": list(video_durations(config, audio)),
            "resolutions": list((config.get("audio_resolutions") if audio else None) or config.get("resolutions", [])),
            "aspects": list((config.get("audio_aspects") if audio else None) or config.get("aspects", [])),
            **({"endFrameMaxSeconds": config["end_frame_max_seconds"]} if config.get("end_frame_max_seconds") else {}),
            "restrictions": [],
            "referenceNote": "",
            **inputs,
        }

    if not config.get("requires_audio_input") and not config.get("standard_unavailable_reason"):
        end_frame = supports_end_frame_target(config)
        routes.append(route(
            "frame", firstFrame=bool(config.get("supports_first_frame")), lastFrame=end_frame,
            restrictions=["Include the cast and setting in the opening image. This mode sends no separate portraits or locations."],
            referenceNote="Start from the scene still or the previous clip’s last frame."
                + (f" Closing frame available up to {config['end_frame_max_seconds']}s." if config.get("end_frame_max_seconds")
                   else " Add a closing still to guide the ending." if end_frame else ""),
        ))
        if config.get("supports_reference_images"):
            limit = HEYGEN_REFERENCE_LIMIT if provider == "heygen" else config.get("max_reference_images")
            restrictions = ["Turn off chaining and remove any last-frame target. This mode leaves the opening composition to the model."]
            if limit is None:
                restrictions.append("The reference image limit is not verified for this OpenRouter route.")
            routes.append(route(
                "character", characterReferences=True, imageReferences=True,
                maxReferenceImages=limit, restrictions=restrictions,
                referenceNote="Guide appearance with attached images and the active portraits of named characters. The scene still stays out of the video request.",
            ))

    if video_uses_audio_input(config, True):
        first_frame = config.get("audio_input_mode") in FAL_FRAME_AUDIO_ROUTES
        if first_frame:
            end_frame = supports_end_frame_target(config, audio=True)
            if config.get("accepts_video_prompt") is False:
                routes.append(route("audio", firstFrame=True, lastFrame=False,
                                    restrictions=[config["note"]], referenceNote=config["audio_note"]))
                return routes
            if config.get("frame_anchoring"):
                routes.append(route(
                    "audio", firstFrame=True, lastFrame=end_frame,
                    frameAnchoring=config["frame_anchoring"],
                    minimumBillableSeconds=config.get("minimum_billable_seconds", 0),
                    restrictions=["Include characters and locations in your stills. This mode sends no separate portraits or locations."],
                    referenceNote=("The opening image and optional closing image guide composition. The rendered frames can differ."
                                   if config["frame_anchoring"] == "guided"
                                   else "Start from a still or the previous clip’s final frame. Add an optional last-frame target."),
                ))
                return routes
            routes.append(route(
                "audio", firstFrame=True, lastFrame=end_frame,
                restrictions=["Include characters in the opening image. This mode sends no separate portraits."],
                referenceNote="Start from a still or the previous clip’s final frame and use the scene’s song segment."
                + (" Add an optional last-frame target." if end_frame else ""),
            ))
        else:
            if provider == "heygen":
                limit = HEYGEN_REFERENCE_LIMIT
            elif config.get("audio_input_mode") == "wan_r2v":
                limit = config.get("max_reference_images", WAN_REFERENCE_LIMIT)
            else:
                limit = SEEDANCE_REFERENCE_LIMIT
            routes.append(route(
                "audio", characterReferences=True, imageReferences=True, maxReferenceImages=limit,
                restrictions=["The image limit includes the scene still, named cast portraits and attached images.",
                              "The model chooses the opening and closing compositions. Last-frame targets are unavailable."],
                referenceNote="The song excerpt guides movement. Your still or the previous clip’s final frame guides composition alongside cast and location images.",
            ))
    return routes


def validate_reference_count(count: int, limit: int, model_name: str) -> None:
    if count > limit:
        raise RuntimeError(
            f"{model_name} accepts at most {limit} reference images including the scene image. "
            "Reduce named portraits or attached images; no references will be dropped automatically."
        )
