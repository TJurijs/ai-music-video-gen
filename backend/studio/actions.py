"""Version-aware, typed operations. All changes go through the running studio."""
import json
import math
from collections import Counter
from typing import Literal

from .core import Studio, StudioError, fields, pick, scene_selection, tool

PHASE = Literal["video", "image", "all"]
_PROJECT = ("id", "name", "plan_version_name", "plan_version_root_id", "description", "style",
            "story_seed", "aspect_ratio", "default_image_model", "default_video_model", "default_video_resolution")
_CHARACTER = ("id", "name", "description", "trigger_word", "reference_image_url", "portrait_status", "portrait_model")
_SONG = ("id", "title", "artist", "duration", "bpm", "status", "error_message", "file_url")


def _text(value, label):
    if not value.strip():
        raise StudioError(f"Enter a {label}.")
    return value.strip()


def _confirmed(confirm):
    if confirm is not True:
        raise StudioError("This sends media to a paid provider. Obtain approval first and set confirm=true.")


@tool(read_only=True)
def providers(api: Studio) -> dict:
    """Check studio connectivity and provider key presence. This does not test balances or reveal credentials."""
    return {"status": api.get("health")["status"], "configured": api.get("providers")}


@tool(read_only=True)
def projects(api: Studio) -> dict:
    """List projects and their plan version IDs. Use the desired version ID as project for all actions."""
    rows = api.get("projects")
    return {"projects": [
        {"id": p["id"], "name": p["name"],
         "versions": [pick(v, "id", "name", "scene_count", "scenes_done") for v in p["plan_versions"]]}
        for p in rows
    ]}


@tool(read_only=True)
def project(api: Studio, project: int) -> dict:
    """Show one plan's brief, settings, song, cast and render counts."""
    p = api.project(project)
    return {**pick(p, *_PROJECT), "songs": [pick(s, *_SONG) for s in p["songs"]],
            "characters": [pick(c, *_CHARACTER) for c in p["characters"]],
            "scene_status": dict(Counter(s["status"] for s in p["scenes"]))}


@tool
def create_project(api: Studio, name: str, aspect_ratio: str = "16:9", style: str | None = None,
                   story_seed: str | None = None) -> dict:
    """Create an empty project with an optional visual style and story brief."""
    return pick(api.post("projects", **fields(name=_text(name, "project name"), aspect_ratio=aspect_ratio,
                                             style=style, story_seed=story_seed)), *_PROJECT)


@tool
def edit_project(api: Studio, project: int, name: str | None = None, style: str | None = None,
                 story_seed: str | None = None, description: str | None = None,
                 video_model: str | None = None, resolution: str | None = None,
                 image_model: str | None = None, apply_all: bool = False) -> dict:
    """Edit a plan's brief or generation defaults. apply_all resets existing image and video overrides where compatible."""
    patch = fields(name=_text(name, "project name") if name is not None else None, style=style, story_seed=story_seed,
                   description=description, default_video_model=video_model, default_video_resolution=resolution,
                   default_image_model=image_model)
    if not patch and not apply_all:
        raise StudioError("Choose at least one project field to update.")
    return pick(api.patch(f"projects/{project}", apply_defaults_to_all_scenes=apply_all, **patch),
                *_PROJECT, "defaults_application")


@tool
def new_version(api: Studio, project: int, name: str, copy_scenes: bool = True) -> dict:
    """Fork a plan with the song and active portraits. Optionally copy prompts and frames. Reattach extra references in the new plan."""
    version = api.post(f"projects/{project}/plan-versions", name=_text(name, "version name"), copy_scenes=copy_scenes)
    return pick(version, *_PROJECT)


