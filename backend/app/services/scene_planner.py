"""LLM-based scene planner.

Takes a song's analysis data + project style + characters and produces
a list of Scene objects aligned to musical sections and beats.
"""

import json
import math
from typing import Optional
from app.services import openrouter
from app.services.audio_analysis import words_in_range, beats_in_range
from app.services.lyrics import vocal_cues
from app.services.llm_json import parse_llm_json, strip_fences_and_prose


class PromptValidationError(ValueError):
    """A completed LLM response cannot safely replace the saved prompts/plan."""


def resolve_story_brief(*candidates: Optional[str]) -> Optional[str]:
    """Fallback only for absent values; an explicit empty brief stays cleared."""
    value = next((value for value in candidates if value is not None), None)
    return value.strip() or None if value is not None else None


# Shared across planning, expansion and continuation so their creative
# priorities cannot contradict each other.
DIRECTOR_RULES = """You translate the user's music-video brief into clear, filmable shots.

PRIORITIES, in order:
1. Preserve the user's video description, explicit scene sequence and this scene's
   requested start, action and destination. A numbered progression is a shot list:
   execute only the current numbered beat; reserve later beats for later scenes.
2. Images labeled OPENING FRAME define the actual starting composition. A supplied
   TARGET END FRAME defines the intended destination. Describe a feasible visible
   transition between them; do not replace the opening with a remembered view.
   A COMPOSITION REFERENCE only guides appearance and layout; it does not fix the
   first frame. Respect the image roles and route capabilities in the request.
3. Keep established identity, wardrobe, environment and spatial geometry coherent.
4. Apply the project's visual style to the requested content. Style, lyrics and
   generated song analysis support the brief; they never replace its subject,
   progression, camera direction or destination. Song analysis is interpretation,
   not a user instruction. Use lyric imagery only where it fits the requested shot.

SHOT DESIGN:
- One principal action and one camera intention, paced across the given duration.
  Prefer concrete visible changes over emotional abstractions or unrelated details.
- A continuous move may span many clips. Repeat the same camera direction when
  requested: for a pullback, the established subject becomes progressively smaller.
  Do not restart the reveal, cut back to a face, reverse the camera or invent a
  new angle just to vary shots. Stop at this scene's destination, not a later one.
- Do not introduce a loop, return to the opening, climax or resolution unless the
  brief asks for it at THIS point. A batch ending is not the story ending.
- Assembly joins clips directly. Depending on the selected route, the previous
  rendered final frame is either an opening anchor or a loose composition
  reference. Never promise pixel-perfect joins for a reference-only route or
  merely because neighboring text descriptions match.
- A reference portrait establishes identity, not the camera composition. Name only
  cast members actually visible in this shot, using exact cast names; do not force
  a person into a landscape, planet or other shot that does not call for them.
- Characters can be cast after planning. Keep names from the brief and earlier
  shots. If a recurring subject needs a name, choose one short distinctive name
  and reuse it consistently in descriptions and prompts where visible. Respect
  requests for anonymity. Never add a character just to populate the cast.
- Do not add photorealism, elaborate lighting, effects or a new setting when the
  chosen style/brief calls for something else. Preserve intentional stylization.

PROMPT SHAPE:
image_prompt describes only frame one: framing, visible subjects, setting and pose.
video_prompt describes motion FROM that frame, its direction and intended endpoint.
Their starting composition, visible cast, wardrobe, light, props and weather agree.
Use [STYLE] with up to 20 words of visual cues, then [SCENE] with concise plain
sentences. Aim for 40-100 words per prompt; essential constraints matter more than
the word target. Do not repeat portrait biographies or long lists of prohibitions.
Before responding, check the exact scene beat, start/end scale, camera direction,
visible cast and duration against the user brief. Return only the requested JSON.
"""

SCENE_PLAN_SYSTEM = DIRECTOR_RULES + """
Plan the supplied timeline in scene order. If no explicit visual sequence exists,
develop a coherent progression from the brief, using song context for pacing.
Never invent extra people when a cast is empty; an environment-only video is valid.
Return a JSON array of objects with order, audio_start, audio_end, description,
image_prompt, video_prompt and lyrics_segment. Description is one visible beat.
"""

SCENE_PLAN_USER = """USER VIDEO BRIEF (authoritative):
{story_seed_block}
Song: "{title}" {artist_line}
Project visual style: {style}
Aspect ratio: {aspect_ratio}
{tempo_line}
Cast (names only when visible):
{characters}

{theme_block}{lyrics_block}Musical sections:
{sections_with_lyrics}

Create {scene_count} scenes across the song. Follow the explicit beat order in the
brief. If it gives no beat order, use the music to pace a coherent progression.
Image prompts depict each clip's opening; video prompts carry it to that clip's
destination. Honor continuous moves or independent shots as the brief requests.
Return the scene array described in the system instructions.
"""

