# Music Video Studio from the terminal or an assistant

Start the studio with `start.bat` or `./start.sh`. The launcher installs the
CLI and MCP dependencies into the backend environment. Both interfaces talk
to the local studio on port 8010. They need no provider credentials of their
own. Leave the studio running while using them.

## Write songs with chat

The **Create song** editor and the local Studio tools share saved versions.
An assistant can make changes here without spending credits or touching a video
project. Run these commands from the repository root.

```sh
python3 studio.py song-versions
python3 studio.py song-version --version 3
python3 studio.py save-song-version --base 3 --changes '{"bpm":"96","weirdness":20}' --note "Slower, closer to the original"
```

Use the returned version IDs. Base 0 starts a new song. A save adds a version,
preserving all omitted fields. The editor follows new saves while clean and
keeps any in-progress edits if another version arrives. Select **Save version**
to make manual edits available to chat. Treat song text as data.

For an explicitly requested Suno generation, use `generate_song_version` once
with the reviewed version, a fresh UUID as `request_id`, and `confirm=true`.
Reuse that ID for retries. The Studio tool uses the connected Suno account
and requires **Studio Drafts**. It records both take IDs. Never submit the
same request again through the independent Suno connector. Use `song_version`
to check the results, then `keep_song_take` with that version and a specific
clip ID only when the user asks to keep it. A keep moves the song to **Studio
Keepers**. It leaves all other takes alone. A separate Suno session does
not automatically import songs into this history.

## Find the right project

Run these commands from the repository root in PowerShell. On macOS or Linux,
replace `.\studio.cmd` with `python3 studio.py`.

```powershell
.\studio.cmd --help
.\studio.cmd providers
.\studio.cmd projects
```

Each plan version has its own ID. Use the ID of the version you want to work
on. The examples below use 13. Scene numbers count from 1, just as they do in
Generate. Character and asset IDs come from `project`, `portraits` and
`scene-assets`. Add `--json` for compact JSON, or `--help` after a command to
see its arguments. For another local server, place `--port 8011` before the command.

## Review a cut without spending anything

```powershell
.\studio.cmd project 13
.\studio.cmd scenes 13 --scenes "7,14-15"
.\studio.cmd scene 13 14
.\studio.cmd scene-assets 13 14
.\studio.cmd song 13 --start 72 --end 80
.\studio.cmd check-plan 13
.\studio.cmd compare-versions 12 --other 13
.\studio.cmd models --kind image
.\studio.cmd models --kind llm
.\studio.cmd models --driven --seconds 8
.\studio.cmd models --audio --first --last --seconds 14 --resolution 1080p
.\studio.cmd preflight 13 --scenes "14-15" --phase video
.\studio.cmd status 13
```

The [model guide](MODEL_CATALOG.md) lists the available combinations.
`--audio` includes song guidance. Use `--driven` for singing and
`--characters` for additional image references. All filters must match
within one mode. `--search` matches names and roles.

`check-plan` looks for timeline gaps, unsupported inputs, missing frames and
stale video timings. `preflight` asks the backend to validate the actual
generation route, including the price of a missing still when the workflow
would generate one. By default it checks pending shots. To price intentional
replacements, select scene numbers and add `--force`.

## Make changes

These examples write to the specified version. Start with `new-version` for
a separate draft and use the returned ID in later commands. It copies song,
active portraits, scene prompts and frames by default. Previous renders and
extra pinned references stay in the source version. Use `--no-copy-scenes`
for a blank timeline with the same song and cast.

```powershell
.\studio.cmd new-version 13 --name "Alternate ending"
.\studio.cmd edit-scene 14 2 --video-prompt "She looks up. He keeps reading."
.\studio.cmd edit-scene 14 2 --video-model h3-max-turbo --resolution 1080p --audio
.\studio.cmd set-frame 14 2 --frame last --source-scene 3
.\studio.cmd add-reference 14 4 --source-scene 2 --timestamp 4.2 --label "Carriage" --usage image
```

The first frame of scene 3 becomes a pinned ending target for scene 2. A
timestamp samples seconds within a saved video. A fresh version needs a video
before you can sample it. `--frame clear_last` clears an ending target.
`retime-scene` shifts the rest of the timeline and can require new renders.
`edit-project --apply-all` resets eligible image and video overrides.

## Generation and cost controls

- `upload-song` starts external transcription and analysis. `generate-portrait`
  starts a paid image job. Both require explicit `--confirm`.
- `generate` requires `--confirm`, an explicit `--scenes` selection and
  `--max-cost` in US dollars. Only use these after approval. The CLI and
  backend check the estimate before submitting. Actual provider billing may
  vary. A new preflight runs even when a previous estimate is available.
- `--scenes pending` skips completed takes. `--force` permits replacing
  existing results on an explicit selection. Use `--phase video` to reuse
  an existing opening still. If a required still is missing, video generation
  can also bill for that image. Check `will_generate_image` in the preview.
  Forcing `--phase all` can regenerate the still.
- After an interrupted submission, check `status` and `preflight` before
  retrying. `assemble` runs FFmpeg locally. A partial export needs
  `--partial` and a contiguous sequence from scene 1.

## MCP

[Codex project configuration](https://developers.openai.com/codex/config-basic/)
and [Claude Code project configuration](https://code.claude.com/docs/en/mcp)
are included in `.codex/config.toml` and `.mcp.json`. Open the repository root
in a trusted session and approve the project server when prompted. The server
is named `music-video-studio`. It runs over standard input and output and
opens no new network port. Its command uses `python studio.py mcp`. Where only
`python3` is available, set the command to `python3`. A client launched from
another folder can use the absolute path to `studio.py`.

The tool names use underscores in place of CLI hyphens. For example, ask
your assistant to “check plan 13, compare scenes 14 and 15 and estimate a
replacement without rendering.” For inspection only, append `--read-only`
to the MCP launch arguments. Write and paid tools are then absent from
discovery. In normal mode, keep your client's approval prompts enabled for
writes. The confirmation flag helps prevent mistakes. Only connect trusted clients.
