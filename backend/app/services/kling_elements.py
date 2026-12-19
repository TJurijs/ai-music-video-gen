"""Explicit, pinned image-based Elements for the fal Kling frame routes."""
import json
import hashlib
import os
import re

from app.models import Character, CharacterAsset
from app.config import VIDEO_MODELS
from app.services.media_files import storage_path_is_safe
from app.services.reference_inputs import explicit_references


def _name_key(name):
    return " ".join(name.split()).casefold()


def _check_distinct_views(paths):
    fingerprints = set()
    for path in paths:
        with open(path, "rb") as image_file:
            fingerprint = hashlib.file_digest(image_file, "sha256").hexdigest()
        if fingerprint in fingerprints:
            raise RuntimeError("Use different reference images for each Element view.")
        fingerprints.add(fingerprint)


O3_REFERENCE_INPUT_LIMIT = 4  # Conservative app limit for Elements + individual images.


def reference_groups(references):
    groups = {}
    for reference in references:
        if reference["role"] == "character":
            groups.setdefault(_name_key(reference["label"]), []).append(reference)
    return groups


def resolve_reference_images(scene, db, config=None):
    """O3 accepts a single portrait/appearance image alongside the first frame."""
    config = config or VIDEO_MODELS.get(scene.video_model, {})
    if config.get("fal_kling_mode") != "o3":
        return []
    references = explicit_references(scene, db, "video")
    groups = reference_groups(references)
    return [reference for reference in references if reference["role"] == "location" or (
        reference["view"] == "front" and len(groups[_name_key(reference["label"])]) == 1
    )]


def validate_reference_inputs(elements, images):
    if len(elements) + len(images) > O3_REFERENCE_INPUT_LIMIT:
        raise RuntimeError("This O3 workflow accepts up to 4 inputs total across multi-view Elements and individual reference images. Remove an input or set it to Still only.")
    names = {_name_key(element["name"]) for element in elements}
    if any(image["role"] == "character" and _name_key(image["label"]) in names for image in images):
        raise RuntimeError("A character is selected as both an Element and an individual reference. Keep one reference type for that character.")


def resolve_elements(scene, db, bindings=None, *, config=None):
    config = config or VIDEO_MODELS.get(scene.video_model, {})
    individual_images = config.get("fal_kling_mode") == "o3"
    if bindings is None:
        try:
            bindings = json.loads(scene.kling_elements_json or "[]")
        except (TypeError, ValueError) as exc:
            raise RuntimeError("Saved Kling Elements are invalid. Select the reference views again.") from exc
    if not isinstance(bindings, list) or len(bindings) > 3:
        raise RuntimeError("Kling accepts up to 3 image-based Elements in this frame workflow.")
    resolved, seen, names = [], set(), set()
    for binding in bindings:
        if not isinstance(binding, dict):
            raise RuntimeError("Each Kling Element must select a character and its portrait views.")
        character = db.get(Character, binding.get("character_id"))
        if not character or character.project_id != scene.project_id or character.id in seen:
            raise RuntimeError("Select each Element once, from this project's Characters.")
        seen.add(character.id)
        if not character.name.strip() or _name_key(character.name) in names:
            raise RuntimeError("Selected Elements need distinct, non-empty character names so their prompt references are unambiguous.")
        names.add(_name_key(character.name))
        ids = [binding.get("frontal_asset_id"), *binding.get("reference_asset_ids", [])]
        if not 2 <= len(ids) <= 4 or len(set(ids)) != len(ids) or not all(type(i) is int for i in ids):
            raise RuntimeError(f"{character.name} needs a front view plus 1–3 distinct additional portrait views.")
        paths, fingerprints = [], set()
        for asset_id in ids:
            asset = db.get(CharacterAsset, asset_id)
            if not asset or asset.character_id != character.id:
                raise RuntimeError(f"A selected view for {character.name} is missing or belongs to another character.")
            path = asset.file_path
            if not storage_path_is_safe(path) or not os.path.isfile(path):
                raise RuntimeError(f"A selected view for {character.name} is missing. Select or upload another view.")
            with open(path, "rb") as image_file:
                fingerprint = hashlib.file_digest(image_file, "sha256").hexdigest()
            if path in paths or fingerprint in fingerprints:
                raise RuntimeError("Use different reference images for each Element view.")
            fingerprints.add(fingerprint)
            paths.append(path)
        resolved.append({**binding, "name": character.name, "character_id": character.id, "paths": paths})

    # Captured frames and uploads use the same Element contract as portrait
    # assets, but must not need a synthetic Character just to carry an image.
    groups = {}
    for reference in explicit_references(scene, db, "video"):
        if reference["role"] != "character":
            if individual_images:
                continue
            raise RuntimeError(
                "Kling accepts character Elements, not loose location references. "
                "Set location attachments to Image only and use them to compose the first frame."
            )
        groups.setdefault(_name_key(reference["label"]), []).append(reference)
    for key, references in groups.items():
        if individual_images and len(references) == 1 and references[0]["view"] == "front":
            continue  # An individual appearance image, not a multi-view Element.
        name = " ".join(references[0]["label"].split())
        if key in names:
            raise RuntimeError(
                f"{name} is selected in both portrait Elements and attached references. "
                "Keep one complete set of views for this character."
            )
        fronts = [ref for ref in references if ref["view"] == "front"]
        additional = [ref for ref in references if ref["view"] == "additional"]
        if len(fronts) != 1 or not 1 <= len(additional) <= 3:
            raise RuntimeError(f"{name} needs one front view plus 1–3 distinct additional views for Kling. Use the same character name on each view.")
        ordered = fronts + additional
        paths = [ref["file_path"] for ref in ordered]
        _check_distinct_views(paths)
        names.add(key)
        resolved.append({"name": name, "paths": paths, "scene_reference_ids": [ref["id"] for ref in ordered]})
    if len(resolved) > 3:
        raise RuntimeError("Kling accepts up to 3 characters total, including portrait Elements and attached character views.")
    return resolved