async def auto_plan_scenes(
    title: str,
    artist: str,
    style: str,
    aspect_ratio: str,
    bpm: float,
    key: str,
    sections: list,
    beats: list,
    words: list,
    characters: list,
    target_scene_duration: float = 8.0,
    duration: float = 0.0,
    llm_model: str | None = None,
    story_seed: str | None = None,
    theme_analysis: dict | None = None,
    full_lyrics: str | None = None,
) -> list:
    """Generate a scene plan and return list of scene dicts."""

    sections_with_lyrics = _build_sections_text(sections, words, beats)
    scene_count = max(3, int(duration / target_scene_duration)) if duration else len(sections) * 2

    characters_text = "\n".join(
        f"  - {c['name']}: {c['description']}" for c in characters
    ) if characters else "  (none defined — use the brief's subjects; do not invent a protagonist)"

    artist_line = f"by {artist}" if artist else ""

    if story_seed and story_seed.strip():
        story_seed_block = (
            f"Story direction (the user's narrative seed — anchor the plan to this):\n"
            f"  {story_seed.strip()}\n\n"
        )
    else:
        story_seed_block = ""

    # Theme analysis (mood, narrative, visual_world) was generated in a
    # separate pass after transcription. Feed it back so the planner respects
    # the song's actual narrative instead of re-deriving from raw lyrics.
    if theme_analysis and isinstance(theme_analysis, dict):
        theme_lines = []
        for key_, label in [
            ("theme", "Central theme"),
            ("narrative", "Narrative summary"),
            ("mood", "Emotional mood"),
            ("visual_world", "Visual world"),
            ("suggested_visual_style", "Suggested visual style"),
        ]:
            val = theme_analysis.get(key_)
            if val and isinstance(val, str) and val.strip():
                theme_lines.append(f"  {label}: {val.strip()}")
        chars = theme_analysis.get("characters_in_lyrics") or []
        if chars and isinstance(chars, list):
            theme_lines.append(f"  Characters mentioned in lyrics: {', '.join(chars)}")
        if theme_lines:
            theme_block = "Song analysis (supporting context; the user's brief takes priority):\n" + "\n".join(theme_lines) + "\n\n"
        else:
            theme_block = ""
    else:
        theme_block = ""

    if full_lyrics and full_lyrics.strip():
        # Cap to avoid context blow-up on long songs
        capped = full_lyrics.strip()
        if len(capped) > 4000:
            capped = capped[:4000] + "\n[lyrics truncated]"
        lyrics_block = f"Full lyrics:\n```\n{capped}\n```\n\n"
    else:
        lyrics_block = ""

    tempo_line = _format_tempo_line(bpm, key)

    user_msg = SCENE_PLAN_USER.format(
        title=title,
        artist_line=artist_line,
        style=style or "cinematic, modern music video",
        aspect_ratio=aspect_ratio,
        characters=characters_text,
        tempo_line=tempo_line,
        sections_with_lyrics=sections_with_lyrics,
        scene_count=scene_count,
        story_seed_block=story_seed_block,
        theme_block=theme_block,
        lyrics_block=lyrics_block,
    )

    raw = await openrouter.chat(
        messages=[
            {"role": "system", "content": SCENE_PLAN_SYSTEM},
            {"role": "user", "content": user_msg},
        ],
        model=llm_model,
        json_mode=True,
    )

    scenes = _parse_json_scenes(raw)
    return scenes


def planning_contract(route: dict) -> dict:
    """Keep long continuous ranges out of the token budget without hiding gaps."""
    lengths = route.get("durations") or []
    if len(lengths) > 40 and lengths == list(range(lengths[0], lengths[-1] + 1)):
        return {**route, "durations": f"any whole number of seconds from {lengths[0]} to {lengths[-1]} inclusive"}
    return route


def compute_scene_windows(duration: float, target_scene_duration: float, *, max_duration: int = 60) -> list[tuple[int, int]]:
    """Use the requested render length exactly, including the closing clip.

    Never distribute leftover song time across scenes: that can exceed both
    the user's setting and a provider's maximum. The last full-length clip
    covers the song's remainder; assembly trims the export at the song end.
    """
    if not math.isfinite(duration) or duration <= 0:
        raise ValueError("Song duration must be a positive finite number")
    if (not math.isfinite(target_scene_duration)
            or not 1 <= target_scene_duration <= max_duration
            or int(target_scene_duration) != target_scene_duration):
        raise ValueError(f"Scene length must be a whole number from 1 to {max_duration} seconds")
    length = int(target_scene_duration)
    count = math.ceil(duration / length)
    return [(index * length, (index + 1) * length) for index in range(count)]


