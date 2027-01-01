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
OpenRouter, fal and Zernio API keys. Saved keys take effect for new requests across
projects. Removing a local override restores the environment key if one exists.
Generation key indicators report configuration only. Zernio lists the accounts
available to the saved key. Suno shows the connected plan and song credits.

### Song editor with Suno MCP

1. Select **Create song** on Projects or in the Song step. Choose **Connect Suno**
   and approve access in the Suno tab on the same computer. You can also connect
   or disconnect under **Connections**. Studio uses [Suno MCP](https://help.suno.com/en/articles/14486145)
   and the credits of the account you sign in with. No developer API key is needed.
2. Choose **My lyrics**, **Song idea**, or **Instrumental**. Insert section labels
   at the cursor. Set style, exclusions, vocals, a length target and optional
   advanced controls. Key and tempo are included as style directions. Unset
   controls use Suno defaults.
3. Use **Save version** after manual edits to share the exact lyrics and settings
   with an assistant using [Studio tools](docs/STUDIO_TOOLS.md#write-songs-with-chat).
   Versions stay in this computer's Studio database, separate from video projects.
   Saving costs no credits. The current unsaved draft stays in this browser.
   **History** lets you load a version or reuse just its lyrics or settings.
4. For organized generation, choose **Enable workspaces** to grant Suno library
   management access, then **Set up workspaces**. Studio uses two unshared
   [Suno workspaces](https://help.suno.com/en/articles/4326849). New takes go to
   **Studio Drafts**. Choose **Keep** on a take to move it to **Studio Keepers**.
   **History → Keepers only** shows your picks. All generated takes still appear
   in All Songs. Studio never trashes or publishes songs. Uncheck **Studio Drafts**
   to generate without workspace access.
5. Review **Generate two takes** before confirming. Studio saves changes before
   generation and links each pair of takes to that version. Generation uses song
   credits. If a response is interrupted, check the library first. **Review retry**
   repeats the original request with the same ID.
6. Choose **Listen on Suno** to compare takes. Download your choice there and use
   **Upload audio** in an empty project's Song step. Suno's download limits apply.
   Generating takes never changes an existing project's audio.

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
| `ZERNIO_API_KEY` | Optional TikTok and Instagram publishing |
| `STORAGE_DIR` | Optional generated-media location |
| `PUBLIC_BASE_URL` | Optional backend URL used in asset links |

Open **Models** from Projects or the studio header. Select the inputs you
need together to see compatible provider modes. The [model guide](docs/MODEL_CATALOG.md)
covers the video, image and planning options, including the optional ChatGPT connection.
New projects default to HappyWan, Nano Banana 3 and Gemini 3.5 Flash Lite
unless a supported override is configured. Saved media remains playable
when its model retires. Choose a current model before creating another take.
Model defaults and prices live in [config.py](backend/app/config.py).

### Publish a full video and a Short together

1. In **Projects → Social Media**, use **Open MP4** for a local file with
   audio (up to 1 GB), choose **Saved videos & exports**, or open a playlist
   song. You can also go straight from **Assembly** to **Social Media**.
   Studio keeps a local copy of each new MP4. Reopening identical content
   reuses the saved video, clips and posting history.
2. Seek to a highlight, click **Choose Short**, adjust the start, end and
   framing, then **Listen**. Click **Use Short** to prepare the previews
   locally. For TikTok and Instagram, Studio keeps the full video's original
   framing and prepares a 9:16 version of the Short.
   You can also select an existing clip or publish just the full video.
3. Check the accounts and selected posts. Recorded uploads are skipped.
   The playlist and release editor show remaining TikTok and Instagram
   uploads separately. A full video and a Short use two slots. When one
   slot remains, Studio selects the full video first. Deselect it to
   choose the Short instead. Greyed out posts stay unsent.
   TikTok Business availability is estimated from the last 24 hours of
   Zernio video receipts. Instagram supplies its own rolling quota.
   Studio checks again before accepting a release. If Zernio still holds
   a Studio TikTok video for the daily cap, Studio tries to cancel the
   verified pending entry while running. Check Zernio if cancellation
   cannot be confirmed.
   Filter by **Needs retry** and open the song to retry failed posts
   manually. Review the current settings and selected versions first.
   **Review & edit → TikTok** shows visibility for both lengths.
   [Public-only connections](https://docs.zernio.com/platforms/tiktok#connection-lanes)
   use **Public** automatically. If the account offers other audiences,
   [choose visibility](https://developers.tiktok.com/doc/content-sharing-guidelines/)
   for this release. Comments, Duet and Stitch start checked for both videos
   where the account allows them. Adjust each in **Review & edit**.
   Under **Review & edit → Instagram**, **Share full video to feed** starts
   checked and **Share Short to feed** starts unchecked. You can change either
   for this release. Both videos publish as Reels.
   **Label as AI-generated** starts on for TikTok and Instagram. Each platform
   has its own setting for both lengths. Instagram accepts the
   [AI label](https://docs.zernio.com/platforms/instagram/fields) at publication only.
   YouTube batch uploads are public, marked as music and not made for kids,
   with synthetic content disclosed and subscriber notifications off.
4. Choose **Thumbnail** under each preview to pick a frame, or use the image
   button to upload a JPEG or PNG up to 2 MB. Studio remembers a separate
   choice for the full video and each saved Short in this browser. Each choice
   applies to all selected new posts of that version. Leaving it blank keeps
   each platform's default. To change an existing YouTube cover, select a new
   one, choose **Update on YouTube** and confirm. Existing TikTok and Instagram
   posts stay unchanged.

   If YouTube limits thumbnail changes, **Publishing limits** and the video
   editor show its suggested retry time when available. For a channel limit
   without a retry time, Studio estimates a [24-hour wait](https://support.google.com/youtube/answer/72431?hl=en)
   from the first refusal. Older failures use the last saved database activity
   before the upgrade as an approximate upper bound. **Needs retry** includes
   affected videos. Choose **Retry thumbnail** to send just the selected image.
   Studio never retries a refused thumbnail automatically.

   For a frame, Studio sends the captured image to YouTube and the corresponding
   time in each video to [Instagram](https://docs.zernio.com/platforms/instagram/fields)
   and [TikTok](https://docs.zernio.com/platforms/tiktok/posts#video-cover).
   Some TikTok connections insert an uploaded image at the start of the video.
   Choose a frame to keep the original timing. Studio waits for
   [YouTube Shorts processing](https://developers.google.com/youtube/data/reference/rest/v3/thumbnails/set)
   before submitting a Short thumbnail. Keep Studio running to finish this step.

   Optionally open **Review & edit** to change titles, captions, playlist
   or platform settings. **Edit templates** saves defaults in this
   browser. Other edits apply to the current release. **Individual posts**
   provides the separate editors, including private and unlisted YouTube uploads.
5. Click **Publish all 6 posts** or the button showing your selected count.
   This starts publishing immediately. Leave Studio running while it checks
   each result. A Short directing viewers to a profile waits for its full
   video to publish when sending both together.
6. When both Instagram posts have public URLs, click **Open Reels on your phone**.
   Scan the code for the Short or the full video to review it on Instagram.
   The codes open the two posts independently. Viewers can find the full video
   through the profile prompt in the Short’s caption.

New posts use the full video title, including artist credits, even when an
imported Short has a different title. **Video title** sets the shared name.
Templates and individual edits can override it. Published posts stay unchanged.
A public YouTube original gets
“Full video on my channel” followed by the full video URL on a separate line
in its Short description. TikTok and Instagram use
“Full video on my profile” when a public original is available or selected.
All six posts share five hashtags. Studio starts
with `#AIMusic` and `#MusicVideo`, then suggests three more using the video’s
title, credits, language and topics. If the original is on the connected YouTube
channel, Studio can also use its keywords, audio language and credit line.
Missing or anonymous credits are skipped. Sparse details can yield broader tags.
Studio generates suggestions locally and uses `#Поэзия` or `#Poetry` for poetry.
Generic music tags use the plain word in the video's language, such as
`#Музыка`, `#Music` or `#Mūzika`. Manual tags and genre names are preserved.

Edit **Hashtags · All platforms** under the video title or keep the
suggestions. This browser remembers edits for that video. **Use suggestions**
restores automatic tags. Existing hashtags in a caption count toward the five.
The tags follow the text in Instagram and TikTok captions and YouTube
descriptions, even after you edit a caption. YouTube also gets the same
keywords without the leading `#` by default. To place the tags elsewhere
in a TikTok or Instagram caption template, include `{hashtags}`.
Templates accept `{title}`, `{artist}`, `{lyrics}`, `{tags}` and, in social captions,
`{shortTitle}`, `{profile}`, `{original}` and `{link}`. The default `{profile}` omits
the URL. Use `{original}` to also include the same account’s full post URL,
or `{link}` for the public YouTube URL.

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
3. Open **Social Media → Individual posts → YouTube → Full video** on a full assembly. The form starts with
   **Public** visibility, **No** for made for kids, synthetic content disclosure
   on and subscriber notifications off. Review the channel, lyrics, locally
   suggested tags and audience before confirming. Partial exports stay local.
   The progress bar and video link survive page refreshes. If interrupted,
   check YouTube Studio before retrying.
   - Choose **Find frame in video** to search by scene, lyric or action, scrub
     through the export and capture a frame. JPEG and PNG files also work.
4. After the full video is uploaded, choose **Short clip → Create Short** under **YouTube**.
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
   - The Short description includes the channel prompt and a copyable URL for
     public originals. Private and unlisted originals get only the shared hashtags. YouTube makes
     [Shorts description URLs non-clickable](https://support.google.com/youtube/answer/13748639).
5. **Disconnect** removes local authorization. **Forget client** also removes
   the desktop client from this machine. To revoke access at Google, use
   [Google Account connections](https://myaccount.google.com/connections).
   Neither action removes published videos. Google sign-in and uploads are UI-only.

### Sync an existing YouTube playlist

Open **Projects → Social Media → Import playlist**. Studio reads **AI Music videos**
on your connected YouTube channel. Each song opens directly in publishing, with
Full and Short slots for YouTube, TikTok and Instagram. Use **Refresh playlist**
to check again. Studio pairs Shorts using saved upload records and links in older YouTube descriptions.
Review title-only matches before using them.

You can leave a song while it uploads. Keep the Studio server running.
The Social Media list shows pending uploads and updates its checkmarks and
counts automatically. Studio keeps checking submitted posts in the background,
even when the browser is closed. Status checks never re-submit a video.

Studio uses existing upload receipts and matches local exports by filename and
duration. Review these copies before sharing. For missing media, attach your own
MP4 or [download your upload in YouTube Studio](https://support.google.com/youtube/answer/56100).
Attach the full video first. Then attach its existing Short or, if one is missing,
use **Choose Short** to trim, frame and listen, or attach a portrait or square MP4.

The history check reads posts available to Zernio. It may miss older uploads.
Under **Files and posting history → Check existing posts**, choose **Already posted** or **To publish** for
each account and format. Matching captions need review because they can describe
either version. Studio remembers these choices locally. Refreshing, attaching
and preparing previews never publish a post.

Open a song to check saved post IDs against YouTube and the connected Instagram
and TikTok accounts. **Check live status** runs the check again. After you
manually delete a YouTube Short or an Instagram or TikTok post, choose **I
deleted it** beside the missing copy and confirm **Allow republishing**.
Studio rechecks those IDs before reopening the selected destinations. A failed
check leaves them locked. The original YouTube video stays linked to the song.

Removed YouTube Shorts stay under **Publishing history** with their local files.
Use **Choose Short** to make a fresh cut. For a wide shot with subjects at both
edges, select **Keep full picture with blurred background**. Review the rendered
preview and the selected platforms before publishing.

### TikTok and Instagram through Zernio

1. Connect your TikTok account and an [Instagram professional account](https://docs.zernio.com/platforms/instagram)
   in the [Zernio dashboard](https://zernio.com/dashboard). Create a
   [Zernio API key](https://zernio.com/dashboard/api-keys), save it in
   **Connections → Publishing → Zernio**, and verify the account names.
   YouTube keeps its own sign-in.
2. To post separately after a full assembly, open **Social Media → Individual posts** and choose **TikTok** or
   **Instagram**. Use **Full video** or **Short clip**. Choose a saved clip,
   including a previously uploaded YouTube Short, or trim a new one and select
   **Prepare preview**. This works before any YouTube upload.
3. Select **Prepare preview**. Full videos keep their original framing, including
   landscape. Studio reuses compatible video and audio tracks without re-encoding.
   Shorts use 1080 × 1920 with a blurred background where needed. Both
   destinations reuse the same preview for each format. The full
   assembly stays unchanged. Studio checks [TikTok account limits](https://docs.zernio.com/platforms/tiktok/posts)
   and [Instagram media limits](https://docs.zernio.com/platforms/instagram/media)
   before publishing. Both lengths post as [Reels on Instagram](https://docs.zernio.com/platforms/instagram/posts).
   Zernio lists 9:16 for Reels. Landscape uploads and how they display depend on
   the platform. Studio does not automatically retry with different framing.
4. Watch the preview, check the account and edit the caption. A Short uses
   a profile prompt when that account has a public full video. Check TikTok visibility
   or decide whether to share a Reel to the feed. Review and confirm each
   destination separately. Only confirmation starts the [Zernio upload](https://docs.zernio.com/guides/media-uploads),
   which creates a temporary public media URL and submits the post immediately.
5. Check **Publishing history** for progress and links. If a submission was interrupted
   and its outcome is unknown, check the dashboard. Studio never retries it automatically.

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
5. **Assembly** — Review the sequence and assemble the finished opening or full
   video. Complete missing shots and resolve overlapping takes first.
   **Match chained clips** is on by default for linked scenes. At export,
   Studio compares the frames on either side of each linked cut. If they
   show the same shot, it can ease a small zoom or brightness jump. It skips
   uncertain matches and ordinary cuts. The original takes, Autoplay preview
   and song timing stay unchanged. Clear the checkbox to export without matching.
   For projects with multiple plans, **Cost by version** shows each plan's
   recorded spend. **All versions** includes paid retries and earlier takes.
   Studio counts reused clips only where the generation charge was recorded.
6. **Social Media** — Preview the full video and a short clip and publish to
   YouTube, TikTok and Instagram together or individually. Partial assemblies stay local.

The Projects page opens the newest plan by default. Choose an older version on
the card to open it instead. The card and project header show estimated costs
for the selected plan and for all versions combined.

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
