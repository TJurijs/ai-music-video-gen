"""Explicit, pinned image-based Elements for the fal Kling frame routes."""
import json
import hashlib
import os
import re

from app.models import Character, CharacterAsset
from app.services.media_files import storage_path_is_safe


def resolve_elements(scene, db, bindings=None):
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
        if not character.name.strip() or character.name.casefold() in names:
            raise RuntimeError("Selected Elements need distinct, non-empty character names so their prompt references are unambiguous.")
        names.add(character.name.casefold())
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
    return resolved


def element_prompt(prompt: str, elements: list[dict]) -> str:
    # Replace full names only, longest first, and never rewrite generated tags.
    aliases = {e["name"]: f"@Element{i}" for i, e in enumerate(elements, 1)}
    if aliases:
        pattern = r"(?<!\w)(" + "|".join(re.escape(n) for n in sorted(aliases, key=len, reverse=True)) + r")(?!\w)"
        lookup = {n.casefold(): tag for n, tag in aliases.items()}
        prompt = re.sub(pattern, lambda m: lookup[m[0].casefold()], prompt, flags=re.IGNORECASE)
        prompt += "\n\nCharacter identity references (appearance only; follow the shot's entrance timing):\n"
        prompt += "\n".join(f"{tag} = {name}." for name, tag in aliases.items())
    tags = [int(n) for n in re.findall(r"@Element(\d+)\b", prompt)]
    if any(n < 1 or n > len(elements) for n in tags):
        raise RuntimeError("The prompt references an unselected @Element. Select that character or update the prompt.")
    if len(prompt) > 2500:
        raise RuntimeError("Kling accepts up to 2,500 prompt characters including style and Element guidance. Shorten this scene's prompt.")
    return prompt


def build_payload(config, prompt, duration, start_url, end_url, elements):
    """Pure provider contract, shared by offline tests and paid submission."""
    if type(duration) is not int or duration not in config["durations"] or not start_url:
        raise RuntimeError("Kling needs a first frame and a supported whole-second duration (3–15s).")
    payload = {"prompt": prompt, "start_image_url": start_url, "duration": str(duration),
               "generate_audio": False, "enable_safety_checker": True, "shot_type": "customize"}
    if end_url:
        payload["end_image_url"] = end_url
    if elements:
        payload["elements"] = elements
    # Both app modes use a start frame, whose aspect ratio determines output.
    # Do not invent resolution, input_references or audio_url parameters.
    return payload
