"""Resolve pinned scene references and describe their actual input roles."""
import os

from sqlmodel import select

from app.services.media_files import storage_path_is_safe


def explicit_references(scene, db, usage: str) -> list[dict]:
    from app.models import SceneReference

    rows = db.exec(select(SceneReference).where(
        SceneReference.scene_id == scene.id,
        SceneReference.usage.in_([usage, "both"]),
    ).order_by(SceneReference.id)).all()
    references = []
    fields = (
        "id", "role", "usage", "label", "view", "file_path", "source_kind",
        "source_scene_id", "source_asset_id", "source_character_id",
        "source_portrait_asset_id", "source_generation_job_id", "timestamp_seconds",
        "crop_json",
    )
    for row in rows:
        if row.role not in ("location", "character") or row.view not in ("front", "additional"):
            raise RuntimeError("A saved scene reference has an invalid role. Remove it and attach the image again.")
        if not row.label.strip():
            raise RuntimeError("Give each scene reference a name before generating.")
        if not storage_path_is_safe(row.file_path) or not os.path.isfile(row.file_path):
            raise RuntimeError(f"Reference '{row.label}' is missing. Remove it or attach another image before generating.")
        references.append({key: getattr(row, key, None) for key in fields})
    return references


def unique_paths(paths) -> list[str]:
    """Deduplicate paths without discarding distinct references or their roles."""
    seen, result = set(), []
    for path in paths:
        key = os.path.normcase(os.path.realpath(path))
        if key not in seen:
            seen.add(key)
            result.append(path)
    return result


def reference_prompt(prompt: str, paths: list[str], references: list[dict], *, picture: bool = False) -> str:
    """Label only images actually sent, retaining their payload index."""
    lines = []
    for reference in references:
        path = os.path.normcase(os.path.realpath(reference["file_path"]))
        index = next((i for i, item in enumerate(paths, 1)
                      if os.path.normcase(os.path.realpath(item)) == path), None)
        if index is None:
            raise RuntimeError("A selected scene reference was not included in the generation inputs.")
        image = f"<Picture {index}>" if picture else f"Image {index}"
        label = reference["label"].strip()
        if reference["role"] == "location":
            lines.append(
                f"{image}: LOCATION / APPEARANCE reference '{label}'. Preserve its recognizable "
                "architecture, layout, materials and lighting where compatible with the requested shot. "
                "It does not require an identical camera angle or copying people from this image."
            )
        else:
            lines.append(
                f"{image}: CHARACTER reference '{label}' ({reference['view']} view). Preserve this "
                "character's face, hair, costume and identity. Follow the scene prompt's placement "
                "and entrance timing; this reference does not require the character in the opening frame."
            )
    if lines:
        prompt += "\n\n[ATTACHED IMAGE REFERENCES]\n" + "\n".join(lines)
    return prompt
