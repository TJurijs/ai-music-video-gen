"""Portable Studio plans. Only explicitly listed fields and still/audio files travel."""
from __future__ import annotations

import hashlib
from functools import lru_cache
import json
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

from sqlalchemy.exc import SQLAlchemyError
from sqlmodel import Session, select

from app.models import (
    Character, CharacterAsset, Project, ProjectRepository, Scene, SceneAsset, ScenePromptVersion,
    SceneReference, Song,
)
from app.services.media_files import (
    AUDIO_EXTENSIONS, IMAGE_EXTENSIONS, remove_storage_files, storage_path_is_safe,
    upload_destination,
)
from .core import StudioError

FORMAT = "music-video-studio/1"
# Order matters. IDs in the manifest are one-based positions within each list.
# This keeps a checkout stable across databases with different primary keys.
TABLES = {
    "projects": (Project, "plan_version_name name description style aspect_ratio story_seed "
                 "target_scene_duration scene_length_mode scene_timing_plan_json default_image_model "
                 "default_video_model default_video_resolution created_at updated_at"),
    "songs": (Song, "title artist source file_path duration bpm key lyrics transcription_json "
              "beats_json sections_json theme_analysis status created_at"),
    "characters": (Character, "name description reference_image_path trigger_word portrait_model created_at"),
    "portraits": (CharacterAsset, "character_id file_path model_used cost_usd is_active description created_at"),
    "scenes": (Scene, "order audio_start audio_end lyrics_segment description video_prompt image_prompt "
               "reference_image_path video_model image_model image_model_override video_model_override "
               "resolution align_to_beats prompts_expanded audio_sync_enabled target_end_frame_path "
               "target_end_frame_source_scene_id video_reference_mode kling_elements_json chain_from_prev "
               "extracted_last_frame_path created_at"),
    "images": (SceneAsset, "scene_id file_path model_used cost_usd is_active created_at"),
    "references": (SceneReference, "scene_id role usage label view file_path source_kind source_scene_id "
                   "source_asset_id source_character_id source_portrait_asset_id timestamp_seconds crop_json created_at"),
    "prompts": (ScenePromptVersion, "scene_id prompt_type text source cost_usd is_active created_at"),
}
FIELDS = {key: set(columns.split()) for key, (_, columns) in TABLES.items()}
LINKS = {
    "scene_id": "scenes", "character_id": "characters",
    "source_character_id": "characters", "source_scene_id": "scenes",
    "source_portrait_asset_id": "portraits", "source_asset_id": "images",
    "target_end_frame_source_scene_id": "scenes",
}
MEDIA = {
    "songs": {"file_path": "audio"},
    "portraits": {"file_path": "characters"},
    "characters": {"reference_image_path": "characters"},
    "images": {"file_path": "references"},
    "references": {"file_path": "references"},
    "scenes": {"reference_image_path": "references", "target_end_frame_path": "references",
               "extracted_last_frame_path": "references"},
}


def _remap(row, ids):
    """Pinned image snapshots survive even if the original source was removed."""
    for field, table in LINKS.items():
        if row.get(field) is None:
            continue
        if type(row[field]) is not int:
            raise StudioError(f"Invalid {field} in project.")
        new = ids[table].get(row[field])
        if new is None and field in ("scene_id", "character_id"):
            raise StudioError(f"Missing parent for {field}.")
        row[field] = new
    if row.get("kling_elements_json"):
        bindings = json.loads(row["kling_elements_json"])
        for binding in bindings:
            binding["character_id"] = ids["characters"][binding["character_id"]]
            binding["frontal_asset_id"] = ids["portraits"][binding["frontal_asset_id"]]
            binding["reference_asset_ids"] = [ids["portraits"][i] for i in binding["reference_asset_ids"]]
        row["kling_elements_json"] = json.dumps(bindings)
    if row.get("scene_timing_plan_json"):
        plan = json.loads(row["scene_timing_plan_json"])
        for member in plan.get("cast", []):
            member["id"] = ids["characters"].get(member["id"])
        row["scene_timing_plan_json"] = json.dumps(plan, ensure_ascii=False)


