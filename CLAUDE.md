# CLAUDE.md — Agent Instructions

This file is read automatically by Claude Code at the start of every
session. If you're an AI agent (Claude / Cursor / Aider / Cline) working
on this codebase, **read this end-to-end before making changes**.

---

## What this project is

An AI-driven music-video studio. User uploads a song → backend extracts
beats / sections / lyrics → LLM plans scenes → image model renders stills
→ video model animates them → ffmpeg assembles the final MP4 with the
song muxed in.

**Video routes are selected per scene and input mode.**
`backend/app/services/video_capabilities.py` describes the combinations
the app actually submits; `/api/models` exposes them as `routes` for the UI.
Provider catalog flags alone do not prove that an input is connected.
- **OpenRouter:** first-frame mode, or separate character-reference mode
  where supported. These modes are exclusive. Wan 3.0 frame mode also
  accepts an optional target end frame, with audio reference off.
- **fal audio reference:** Wan 2.7 and LTX 2.5 Fast use a first frame plus
  the scene's song segment. Wan 2.7 also accepts an optional target last frame
  on this route. Seedance and Wan 3.0 audio routes use scene
  images and character portraits as loose references, not exact first
  frames. Image limits, lengths and qualities vary by route.
- **HeyGen:** image-to-video or reference-to-video, with an optional song
  reference. Read its connected route capabilities rather than assuming
  OpenRouter or fal semantics.
- **fal Kling 3.0 / O3:** separate provider keys. Frame mode combines the
  first frame, optional last frame and up to 3 explicitly selected Elements.
  Each Element pins a front image plus 1–3 additional images, either from
  saved portrait assets or attached character snapshots grouped by name;
  named locations/cast are never implicitly added. O3 supports entering
  characters; V3 binding is intended for subjects visible in supplied frames.
  O3 additionally accepts individual portrait/location images in `image_urls`,
  together with the first frame. A lone attached character front view uses this
  input and is labeled `@ImageN`; adding extra views under the same name creates
  an `@ElementN` instead. The app limits O3 to 4 combined images/Elements, with
  at most 3 multi-view Elements. V3 still requires complete multi-view Elements.
  No uploaded audio, video Elements or generated sound are connected.
  Preserve the saved payload and queue URLs on resume.

**Shared visual inputs:** `SceneReference` stores immutable image snapshots from
uploads, saved scene image versions, portrait versions, or a precise video timestamp
(optionally cropped). Each attachment has a `character` or `location` role and an
`image`, `video`, or `both` usage. `reference_inputs.py` resolves only the requested
phase. Matching explicit character names replace implicit named portraits for that
phase; location images never replace cast. Label each sent image in the outgoing
prompt and preserve provenance in job/asset metadata. Reject unsupported combinations
and combined image limits before generating anything; never quietly drop attachments.
Kling V3 accepts grouped character views; O3 also accepts individual character/location images. First/last-frame
choices are separate exact-frame inputs, not ordinary references. Source regeneration
or deletion must not change a saved snapshot. Saved jobs resume their original inputs.

**AI reference images:** Add image → Generate with AI uses a separate image job
(`request_json.route="reference-image"`, no scene render claim). Snapshot all chosen
guide versions before submission; never silently omit one. The client request UUID
is idempotent, including failed/interrupted jobs. Never auto-retry a paid image call.
Persist provider usage and original output before validating the result. Generated
images remain in the project's AI-image library; only the explicit Add reference /
Use as first/last frame action attaches them, through the same idle-state checks as
other visual inputs. Store source_generation_job_id in snapshot provenance.

Kling prompt tags are route-specific: `@ImageN` is connected only on fal O3;
`@ElementN` is connected on fal Kling V3/O3. Flag unsupported tags immediately
in draft scene settings, and block new paid work in preflight and the pipeline.
Validate tag indices against current inputs on Kling routes. Never rewrite a saved
prompt or reinterpret its numeric bindings silently; character names are translated
into the connected Kling payload's tags at submission. Saved job resumes keep
their original prompt and inputs.

Native generated sound is different from following an existing song.
Audio-reference support does not guarantee perfect singing synchronization;
the original song is used during preview and final assembly.

**Stack:**
- **Backend:** FastAPI + SQLModel + SQLite (`backend/musicvideo.db`)
- **Frontend:** Next.js 16 App Router + React 19 + React Query + TypeScript
  + Tailwind; exact versions are in `frontend/package.json`.
