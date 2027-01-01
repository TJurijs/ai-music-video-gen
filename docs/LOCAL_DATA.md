# Local setup and backups

[Music Video Studio](../README.md) · [Project guide](GUIDE.md) · [Publishing](PUBLISHING.md) · [CLI & MCP](STUDIO_TOOLS.md)

## Connections

Open **Connections** to add, replace or remove provider keys. A saved key
takes priority over the environment. Removing it restores the environment
value if present. A configured key can still have an expired plan or no
remaining credit.

Keys and sign-in information belong to the operating system user. Separate
checkouts running as the same user on one computer can share connections.
A new project or clone can therefore open with existing accounts connected.

| System | Local credential storage |
| --- | --- |
| Windows | Current-user DPAPI under `%LOCALAPPDATA%\MusicVideoStudio` |
| macOS and Linux | Studio stores API keys in unencrypted files with owner-only permissions under `$XDG_CONFIG_HOME/music-video-studio`, normally `~/.config/music-video-studio` |

For file-based configuration, copy [backend/.env.example](../backend/.env.example)
to `backend/.env`, edit the copy and restart Studio. Keep the populated file private.

| Variable | Purpose |
| --- | --- |
| `OPENROUTER_API_KEY` | Planning, images, transcription and video |
| `FAL_API_KEY` | Word timing, audio-driven performance and other fal video models |
| `ZERNIO_API_KEY` | Optional TikTok and Instagram publishing |
| `STORAGE_DIR` | Media directory. Use an absolute path for custom storage. |
| `DEFAULT_VIDEO_MODEL`, `DEFAULT_IMAGE_MODEL`, `DEFAULT_LLM_MODEL` | Initial model choices from the [catalog](../backend/app/config.py) |
| `FRONTEND_URL`, `PUBLIC_BASE_URL` | Local browser and media addresses. Keep the defaults for normal use. |

### Optional ChatGPT connection

Sign in with ChatGPT in Codex. With the [Codex CLI](https://developers.openai.com/codex/cli/),
run `codex login` and choose **Sign in with ChatGPT**. Restart Studio after
installing Codex. Use **Connections → Connect ChatGPT** to check the available
models, then **Refresh models** after switching accounts.

Choose a writing assistant and reasoning level in **Scene plan**. Choose
**ChatGPT Images** separately in **Defaults** or for one portrait, reference
or still. Each request starts a fresh thread through the
[Codex app server](https://developers.openai.com/codex/app-server) and sends
the relevant brief, lyrics or selected images. ChatGPT plan limits apply.
Studio excludes this usage from dollar estimates. Disconnecting Studio
leaves Codex signed in. Transcription and video use separate providers.

## What stays on disk

| Location | Contents |
| --- | --- |
| `backend/musicvideo.db` | SQLite project library, scene settings, saved song versions and job history |
| `backend/storage/` | Uploaded audio, reference images, generated takes and exported videos, unless overridden |
| `backend/backups/` | Automatic database snapshots before schema changes |
| Browser storage | Unsaved song drafts and preferences such as publishing templates and thumbnail selections |

Stop Studio before copying a library. Back up the database and the media
directory together. Keep any adjacent SQLite journal files with the database.
A migration backup alone cannot restore the media. Some saved paths are
machine-specific. Restore the original folder layout when possible.

## Move an editable plan

To transfer one plan without rendered videos, run these commands from the
repository root. Replace `16` with the ID from `projects`. On Windows use
`.\studio.cmd` in place of `python3 studio.py`.

```sh
python3 studio.py projects
python3 studio.py pack 16 --folder private-workspaces/my-film/studio-project
```

The folder includes audio, analysis, cast, stills, saved endings, references,
prompts and generation settings. It excludes video clips, provider jobs and
credentials. Keep the folder private. Older media can remain after later packs.

Transfer the folder to the destination and install Studio. If you already have
a library there, restore the plan and refresh Projects.

```sh
python3 studio.py restore --folder private-workspaces/my-film/studio-project
```

Each restore adds an independent project. On first launch with no database,
Studio automatically imports a root `studio-project/project.json` or a single
matching bundle under `private-workspaces/*/studio-project/`. Check Projects
before restoring manually to avoid duplicates.

For Git-based transfers, use a separate **private** checkout as
`private-workspaces/my-film`. Review the packed files before committing to
that private repository. After pushing its `main` branch, run
`python3 studio.py link-repo 16 --folder private-workspaces/my-film/studio-project`.
The project badge compares against the last linked `origin/main` snapshot.
Studio never pushes or polls the remote automatically.

## Troubleshooting

| Symptom | First check |
| --- | --- |
| The launcher cannot find a dependency | Run `python3 --version` (`python --version` on Windows), `node --version`, `npm --version`, `ffmpeg -version` and `ffprobe -version` in the same terminal. Use Python 3.11 or 3.12 for the pinned packages. |
| The project list will not load | Check the terminal, then open [the health endpoint](http://127.0.0.1:8010/api/health). Expect a status of `ok`. |
| A port is busy | Stop the other Studio instance after its jobs finish. The launchers use ports 3000 and 8010. |
| A render stopped | Check job status and look for **Resume video**. Studio can resume some saved provider tasks. If submission was interrupted before a task ID arrived, check the provider before retrying. |
| A post has an uncertain status | Check the destination account and [publishing history](PUBLISHING.md#limits-failed-posts-and-replacements) before sending again. |

Keep both servers on localhost. Studio has no user login or separation
between users. Anyone with access to the running app could access media or
trigger requests on connected accounts.