def _records(db, project):
    scenes = select(Scene.id).where(Scene.project_id == project)
    cast = select(Character.id).where(Character.project_id == project)
    filters = {
        "projects": Project.id == project, "songs": Song.project_id == project,
        "characters": Character.project_id == project, "portraits": CharacterAsset.character_id.in_(cast),
        "scenes": Scene.project_id == project,
        "images": SceneAsset.scene_id.in_(scenes) & (SceneAsset.asset_type == "image"),
        "references": SceneReference.scene_id.in_(scenes),
        "prompts": ScenePromptVersion.scene_id.in_(scenes),
    }
    rows = {key: db.exec(select(cls).where(filters[key]).order_by(cls.id)).all()
            for key, (cls, _) in TABLES.items()}
    if not rows["projects"]:
        raise StudioError("No matching local project. Check the project or plan ID.")
    if any(s.status == "analyzing" for s in rows["songs"]) or any(
        s.generation_run_id or s.status.startswith("generating") for s in rows["scenes"]
    ) or any(c.portrait_status == "generating" for c in rows["characters"]):
        raise StudioError("Wait for active work on this project to finish before packing it.")
    return rows


def _digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


@lru_cache(maxsize=1024)
def _cached_digest(path, mtime_ns, ctime_ns, size):
    return _digest(path)


def _snapshot(db, project):
    rows = _records(db, project)
    ids = {key: {obj.id: i for i, obj in enumerate(group, 1)} for key, group in rows.items()}
    data = {key: [obj.model_dump(mode="json", include=FIELDS[key]) for obj in group]
            for key, group in rows.items()}
    data["format"] = FORMAT
    sources = {}
    for key in TABLES:
        for row in data[key]:
            _remap(row, ids)
            for field, category in MEDIA.get(key, {}).items():
                if row[field] is None:
                    continue
                src = Path(row[field]).resolve()
                if not storage_path_is_safe(str(src)) or not src.is_file():
                    raise StudioError(f"Missing or unmanaged {category} file: {src.name}")
                stat = src.stat()
                name = _cached_digest(src, stat.st_mtime_ns, stat.st_ctime_ns, stat.st_size) + src.suffix.lower()
                _check_name(name, category)
                sources[name] = src
                row[field] = name
    return data, sources


def _check_name(name, category):
    allowed = AUDIO_EXTENSIONS if category == "audio" else IMAGE_EXTENSIONS
    if not re.fullmatch(r"[a-f0-9]{64}\.[a-z0-9]+", name) or name.split(".")[1] not in allowed:
        raise StudioError(f"Invalid {category} media name.")


def _copy_verified(src, dest, digest):
    with src.open("rb") as source, dest.open("xb") as target:
        shutil.copyfileobj(source, target)
    if _digest(dest) != digest:
        raise StudioError("Media changed or is damaged. Check the files and retry.")


def _read(folder):
    manifest = folder / "project.json"
    if manifest.is_symlink() or (folder / "media").resolve() != folder / "media":
        raise StudioError("Use a regular project folder without media links.")
    data = json.loads(manifest.read_text(encoding="utf-8"))
    if (data.get("format") != FORMAT or set(data) != {"format", *TABLES}
            or len(data["projects"]) != 1 or len(data["songs"]) > 1):
        raise StudioError("Unrecognized Studio project format.")
    for key in TABLES:
        if not isinstance(data[key], list) or any(
            not isinstance(row, dict) or set(row) != FIELDS[key] for row in data[key]
        ):
            raise StudioError(f"Invalid {key} in project.json.")
    return data