- **AI providers:** OpenRouter for LLM/image/standard video routes; fal for
  supported audio-reference videos and word-level transcription; HeyGen
  for its video routes. Provider credentials are configured separately.
- **Media tools:** ffmpeg + ffprobe (system binaries, must be on PATH)

---

## First-time-on-this-machine checklist

If this is the first time you (the agent) are working in this repo on
this machine, verify these are in place BEFORE making changes:

```bash
# 1. Python version — current launchers require 3.11+
python3 --version            # expect 3.11 or higher
# If too old on macOS:  brew install python@3.11

# 2. ffmpeg + ffprobe on PATH
ffmpeg -version | head -1
ffprobe -version | head -1
# If missing on macOS:  brew install ffmpeg

# 3. Node 20.9+ (Next.js 16)
node --version

# 4. Backend venv exists with deps installed
ls backend/.venv/bin/python  # macOS / Linux
# If missing:  ./start.sh    (or manually: cd backend && python3 -m venv .venv && source .venv/bin/activate && pip install -r requirements.txt)

# 5. .env file with at least OPENROUTER_API_KEY
ls backend/.env || ls .env
# If missing:  cp backend/.env.example backend/.env  (then paste your key)
```

If ANY of those fails, fix it before touching code. The error messages
you'll get from running the wrong-version Python or missing-ffmpeg
environment are cryptic and waste time.

**Run any of these to confirm everything works end-to-end:**

```bash
# Backend imports without error
cd backend && .venv/bin/python -c "from app.main import app; print('ok')"

# Frontend type-check
cd frontend && npx tsc --noEmit

# Full system: ./start.sh then visit localhost:3000 and create a project
```

## Run + verify changes

**Startup options:**

| Option | Command | Notes |
|---|---|---|
| Shell script (macOS/Linux) | `./start.sh` | Supervises both services; creates venv on first run. Optional `--reload`. |
| Batch file (Windows) | `start.bat` | Delegates to the PowerShell launcher. |
| PowerShell (Windows) | `./start.ps1` | Supervises backend + frontend; reload is off by default. Use `-Reload` only when appropriate. |
| **Claude Code Preview** | open Preview panel, pick `backend` + `frontend` from `.claude/launch.json` | Cross-platform; logs render in the preview pane. |

If you're running Claude Code on macOS and using Preview mode, the
launch.json defaults to `python3` (Mac convention). On Windows, swap
to `python` — see the `_comment` field in `.claude/launch.json`.

**Manual** (if you want to avoid the helper scripts):
```bash
# Backend (port 8010)
cd backend
python3 -m uvicorn app.main:app --host 127.0.0.1 --port 8010 --timeout-graceful-shutdown 300

# Frontend (port 3000, proxies /api/* → :8010)
cd frontend
npm run dev
```

Either way: the first launch installs Python + npm deps (~2–3 min);
subsequent starts are instant.

**Always** run these checks before declaring work done:
```bash
# Backend can start
cd backend && .venv/bin/python -c "from app.main import app; print('ok')"

# Frontend type-check
cd frontend && npx tsc --noEmit
```

The user expects clean output from both. Don't ship code that fails either.

When testing in Claude Code Preview, you can:
- Watch backend logs via the `backend` preview tab
- Hit the running frontend via the `frontend` preview tab
- Use the `mcp__Claude_Preview__preview_*` tools to interact with the UI
  (click, fill, screenshot, console_logs, network) — these are pre-
  authorized in `.claude/settings.json`

---

## Code conventions — DO follow

### 1. Storage URLs go through `to_storage_url()`

Every response that returns a public URL for a file in `storage/` must use
the helper in `backend/app/services/urls.py`. Never hardcode `http://localhost:8010/...`.

```python
# ✅ Right
from app.services.urls import to_storage_url
return {"url": to_storage_url(asset.file_path)}

# ❌ Wrong
return {"url": f"http://localhost:8010/storage/{...}"}
```

The base URL is `settings.public_base_url` (env-configurable).

For files **mutated in place** (same filename, new bytes per regen — e.g.
`extracted_last_frame_path` which is always `scene_N_last.jpg`), pass
`cache_bust=True` to append an mtime query string. Otherwise browsers
hold the stale cached version after a regen.

### 2. LLM JSON parsing goes through `parse_llm_json()`

