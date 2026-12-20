# Music Video Studio

Music Video Studio is a local-first workflow for turning a song into a planned,
generated, and assembled music video:

`song -> analysis -> characters -> scene plan -> image/video clips -> final MP4`

The backend is FastAPI + SQLModel + SQLite. The frontend is Next.js 16,
React 19, TypeScript, React Query, and Tailwind. ffmpeg/ffprobe validate and
assemble media.

## Quick start

Prerequisites:

- Python 3.11+
- Node.js 20.9+
- ffmpeg and ffprobe on `PATH`
- API keys for the providers you use

On Windows:

```powershell
Copy-Item backend/.env.example backend/.env
# Fill in backend/.env, then:
./start.ps1
```

`start.bat` is a wrapper around the same PowerShell launcher. Both services run
in one terminal and stop together with Ctrl+C.

On macOS/Linux:

```bash
cp backend/.env.example backend/.env
# Fill in backend/.env, then:
./start.sh
```

The launchers create `backend/.venv`, install dependencies only when lock files
change, and start both services in the current terminal.

The backend runs without automatic code reload so editing a file cannot interrupt
a paid generation. For backend development, opt in with `./start.ps1 -Reload`
or `./start.sh --reload`, then avoid code edits during generation. Restart the
launcher to apply backend changes in normal mode. The launcher sets the frontend
API destination to `http://127.0.0.1:8010` so a stale `frontend/.env.local` cannot
disconnect the app from the backend it just started.

| Service | URL |
|---|---|
| Frontend | http://localhost:3000 |
| Backend | http://localhost:8010 |
| API docs | http://localhost:8010/docs |

The servers bind to loopback by default. The app has no user authentication, so
do not expose either port to a network without adding an authenticated reverse
proxy and reviewing the API threat model.

## CLI and assistant tools

Start the studio, then run `.\studio.cmd projects` on Windows or
`python3 studio.py projects` on macOS and Linux. Use a plan version ID and the
scene numbers displayed in Generate. `preflight` checks readiness and estimates
cost without starting renders.

The same commands are available through the project MCP settings for Codex and
Claude Code. See the [CLI and MCP guide](docs/STUDIO_TOOLS.md) for examples,
the inspection-only mode, and how to set a render budget.

## Configuration

Copy [`backend/.env.example`](backend/.env.example) to `backend/.env`.

| Variable | Required for |
|---|---|
| `OPENROUTER_API_KEY` | LLM planning, image generation, and OpenRouter video routes |
| `FAL_API_KEY` | fal video/audio-reference routes and word-level transcription |
| `STORAGE_DIR` | Optional generated-media location |
| `PUBLIC_BASE_URL` | Optional backend URL used in asset links |

Open **Models** from Projects or the studio header. Select the inputs you
need together to see compatible provider modes. The [model guide](docs/MODEL_CATALOG.md)
covers all nine video models, three image models and three planning assistants.
New projects default to HappyWan, Nano Banana 3 and Gemini 3.5 Flash Lite
unless a supported override is configured. Saved media remains playable
when its model retires. Choose a current model before creating another take.
Model defaults and prices live in [config.py](backend/app/config.py).
The Projects page reports configured keys. It does not check balances.
Restart the backend after editing `backend/.env`.

## Workflow

1. **Song** — Upload a track. The studio detects beats and sections locally.
   For lyrics it sends the audio to fal Whisper for word timestamps, with
   OpenRouter as a text-only fallback. Export always uses the original song.
2. **Characters** — Optionally add recurring cast members. The active portrait
   follows a name in a scene or prompt. Explicitly attached views stay pinned.
3. **Scene plan** — Choose the video model and input mode before splitting.
   Use adaptive cuts for musical phrasing or fixed lengths for predictable clips.
   Add a scene manually or create another version to try a different edit.
   Select a shot in the timeline for timing, descriptions and prompts.
4. **Generate** — Pick a scene, then open **Settings & inputs**. Set its
   first frame, link the previous ending, or choose reference mode. A linked
   scene waits for its source. Models that use composition guides can change
   the framing. Choose an optional last image where supported. Use **Add image**
   for portraits, uploaded images, stills, frames captured from other videos,
   or a new AI-generated reference. Set each attachment to Still, Video or Both.
   In song and reference mode, an existing image plus cast references can guide
   the shot. Portraits alone also work without generating a paid still.
   Check the provider, timing, inputs and estimated cost before confirming.
5. **Export** — Review the sequence and assemble the finished opening or full
   video. Complete missing shots and resolve overlapping takes first.

**Defaults** applies to the current plan version. Save to preserve scene overrides.
Apply to all scenes requires confirmation and reports incompatible clips. Previous
renders stay in history. If a render was interrupted, look for **Resume video**
before starting a replacement.

## Reliability model

- Uploads are size-bounded, media-probed, and written through controlled paths.
- Scene generation uses an atomic ownership token, preventing duplicate runs.
- OpenRouter and fal task handles are persisted when the provider offers
  them. After a backend restart, Retry resumes the saved task instead of paying
  for a second submission.
- New output files are activated only after validation; failed replacements do
  not destroy the previous usable asset.
- SQLite enables foreign keys, WAL, a busy timeout, uniqueness invariants, and
  startup recovery for interrupted local work.
- A consistent database backup is created before compatibility schema changes.
- The Windows launcher forces UTF-8 so Unicode prompts and logs cannot trigger
  legacy `charmap` failures.

Provider calls that do not return a durable remote task handle cannot be resumed
exactly after a process crash. See [`AUDIT.md`](AUDIT.md) for the remaining
production limitations and recommended next architecture.

## Development checks

Backend:

```powershell
cd backend
./.venv/Scripts/python.exe -m pip install -r requirements-dev.txt
./.venv/Scripts/python.exe -m ruff check app tests --select F,E9
./.venv/Scripts/python.exe -m pytest -q
./.venv/Scripts/python.exe -m pip_audit -r requirements.txt
```

Frontend:

```powershell
cd frontend
npm ci
npm run check
npm audit --audit-level=high
```

The same checks run in [`.github/workflows/ci.yml`](.github/workflows/ci.yml).

## Data and backups

- SQLite database: `backend/musicvideo.db`
- Generated media: `backend/storage/` unless `STORAGE_DIR` overrides it
- Automatic migration backups: `backend/backups/`

Database paths are local-machine paths. Copying only the database to another
machine does not copy its media; migrate the database and storage directory
together.

## Code map

```text
backend/app/
  main.py                    application lifecycle and storage streaming
  database.py                SQLite configuration, migrations, invariants
  routers/                   projects, songs, scenes, generation APIs
  services/
    generation_service.py    image/video orchestration and remote resume
    media_files.py           bounded uploads and ffprobe validation
    assembly.py              normalized ffmpeg assembly
    pricing.py               preflight and recorded cost calculations
    openrouter.py             OpenRouter API client
    fal_client.py             fal queue submit/poll/cancel client

frontend/
  app/                       Next.js routes
  components/studio/         five-step project workflow
  lib/api.ts                 typed fetch client
  lib/types.ts               shared frontend domain types
```

## Current scope

This is a strong local single-user application, not yet a multi-user production
service. The next meaningful architectural step is a durable worker queue and
proper schema migrations, not a wholesale UI rewrite. Details and priorities are
in [`AUDIT.md`](AUDIT.md).