def pack(engine, project: int, folder: Path):
    folder = folder.resolve()
    folder.mkdir(parents=True, exist_ok=True)
    if any(folder.iterdir()):
        if not (folder / "project.json").is_file():
            raise StudioError("Choose an empty directory or an existing Studio export.")
        _read(folder)
    with Session(engine) as db:
        # SQLite's default driver doesn't start a read transaction on SELECT.
        db.connection().exec_driver_sql("BEGIN")
        data, sources = _snapshot(db, project)
    media = folder / "media"
    media.mkdir(exist_ok=True)
    # Publish the manifest last. Previous checkouts remain usable on failure.
    with tempfile.TemporaryDirectory(dir=folder) as temp:
        for name, src in sources.items():
            digest = name.split(".")[0]
            dest = media / name
            if dest.is_symlink() or (dest.exists() and _digest(dest) != digest):
                raise StudioError(f"Damaged or linked file in export: {name}")
            if not dest.exists():
                staged = Path(temp) / name
                _copy_verified(src, staged, digest)
                staged.replace(dest)
        manifest = Path(temp) / "project.json"
        manifest.write_text(json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
                            encoding="utf-8", newline="\n")
        manifest.replace(folder / "project.json")
    return {"folder": str(folder), "project": project, "media_files": len(sources),
            **{key: len(data[key]) for key in TABLES if key != "projects"}}


def restore(engine, folder: Path):
    folder = folder.resolve()
    data = _read(folder)
    media = folder / "media"
    sources = {}
    for key in TABLES:
        for row in data[key]:
            for field, category in MEDIA.get(key, {}).items():
                name = row[field]
                if name is None:
                    continue
                _check_name(name, category)
                src = media / name
                if src.resolve() != src or not src.is_file():
                    raise StudioError(f"Missing or linked media: {name}")
                sources[name] = src

    ids = {key: {} for key in TABLES}
    files = {}
    created = []
    scenes = []
    try:
        with Session(engine) as db, db.begin():
            for key, (model, _) in TABLES.items():
                for index, row in enumerate(data[key], 1):
                    # Forward links (scene to future scene, outline to cast) resolve last.
                    if key == "projects":
                        outline = row.pop("scene_timing_plan_json")
                    if key == "scenes":
                        target = row.pop("target_end_frame_source_scene_id")
                    shared_owner = None
                    if key == "images" and row["is_active"]:
                        shared_owner = ("scenes", row["scene_id"], "reference_image_path")
                    elif key == "portraits" and row["is_active"]:
                        shared_owner = ("characters", row["character_id"], "reference_image_path")
                    _remap(row, ids)
                    if key in ("songs", "characters", "scenes"):
                        row["project_id"] = ids["projects"][1]
                    for field, category in MEDIA.get(key, {}).items():
                        name = row[field]
                        if name is None:
                            continue
                        # Active still and its version point at the same local file.
                        # Independent shots and pinned copies can be deleted independently.
                        owner = shared_owner or (key, index, field)
                        if (owner, name) not in files:
                            dest = upload_destination(ids["projects"][1], category, "restored", name.split(".")[1])
                            if not storage_path_is_safe(dest):
                                raise StudioError("Invalid local storage destination.")
                            created.append(dest)
                            _copy_verified(sources[name], Path(dest), name.split(".")[0])
                            files[owner, name] = dest
                        row[field] = files[owner, name]
                    if key == "images":
                        row["asset_type"] = "image"
                    elif key == "scenes":
                        row["status"] = "image_ready" if row["reference_image_path"] else "pending"
                    elif key == "characters":
                        row["portrait_status"] = "done" if row["reference_image_path"] else "idle"
                    elif key == "songs" and row["status"] not in ("ready", "pending"):
                        row["status"] = "pending"
                    obj = model.model_validate(row)
                    db.add(obj)
                    db.flush()
                    ids[key][index] = obj.id
                    if key == "projects":
                        project = obj
                    elif key == "scenes":
                        scenes.append((obj, target))
            for scene, target in scenes:
                scene.target_end_frame_source_scene_id = ids["scenes"].get(target)
            if outline:
                row = {"scene_timing_plan_json": outline}
                _remap(row, ids)
                project.scene_timing_plan_json = row["scene_timing_plan_json"]
    except BaseException:
        remove_storage_files(created)
        raise
    return {"project": ids["projects"][1], "scenes": len(scenes), "characters": len(data["characters"]),
            "media_files": len(sources)}