LLM responses are messy — markdown fences, prose wrappers, occasional
singleton-arrays-instead-of-objects. The helper in
`backend/app/services/llm_json.py` handles all of that.

```python
# ✅ Right
from app.services.llm_json import parse_llm_json
parsed = parse_llm_json(raw_response, context="My Feature")

# ❌ Wrong — re-inventing the tolerance logic per call site
parsed = json.loads(raw_response.strip("`json\n"))
if isinstance(parsed, list): parsed = parsed[0]
```

Use `expect="dict"` (default) or `expect="list"`. Errors include the first
300 chars of the raw response in the message — keep that pattern.

### 3. Versioned rows use `make_active()` / `delete_and_promote()`

Several tables share an "exactly one active row per scope" lifecycle:
`SceneAsset` (image/video per scene), `ScenePromptVersion` (image / video
prompt history), `CharacterAsset` (portrait versions). The helpers
in `backend/app/services/versioning.py` enforce the invariant.

```python
# ✅ Right
from app.services.versioning import make_active
make_active(
    db,
    target=new_asset,
    siblings_filter=[SceneAsset.scene_id == scene.id,
                     SceneAsset.asset_type == "image"],
    on_active_change=lambda a: setattr(scene, "reference_image_path", a.file_path),
)
db.commit()

# ❌ Wrong — manual deactivation loops
priors = db.exec(select(SceneAsset).where(...is_active == True)).all()
for p in priors: p.is_active = False
new_asset.is_active = True
db.add(new_asset)
```

### 4. Endpoints have a top-level try/except with traceback logging

`generate_scene_batch`, `generate_continuation_prompt`, and similar
endpoints wrap their entire body. Any unhandled exception logs
`traceback.print_exc()` and surfaces a 500 with a specific message:

```python
try:
    # all the work
    return result
except HTTPException:
    raise  # let intentional ones through
except Exception as e:
    print(f"[my-endpoint] uncaught:")
    traceback.print_exc()
    raise HTTPException(500, f"My endpoint crashed ({type(e).__name__}: {str(e)[:300]}).")
```

Generic "500: Internal Server Error" toasts without detail are the past.
Prompt-validation failures return actionable 502 responses without replacing
saved work. Roll back the request transaction before recording failed LLM
billing in a separate session, or SQLite can block the second writer.

### 5. Schema migrations go through `_apply_schema_migrations()`

SQLModel's `create_all()` only creates new TABLES, it does NOT alter
existing ones to add new fields. Adding a column to an existing model:

1. Add the field to the model in `backend/app/models.py`
2. Add it to the `expected` dict in `_apply_schema_migrations()` in
   `backend/app/main.py`:

```python
expected = {
    "scene": {
        "your_new_column": "VARCHAR",  # or BOOLEAN NOT NULL DEFAULT 0, etc.
    },
}
```

The startup hook runs `ALTER TABLE ADD COLUMN` for any missing fields.

### 6. Frontend confirms use `useConfirm()`, not `window.confirm()`

The codebase replaced all native confirms with an in-app overlay:

```tsx
// ✅ Right
const confirm = useConfirm();
if (await confirm({ title: "Delete X", message: "...", destructive: true })) { ... }