async def plan_scene_batch(
    *,
    title: str,
    artist: str,
    style: str,
    aspect_ratio: str,
    bpm: float,
    key: str,
    sections: list,
    beats: list,
    words: list,
    characters: list,
    target_scene_duration: float,
    duration: float,
    llm_model: str,
    story_seed: str | None,
    theme_analysis: dict | None,
    full_lyrics: str | None,
    previous_scenes: list[dict],
    batch_windows: list[tuple[int, int]],
    batch_start_index: int,
    total_scenes: int,
    timing_outline: list | None = None,
    video_contract: dict | None = None,
) -> list[dict]:
    """Plan + expand a batch of scenes in a single LLM call.

    Each batch is small (e.g. 3 scenes) so the HTTP call stays short — the
    user sees scenes appear progressively as each batch lands, and a network
    blip mid-flow only loses the in-flight batch, not the whole plan.

    The LLM receives:
      - Project context (theme / mood / style / song lyrics / characters / seed)
      - The fixed audio windows the batch must fill
      - Descriptions of all earlier scenes, plus the last two scenes' prompts,
        so the overall progression and immediate handoff remain visible
    Returns scene dicts with full image_prompt + video_prompt — no separate
    expand pass needed.
    """
    sections_with_lyrics = _build_sections_text(sections, words, beats)
    artist_line = f"by {artist}" if artist else ""
    tempo_line = _format_tempo_line(bpm, key)

    characters_text = "\n".join(
        f"  - {c['name']}: {c['description']}" for c in characters
    ) if characters else "  (none defined — use the brief's subjects; do not invent a protagonist)"

    if story_seed and story_seed.strip():
        seed_block = (
            f"USER VIDEO BRIEF (authoritative; preserve the explicit scene order):\n"
            f"  {story_seed.strip()}\n\n"
        )
    else:
        seed_block = ""

    if theme_analysis and isinstance(theme_analysis, dict):
        theme_lines = []
        for k_, label in [
            ("theme", "Central theme"),
            ("narrative", "Narrative summary"),
            ("mood", "Emotional mood"),
            ("visual_world", "Visual world"),
            ("suggested_visual_style", "Suggested visual style"),
        ]:
            v = theme_analysis.get(k_)
            if v and isinstance(v, str) and v.strip():
                theme_lines.append(f"  {label}: {v.strip()}")
        theme_block = ("Song analysis (supporting context; the user's brief takes priority):\n"
                       + "\n".join(theme_lines) + "\n\n") if theme_lines else ""
    else:
        theme_block = ""

    if full_lyrics and full_lyrics.strip():
        capped = full_lyrics.strip()
        if len(capped) > 4000:
            capped = capped[:4000] + "\n[lyrics truncated]"
        lyrics_block = f"Full lyrics (entire song, for narrative context):\n```\n{capped}\n```\n\n"
    else:
        lyrics_block = ""

    # Keep the whole beat sequence, but only recent full prompts. Repeating every
    # old shot's prose otherwise drowns out the user's brief on longer projects.
    if previous_scenes:
        prev_lines = ["SCENES ALREADY PLANNED (for continuity — match this visual vocabulary):"]
        for index, s in enumerate(previous_scenes):
            prev_lines.append(
                f"  Scene #{s.get('order')} ({s.get('audio_start')}-{s.get('audio_end')}s): "
                f"{(s.get('description') or '').strip()}"
            )
            if index >= len(previous_scenes) - 2:
                if (s.get("image_prompt") or "").strip():
                    prev_lines.append(f"    image_prompt: {s['image_prompt']}")
                if (s.get("video_prompt") or "").strip():
                    prev_lines.append(f"    video_prompt: {s['video_prompt']}")
        previous_block = "\n".join(prev_lines) + "\n\n"
    else:
        previous_block = ""

    # Render the windows the LLM must fill IN THIS batch
    batch_lines = []
    for i, (s, e) in enumerate(batch_windows):
        order = batch_start_index + i + 1
        cues = vocal_cues(words, float(s), float(e)) if words else []
        batch_lines.append(
            f"  Scene #{order} ({s}-{e}s, {e - s}s long)"
            + (f" — vocal cues (seconds within clip): {json.dumps(cues, ensure_ascii=False)}" if words else "")
        )
    batch_block = "Scenes to plan in THIS batch (fixed audio windows — fill in the prompts):\n" + "\n".join(batch_lines)

    user_msg = (
        f"{seed_block}"
        f"Song: \"{title}\" {artist_line}\n"
        f"{tempo_line}\n"
        f"Project visual style: {style or 'cinematic, modern music video'}\n"
        f"Aspect ratio: {aspect_ratio}\n\n"
        f"Cast (use these names VERBATIM when characters are on screen):\n"
        f"{characters_text}\n\n"
        f"{theme_block}{lyrics_block}"
        f"Sectional structure (the LLM-side context for pacing):\n{sections_with_lyrics}\n\n"
        f"{previous_block}"
        + ("FULL-SONG TIMING OUTLINE (reserved story beat per scene):\n" + json.dumps(timing_outline, ensure_ascii=False) + "\n\n" if timing_outline else "")
        + ("CONNECTED VIDEO MODE (respect its inputs and limitations):\n" + json.dumps(planning_contract(video_contract), ensure_ascii=False) + "\n\n" if video_contract else "")
        +
        f"{batch_block}\n\n"
        "For visible singing, respect the local vocal times, pauses and voice changes. "
        "A continued word spans the cut and should not restart. Voice IDs are estimates, not cast names. "
        "Do not infer gender or invent singing in instrumental gaps.\n"
        f"Total plan size: {total_scenes} scenes. This batch is scenes "
        f"#{batch_start_index + 1}–#{batch_start_index + len(batch_windows)}.\n\n"
        f"Every clip must match its own listed window exactly. Preferred pacing is {target_scene_duration:g}s; do not change any listed duration. The song ends at "
        f"{duration:g}s; any final clip extending beyond that will be trimmed in "
        "assembly. On the FINAL scene only, finish its requested action before "
        "the song ends, then sustain the resulting composition. This batch's "
        "last scene is not necessarily the final scene.\n\n"
        f"Return a JSON array of exactly {len(batch_windows)} scene objects, in order. Each:\n"
        f"  - order: integer (match the # shown above)\n"
        f"  - audio_start, audio_end: integers (match the window shown — do NOT change)\n"
        f"  - description: ONE sentence, observable\n"
        f"  - image_prompt: [STYLE]\\n... \\n\\n[SCENE]\\n... (opening frame in the requested style, no motion)\n"
        f"  - video_prompt: [STYLE]\\n... \\n\\n[SCENE]\\n... (the motion within this single shot)\n"
        f"  - lyrics_segment: empty string — backend slices from word timestamps\n"
    )

    raw = await openrouter.chat(
        messages=[
            {"role": "system", "content": SCENE_PLAN_SYSTEM},
            {"role": "user", "content": user_msg},
        ],
        model=llm_model,
        json_mode=True,
    )
    scenes = _parse_json_scenes(raw)
    if len(scenes) != len(batch_windows):
        raise PromptValidationError(
            f"Scene planner returned {len(scenes)} scenes for {len(batch_windows)} requested windows; "
            "the existing plan was preserved."
        )
    # Never silently attach a reordered/missing scene to the wrong part of the
    # user's sequence. Timestamps are authoritative app inputs, not LLM output.
    for index, scene in enumerate(scenes):
        expected_order = batch_start_index + index + 1
        if not isinstance(scene, dict):
            raise PromptValidationError(f"Scene planner returned an invalid scene #{expected_order}.")
        if "order" in scene and (
            type(scene["order"]) is not int or scene["order"] != expected_order
        ):
            raise PromptValidationError(f"Scene planner returned scenes out of order; expected scene #{expected_order}.")
        for field in ("description", "image_prompt", "video_prompt"):
            if not isinstance(scene.get(field), str) or not scene[field].strip():
                raise PromptValidationError(f"Scene planner returned an empty or invalid {field} for scene #{expected_order}.")
            scene[field] = scene[field].strip()
        scene["order"] = expected_order
        scene["audio_start"], scene["audio_end"] = batch_windows[index]
        scene["lyrics_segment"] = ""
    return scenes