@tool(read_only=True)
def compare_versions(api: Studio, project: int, other: int) -> dict:
    """Compare two plan version IDs by scene number, including timing, prompts, models and frame settings."""
    a, b = api.project(project), api.project(other)
    if (a.get("plan_version_root_id") or project) != (b.get("plan_version_root_id") or other):
        raise StudioError("Choose two versions of the same project.")
    def details(row):
        return {**pick(row, "audio_start", "audio_end", "description", "image_prompt", "video_prompt", "image_model",
                       "video_model", "resolution", "audio_sync_enabled", "video_reference_mode", "chain_from_prev"),
                "still": bool(row.get("reference_image_url")), "end_target": bool(row.get("target_end_frame_url")),
                "references": [pick(r, "role", "label", "usage", "view") for r in row.get("visual_references", [])]}

    left, right = [{s["order"]: details(s) for s in p["scenes"]} for p in [a, b]]
    changed = {}
    for n in sorted(left.keys() & right.keys()):
        changes = {k: [v, right[n][k]] for k, v in left[n].items() if v != right[n][k]}
        if changes:
            changed[str(n)] = changes
    return {"versions": [project, other], "only_in_first": sorted(left.keys() - right.keys()),
            "only_in_second": sorted(right.keys() - left.keys()), "changed": changed}


@tool(paid=True)
def upload_song(api: Studio, project: int, file: str, title: str, artist: str = "", confirm: bool = False) -> dict:
    """Upload a local song to an empty project and start external transcription and analysis. Requires approval."""
    _confirmed(confirm)
    return pick(api.upload("songs/upload", file, query={
        "project_id": project, "title": _text(title, "song title"), "artist": artist,
    }), *_SONG)


@tool(read_only=True)
def song(api: Studio, project: int, start: float = 0, end: float | None = None) -> dict:
    """Read the saved song and word timings, with speaker labels if present. Optionally filter by seconds. No reanalysis."""
    songs = api.project(project)["songs"]
    if not songs:
        raise StudioError("This version has no song.")
    if not math.isfinite(start) or start < 0 or (end is not None and (not math.isfinite(end) or end <= start)):
        raise StudioError("Choose an increasing time window in seconds.")
    s = songs[0]
    words = json.loads(s.get("transcription_json") or "[]") or []
    window = [w for w in words if w["end"] > start and (end is None or w["start"] < end)]
    return {**pick(s, *_SONG), "words": window,
            "lyrics": s.get("lyrics") if not words or (start == 0 and end is None) else " ".join(w["word"] for w in window)}


@tool
def save_character(api: Studio, project: int, name: str, description: str, character: int | None = None) -> dict:
    """Add a cast member, or edit the character ID returned by project. Does not generate a portrait."""
    path = f"projects/{project}/characters"
    data = {"name": _text(name, "character name"), "description": _text(description, "character description")}
    return pick(api.post(path, **data) if character is None else api.patch(f"{path}/{character}", **data), *_CHARACTER)


@tool(read_only=True)
def models(api: Studio, kind: Literal["video", "image", "llm"] = "video", search: str = "",
           provider: str | None = None, audio: bool = False, first: bool = False,
           last: bool = False, characters: bool = False, seconds: int | None = None,
           resolution: str | None = None, driven: bool = False) -> dict:
    """Find models by name, purpose and input combination. Audio includes song guidance. Driven selects performance modes."""
    if kind != "video" and any([audio, first, last, characters, seconds is not None, resolution, driven]):
        raise StudioError("Frame, song, character, duration and resolution filters apply to video models.")
    results = []
    for key, model in api.get("models")[kind].items():
        if model.get("available") is False:
            continue
        terms = " ".join((key, model["name"], model.get("model_id", ""), model.get("role", ""), model.get("tagline", "")))
        if search.casefold() not in terms.casefold():
            continue
        if kind != "video":
            service = model.get("provider", "openrouter")
            if provider is None or provider.casefold() == service:
                results.append({"id": key, "provider": service, **pick(model, "name", "role", "max_reference_images",
                                "price_per_image", "billing", "input_per_million", "output_per_million",
                                "reasoning_efforts", "default_effort", "note")})
            continue
        for route in model["routes"]:
            if driven and route.get("audioRole") != "drive":
                continue
            if (provider and route["provider"] != provider.casefold()) or (audio and not route["audioReference"]):
                continue
            if (first and not route["firstFrame"]) or (last and not route["lastFrame"]) or (characters and not route["characterReferences"]):
                continue
            if seconds is not None and seconds not in route["durations"]:
                continue
            if resolution and resolution not in route["resolutions"]:
                continue
            limit = route.get("endFrameMaxSeconds", model.get("end_frame_max_seconds"))
            if last and seconds is not None and limit is not None and seconds > limit:
                continue
            results.append({"id": key, **pick(model, "name", "role", "category", "input_image_price"),
                            **pick(route, "provider", "mode", "firstFrame", "lastFrame", "characterReferences",
                                   "maxReferenceImages", "audioRole", "voiceReference", "durations", "resolutions",
                                   "frameAnchoring", "minimumBillableSeconds", "endFrameMaxSeconds",
                                   "restrictions", "referenceNote"),
                            "motion_prompt": model.get("accepts_video_prompt", True),
                            "rates": model.get("audio_pricing" if route["audioReference"] else "pricing", {})})
    return {"kind": kind, "matches": results}