// ❌ Wrong
if (window.confirm("Delete X?")) { ... }
```

The provider is mounted in `app/providers.tsx`. Esc cancels, Enter confirms.

### 7. API errors flow through `request()` which extracts `detail`

`frontend/lib/api.ts`'s `request()` already extracts FastAPI's `{"detail": "..."}`
shape. So when surfacing mutation errors:

```tsx
const errMsg = mutation.error instanceof Error ? mutation.error.message : null;
// errMsg will be like "500: My endpoint crashed (KeyError: 'foo')." — already clean
```

Don't re-parse the message.

### 8. Prompts are written through `_save_prompt_version`

`Scene.image_prompt` and `Scene.video_prompt` are convenience MIRRORS of
the currently-active `ScenePromptVersion`. Writes go through
`_save_prompt_version()` in `routers/scenes.py` which keeps the version
history and updates the mirror via `make_active`'s `on_active_change`
callback. Never write directly to `Scene.image_prompt` from a router or
service — that bypasses the audit trail and the mirror falls out of sync.

### 9. Project defaults and explicit scene overrides

`Project.default_image_model`, `default_video_model` and
`default_video_resolution` provide starting settings for new scenes.
`Scene.image_model_override` and `video_model_override` distinguish inherited
settings from deliberate scene choices. Use `services/image_models.py` and
`services/video_defaults.py` to apply them. Changing project defaults updates
only inheriting scenes' next-generation settings; saved renders and scene
overrides remain intact. Validate all affected scenes before saving a change.
The scene editor owns length, audio reference, frame sources and reference mode.

### 10. Prompts follow the user's brief and actual input roles

`scene_planner.DIRECTOR_RULES` is shared by planning, expansion and continuation.
The user's brief and explicit numbered sequence outrank lyrics, generated song
analysis and visual style. Perform only the current scene's beat; do not invent
an early ending, loop, camera reversal or cut for variety. A continuous camera
move can span multiple scenes. Character/style expansion preserves explicit
identity and visual decisions, adding only compatible unspecified details.

`resolve_story_brief()` uses the requested/saved story seed, then project
description when the seed is absent. An explicit empty string means cleared;
do not restore old directions through truthy fallback logic. The UI's Save brief
action persists direction independently of generating scenes.

Prompt generation uses the selected route's image roles: exact first-frame
inputs are labeled OPENING FRAME; loose audio-route references are labeled
COMPOSITION REFERENCE and carry no exact-seam promise. Character-only mode does
not send the unused scene still. A configured ending image is a separately
labeled TARGET END FRAME, never an opening frame or identity portrait.
Validate complete results before versioning prompts; do not automatically
repeat a paid planning request after an unusable or disconnected response.

---

## Patterns to avoid — DO NOT add back

### OmniHuman / post-process lipsync (LatentSync / MuseTalk / Wav2Lip)

These all got tried (fal OmniHuman, LatentSync, MuseTalk, Wav2Lip via
the lipsync_model field, audio-sync via the audio_sync_enabled field on
v0). OmniHuman has no separate character ref slot — useless for
multi-character scenes. The post-process lipsync models produce visible
artifacts on music vocals (sustained notes, vibrato). All removed.

Current audio-reference routes take song audio as a synthesis input, not
a post-processing mouth overlay. The connected fal/HeyGen routes and their
input combinations are described in `video_capabilities.py`.

Do not reintroduce the post-process lipsync path or OmniHuman. If you
want lipsync on a scene, use the existing audio-sync toggle.

### Automatic targets from the next scene's planned still

Old chaining passed scene N+1's *planned still* to the video model as a
soft target. The model rarely landed on it pixel-perfect → visible seam
discontinuity. **Removed.**

Current chaining uses `Scene.chain_from_prev` (off by default). Scene N+1
uses scene N's **extracted last frame** (real rendered pixels) as a first
frame on exact-frame routes, or a composition reference on reference-only
audio routes. See `generation_service.py` and `_extract_last_frame()`.

An explicit target end frame is a separate, connected feature for Wan 3.0
on OpenRouter in frame mode with audio reference off. The user can pin
another rendered scene's opening frame or upload an ending image. Targets
are immutable snapshots validated by `services/end_frame.py`; changing the
source variant later does not silently change the target. This does not
restore automatic next-planned-still chaining, and the rendered join still
needs visual review.

### Per-clip motion-offset trim in assembly

`_detect_motion_offset()` used to trim leading frames per clip to mask
old chaining's slow-ramp artifact. With old chaining gone, the trim
silently shortened videos. **Removed.** Assembly now rounds each planned
song boundary to the 24 fps output grid. It preserves opening frames and
playback speed, trimming surplus tail frames or holding the last frame
of a short clip so later cuts stay on the original song clock.

### Hardcoded `http://localhost:8010/storage/...` strings

One helper: `to_storage_url()` in `services/urls.py`. Use it.

### Manual `is_active = True/False` loops

One set of helpers: `services/versioning.py`. Use them.

### `window.confirm()` / `window.alert()` popups

`useConfirm()` overlay.

### Re-implementing LLM JSON parsing

`parse_llm_json()`.

### Adding a field to a model without a migration entry

The .db file is gitignored. Developers get a fresh DB on first run, BUT
existing developers already have a DB. New fields must be registered in
`_apply_schema_migrations()` or they'll silently 500 on read.

### `/scenes/auto-plan` and `/scenes/expand-all`