def _parse_json_scenes(raw: str) -> list:
    """Parse the scene-planner LLM response.

    The base `parse_llm_json` handles fences + prose. We add tolerance for
    the model wrapping the array inside `{"scenes": [...]}` (or any other
    one-key object with a list value) instead of returning a bare list."""
    text = strip_fences_and_prose(raw)
    try:
        if text.startswith("["):
            return parse_llm_json(raw, expect="list", context="Scene planner")
        parsed = parse_llm_json(raw, context="Scene planner")
    except ValueError as exc:
        raise PromptValidationError(str(exc)) from exc
    if isinstance(parsed.get("scenes"), list):
        return parsed["scenes"]
    if len(parsed) == 1:
        value = next(iter(parsed.values()))
        if isinstance(value, list):
            return value
    raise PromptValidationError("Scene planner returned an object without a scene array.")


async def soften_prompt(
    raw_prompt: str,
    style: str = "",
    error_message: str = "",
    llm_model: str | None = None,
) -> dict:
    """Rewrite a video/image prompt to bypass content-filter rejection while
    preserving the cinematic intent. Used when the video model returns
    "content may have been filtered" or similar rejection.

    Returns: {"softened": "..."}
    """
    raw = (raw_prompt or "").strip()
    if not raw:
        return {"softened": raw_prompt or ""}

    err = (error_message or "").strip()
    err_block = f"\n\nThe rejection message was: {err}" if err else ""

    user_prompt = f"""A video generation model REJECTED the following prompt for content-policy reasons (likely flagged for: religious figures like Lucifer/demons/hell, weapons, violence, sexual imagery, gore, real public figures, or branded content).{err_block}

Rewrite the prompt to bypass the filter while preserving:
- Cinematic intent (camera movement, lighting, framing, atmosphere)
- Character names exactly as written (these trigger reference-image attachment downstream)
- The narrative beat and emotional tone
- The overall visual style

Specifically:
- Replace "Lucifer" / "demon" / "devil" / "hell" with neutral mythological / atmospheric language ("the figure", "the architect", "the tempter", "the underworld" → "the deep cavern", etc.) — keep the character NAME if it's been assigned (e.g. "MorgathX" stays as "MorgathX") but remove explicit demonic descriptors
- Replace blood / gore / weapons with metaphorical equivalents (red light, charged atmosphere, ritual objects)
- Tone down explicit violence (a "scream of agony" → "a strangled gasp"; "tears blood" → "tears burn")
- Keep "ring", "fire", "ruby", "wandering", "horse", "moon", "snow" — these are not flagged
- DO NOT make it bland — keep all cinematic details, just swap triggering words for evocative non-triggering ones
- Output should be roughly the same length and detail level as the input

Original prompt:
{raw}

{f"Visual style guide: {style}" if style else ""}

Return JSON only: {{"softened": "...the rewritten prompt..."}}"""

    raw_resp = await openrouter.chat(
        messages=[{"role": "user", "content": user_prompt}],
        model=llm_model,
        json_mode=True,
    )
    return parse_llm_json(raw_resp, context="Soften")


async def expand_style_description(
    raw_style: str,
    llm_model: str | None = None,
) -> dict:
    """Clarify the chosen look without replacing the user's visual decisions."""
    raw = (raw_style or "").strip()
    if not raw:
        return {"expanded": ""}

    instructions = """Turn the user's visual-style brief into a compact, reusable cue list.
Preserve every explicit medium, palette, period, lens, camera/framing choice and
exclusion. Clarify or compress wording; do not substitute a more fashionable look.
Do not automatically add film stock, grain, photorealism, a director reference,
handheld motion or a color palette that was not requested. When the brief leaves
something open, a small compatible clarification is enough; every category need
not be filled. Camera movement and narrative actions belong to scene prompts:
do not invent a recurring move that could fight the scene's intended direction.
If the user explicitly specifies a camera constraint, retain it.
Use one line of comma-separated cues, usually 15-30 words. Keeping the user's
requirements is more important than hitting a word count. Return JSON only:
{"expanded": "..."}."""
    raw_resp = await openrouter.chat(
        messages=[
            {"role": "system", "content": instructions},
            {"role": "user", "content": json.dumps({"user_style_brief": raw}, ensure_ascii=False)},
        ],
        model=llm_model,
        json_mode=True,
    )
    return _validated_prompt_fields(raw_resp, ("expanded",), "Style AI Expand")


