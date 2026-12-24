# Music Video Studio

Music Video Studio is a local-first workflow for turning a song into a planned,
generated, and assembled music video:

`song -> analysis -> scene plan -> optional characters -> image/video clips -> final MP4`

The backend is FastAPI + SQLModel + SQLite. The frontend is Next.js 16,
React 19, TypeScript, React Query, and Tailwind. ffmpeg/ffprobe validate and
assemble media.

## Quick start

Prerequisites:

- Python 3.11+
- Node.js 20.9+
- ffmpeg and ffprobe on `PATH`
- API keys for the providers you use, or a local Codex sign-in for ChatGPT writing and images

On Windows:

```powershell
./start.ps1
```

`start.bat` is a wrapper around the same PowerShell launcher. Both services run
in one terminal and stop together with Ctrl+C.

On macOS/Linux:

```bash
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

Open **Connections** in the Projects or studio header to add, replace or remove
OpenRouter and fal API keys. Saved keys take effect for new requests across
projects. Removing a local override restores the environment key if one exists.
The screen reports configuration only. It doesn't test provider balances.

### ChatGPT via Codex

1. Sign in with ChatGPT in Codex. The Windows launcher detects the desktop
   app automatically. If you use the [Codex CLI](https://developers.openai.com/codex/cli/),
   run `codex login` and choose **Sign in with ChatGPT**. Restart Studio after
   installing Codex.
2. Select **Connections → Connect ChatGPT**. This checks the sign-in and
   reads the available models without starting a generation. Use **Refresh
   models** after switching accounts or updating Codex.
3. In **Scene plan**, choose a ChatGPT assistant and reasoning level. Other
   writing tools for the same plan on this device use that choice too.
   Choose **ChatGPT Images** separately in **Defaults**, on a portrait,
   for a scene still, or under **Add image**.

Studio uses the [Codex app server](https://developers.openai.com/codex/app-server)
over local standard input/output. Each request starts a new ephemeral thread
and sends the relevant prompt, lyrics and selected images to ChatGPT. Existing
chat history stays separate. Codex manages [authentication](https://developers.openai.com/codex/auth).
Studio saves only model information and the last check time. Disconnecting
removes those settings and leaves the CLI signed in.

ChatGPT plan usage and limits apply. Studio tracks this usage separately from
API dollar estimates. A failed ChatGPT request never retries through OpenRouter.
Transcription and video generation keep their own providers.

### Local storage and provider keys

Credentials belong to the OS user running the local backend. They are separate
from the repository, project data and video exports. Windows uses current-user
DPAPI under `%LOCALAPPDATA%\MusicVideoStudio`. On macOS/Linux the backend uses
unencrypted files with mode 0600 under `$XDG_CONFIG_HOME/music-video-studio`
(default `~/.config/music-video-studio`). Keep these directories private.
Clones running under the same OS user on the same machine share this configuration.

Alternatively copy [`backend/.env.example`](backend/.env.example) to `backend/.env`.
Restart the backend after editing environment variables.

| Variable | Required for |
|---|---|
| `OPENROUTER_API_KEY` | OpenRouter assistants, images, transcription fallback and video routes |
| `FAL_API_KEY` | fal video/audio-reference routes and word-level transcription |
| `STORAGE_DIR` | Optional generated-media location |
| `PUBLIC_BASE_URL` | Optional backend URL used in asset links |

Open **Models** from Projects or the studio header. Select the inputs you
need together to see compatible provider modes. The [model guide](docs/MODEL_CATALOG.md)
covers the video, image and planning options, including the optional ChatGPT connection.
New projects default to HappyWan, Nano Banana 3 and Gemini 3.5 Flash Lite
unless a supported override is configured. Saved media remains playable
when its model retires. Choose a current model before creating another take.
Model defaults and prices live in [config.py](backend/app/config.py).

### Optional YouTube connection

1. For a single account, choose [Personal mode](https://console.cloud.google.com/auth/overview/personal)
   and create a Desktop app client. Only the creating Google account can sign in.
   Existing External projects cannot convert to Personal. An External client in
   Testing requires a listed test user and [authorization expires after seven days](https://support.google.com/cloud/answer/15549945).
2. Download the client JSON **outside this repository**. Enable
   [YouTube Data API v3](https://console.cloud.google.com/apis/library/youtube.googleapis.com)
   in the same project. Studio uses `youtube.upload` and `youtube.readonly`
   to upload and confirm the destination channel. Import the JSON under **Connections →
   YouTube**, select **Connect to YouTube**, and sign in on the same computer that
   runs Studio. The [desktop sign-in flow](https://developers.google.com/identity/protocols/oauth2/native-app)
   uses a temporary loopback port and expires after five minutes.
   If the download is unavailable, choose **Enter client details** and use the
   desktop client ID and secret shown by Google. To switch from Testing, choose
   **Replace JSON** or **Enter client details** and then **Sign in to switch**.
   The current connection stays in place until Google confirms the new one.
   **Cancel switch** restores the original client.
   To include a playlist, choose **Enable playlists** and sign in again.
   This optional [YouTube permission](https://developers.google.com/youtube/v3/docs/playlistItems/insert)
   adds `youtube.force-ssl`. Review the playlist at upload time. A unique
   **AI Music videos** playlist is preselected for public uploads only.
3. Open **Export → Upload to YouTube** on a full assembly. The form starts with
   **Public** visibility, **No** for made for kids, synthetic content disclosure
   on and subscriber notifications off. Review the channel, lyrics, locally
   suggested tags and audience before confirming. Partial exports stay local.
   The progress bar and video link survive page refreshes. If interrupted,
   check YouTube Studio before retrying.
   - Choose **Find frame in video** to search by scene, lyric or action, scrub
     through the export and capture a frame. JPEG and PNG files also work.
4. After the full video is uploaded, choose **Create Short** in **Export**.
   Studio uses the current uploaded export's local MP4, so keep that file.
   Start at the player's position or pick a scene or lyric. Drag the selection,
   trim either end, or enter times in minutes and seconds. The selection defaults
   to 30 seconds and supports [up to three minutes](https://support.google.com/youtube/answer/15424877).
   - Choose **9:16**, **3:4**, **4:5** or **1:1**. Drag the picture or move
     the slider to position the crop for the whole clip. **Listen** plays the selection.
   - Studio copies the full video’s YouTube title. Edit the Short title freely
     or choose **Use video title** to restore it. If YouTube is unavailable,
     Studio falls back to the saved upload title or the project name.
   - Enable playlists in **Connections** on the same channel. Studio preselects
     **AI Music** or **AI Music Videos** if unambiguous. **Upload to YouTube**
     shows the destination and clip details. Once you confirm, Studio renders
     and uploads the public Short with the Music category, general audience,
     AI disclosure on and subscriber notifications off.
   - Optionally use **Prepare preview** first to render a local MP4 with
     the original audio. **Save Short** downloads a copy and **Edit Short**
     reopens the draft. Upload uses this exact file unless you change the
     trim, aspect ratio or crop position.
   - The description starts with `full video` followed by the original YouTube URL. YouTube makes
     [Shorts description URLs non-clickable](https://support.google.com/youtube/answer/13748639).
     After publishing, choose **Set related video in Studio** to
     [add a clickable link](https://support.google.com/youtube/answer/14075157)
     to the full video if your channel has advanced features.
5. **Disconnect** removes local authorization. **Forget client** also removes
   the desktop client from this machine. To revoke access at Google, use
   [Google Account connections](https://myaccount.google.com/connections).
   Neither action removes published videos. Google sign-in and uploads are UI-only.

## Workflow

1. **Song** — Upload a track. The studio detects beats and sections locally.
   With fal connected, [Scribe v2](https://fal.ai/models/fal-ai/elevenlabs/speech-to-text/scribe-v2/api)
   detects words, timestamps and estimated voice changes. For a dense mix, choose
   **Isolate vocals + Scribe v2** to run [Demucs](https://fal.ai/models/fal-ai/demucs/api)
   first. Whisper is also available. Without fal, OpenRouter returns lyrics only.
   **Word timing** lets you listen from any word. **Detect vocals again** can
   refresh an existing song's cues without moving cuts or generating media.
   **Edit lyrics** fixes individual mistakes locally. Split timings marked ≈ are
   estimates. Export always uses the original song.
2. **Scene plan** — Choose the video model and input mode before splitting.
   Use adaptive cuts for musical phrasing or fixed lengths for predictable clips.
   Add a scene manually or create another version to try a different edit.
   Select a shot in the timeline for timing, descriptions and prompts.
3. **Characters** — Use **Suggest from scene plan** to add recurring characters
   from the saved shots or enter them manually. You can also add characters
   before planning or skip this step. Active portraits follow names in scenes
   and prompts. Explicitly attached views stay pinned.
4. **Generate** — Pick a scene, then open **Settings & inputs**. Set its
   first frame, link the previous ending, or choose reference mode. A linked
   scene waits for its source. Models that use composition guides can change
   the framing. Choose an optional last image where supported. Use **Add image**
   for portraits, uploaded images, stills, frames captured from other videos,
   or a new AI-generated reference. Set each attachment to Still, Video or Both.
   In song and reference mode, an existing image plus cast references can guide
   the shot. Portraits alone also work without generating a paid still.
   Check the provider, timing, inputs and estimated cost before confirming.
   Open a rendered clip and turn on **Autoplay** to review consecutive scenes
   against the original song without exporting. **Replay cut** starts just
   before the last transition. Playback stops at a missing or mistimed take.
   Turn Autoplay off to loop the current clip.
5. **Export** — Review the sequence and assemble the finished opening or full
   video. Complete missing shots and resolve overlapping takes first.
   **Match chained clips** is on by default for linked scenes. At export,
   Studio compares the frames on either side of each linked cut. If they
   show the same shot, it can ease a small zoom or brightness jump. It skips
   uncertain matches and ordinary cuts. The original takes, Autoplay preview
   and song timing stay unchanged. Clear the checkbox to export without matching.
   For projects with multiple plans, **Cost by version** shows each plan's
   recorded spend. **All versions** includes paid retries and earlier takes.
   Studio counts reused clips only where the generation charge was recorded.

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

The database contains machine-specific paths. Keep the database and storage
together for a full local backup.

### Move an editable project without videos

Start Studio to install its dependencies. Use `studio.cmd projects` to find
the plan ID. Export a single plan inside a separate **private** Git checkout.
Here is an example using a private repo you already own.

```powershell
git clone https://github.com/OWNER/PRIVATE-REPO.git private-workspaces/my-film
.\studio.cmd pack 16 --folder private-workspaces/my-film/studio-project
git -C private-workspaces/my-film add -- studio-project
git -C private-workspaces/my-film commit -m "Save editable project"
git -C private-workspaces/my-film push origin main
.\studio.cmd link-repo 16 --folder private-workspaces/my-film/studio-project
```

Replace 16 with the project ID on this machine. Review staged files before
committing. The export contains the song, analysis, cast, stills, saved endings,
references, image and prompt history, and generation settings. Videos, provider
jobs, account connections, and keys stay local. Each distinct media file is
stored once. Older media is retained when you update an export.

For a fresh installation, clone the private repo into `private-workspaces/my-film`
before launching Studio. The launcher imports a single bundled project on first
start. A checkout with its own `studio-project/project.json` takes precedence.
With an existing library, run the following command and refresh Projects.

```powershell
.\studio.cmd restore --folder private-workspaces/my-film/studio-project
```

Restore always adds a new, independent project. On macOS or Linux, replace
`.\studio.cmd` with `python3 studio.py`. Add your own keys in Connections for
generation. The GitHub badge compares saved project data with the last linked
`origin/main` snapshot. It uses local Git information during restore or
`link-repo`. It never pushes automatically or polls GitHub for remote changes.
Use the pack, commit, push and link steps again to save later edits.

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