Removed in v1. The single batch endpoint `/scenes/generate-batch`
produces fully-expanded scenes (image_prompt + video_prompt +
description) inline, in batches. Per-scene re-expansion still happens
via `/scenes/{id}/expand-prompts`. Adding a new "plan everything at
once" endpoint is reverting to the v0 architecture — don't.

---

## How the pipeline flows

```
User uploads / generates song
  └─→ songs.upload (POST /songs/upload)
      └─→ audio_analysis.analyze_song()
          ├─→ librosa: BPM, key, beats, sections
          ├─→ fal whisper (if FAL_API_KEY) OR openrouter: lyric transcription
          └─→ openrouter LLM: theme / narrative / mood / visual_world

User clicks "Suggest characters"
  └─→ projects.suggest_characters
      └─→ scene_planner.suggest_characters() → 3 character cards

User clicks "Generate Scenes" or "Just scene 1"
  └─→ POST /scenes/generate-batch (one call per batch of N scenes)
      └─→ scene_planner.plan_scene_batch()
          └─→ openrouter LLM (user brief + exact scene order + prior context)
              → fully-expanded scene dicts inserted into DB

User clicks chain icon `🔗` on a rendered scene
  └─→ POST /scenes/{id}/chain-next
      └─→ ensures scene N+1 exists with chain_from_prev=true, empty prompts

User clicks wand icon `✨` on a chained scene
  └─→ POST /scenes/{id}/continuation-prompt
      └─→ scene_planner.generate_continuation_prompts()
          └─→ Multimodal LLM call: brief + current beat + supporting song context
              + previous final image (anchor or reference, depending on route)
              + optional target ending image
              → video_prompt + 1-line description (NOT image_prompt — chained
              scenes don't use one)

User clicks "Img" on a scene
  └─→ POST /generation/scene (phase="image")
      └─→ BackgroundTask: generation_service.generate_scene(phase="image")
          └─→ openrouter image gen + character refs

User clicks "Vid" on a scene
  └─→ POST /generation/scene (phase="video")
      └─→ BackgroundTask: generation_service.generate_scene(phase="video")
          ├─→ Validate route, timing, quality, aspect and reference count
          ├─→ Resolve selected scene image / prior rendered final image
          ├─→ Build the connected provider's actual payload:
          │     - exact first frame (+ supported explicit end target), OR
          │     - named character portraits, OR
          │     - song excerpt + route-specific frame/reference inputs
          ├─→ Submit once; preserve provider job identity for resume
          ├─→ Poll, download, validate duration, extract final frame
          └─→ _save_asset() via make_active()

User clicks "Assemble final video"
  └─→ POST /generation/assemble/{project_id}
      └─→ BackgroundTask: assembly.assemble_project()
          ├─→ ffmpeg concat (re-encode video)
          ├─→ ffmpeg mux with song audio (-shortest, -movflags +faststart)
          └─→ GenerationJob status="completed", result_path=storage/N/final.mp4
```

---

## Frontend architecture

The studio is a **multi-step workflow** rendered as a stack of "cells":

```
FlowStudio
├── ModelsButton       — header comparison of connected modes/providers/limits
├── ProjectDefaults    — image/video defaults; explicit inheritance per scene
├── StepSongCell        — upload/generate the song + audio analysis
├── StepCharactersCell  — define cast (manual or AI Suggest)
├── StepPlanCell        — Generate Scenes (full song) / Just scene 1
├── StepGenerateCell    — per-scene image / video rendering
└── StepAssembleCell    — assemble final video, scrub strip, download
```

Per-scene UI lives in `cells/generate/`:
- `SceneGenRow.tsx` — scene state, generation actions, uploads, variants,
  preview and settings. `SceneVideoSettings.tsx` owns the draft model,
  quality, length, audio reference and image-source controls, including the
  selected route's actual accepted inputs and reference limits.
  Its header is a single 40px summary row, collapsed by default even for
  unrendered scenes. The expanded editor is two compact toolbar rows, with
  model/length/quality/image choices above mode/source/audio/reference controls.
  Open last-frame targets, Elements and help on demand; keep the target editor
  mounted and its dirty state visible so closing a panel cannot discard a draft
  or unlock generation. Avoid permanent cards for unsupported inputs or help.
- `EndFramePicker.tsx` — supported ending targets from a scene or upload.
- `VisualInputPicker.tsx` — shared image/video-frame/portrait/upload selector with
  exact timestamp, crop, input role, and generation scope. `VisualReferenceStrip.tsx`
  keeps attached thumbnails and Still/Video/Both choices visible in one compact row.
  The scene settings and generation controls stay locked while the picker is open
  or a reference mutation is pending. Backend `visual_inputs.py` rechecks idle state
  after extraction and before committing; no capture can race a generation claim.