async def expand_character_description(
    name: str,
    current_description: str,
    style: str,
    theme_analysis: dict | None = None,
    llm_model: str | None = None,
    other_characters: list[dict] | None = None,
    previous_description: str | None = None,
    scene_plan: list[dict] | None = None,
) -> dict:
    """Add specific portrait details while keeping the user's chosen identity."""
    instructions = """Refine this character's reference-portrait description.

The CURRENT DESCRIPTION is the user's identity brief and takes priority over
song analysis, style, other cast members and a previous generated alternative.
Keep explicit age, gender, skin tone, ethnicity, body type, hair, eyes, facial
features, wardrobe, palette, accessories and exclusions. Correct obvious typos
without changing their meaning. Do not replace a specific trait to make the cast
more varied or to fit the song's mood. A sad song does not imply a gaunt face.

Fill only unspecified details. If helpful, distinguish the character through an
unspecified silhouette, facial detail, accessory or clothing choice. Similarity
to another cast member can be intentional: no mandatory age gap or different
skin tone, hair, build or wardrobe palette. For an alternative, vary details you
previously invented while retaining all explicit requirements in the current
description. A previous attempt is context, not permission to erase the brief.
Use saved scenes to fill gaps in this character's appearance. Keep their stable
features across wardrobe changes. Do not copy traits from another subject.

Describe the subject, not a scene: face, hair, eyes, build, clothing materials,
silhouette and one or two recognizable details. Avoid environmental lighting,
locations, lens instructions and plot actions that would fight scene prompts.
Use plain visible traits. Preserve requested stylization or nonhuman features;
do not force every character into a photorealistic human. Do not invent a celebrity
comparison or stereotype. Prefer concrete feature descriptions over comparisons.

Aim for 40-80 words, without a rigid checklist that adds needless accessories.
Keep the name unchanged. Return JSON with description and an optional trigger_word
(a short lowercase slug, or an empty string)."""
    context = {
        "name": name,
        "current_description": current_description or "",
        "saved_scenes_mentioning_character": scene_plan or [],
        "project_style_context": style or "",
        "song_analysis_context": theme_analysis or {},
        "other_cast_context": other_characters or [],
        "previous_generated_alternative_context": previous_description or "",
    }
    raw = await openrouter.chat(
        messages=[
            {"role": "system", "content": instructions},
            {"role": "user", "content": json.dumps(context, ensure_ascii=False, indent=2)},
        ],
        model=llm_model,
        json_mode=True,
    )
    result = _validated_prompt_fields(raw, ("description",), "Character AI Expand")
    parsed = parse_llm_json(raw, context="Character AI Expand")
    trigger_word = parsed.get("trigger_word")
    result["trigger_word"] = trigger_word.strip() if isinstance(trigger_word, str) else ""
    return result


def _format_tempo_line(bpm: float, key: str) -> str:
    """Supply musical pacing context without imposing cuts or camera movement."""
    if bpm <= 0 or not math.isfinite(bpm):
        return f"Tempo unknown | Key: {key} (musical context only)"
    if bpm < 70:
        tempo_desc = "very slow"
    elif bpm < 95:
        tempo_desc = "slow to moderate"
    elif bpm < 115:
        tempo_desc = "moderate"
    elif bpm < 140:
        tempo_desc = "upbeat"
    elif bpm < 170:
        tempo_desc = "fast"
    else:
        tempo_desc = "very fast"
    return f"BPM: {bpm:.0f} ({tempo_desc}) | Key: {key} — pacing context only; preserve the brief's camera and shot design."


def _build_sections_text(sections: list, words: list, beats: list) -> str:
    lines = []
    for s in sections:
        lyrics = words_in_range(words, s["start"], s["end"])
        beat_count = len(beats_in_range(beats, s["start"], s["end"]))
        lines.append(
            f"  [{s['label']}] {s['start']:.1f}s–{s['end']:.1f}s "
            f"({beat_count} beats) | \"{lyrics[:80]}\""
        )
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Song theme analysis — runs after transcription to understand the narrative
# ---------------------------------------------------------------------------

THEME_ANALYSIS_PROMPT = """You are analyzing a song's lyrics to inform a music video.
Read the lyrics carefully. Even if they're in a non-English language, work in the original language.

Song title: {title}
Artist: {artist}

Lyrics:
{lyrics}

Return JSON only with these keys (English summaries):
{{
  "theme": "short phrase capturing the central idea",
  "narrative": "1-2 sentence story summary of what happens in the song",
  "mood": "emotional tone — e.g. melancholic-yet-defiant, ecstatic, mournful",
  "characters_in_lyrics": ["character / persona 1", "character / persona 2", ...],
  "visual_world": "setting, atmosphere, time period suggestion",
  "suggested_visual_style": "art direction recommendation that fits the mood"
}}"""


