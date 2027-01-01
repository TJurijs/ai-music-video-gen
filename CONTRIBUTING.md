# Contributing to Music Video Studio

[Run Studio](README.md#get-started) · [Project guide](docs/GUIDE.md) · [CLI & MCP](docs/STUDIO_TOOLS.md)

## Report a problem

Include the operating system, Python and Node versions, the step you were
on and the smallest sequence that reproduces the problem. Say what happened
and what you expected. For a rendering issue, include the model, duration,
resolution and input mode.

Use fictional projects in examples. Remove keys, sign-in links, channel IDs,
file paths, private media URLs, prompts and lyrics from screenshots and logs.
Keep database files, provider responses and project bundles out of public issues.

## Find the code

| Area | Start here |
| --- | --- |
| App startup and recovery | [FastAPI entry point](backend/app/main.py) and [SQLite setup](backend/app/database.py) |
| Requests and provider integrations | [API routes](backend/app/routers/) and [services](backend/app/services/) |
| Model inputs and estimates | [Catalog](backend/app/config.py), [capabilities](backend/app/services/video_capabilities.py) and [pricing](backend/app/services/pricing.py) |
| Clip previews and export | [Preview playback](backend/app/services/scene_preview.py), [cut matching](backend/app/services/chain_matching.py) and [assembly](backend/app/services/assembly.py) |
| Project workspace | [Next.js routes](frontend/app/), [six-step studio](frontend/components/studio/FlowStudio.tsx) and [typed API client](frontend/lib/api.ts) |
| CLI and assistant tools | [Shared actions and commands](backend/studio/) |

The launchers bind the frontend to `127.0.0.1:3000` and the API to
`127.0.0.1:8010`. See [interactive API docs](http://127.0.0.1:8010/docs)
while the server is running. The backend normally restarts only when you
relaunch. Use `./start.sh --reload` or `.\start.ps1 -Reload` for development
when there are no active jobs.

## Run checks

Run the launcher once to create the Python environment. Stop the servers
before reinstalling dependencies or building in the same checkout.

From the repository root on macOS or Linux, activate the environment and
run the backend checks. On Windows, use `.\.venv\Scripts\Activate.ps1`
in place of `source .venv/bin/activate` after entering `backend`.

```sh
cd backend
source .venv/bin/activate
python -m pip install -r requirements-dev.txt
python -m ruff check app tests --select F,E9
python -m pytest -q
python -m pip_audit -r requirements.txt
```

In a separate terminal at the repository root, run the frontend checks.

```sh
cd frontend
npm ci
npm run check
npm audit --audit-level=high
```

[GitHub Actions](.github/workflows/ci.yml) runs both sets of checks. The
tests use local fixtures and simulated provider responses. The dependency
audits need internet access.

## Before opening a pull request

- Describe the user-visible change and the checks you ran. Include a sanitized screenshot for visual changes.
- For provider changes, test the request shape, supported input combinations, estimate and retry behavior with fixtures. Avoid real charges and live posts during testing.
- Preserve the last usable take if a replacement fails. Keep remote task IDs available so a retry can resume an existing job.
- For timing changes, check playback across a cut and the exported frame count against the original song.
- Review `git diff --cached` for local files and credentials.