- `FrameSlot.tsx` — left/right slot for image / video
- `DescriptionWithPromptTooltip.tsx` — hover preview of the prompts the
  model will see
- `CharacterRefsBadge.tsx` — named character portrait references; separate
  portraits are only sent on routes that support them, not all frame modes.
- `VideoModelCard.tsx`, `SplitGenerateButton.tsx`, `SceneStatus.tsx`,
  `VariantGallery.tsx`, `PromptVersionGallery.tsx`, `ScenePreview.tsx`

**State management:** React Query. Every query key is structured (e.g.
`["project", projectId]`). After a mutation, call `qc.invalidateQueries(...)`
or pass `onSuccess: refresh` where `refresh` invalidates the right key.

**Auto-polling** is wired ad-hoc per cell:
- `StepPlanCell` polls every 2s while the batch loop is running
- `StepAssembleCell` polls `/api/generation/assemble/{id}/status` every 3s
- `StepCharactersCell` polls the project every 2.5s while a portrait is `generating`

---

## File map (where to look for things)

| Concern | File |
|---|---|
| Add a new video model | `backend/app/config.py` (`VIDEO_MODELS` dict) |
| Connected input combinations and limits | `backend/app/services/video_capabilities.py` |
| Project video defaults and overrides | `backend/app/services/video_defaults.py` |
| Explicit ending-image targets | `backend/app/services/end_frame.py` |
| Add a new image model | `backend/app/config.py` (`IMAGE_MODELS` dict) |
| New LLM-driven feature (prompt) | `backend/app/services/scene_planner.py` |
| Change how characters are described | `expand_character_description` in `scene_planner.py` |
| Change how scenes are planned in batch | `plan_scene_batch` in `scene_planner.py` |
| Change the wand (continuation prompt) | `generate_continuation_prompts` in `scene_planner.py` |
| Per-scene generation pipeline | `backend/app/services/generation_service.py` |
| Final ffmpeg assembly | `backend/app/services/assembly.py` |
| Pricing | `backend/app/services/pricing.py` |
| HTTP range request handler (video scrub) | `backend/app/main.py` (`@app.get("/storage/{path:path}")`) |
| Frontend mutation/query helpers | `frontend/lib/api.ts` |
| Frontend shared types | `frontend/lib/types.ts` |
| Confirm dialog system | `frontend/components/ConfirmDialog.tsx` |
| Per-scene UI | `frontend/components/studio/cells/generate/SceneGenRow.tsx` |
| Plan-step UI | `frontend/components/studio/cells/StepPlanCell.tsx` |
| Assembly UI | `frontend/components/studio/cells/StepAssembleCell.tsx` |

---

## Known gotchas

### OpenRouter contract drifts per provider

- **Seedance** has a server-side image-content filter that **refuses
  photoreal portraits as `input_references`** with `InputImageSensitiveContentDetected`.
  The backend used to auto-degrade (drop refs, then first_frame) but
  that silently broke chaining. v1 surfaces the error explicitly so the
  user picks recovery (switch to Kling/Veo, or activate a less
  recognizable portrait variant).
- **Veo** requires `personGeneration="allow_adult"` to render real people.
  We set it on every Veo submission. Without it, Veo refuses.
- **Veo + refs incompatibility**: Veo on OpenRouter ignores
  `input_references` when a `first_frame` is also present. So
  `supports_reference_images=False` for Veo variants in `VIDEO_MODELS`.
- **Kling on OpenRouter** ignores `input_references` entirely (the
  feature is exposed in Kling's native UI but OpenRouter's passthrough
  drops it). So `supports_reference_images=False`.
- **Gemini Image** occasionally returns *text describing the image*
  instead of an image. Auto-retry-on-text in `generate_image` handles
  this; the most common cause is a celebrity name in the prompt
  tripping the likeness filter.

### Backend reload kills in-flight requests

`uvicorn --reload` watches files; saving any Python file kills the worker.
Mitigations:
- Startup uses `--timeout-graceful-shutdown 300` so in-flight requests
  get 5 minutes to finish before reload.