@tool(paid=True)
def generate_portrait(api: Studio, project: int, character: int, image_model: str | None = None,
                      confirm: bool = False) -> dict:
    """After approval, queue one paid portrait from the saved character description and optional image model ID."""
    _confirmed(confirm)
    return api.post(f"projects/{project}/characters/{character}/portrait", **fields(image_model=image_model))


def _row(s):
    first = "previous" if s["chain_from_prev"] else "still" if s.get("reference_image_url") else None
    if s["video_reference_mode"] == "character" and not s["audio_sync_enabled"]:
        first = None
    return {"scene": s["order"], "start": s["audio_start"], "end": s["audio_end"],
            **pick(s, "status", "video_model", "resolution", "lyrics_segment", "description"),
            "song_input": s["audio_sync_enabled"], "mode": s["video_reference_mode"],
            "first": first,
            "last": bool(s.get("target_end_frame_url")), "reference_count": len(s.get("visual_references", []))}


@tool(read_only=True)
def scenes(api: Studio, project: int, scenes: str = "all") -> dict:
    """List the timeline with lyrics, models and inputs. Use visible scene numbers like '2,5-8' or 'all'."""
    selected = scene_selection(api.project(project)["scenes"], scenes)
    return {"project": project, "scenes": [_row(s) for s in selected]}


@tool(read_only=True)
def scene(api: Studio, project: int, scene: int) -> dict:
    """Read the exact prompts, lyrics, mode, frames and media links for one visible scene number."""
    s = api.scene(project, scene)
    return {**_row(s), **pick(s, "image_prompt", "video_prompt", "image_model", "video_model_override",
                              "image_model_override", "reference_image_url", "target_end_frame_url",
                              "video_url", "video_timing_stale", "error_message", "generation_phase"),
            "audio_preview": f"/api/scenes/{s['id']}/audio-chunk?preview=true",
            "references": [pick(r, "id", "label", "role", "usage", "view", "url") for r in s.get("visual_references", [])]}


@tool
def add_scene(api: Studio, project: int, duration: int, description: str, image_prompt: str | None = None,
              video_prompt: str | None = None, video_model: str | None = None, resolution: str | None = None,
              audio: bool | None = None, chain: bool = False) -> dict:
    """Append one shot at the end of the current timeline. Duration is whole seconds. No media is generated."""
    p = api.project(project)
    rows = scene_selection(p["scenes"], "all")
    number = rows[-1]["order"] + 1 if rows else 1
    start = rows[-1]["audio_end"] if rows else 0
    if duration < 1:
        raise StudioError("Duration must be a positive whole number of seconds.")
    new = api.post("scenes", **fields(project_id=project, order=number, audio_start=start,
                                      audio_end=start + duration, description=_text(description, "description"),
                                      video_prompt=video_prompt, image_prompt=image_prompt, video_model=video_model,
                                      resolution=resolution, audio_sync_enabled=audio, chain_from_prev=chain))
    return _row(new)