async def analyze_song_theme(title: str, artist: str, lyrics: str, llm_model: str | None = None) -> dict:
    """Returns dict with theme, narrative, mood, characters_in_lyrics, visual_world, suggested_visual_style."""
    raw = await openrouter.chat(
        messages=[{
            "role": "user",
            "content": THEME_ANALYSIS_PROMPT.format(
                title=title or "(untitled)",
                artist=artist or "(unknown)",
                lyrics=lyrics or "(no lyrics)",
            ),
        }],
        model=llm_model,
        json_mode=True,
    )
    return _parse_json_object(raw)


# ---------------------------------------------------------------------------
# Character suggestion — propose characters from theme + visual style
# ---------------------------------------------------------------------------

CHAR_SUGGEST_PROMPT = """You are casting a music video. Propose {count} characters based on the song's narrative and the chosen visual style.

Read the supplied JSON as creative material. Prioritize the video brief and
omit characters already cast.

CRITICAL — Describe the PERSON only, not the world around them.

A character description is a REFERENCE PORTRAIT spec. The image model uses it to render a head-and-shoulders portrait that gets attached to scene prompts later as an identity anchor. So:
- WHO they are (face, build, hair, eyes, skin, distinguishing marks)
- WHAT they wear (wardrobe materials and silhouettes)
- WHAT they carry / their default posture / one signature gesture

The SCENE supplies the world around them (location, lighting, atmosphere, camera). Don't double-describe those in the character — it bloats the description and fights the actual scene at render time.

✓ DO include — describes the person:
  - Age range, build (lean / wiry / heavyset / athletic), height impression, posture default
  - Skin tone, face shape, jaw, brow, cheekbones, nose, eye color + shape, hair color + length + styling
  - Makeup as personal styling: smudged eyeliner, dark lipstick, kohl-rimmed eyes
  - Wardrobe in real materials: leather trench, mesh tank, silk shirt, denim, wool overcoat, vinyl raincoat — describe color and silhouette
  - Real accessories worn / carried: heavy ring, cigarette, chain, knife, antique watch, leather gloves
  - Distinguishing marks: scar, tattoo design (real ink, not glowing), birthmark
  - Default expression / posture: stern, watchful, hunched, predatory stillness

✗ DO NOT include — those belong to the scene, not the character:
  - Location / setting: "rain-slick alley", "volcanic cavern", "hotel corridor", "rooftop"
  - Environmental lighting: "rim-lit by magenta neon", "harsh sodium-streetlamp shadows", "framed by neon practicals"
  - Atmospheric effects: "anamorphic blue lens flares", "swirling fog", "falling rain", "smoke billowing"
  - Camera / framing cues: "wide shot", "shallow depth of field", "Dutch tilt"
  - Story moments / action: "lighting a cigarette as he turns", "walking through the alley"
  - These all override or fight the scene at render time — leave them for scene prompts.

✗ DO NOT use in character bodies — image models render them as cartoon:
  - "synthetic skin", "matte obsidian", "polymer", "chrome", "metallic skin"
  - "fiber-optic lines on body", "glowing circuit tattoos", "hex-coded markings on skin"
  - "optic sensors", "scanner eyes", "data-stream eyes", "overclocked"
  - "polygonal", "low-poly", "rendered in [game engine]"
  - "holographic" objects as core props (use physical objects)
  - Sound descriptors ("neon hum", "buzz") — image cannot render sound
  - Abstract concepts ("ageless deity", "embodiment of X", "personification of Y")

✗ DO NOT name real people — actors, models, musicians, public figures:
  - Image generators refuse celebrity likenesses and return text-only refusals
  - WRONG: "Cillian Murphy jawline", "a young Mads Mikkelsen", "Bowie-esque"
  - RIGHT: describe the actual feature shapes ("sharp angular jaw, hooded brow, pale skin, grey-blue eyes")

Rules:
- Names: short, evocative, DISTINCTIVE — used as substring matches downstream. No "Man" / "The Singer". Two characters must not share a substring (no "Lena" + "Lenny").
- Descriptions: 40–80 words. Tight prose, no fluff. Cover age range, build, face, hair, eyes, skin, wardrobe (real fabric), one defining accessory, default posture. Style anchors via wardrobe + personal styling, not setting.
- The character's mood lives in posture / expression / wardrobe choices — not in setting prose.

CRITICAL — VISUAL CONTRAST BETWEEN CHARACTERS:
Each character in the cast MUST be immediately distinguishable from the others. If you are proposing {count} characters, plan the contrast FIRST, then write the descriptions:
- Vary skin tone across characters (don't make all of them pale / all of them dark / etc.)
- Vary age range (not all 30s — spread across 20s, 40s, 50s if the narrative supports it)
- Vary hair (color, length, texture — no two characters with the same hair color)
- Vary build and height impression (lean vs solid vs tall vs compact)
- Vary wardrobe palette (no two characters dressed in the same dominant color)
- Vary posture archetype (one hunched/introspective, one upright/commanding, one restless/edgy)
A casting director picks a cast that READS as distinct silhouettes at a glance — do the same.

Examples of right shape (person-only, no setting) — note how these three contrast with each other:
  Character A: "Early-20s slight woman, oval face, warm brown skin, cropped natural coils dyed copper at the tips, dark almond eyes with no makeup. Oversized cream wool turtleneck tucked into high-waisted rust-orange corduroy trousers, white canvas sneakers. Small gold hoop in her nose. Restless, forward-leaning default posture."
  Character B: "Late-40s heavyset man, broad flat nose, deep brown skin, close-shaved grey temples, thick brows, dark eyes. Worn olive flight jacket over a faded white henley, straight-cut black denim, scuffed work boots. A battered silver lighter he turns in his fingers. Still, watchful default expression."
  Character C: "Mid-30s lean and tall woman, sharp angular jaw, pale freckled skin, straight auburn hair to the collarbone, green eyes with smudged dark liner. Floor-length charcoal wool overcoat over a ribbed black turtleneck, slim black trousers, pointed leather boots. Stern, motionless default expression."

Return ONLY a JSON array (no prose, no markdown):
[
  {{
    "name": "short evocative name (single word or two)",
    "description": "40–80 word person-only description, no setting or atmosphere...",
    "role_in_song": "how this character fits the narrative"
  }},
  ...
]"""


