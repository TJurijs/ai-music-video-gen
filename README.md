# Music Video Studio

Turn a song into a music video, one shot at a time. Plan cuts around the
lyrics, guide AI video models with reference images and play the shots back
against the original track before exporting an MP4.

[Get started](#get-started) · [Project guide](docs/GUIDE.md) · [Models](docs/MODEL_CATALOG.md) · [Publishing](docs/PUBLISHING.md) · [CLI & MCP](docs/STUDIO_TOOLS.md)

![Studio’s Projects screen with three music videos, their scene progress and estimated costs](docs/images/projects.jpg)

*The Studio interface with fictional projects, AI-generated covers and example costs.*

## How it works

- **Plan the cut.** Find beats and vocal cues, sketch the story and try a second edit without losing the first.
- **Direct a performance.** Reuse character portraits, choose the opening and closing frames, or carry one shot into the next. Compare takes and check the cost before rendering.
- **Watch the transition.** Autoplay adjacent scenes with the song. Replay a cut, replace a single shot and assemble the finished sequence locally.
- **Make a Short.** Pick the highlight, adjust the crop and listen before publishing the full video and the Short to YouTube, TikTok or Instagram.

## Get started

Use **Python 3.11 or 3.12**, **Node.js 22.12+** with npm, and **FFmpeg** with
`ffprobe`. Make sure the commands are available in your terminal.

```sh
git clone https://github.com/TJurijs/ai-music-video-gen.git
cd ai-music-video-gen
```

| Platform | Start from the repository folder |
| --- | --- |
| macOS or Linux | `./start.sh` |
| Windows | `.\start.bat` |

The first run installs dependencies. Open [localhost:3000](http://localhost:3000)
when both services are ready. Keep the terminal open while you work. Press
**Ctrl+C** to stop Studio.

**Try it without an API key.** Open **Social Media → Open MP4** and pick a
local video with sound. Click **Choose Short**, set the start and end, adjust
the crop and press **Listen**. **Use Short** renders a local preview without
posting anything.

## Make your first video

Open **Connections** and choose the services you want. You can start with
OpenRouter for lyrics, scene planning, stills and standard video. Add fal
for word timing and audio-driven performances.

| Task | Connection |
| --- | --- |
| Write a song or compare takes | Suno, optional if you already have audio |
| Transcribe the song | fal for timed words, or OpenRouter for lyrics |
| Plan scenes and create stills | OpenRouter or ChatGPT via Codex |
| Generate video | OpenRouter or fal, depending on the model |
| Publish | YouTube directly, TikTok and Instagram through Zernio |

> **Uploading a song starts analysis automatically.** Studio detects beats
> locally and sends audio for transcription. It may also send lyrics to your
> selected assistant. Provider charges or plan limits can apply.

Select **New project**, upload a track and start with two adjacent shots.
[Walk through a first cut](docs/GUIDE.md) or [compare model inputs](docs/MODEL_CATALOG.md)
before rendering the whole song.

## Running locally

Studio runs on one computer for one user. Projects, media and exports live on
disk. The app has no login, so keep both ports on localhost. Read about
[credentials and backups](docs/LOCAL_DATA.md) before sharing a workspace.

[Troubleshooting](docs/LOCAL_DATA.md#troubleshooting) · [Contributing](CONTRIBUTING.md) · [![CI](https://github.com/TJurijs/ai-music-video-gen/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/TJurijs/ai-music-video-gen/actions/workflows/ci.yml)