@tool
def edit_scene(api: Studio, project: int, scene: int, description: str | None = None,
               video_prompt: str | None = None, image_prompt: str | None = None,
               video_model: str | None = None, image_model: str | None = None,
               resolution: str | None = None, audio: bool | None = None, chain: bool | None = None,
               mode: Literal["frame", "character"] | None = None,
               inherit_video: bool = False, inherit_image: bool = False) -> dict:
    """Save new prompts or model/input settings without generating. Use inherit_video or inherit_image to reset defaults."""
    if inherit_video and any(v is not None for v in (video_model, resolution, audio, mode)):
        raise StudioError("Choose inherited or explicit video settings.")
    if inherit_image and image_model is not None:
        raise StudioError("Choose inherited or explicit image settings.")
    patch = fields(description=description, video_prompt=video_prompt, image_prompt=image_prompt,
                   video_model=video_model, image_model=image_model, resolution=resolution,
                   audio_sync_enabled=audio, chain_from_prev=chain, video_reference_mode=mode,
                   video_model_override=False if inherit_video else None, image_model_override=False if inherit_image else None)
    if not patch:
        raise StudioError("Choose at least one scene field to update.")
    row = api.scene(project, scene)
    if chain and (scene == 1 or (mode or row["video_reference_mode"]) == "character"):
        raise StudioError("Chaining needs a previous scene and first-frame mode.")
    result = api.patch(f"scenes/{row['id']}", **patch)
    return {**_row(result), **pick(result, "image_model", "video_prompt", "image_prompt")}


@tool
def retime_scene(api: Studio, project: int, scene: int, duration: int) -> dict:
    """Change one shot's duration in whole seconds and shift subsequent clips. Changed timings require new renders."""
    s = api.scene(project, scene)
    result = api.post(f"scenes/{s['id']}/timing", duration=duration)
    return {"scene": scene, "duration": duration, "shifted_scenes": result["shifted_scenes"]}


@tool(read_only=True)
def check_plan(api: Studio, project: int) -> dict:
    """Check coverage against song length, gaps, overlaps, stale takes, unsupported durations and chain dependencies."""
    p = api.project(project)
    rows = scene_selection(p["scenes"], "all")
    catalog = api.get("models")["video"]
    issues = []
    end = 0
    for s in rows:
        number = s["order"]
        if abs(end - s["audio_start"]) > 0.001:
            issues.append({"scene": number, "issue": "gap" if s["audio_start"] > end else "overlap",
                           "seconds": round(abs(s["audio_start"] - end), 3)})
        end = s["audio_end"]
        model = catalog.get(s["video_model"], {})
        mode = "audio" if s["audio_sync_enabled"] or model.get("requires_audio_input") else s["video_reference_mode"]
        route = next((r for r in model.get("routes", []) if r["mode"] == mode), None)
        def warn(msg):
            issues.append({"scene": number, "issue": msg})
        if s.get("video_timing_stale"):
            warn("Saved take belongs to an older song window.")
        if not route:
            warn("Model or selected input mode unavailable for another render.")
            continue
        if s["duration"] not in route["durations"] or s["resolution"] not in route["resolutions"]:
            warn("Length or resolution unsupported by this mode.")
        if s.get("target_end_frame_url"):
            limit = route.get("endFrameMaxSeconds", model.get("end_frame_max_seconds"))
            if not route["lastFrame"]:
                warn("Closing target unsupported by this mode.")
            elif limit is not None and s["duration"] > limit:
                warn(f"Closing target supports clips up to {limit} seconds. Shorten this scene or clear its last frame.")
        if s["chain_from_prev"]:
            previous = next((r for r in rows if r["order"] == number - 1), None)
            if not previous or not previous.get("extracted_last_frame_url") or previous.get("video_timing_stale"):
                warn("Waiting for previous scene's final frame.")
        elif route["firstFrame"] and not s["reference_image_url"]:
            warn("Missing opening still.")
    duration = p["songs"][0].get("duration") if p["songs"] else None
    if not rows:
        issues.append({"issue": "No scenes yet."})
    if duration is None:
        issues.append({"issue": "Song duration unavailable."})
    elif abs(end - duration) > 0.001:
        issues.append({"issue": "Plan ends before song" if end < duration else "Plan runs past song",
                       "seconds": round(abs(duration - end), 3)})
    return {"project": project, "scene_count": len(rows), "plan_end": end, "song_length": duration, "issues": issues}


