"""One opening planning call chooses musical timing and expands its first batch."""
import hashlib
import json
import math

from app.services import openrouter
from app.services.llm_json import parse_llm_json
from app.services.scene_planner import DIRECTOR_RULES, PromptValidationError, planning_contract


def song_signature(song):
    return hashlib.sha256(json.dumps([song.id, song.duration, song.bpm, song.lyrics, song.beats_json,
                                     song.sections_json, song.transcription_json], ensure_ascii=False).encode()).hexdigest()


def validate_timeline(outline, duration, allowed):
    if not math.isfinite(duration) or duration <= 0:
        raise PromptValidationError("The song needs a known positive duration before planning.")
    if not isinstance(outline, list) or not outline or len(outline) > math.ceil(duration / min(allowed)):
        raise PromptValidationError("The planner returned an invalid or unnecessarily long timing outline.")
    windows, start = [], 0
    for index, item in enumerate(outline):
        if not isinstance(item, dict) or type(item.get("duration")) is not int or item["duration"] not in allowed:
            raise PromptValidationError(f"Scene {index + 1} has a duration unsupported by the selected video mode.")
        if not isinstance(item.get("beat"), str) or not item["beat"].strip():
            raise PromptValidationError(f"Scene {index + 1} needs a visible story beat in the timing outline.")
        end = start + item["duration"]
        if start >= duration:
            raise PromptValidationError("The timing outline continues after the song has already ended.")
        windows.append((start, end))
        start = end
    if start < duration or start - duration >= min(allowed):
        raise PromptValidationError("The timing outline must cover the entire song with less than one minimum-length clip of excess at the end.")
    return windows


def validate_batch(scenes, windows, start_index):
    if not isinstance(scenes, list) or len(scenes) != len(windows):
        raise PromptValidationError(f"The planner must return {len(windows)} complete scenes for this batch.")
    for index, scene in enumerate(scenes):
        order = start_index + index + 1
        if not isinstance(scene, dict) or type(scene.get("order")) is not int or scene["order"] != order:
            raise PromptValidationError(f"The planner returned scenes out of order; expected scene {order}.")
        for field in ("description", "image_prompt", "video_prompt"):
            if not isinstance(scene.get(field), str) or not scene[field].strip():
                raise PromptValidationError(f"Scene {order} is missing {field}.")
            scene[field] = scene[field].strip()
        scene["audio_start"], scene["audio_end"] = windows[index]
    return scenes


async def plan_adaptive_opening(*, song, project, characters, brief, preferred_length, route, batch_size, llm_model):
    allowed = route["durations"]
    # Word timestamps and musical boundaries are the actual analyzed song;
    # no fresh analysis, transcription or video generation is submitted here.
    def parsed(value, fallback):
        try:
            return json.loads(value or "null") or fallback
        except (ValueError, TypeError):
            return fallback
    context = {
        "user_video_brief_authoritative": brief,
        "style": project.style or "", "aspect_ratio": project.aspect_ratio,
        "cast": [{"name": c.name, "description": c.description} for c in characters],
        "song": {"title": song.title, "artist": song.artist, "duration": song.duration,
                 "bpm": song.bpm, "key": song.key, "lyrics": song.lyrics,
                 "words": parsed(song.transcription_json, []), "sections": parsed(song.sections_json, []),
                 "beats": parsed(song.beats_json, []), "analysis_supporting_only": parsed(song.theme_analysis, {})},
        "connected_video_mode": planning_contract(route), "preferred_scene_length": preferred_length,
    }
    prompt = (
        "Choose a coherent FULL-SONG timing outline and expand only its opening batch in ONE response. "
        "Vary scene lengths deliberately: use lyric phrase endings, musical section changes, rhythmic energy, "
        "instrumental breathing room and how long each visual action needs. Avoid cutting spoken/sung phrases "
        "or switching away mid-word. For visible singing, use word start/end times to specify local entrances, "
        "pauses and exits in each prompt. Speaker IDs are estimates, never proof of a name or gender. "
        "Prefer cuts in vocal gaps "
        "when a nearby supported whole-second boundary is available. Word/beat boundaries need not be exact "
        "because supported clip lengths take precedence. Do not force every clip to the preferred length. "
        "Honor the user's visual sequence and tone; lyrics are pacing context, not a requirement for literal illustration. "
        "Do not add action beats or characters just to fill a timing slot. Keep each shot achievable in the connected model. "
        "Use ONLY the listed allowed durations. Start at 0, keep every scene contiguous, cover the entire song, "
        "and minimize final overshoot to less than the shortest supported clip; assembly trims that tail. "
        "No scene may start after the song ends. A target ending image is not automatically supplied. "
        "The capability flags describe available options, not inputs already attached. Separate character Elements "
        "must be selected later; normally establish visible cast in the opening still. "
        "Do not promise mouth synchronization when audioReference is false. References do not grant pixel-perfect joins.\n\n"
        + json.dumps(context, ensure_ascii=False)
        + '\n\nReturn JSON {"timeline":[{"duration":8,"beat":"one concise visible story beat"},...],'
        + '"scenes":[{"order":1,"description":"...","image_prompt":"...","video_prompt":"..."},...]}. '
        + f"timeline covers the whole song. scenes contains exactly the first {batch_size} scenes, or all scenes if fewer. "
        "Use the chosen durations and timeline beats in those prompts. image_prompt describes its opening; "
        "video_prompt describes one shot's motion. Keep prompts concise. Do not expand the remaining scenes yet."
    )
    raw = await openrouter.chat(messages=[{"role": "system", "content": DIRECTOR_RULES},
                                           {"role": "user", "content": prompt}], model=llm_model, json_mode=True)
    try:
        result = parse_llm_json(raw, context="Adaptive scene plan")
    except ValueError as exc:
        raise PromptValidationError(str(exc)) from exc
    windows = validate_timeline(result.get("timeline"), song.duration, allowed)
    scenes = validate_batch(result.get("scenes"), windows[:batch_size], 0)
    return result["timeline"], windows, scenes