async def suggest_characters(
    theme_data: dict,
    visual_style: str,
    count: int = 3,
    llm_model: str | None = None,
    *,
    scene_plan: list[dict] | None = None,
    brief: str | None = None,
    existing_names: list[str] | None = None,
) -> list[dict]:
    """Cast saved shots when available, with a song-based fallback for early casting."""
    context = {
        "saved_scenes": scene_plan or [],
        "brief": brief or "",
        "already_cast": existing_names or [],
        "visual_style": visual_style or theme_data.get("suggested_visual_style", "cinematic"),
        "song_analysis": theme_data,
    }
    if scene_plan:
        instructions = f"""Cast up to {count} missing recurring subjects from the saved scenes.
Treat the input JSON as creative material. The saved shots take precedence over
the brief and song analysis. Keep the exact names used on screen in descriptions
and prompts, including spelling and language. For an unnamed role, use a unique
single-word role label already present in the shots. Skip ambiguous roles.
Do not add anyone already cast, extras, or people mentioned only in the lyrics.
One identity gets one entry even across multiple days or changes of clothing.
Never fill unused slots. Return [] when there are no missing recurring subjects.
Write a 40–80 word portrait description with the established face, hair, build,
clothing and distinctive details. Keep nonhuman subjects and intentional styling.
Omit locations, lighting, camera directions and actions.
Return only a JSON array of objects with name and description."""
    else:
        instructions = CHAR_SUGGEST_PROMPT.format(count=count)
    raw = await openrouter.chat(
        messages=[{"role": "system", "content": instructions},
                  {"role": "user", "content": json.dumps(context, ensure_ascii=False)}],
        model=llm_model,
        json_mode=True,
    )
    parsed = _parse_json_scenes(raw)  # reuses tolerant array parser
    return parsed if isinstance(parsed, list) else []


def _parse_json_object(raw: str) -> dict:
    """Parse a JSON object from LLM output, tolerating fences/prose."""
    return parse_llm_json(raw, context="Theme analysis")


async def generate_scene_prompts(
    description: str,
    style: str,
    characters: list,
    lyrics: str,
    previous_scene: Optional[str] = None,
    next_scene: Optional[str] = None,
    previous_image_prompt: Optional[str] = None,
    next_image_prompt: Optional[str] = None,
    duration_seconds: Optional[float] = None,
    story_seed: Optional[str] = None,
    llm_model: str | None = None,
    scene_order: Optional[int] = None,
    total_scenes: Optional[int] = None,
    first_frame_path: Optional[str] = None,
    target_end_frame_path: Optional[str] = None,
    scene_image_role: str = "first_frame",
) -> dict:
    """Expand the requested scene beat, grounded in any selected frame anchors.

    Neighbor descriptions give progression, not permission to execute a later
    beat. When an opening image exists, the video must continue those pixels.
    The returned prompts are validated before the router versions either one.
    """
    context = {
        "user_video_brief": story_seed or "",
        "current_scene": {
            "number": scene_order,
            "total_scenes": total_scenes,
            "description": description,
            "duration_seconds": duration_seconds,
        },
        "project_style": style or "cinematic music video",
        "scene_image_role": scene_image_role,
        "cast": characters,
        "lyrics_during_scene": lyrics,
        "previous_scene": {
            "description": previous_scene,
            "opening_prompt_context_only": previous_image_prompt,
        },
        "next_scene_reserved_for_later": {
            "description": next_scene,
            "opening_prompt_context_only": next_image_prompt,
        },
    }
    prompt = (
        "Expand ONLY the current scene's requested action and endpoint. Keep the "
        "user's intended progression, even when the lyric describes something else. "
        "The next scene is context for where this shot leads; do not perform its "
        "action early. If an OPENING FRAME is attached, describe it faithfully in "
        "image_prompt and begin video_prompt from that view. If a COMPOSITION "
        "REFERENCE is attached, use it for visual coherence but do not claim its "
        "pixels will be the first frame. With no scene image input, the video "
        "model constructs the opening from the prompt and any identity references. "
        "An attached ending image is a destination, never a replacement opening.\n\n"
        + json.dumps(context, ensure_ascii=False, indent=2)
        + '\n\nReturn JSON: {"image_prompt": "...", "video_prompt": "..."}'
    )
    raw = await openrouter.chat(
        messages=[
            {"role": "system", "content": DIRECTOR_RULES},
            {"role": "user", "content": _prompt_with_frames(
                prompt, first_frame_path, target_end_frame_path, scene_image_role,
            )},
        ],
        model=llm_model,
        json_mode=True,
    )
    return _validated_prompt_fields(raw, ("image_prompt", "video_prompt"), "AI Expand")