def _fingerprint(data):
    return hashlib.sha256(json.dumps(data, sort_keys=True, allow_nan=False).encode()).hexdigest()


def repository_status(db, project_id):
    """Compare local work to the last recorded remote revision without network or Git access."""
    receipt = db.get(ProjectRepository, project_id)
    if not receipt:
        return None
    try:
        data, _ = _snapshot(db, project_id)
        state = "synced" if _fingerprint(data) == receipt.fingerprint else "changed"
    except (StudioError, OSError, ValueError, TypeError, KeyError, AttributeError):
        state = "unverified"
    return {"repository": receipt.repository, "revision": receipt.revision, "state": state}


def _git(folder, *args):
    result = subprocess.run(["git", "-C", str(folder), "--no-optional-locks", *args],
                            capture_output=True, timeout=30)
    if result.returncode:
        raise StudioError("Could not verify origin/main. Push or fetch the private repository first.")
    return result.stdout.decode("utf-8").strip()


def link_repo(engine, project, folder):
    """CLI only. Bind to a local remote-tracking ref, never a URL from a manifest."""
    folder = folder.resolve()
    root = folder.parent
    if not (root / ".git").exists() or not re.fullmatch(r"[a-zA-Z0-9._-]+", folder.name):
        raise StudioError("Use a project folder directly inside its own Git checkout.")
    origin = _git(root, "remote", "get-url", "origin").removesuffix("/").removesuffix(".git")
    match = re.fullmatch(r"(?:https://github\.com/|git@github\.com:|ssh://git@github\.com/)"
                         r"([\w-]+/[\w][\w.-]*)", origin, re.ASCII)
    if not match:
        raise StudioError("Choose a GitHub origin without embedded credentials.")
    revision = _git(root, "rev-parse", "--verify", "refs/remotes/origin/main^{commit}")
    committed = json.loads(_git(root, "show", f"{revision}:{folder.name}/project.json"))
    tracked = set(_git(root, "ls-tree", "-r", "--name-only", revision, "--", folder.name).splitlines())
    with Session(engine) as db, db.begin():
        data, files = _snapshot(db, project)
        if committed != data or any(f"{folder.name}/media/{name}" not in tracked for name in files):
            raise StudioError("The saved project or its media differs from origin/main. Pack and push before linking.")
        receipt = ProjectRepository(project_id=project, repository=match[1], revision=revision,
                                    fingerprint=_fingerprint(data))
        db.merge(receipt)
        return {"repository": receipt.repository, "revision": revision, "state": "synced"}


def run_local(command, folder=None, project=None):
    if command == "bootstrap":
        root = Path(__file__).resolve().parents[2]
        if (root / "backend/musicvideo.db").exists():
            return {"setup": "Existing library preserved"}
        folder = root / "studio-project"
        if not (folder / "project.json").is_file():
            candidates = list(root.glob("private-workspaces/*/studio-project/project.json"))
            if len(candidates) != 1:
                return {"setup": "No single bundled project. Use studio restore to add projects manually."}
            folder = candidates[0].parent
        command = "restore"
    from app.database import create_db_and_tables, engine, ensure_integrity_indexes
    try:
        if command == "pack":
            return pack(engine, project, Path(folder))
        create_db_and_tables()
        ensure_integrity_indexes()
        if command == "link_repo":
            return link_repo(engine, project, Path(folder))
        result = restore(engine, Path(folder))
        if (Path(folder).resolve().parent / ".git").exists():
            try:
                result.update(link_repo(engine, result["project"], Path(folder)))
            except (StudioError, OSError, subprocess.SubprocessError, ValueError, SQLAlchemyError):
                result["warning"] = "Restored locally. Could not confirm a matching GitHub snapshot."
        return result
    except (OSError, subprocess.SubprocessError, ValueError, TypeError, KeyError, AttributeError, SQLAlchemyError) as exc:
        # Database exceptions can include the entire project or provider payload.
        raise StudioError(f"Could not {command} project ({type(exc).__name__}). Check the folder and Studio database.") from exc