def element_prompt(prompt: str, elements: list[dict], images: list[dict] | None = None) -> str:
    # Replace full names only, longest first, and never rewrite generated tags.
    images = images or []
    aliases = {e["name"]: f"@Element{i}" for i, e in enumerate(elements, 1)}
    aliases.update({image["label"]: f"@Image{i}" for i, image in enumerate(images, 1) if image["role"] == "character"})
    if aliases:
        pattern = r"(?<!\w)(" + "|".join(re.escape(n) for n in sorted(aliases, key=len, reverse=True)) + r")(?!\w)"
        lookup = {n.casefold(): tag for n, tag in aliases.items()}
        prompt = re.sub(pattern, lambda m: lookup[m[0].casefold()], prompt, flags=re.IGNORECASE)
        prompt += "\n\nCharacter appearance references (follow the shot's entrance timing):\n"
        prompt += "\n".join(f"{tag} = {name}." for name, tag in aliases.items())
    for index, reference in enumerate(images, 1):
        role = "CHARACTER APPEARANCE" if reference["role"] == "character" else "LOCATION / APPEARANCE"
        prompt += f"\n@Image{index}: {role} reference '{reference['label']}'. Guide appearance; this is not the first frame. Follow the requested placement and entrance timing."
    tags = [int(n) for n in re.findall(r"@Element(\d+)\b", prompt)]
    if any(n < 1 or n > len(elements) for n in tags):
        raise RuntimeError("The prompt references an unselected @Element. Select that character or update the prompt.")
    image_tags = [int(n) for n in re.findall(r"@Image(\d+)\b", prompt)]
    if any(n < 1 or n > len(images) for n in image_tags):
        raise RuntimeError("The prompt references an unselected @Image. Attach that reference or update the prompt.")
    if len(prompt) > 2500:
        raise RuntimeError("Kling accepts up to 2,500 prompt characters including style and Element guidance. Shorten this scene's prompt.")
    return prompt


def build_payload(config, prompt, duration, start_url, end_url, elements, image_urls=None):
    """Pure provider contract, shared by offline tests and paid submission."""
    if type(duration) is not int or duration not in config["durations"] or not start_url:
        raise RuntimeError("Kling needs a first frame and a supported whole-second duration (3–15s).")
    payload = {"prompt": prompt, "start_image_url": start_url, "duration": str(duration),
               "generate_audio": False, "enable_safety_checker": True, "shot_type": "customize"}
    if end_url:
        payload["end_image_url"] = end_url
    if elements:
        payload["elements"] = elements
    if image_urls:
        if config.get("fal_kling_mode") != "o3":
            raise RuntimeError("Individual image references are connected only for Kling O3.")
        if len(elements) + len(image_urls) > O3_REFERENCE_INPUT_LIMIT:
            raise RuntimeError("This O3 workflow accepts up to 4 Elements and individual images total.")
        payload["image_urls"] = image_urls
    # Both app modes use a start frame, whose aspect ratio determines output.
    # Do not invent resolution, input_references or audio_url parameters.
    return payload