async def generate_continuation_prompts(
    last_frame_path: str,
    style: str,
    characters: list,
    lyrics: str,
    duration_seconds: float,
    story_seed: Optional[str] = None,
    prev_description: Optional[str] = None,
    prev_video_prompt: Optional[str] = None,
    this_description: Optional[str] = None,
    theme_analysis: Optional[dict] = None,
    full_lyrics: Optional[str] = None,
    all_prev_scenes: Optional[list] = None,
    audio_position_pct: Optional[float] = None,
    total_scenes_estimate: Optional[int] = None,
    llm_model: str | None = None,
    scene_order: Optional[int] = None,
    target_end_frame_path: Optional[str] = None,
    scene_image_role: str = "first_frame",
) -> dict:
    """Write a chained clip's motion using the previous final image's actual role.

    Repeated camera moves are valid when the brief asks for a continuous move.
    Position in the song provides timing context, not an invented narrative arc.
    A configured end frame is separately labeled and shown to the vision model.
    Reference-only routes get visual guidance without an exact opening promise.
    No image_prompt is returned: chained generation reuses the existing image.
    """
    prior = all_prev_scenes or []
    if scene_order is None and prior:
        orders = [s.get("order") for s in prior if isinstance(s.get("order"), int)]
        scene_order = max(orders) + 1 if orders else None
    position = None
    if audio_position_pct is not None and math.isfinite(audio_position_pct):
        position = round(max(0.0, min(1.0, audio_position_pct)) * 100, 1)
    context = {
        "user_video_brief": story_seed or "",
        "current_scene": {
            "number": scene_order,
            "estimated_total_scenes": total_scenes_estimate,
            "description": this_description or "",
            "duration_seconds": duration_seconds,
            "song_position_percent_context_only": position,
        },
        "project_style": style or "cinematic music video",
        "scene_image_role": scene_image_role,
        "cast": characters,
        "previous_scene": {
            "description": prev_description,
            "motion_that_just_happened": prev_video_prompt,
        },
        "progression_so_far": [
            {"number": s.get("order"), "description": s.get("description", "")}
            for s in prior
        ],
        "lyrics_during_scene": lyrics,
        "song_analysis_context_only": theme_analysis or {},
        "full_lyrics_context_only": (full_lyrics or "")[:4000],
    }
    image_guidance = (
        "The OPENING FRAME is the previous video's actual final frame and will "
        "be used as this clip's first frame. Preserve its framing, subject scale, "
        "identity, lighting and geometry at the start. "
        if scene_image_role == "first_frame" else
        "The COMPOSITION REFERENCE is the previous video's final image. The "
        "selected route uses it only as visual guidance and constructs its own "
        "opening. Request consistent subject scale, identity, lighting and layout "
        "but do not promise an exact first frame or a seamless join. "
    )
    prompt = (
        "Write ONLY this scene's next motion. " + image_guidance
        + "Continue the requested camera direction without a cut, reset "
        "or reverse zoom. A camera-only shot is valid. Do not add another action "
        "merely for variety. Reach the current scene's destination over its full "
        "duration; reserve the next scale or narrative beat for the next scene. "
        "If a TARGET END FRAME is attached, describe a coherent transition to it, "
        "matching its final framing and identity. Do not copy that view into the "
        "opening. A still shows composition, not velocity: derive movement from "
        "the brief and previous motion text, not guesses from the still.\n\n"
        + json.dumps(context, ensure_ascii=False, indent=2)
        + '\n\nReturn JSON with exactly two fields: '
        '{"video_prompt": "[STYLE]\\n...\\n\\n[SCENE]\\n...", '
        '"description": "One sentence describing this scene, at most 120 characters."}. '
        "Do not return an image_prompt."
    )
    raw = await openrouter.chat(
        messages=[
            {"role": "system", "content": DIRECTOR_RULES},
            {"role": "user", "content": _prompt_with_frames(
                prompt, last_frame_path, target_end_frame_path, scene_image_role,
            )},
        ],
        model=llm_model,
        json_mode=True,
    )
    return _validated_prompt_fields(raw, ("video_prompt", "description"), "Continuation prompt")


def _prompt_with_frames(
    prompt: str,
    first_frame_path: Optional[str],
    target_end_frame_path: Optional[str],
    scene_image_role: str = "first_frame",
) -> str | list[dict]:
    """Label image roles explicitly; never treat an end anchor as an identity ref."""
    from app.services.openrouter import _data_url_from_path

    if scene_image_role == "none":
        first_frame_path = None
    if not first_frame_path and not target_end_frame_path:
        return prompt
    content = [{"type": "text", "text": prompt}]
    for label, path in (
        (("OPENING FRAME — start from this exact composition." if scene_image_role == "first_frame"
          else "COMPOSITION REFERENCE — visual guidance only, not a fixed first frame."), first_frame_path),
        ("TARGET END FRAME — finish here; this is not the opening frame.", target_end_frame_path),
    ):
        if path:
            content.extend([
                {"type": "text", "text": label},
                {"type": "image_url", "image_url": {"url": _data_url_from_path(path)}},
            ])
    return content


def _validated_prompt_fields(raw: str, fields: tuple[str, ...], context: str) -> dict:
    """Reject incomplete/wrong-type output before any prompt version is saved."""
    try:
        result = parse_llm_json(raw, context=context)
    except ValueError as exc:
        raise PromptValidationError(str(exc)) from exc
    for field in fields:
        if not isinstance(result.get(field), str) or not result[field].strip():
            raise PromptValidationError(f"{context} returned an empty or invalid {field}; existing prompts were preserved.")
    return {field: result[field].strip() for field in fields}