def _preview(api, project, scenes, phase, force):
    if force and scenes == "pending":
        raise StudioError("To regenerate, explicitly select scene numbers.")
    if scenes == "pending":
        ids = None
    else:
        selected = scene_selection(api.project(project)["scenes"], scenes)
        ids = [row["id"] for row in selected]
        if not ids:
            raise StudioError("The selection is empty.")
    report = api.post("generation/preflight", project_id=project, phase=phase, force=force, scene_ids=ids)
    if ids is not None and sorted(r["scene_id"] for r in report["scenes"]) != sorted(ids):
        raise StudioError("The scene selection changed. Review the timeline again.")
    if ids is not None and not force:
        existing = {s["id"] for s in selected if (
            bool(s.get("reference_image_url")) if phase == "image" else s["status"] == "done"
        )}
        for row in report["scenes"]:
            if row["scene_id"] in existing and not row.get("resuming"):
                row["ready"] = False
                row["errors"].append("Already generated. Use force for an intentional replacement.")
        report["ready_count"] = sum(row["ready"] for row in report["scenes"])
    return report


@tool(read_only=True)
def preflight(api: Studio, project: int, scenes: str = "pending", phase: PHASE = "video",
              force: bool = False) -> dict:
    """Free provider readiness and USD estimate. scenes accepts 'pending', 'all' or '2,5-8'. Use force for replacements."""
    return _preview(api, project, scenes, phase, force)


@tool(paid=True)
def generate(api: Studio, project: int, scenes: str, max_cost: float, phase: PHASE = "video",
             force: bool = False, confirm: bool = False) -> dict:
    """Queue paid renders after approval and a fresh preflight. Pass scene numbers or 'pending' and a USD estimate ceiling.

    Video generation can also bill for a missing opening still. Check will_generate_image in preflight.
    Actual provider charges can vary. force permits replacing completed takes. Do not retry if submission is uncertain.
    """
    _confirmed(confirm)
    if not math.isfinite(max_cost) or max_cost < 0:
        raise StudioError("Set a nonnegative ceiling in USD.")
    report = _preview(api, project, scenes, phase, force)
    if not report["scenes"]:
        raise StudioError("No matching shots to generate.")
    if report["ready_count"] != report["scene_count"]:
        blocked = [str(s["scene_order"]) for s in report["scenes"] if not s["ready"]]
        raise StudioError("Run preflight to review blocked scenes " + ", ".join(blocked))
    if report["estimated_cost"] > max_cost:
        raise StudioError(f"Estimate of USD {report['estimated_cost']} exceeds the approved USD {max_cost}.")
    ids = {s["scene_id"]: s["scene_order"] for s in report["scenes"]}
    result = api.post("generation/batch", project_id=project, phase=phase, force=force,
                      scene_ids=list(ids), max_estimated_usd=max_cost)
    return {"project": project, "queued": [ids[k] for k in result["scene_ids"]],
            "phase": phase, "estimated_cost": report["estimated_cost"]}


@tool(read_only=True)
def status(api: Studio, project: int) -> dict:
    """Check render progress, active or failed shots, spending by provider and latest assembly URL."""
    p = api.project(project)
    rows = p["scenes"]
    return {"project": project, "counts": dict(Counter(s["status"] for s in rows)),
            "active": [s["order"] for s in rows if s.get("generation_run_id")],
            "attention": [{"scene": s["order"], "error": (s.get("error_message") or "")[:360]}
                          for s in rows if s.get("error_message") or s["status"] == "error"],
            "costs": pick(api.get(f"generation/costs/{project}"), "total_usd", "by_type", "by_provider", "job_count"),
            "assembly": api.get(f"generation/assemble/{project}/status")}


@tool
def assemble(api: Studio, project: int, partial: bool = False) -> dict:
    """Queue a local FFmpeg export from completed clips. Allow a contiguous prefix only with partial=true."""
    rows = api.project(project)["scenes"]
    if not rows or (not partial and any(s["status"] != "done" or s.get("video_timing_stale") for s in rows)):
        raise StudioError("Complete the plan first, or allow a partial export from scene 1.")
    return api.post(f"generation/assemble/{project}")