- The batch endpoint (`generate-batch`) makes SHORT LLM calls per batch
  (~5-10s each), so a single bad reload loses at most one batch.
- `start.ps1` leaves reload off by default. Python changes require a
  controlled restart after checking for in-flight jobs.
- Planning submits each batch once. A disconnected response can already
  have incurred a charge; refresh saved state before explicit recovery.

### Scene chaining requires sequential generation

`scene.chain_from_prev` reads `prev_scene.extracted_last_frame_path`,
which only exists after prev's video has been fully rendered. If you
enable chain on scene 5 but scene 4 hasn't been generated yet, video
gen errors out with: *"Scene 5 is chained from scene 4 but that
scene's video hasn't been rendered yet. Generate scene 4 first."*

The continuation-prompt endpoint enforces the same precondition: it
needs the prev's last frame on disk to feed the vision LLM. Don't
parallelize chained scenes.

### Scene timing must remain the user's requested timing

Planning has two explicit modes. **Fixed** retains the exact selected length.
**Variable** lets the planner choose model-supported whole-second durations from
music sections, beat/word timestamps, the brief and each visual action. The first
`generate-batch` call returns a compact whole-song timing outline plus its first
expanded batch in one paid request. Validate the entire outline and all prompts
before replacing scenes. Save it in `Project.scene_timing_plan_json`; subsequent
batches must use that outline, selected video model/quality and input mode.
Do not silently change timing while expanding later prompts. Resume checks the
song, brief/style/cast and saved prefix. `scene_plan_token` prevents replaying
completed adaptive batches; `planning_admission` blocks concurrent planning
requests across tabs. No automatic paid retry is allowed. Planning choices become
project video defaults only after a successful first replacement batch.

`compute_scene_windows()` keeps the requested planning length; it does
not distribute leftover song time across clips. A final full-length clip
may extend past the song, and export trims at the song end. Planning checks
the default model's supported lengths before making a paid LLM call.
Per-scene edits and generation validate the selected route's duration,
quality and aspect. Do not silently shorten a scene to a provider's nearest
supported duration. Preserve original media when repairing duration mismatches.

### `extracted_last_frame_path` is mutated in place

It's always `storage/{project}/extracted/scene_{N}_last.jpg` regardless
of how many times scene N's video has been regenerated. Browsers cache
the URL → stale chain preview. Fix: `to_storage_url(path, cache_bust=True)`
appends an mtime query string. This is the ONLY file the codebase
mutates in place; everything else uses unique-timestamped filenames.

### `Scene.image_prompt` / `Scene.video_prompt` mirror active prompt version

`Scene.image_prompt` and `Scene.video_prompt` are convenience fields
mirroring the **currently-active** `ScenePromptVersion`. Reads go
through the convenience fields (faster); writes go through
`_save_prompt_version` which keeps the version history and updates
the mirror via `make_active`'s `on_active_change` callback.

Don't write directly to `Scene.image_prompt` — bypasses the audit
trail and the mirror falls out of sync.

---

## Test workflow before declaring done

1. **Backend can start:** `cd backend && .venv/bin/python -c "from app.main import app; print('ok')"`
2. **Frontend type-check:** `cd frontend && npx tsc --noEmit` returns nothing
3. **One smoke test in the area you touched.** Examples:
   - Touched planning/expansion? Run mocked provider-contract tests and verify
     malformed responses preserve saved scenes, prompts and billing records.
   - Touched generation? Test provider payloads, input validation and resume
     behavior offline; verify existing media and statuses through the UI.
   - Touched chaining or the wand? Use fixture media and mocked LLM responses
     to verify frame/reference roles and versioned prompt persistence.
   - Touched the URL helper? Hit `GET /api/projects/{id}` and verify URLs
     point at `settings.public_base_url`.

The user gets unhappy when checks pass but actual behavior is broken.
Always smoke-test.

---

## Style + tone (when surfacing to the user)

The user prefers:
- Direct, technical writing
- Specific data over generalities ("the LLM returned 16 words" not "the LLM was concise")
- "What I did + why + what to check" structure for change summaries
- Tables for comparison
- Code blocks for exact changes
- No emoji-heavy filler, no "I'd be happy to..."
- Honest admissions when you don't know — never invent

When making changes:
- Use TodoWrite for any work spanning >3 distinct steps
- Don't ask "should I X?" if X is the obvious next step — just do it
- Trust-but-verify: after refactoring, smoke-test the actual behavior
