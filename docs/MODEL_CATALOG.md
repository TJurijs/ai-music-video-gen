# Studio model guide

The studio offers **13 video models, 3 OpenRouter still-image models and 3 OpenRouter assistants**.
Connecting ChatGPT adds its image tool and compatible models from the local Codex account.
The [December provider review](VIDEO_MODELS_2026_12.md) describes the earlier catalog.
A provider can offer additional modes outside the studio.

## Choosing a video model

For ordinary motion, start with **HappyWan**. If the audience can see the words
being sung, start with **H3 Max Turbo**. Use **Kling O3 Pro** when someone
enters after the opening frame and their portrait needs to guide their appearance.

These prices are estimated USD for **one 8-second shot** at the listed resolution,
before a new opening still. Each model links to its provider. “Last” means an
optional end target. “Refs” means separate character or location images sent to
the video model. A portrait used to create the opening still works with any model.

| Model | Intended use | Seconds | Opening and ending | Refs | Song input | Example price |
|---|---|---|---|---|---|---|
| [Grok Imagine 1.5 Lite](https://openrouter.ai/x-ai/grok-imagine-video-1.5-lite) | Cheap motion tests | 1–15 | First only | No | Off | $0.25 at 720p including one input image |
| [Grok Imagine 1.5](https://openrouter.ai/x-ai/grok-imagine-video-1.5) | Short transitions | 1–15 | First + last **or** refs | Up to 14 | Off | $1.13 at 720p including one input image |
| [HappyWan](https://openrouter.ai/alibaba/happywan) | Everyday scenes and longer takes | 2–45 | First + last **or** refs | Up to 50 | [Guidance with refs](https://fal.ai/models/alibaba/happy-wan/reference-to-video/api) | $0.80 at 720p |
| [HappyWan Prime](https://openrouter.ai/alibaba/happywan-prime) | Longer takes up to 4K | 2–45 | First + last **or** refs | Up to 50 | [Guidance with refs](https://fal.ai/models/alibaba/happy-wan/prime/reference-to-video/api) | $1.12 at 720p |
| [Kling O3 Standard](https://fal.ai/models/fal-ai/kling-video/o3/standard/reference-to-video/api) | Entrances and continuity | 3–15 | First + last **with** refs | Up to 4, including up to 3 Elements | Off | $0.67 at 720p |
| [Kling O3 Pro](https://fal.ai/models/fal-ai/kling-video/o3/pro/reference-to-video/api) | Entrances and continuity | 3–15 | First + last **with** refs | Up to 4, including up to 3 Elements | Off | $0.90 at 1080p |
| [Kling 4](https://fal.ai/models/kling/v4/image-to-video/api) | Camera moves and acting | 3–30 | First + last | No | Off | $1.26 at 720p |
| [Seedance 2.6](https://openrouter.ai/bytedance/seedance-2.6) | Premium compositions through 4K | 4–30 | First + last **or** refs | Separate mode | Off | ~$2.02 at 720p, 16:9 |
| [H3 Max Turbo](https://fal.ai/models/minimax/h3-max-turbo/image-to-video/api) | Singing with an ending target | 2–15 | First + last | No | Target | $0.32 at 768p or $0.64 at refined 1080p |
| [H3 Max](https://fal.ai/models/minimax/h3-max/image-to-video/api) | Full model for short performances | 2–15 | First + last | No | Target | $0.64 at 768p or $1.28 at refined 1080p |
| [LTX 2.5 Fast](https://fal.ai/models/lightricks/ltx-2.5/audio-to-video/fast/api) | Sung phrases and gestures | 2–20 | First only | No | Target | $1.04 at 1080p |
| [LTX 2.5 Pro](https://fal.ai/models/lightricks/ltx-2.5/audio-to-video/pro/api) | Short vocal exchanges | 2–10 | First only with song | No | Target | $1.36 at 1080p |
| [H3 Max Director](https://fal.ai/models/minimax/h3-max/director/api) | Extended performances | 5–900 | First + last | No | Target | $4.80 minimum at 768p, even for 8 seconds |

- **Song input off** keeps the original song in the edit. The model animates
  the shot without hearing it. [LTX Pro frame mode](https://fal.ai/models/lightricks/ltx-2.5/image-to-video/pro/api)
  accepts a closing still at 6, 8 or 10 seconds when song input is off.
- **Song guidance** lets both HappyWan tiers use the song with portraits or locations.
  The scene still counts toward the 50-image limit. Framing and vocal timing can vary.
- **Target audio** sends the song excerpt for the performance. Test a short
  handoff before a duet. No connected mode accepts a separate voice identity.
  Director bills at least 60 seconds per session.
- **First + last + separate portraits + target song** is unavailable as a
  single mode. For singing, compose the people in the still and use Turbo.
  For an instrumental entrance, use O3 with a separate portrait.
- The [OpenRouter video catalog](https://openrouter.ai/api/v1/videos/models)
  supplies rates for the five OpenRouter choices. Seedance pricing depends
  on dimensions and frame rate. Studio estimates assume 16:9 at 24 fps.

### Comparing takes on one scene

Keep the prompt, timing and images fixed. Change the video model on that scene
and check the new estimate before generating. For singing, H3 Max and Turbo
take the same frames, song and resolutions. Director has a separate minimum.
Both O3 tiers accept the same inputs, with 720p on Standard and 1080p on Pro.
Use one opening still when comparing Grok 1.5 with Lite. For HappyWan and
Prime, use the same mode and a resolution up to 1080p.

## Stills and portraits

| Model | Use | Maximum references | Studio estimate |
|---|---|---|---|
| ChatGPT Images via Codex | Portraits, scene stills and reference images | 8 in Studio | ChatGPT plan usage |
| [FLUX 3.1 Image](https://openrouter.ai/black-forest-labs/flux-3-1-image) | Low-cost drafts with multiple guides | 10 | $0.0225 at 1K, references included |
| [Nano Banana 3](https://openrouter.ai/google/gemini-nano-banana-3) | Default for the same people and settings across shots | 14 | ~$0.04 at 1K |
| [GPT Image 2.6 Sunburst](https://openrouter.ai/openai/gpt-image-2.6-sunburst) | Precise edits or text in the picture | 16 | ~$0.04 at medium quality |

ChatGPT Images uses the connected account's default Codex model to call its
image tool. The requested aspect ratio is guidance. Check the returned framing
before animation. The last two OpenRouter models use token billing. Actual cost depends on inputs and outputs.
See the [OpenRouter image catalog](https://openrouter.ai/api/v1/images/models).

## Planning and writing

The planning assistant is shared across writing tools for each plan on this
device. **Connections → Connect ChatGPT** adds assistants with text and image
input, and a reasoning selector for supported levels. Each request uses a fresh
thread. ChatGPT usage is excluded from project USD estimates. The three
OpenRouter assistants below accept images and structured output. Prices are USD per
million input / output tokens from the [OpenRouter model catalog](https://openrouter.ai/api/v1/models).

| Assistant | Use | Input / output |
|---|---|---|
| [Gemini 3.5 Flash Lite](https://openrouter.ai/google/gemini-3.5-flash-lite) | Default for drafts and quick revisions | $0.30 / $2.50 |
| [Gemini 3.8 Flash](https://openrouter.ai/google/gemini-3.8-flash) | Scene plans and prompt development | $0.825 / $4.125 |
| [Gemini Helium](https://openrouter.ai/google/gemini-helium) | More complex story and continuity checks | $1.50 / $7.50 |

## Existing projects

A retired model label refers to a saved choice. Existing images, takes, song
timing, exports and recorded costs stay in the project. To produce a new
take, choose a current model in **Settings & inputs**, or update the plan's
**Defaults**. Applying defaults to all scenes requires confirmation.
A retired still model does not prevent animating an existing still with a
current video model. Resuming a previously submitted job uses the original
provider handle.

---

## Historical notes from earlier catalog reviews

The following sections describe previous releases only.

## fal Kling routes — 20 October 2026

Four distinct catalog keys keep existing OpenRouter choices and history intact:

| App key | fal queue endpoint | Fixed tier | Silent USD/min equivalent |
| --- | --- | --- | --- |
| kling-v3-standard-fal | fal-ai/kling-video/v3/standard/image-to-video | 720p | 5.04 |
| kling-v3-pro-fal | fal-ai/kling-video/v3/pro/image-to-video | 1080p | 6.72 |
| kling-o3-standard-fal | fal-ai/kling-video/o3/standard/reference-to-video | 720p | 5.04 |
| kling-o3-pro-fal | fal-ai/kling-video/o3/pro/reference-to-video | 1080p | 6.72 |

Connected app combination: exact first frame, optional target last frame, and
0–3 explicitly selected image Elements; 3–15 whole seconds. Each Element uses
a frontal portrait version plus 1–3 distinct additional portrait versions of
that same character/object. Selections stay pinned when active portraits change.
O3 supports entering characters; V3 binding is intended for subjects visible
in supplied frames. No standalone reference-only mode, loose O3 image refs,
video Elements, generated sound or uploaded audio reference is connected.
The original song is used in preview and assembly. Fixed output tier is selected
through Standard/Pro; no unsupported resolution parameter is submitted.

The exact prompt, reference URLs, model, price and provider queue URLs are saved
before polling. Recovery never rebuilds the request from current scene settings.
An unconfirmed submission is held for provider-history reconciliation rather
than automatically posted again. Contract and recovery tests are offline;
no paid Kling render was started during this change.

Sources: [V3 Standard schema](https://fal.ai/models/fal-ai/kling-video/v3/standard/image-to-video/api),
[V3 Pro schema and pricing](https://fal.ai/models/fal-ai/kling-video/v3/pro/image-to-video),
[O3 Standard schema](https://fal.ai/models/fal-ai/kling-video/o3/standard/reference-to-video/api),
[O3 Pro pricing](https://fal.ai/models/fal-ai/kling-video/o3/pro/reference-to-video),
[Kling Element limits](https://kling.ai/quickstart/klingai-element-library-3-user-guide).

The header comparison now shows one row per model with a connected-mode selector.
First/last frame, character and audio filters are ANDed within a single route;
provider, resolution, clip length, displayed USD/min ceiling, usage and moderation
history are filterable. Expanded rows retain details. This supersedes the
older statement below that only Wan 3.0 connects end targets.

## Connected input modes — 19 October 2026

`/api/models` now includes `routes`: one entry per connected frame, character-reference, or song-reference mode. The UI uses this contract for actual provider, first/end frames, separate image references, reference-count limits, duration, resolution, aspect, and incompatible combinations. Provider-level flags remain historical metadata and must not be treated as usable inputs on every route.

Only **Wan 3.0 / OpenRouter / frame mode** currently connects target end frames in the application. A first frame and optional end target cannot be combined with character-reference mode or song-reference mode. Targets guide generation; they do not guarantee a pixel-perfect rendered ending. This supersedes the older September end-frame notes below.

Seedance fal song mode accepts up to **9** reference images and Wan 3 fal song mode accepts up to **10**. Song mode includes the scene image within that total. The application sends **one song segment**, regardless of larger upstream audio-file limits. Wan 2.7 and LTX song modes send **one first frame** and no separate portraits. Standard OpenRouter portrait-count limits are **unverified**: the public catalog does not publish them, so the UI must not claim an unlimited count. Seedance overflow now stops before paid work instead of silently discarding excess portraits.

Read-only schema checks found that Seedance 2.0 and 2.0 Fast on fal support `21:9, 16:9, 4:3, 1:1, 3:4, 9:16`, but not OpenRouter's `9:21`. Their `audio_aspects` now reflect that distinction. Unsupported audio-mode quality and aspect selections require an explicit correction before generation.

Sources checked without generation: [OpenRouter public catalog](https://openrouter.ai/api/v1/videos/models), [Seedance 2.0 fal schema](https://fal.ai/models/bytedance/seedance-2.0/reference-to-video/api), [Seedance 2.0 Fast fal schema](https://fal.ai/models/bytedance/seedance-2.0/fast/reference-to-video/api), [Wan 3.0 fal schema](https://fal.ai/models/alibaba/wan-3.0/reference-to-video/api). No new claim about live rendering quality is made.

## Wan 3 audio-reference connection — 25 September 2026

Wan 3 keeps two distinct routes: OpenRouter `alibaba/wan-3.0` for standard 2–30s video, and fal `alibaba/wan-3.0/reference-to-video` for the app's 2–15s song audio-reference mode. The fal provider permits longer output, but its reference audio is limited to 15 seconds total. The app limits this mode to complete scene-sized audio; it never quietly truncates a longer song segment.

The fal request uses `reference_image_urls` (up to 10), `reference_audio_urls` (one full PCM WAV song segment), integer `duration`, `resolution`, `aspect_ratio`, `prompt`, and the documented audio/safety/prompt-expansion settings. These are image references, not an exact first-frame anchor. The `audio` output flag is distinct from the audio-reference input; assembly continues to use the original song. A prompt can refer to the uploaded song as “Audio 1.”

Both routes offer 480p / 720p / 1080p; fal prices are $0.05 / $0.10 / $0.20 per output second ($0.75 / $1.50 / $3.00 for 15s). Supported fal aspect choices are 16:9, 4:3, 1:1, 3:4, 9:16. UI provider labels name the actual route and mark audio-reference use explicitly. Contract and offline tests validate integration; precise singing/lip-sync quality is untested live.

Sources: [fal Wan 3 request schema](https://fal.ai/models/alibaba/wan-3.0/reference-to-video/api), [fal pricing](https://fal.ai/models/alibaba/wan-3.0/reference-to-video), [Alibaba input constraints](https://www.alibabacloud.com/help/en/model-studio/wan3-video-generation-api-reference).

## Song-driven fal routes

The public fal endpoint schemas and pricing pages were checked without authenticated provider calls. **No live video generation was submitted.** The integration is covered by offline HTTP contract tests, real local ffmpeg timing checks, and saved-job recovery tests; singing quality and provider availability have not been live-tested in this review.

| App model and route | Accepted app output | Audio / frame behavior | Estimated 10s cost |
| --- | --- | --- | --- |
| Wan 2.7 song sync — `fal-ai/wan/v2.7/image-to-video` | 2–15s, 720p / 1080p | WAV driving audio plus the opening frame | $1.00 / $1.50 |
| LTX 2.5 Fast — `lightricks/ltx-2.5/audio-to-video/fast` | 2–20s, **1080p only**, 16:9 / 9:16 | Song required. Use a scene still or the preceding clip’s final frame. | $1.30 |
| LTX 2.5 Pro — `lightricks/ltx-2.5/audio-to-video/pro` | 2–10s, **1080p only**, 16:9 / 9:16 | Choose **Song + first frame** for a song excerpt, still and motion prompt. | $1.70 |

Wan's OpenRouter route remains 2–10s. Its fal song-sync route has its own 2–15s limit, so selecting a 15s Wan scene requires song sync. Both LTX models use fal. With song input off, Pro uses image-to-video at 720p or 1080p for 6, 8 or 10 seconds and accepts an optional last frame.

LTX audio-to-video sends `audio_url`, `image_url`, `prompt` and `aspect_ratio`. The song excerpt sets the duration. Both modes require the cast to be visible in the opening frame and omit separate portrait and closing-frame inputs. Fast costs $0.13 per input-audio second and [Pro costs $0.17](https://fal.ai/models/lightricks/ltx-2.5/audio-to-video/pro). The [Pro audio schema](https://fal.ai/models/lightricks/ltx-2.5/audio-to-video/pro/api) caps audio at ten seconds.

These routes receive a PCM WAV sliced to the full scene duration. A final scene extending beyond the song is padded with silence. Small variations in frame count are corrected to the planned length. Saved fal jobs keep their endpoint, queue URLs, duration, route and estimate so recovery retrieves the original request. Scene chaining passes the prior rendered last frame as the next first frame.

Sources: [Wan API schema](https://fal.ai/models/fal-ai/wan/v2.7/image-to-video/api), [Wan pricing](https://fal.ai/models/fal-ai/wan/v2.7/image-to-video), [LTX Fast A2V schema](https://fal.ai/models/lightricks/ltx-2.5/audio-to-video/fast/api), [LTX Fast A2V pricing](https://fal.ai/models/lightricks/ltx-2.5/audio-to-video/fast).

## OpenRouter review — 17 September 2026

The app catalog was checked against the live public OpenRouter APIs on **17 September 2026**. Discovery used read-only requests; no generation was submitted or charged. The frozen subset in `backend/tests/fixtures/model_catalog_2026_09_17.json` records the provider capability and pricing fields used by the offline contract tests.

## Added routes

| App model | Provider model ID | Supported app output | Estimated video price per second |
| --- | --- | --- | --- |
| Wan 3.0 | `alibaba/wan-3.0` | 2–30s; 480p, 720p, 1080p; first frame or character references | $0.05 / $0.10 / $0.20 |
| Seedance 2.5 | `bytedance/seedance-2.5` | 4–30s; 480p, 720p; first frame or character references | ~$0.1028 / $0.2311 |
| Seedance 2.0 Mini | `bytedance/seedance-2.0-mini` | 4–15s; 480p, 720p; first frame or character references | ~$0.0336 / $0.0756 |
| MiniMax H3 Max | `minimax/hailuo-3-max` | 5–15s; 480p, **768p**; first frame | $0.05 / $0.08 |
| Runway Gen-4.5 | `runway/gen-4.5` | 2–10s; 720p; first frame | $0.12 |
| Gemini 3.1 Flash Lite Image | `google/gemini-3.1-flash-lite-image` | Image generation and reference-image input through chat completions | ~$0.04/image estimate |
| Gemini 3.8 Flash | `google/gemini-3.8-flash` | Planning, JSON responses, image input for continuation | Token billing |
| Gemini 3.5 Flash Lite | `google/gemini-3.5-flash-lite` | Planning, JSON responses, image input for continuation | Token billing |

The five video routes were listed by OpenRouter in July–September 2026. Flash Lite Image was already listed in June but was missing from the app. Gemini 3.8 Flash and 3.5 Flash Lite were listed in September and July respectively. Existing selected model keys and project defaults are preserved.

## Corrections

- Existing Gemini 3 Pro Image and Gemini 3.1 Flash Image keys now use the stable IDs `google/gemini-3-pro-image` and `google/gemini-3.1-flash-image`. The stable IDs accept the same chat-image route as the previews. Flash's estimate is now $0.08 rather than $0.04; actual billed usage replaces this estimate when the provider returns it.
- Both stable image variants and Flash Lite Image advertise image input/output in the chat catalog. The image capability catalog also advertises 16:9, 9:16 and 1:1, among other aspect ratios, and up to 14 reference images. Flash Image's model page documents `image_config` for aspect-ratio control on the chat route.
- Seedance 2.0 Fast now estimates $0.09072/s at 720p using the current $0.0000042/video-token SKU. Its description correctly allows 15 seconds.
- Seedance 2.0 now uses its resolution-specific SKUs: $0.0000077/video-token at 1080p and $0.000004/video-token at 4K, approximately $0.37422/s and $0.7776/s at 16:9.
- The old `gpt-image-1` label incorrectly said “GPT Image 1.5.” It now identifies GPT Image 1 correctly and is marked unavailable in the app. The legacy `seedream-4.5` key is also marked unavailable. These entries were sent to `/chat/completions` despite not being listed as compatible chat-image models. OpenRouter provides these model families through its separate `/images` API; Seedream also uses the `bytedance-seed` namespace there. Existing scene selections remain readable, and users receive instructions to select an available Gemini image model.
- Removed unconditional portrait-acceptance promises from Kling descriptions. Provider moderation can still reject a request.
- Planning cost descriptions no longer incorrectly identify all requests as Claude Sonnet.

## Adapter limits and pricing

Catalog availability is provider verification, **not a completed paid render test**. Provider latency, moderation, account restrictions, and upstream availability still affect generation.

New video entries use the existing OpenRouter `/videos` submit/poll/download adapter. At the September 17 review, none of these five entries accepted the song in the app; the September 25 Wan 3 integration above supersedes that limitation for Wan 3. New Seedance variants do not expose the app's audio-sync switch: the provider advertises audio reference capabilities, but the app has no connected audio route for those variants. Song-driven generation remains connected through the existing Seedance 2.0, Seedance 2.0 Fast and Wan 2.7 fal routes. Those routes and their estimates were retained; they were not newly reverified in this catalog review. All new OpenRouter submissions disable generated audio. Original song audio is added during assembly for every model; this does not imply motion or lip sync to that song.

OpenRouter documents first/last-frame images and character references as separate modes. If both are sent, frame inputs win. The app sends either a first frame or named character portraits, never both. Character mode requires matching names in scene text and saved portrait files, and cannot be combined with scene chaining. Wan 3.0, Seedance 2.5 and Seedance 2.0 Mini have this separate character mode; H3 Max and Runway carry appearance only through the first-frame still.

**End-frame targeting is not connected in the editor or scene pipeline.** Provider capability flags for last-frame support are retained as metadata, but are not usable app controls. Scene chaining is connected: it reuses the previous rendered clip's final frame as the next clip's first frame. Wan 3.0 and Runway Gen-4.5 also lack provider last-frame targeting. H3 Max does not accept 720p; use 480p or 768p. Video reference-count limits are not currently validated per model.

Seedance prices are estimates for 24 fps at 16:9: `width × height × duration × 24 / 1024 × token price`. Other aspect ratios, exact output dimensions, input charges, reference assets, and provider pricing changes can change the final charge. The displayed video rates, preflight estimate and saved video-job costs share the catalog rates; video-job costs are estimates, not reconciled provider invoices. Image prices are planning estimates, not flat provider quotes. The catalog does not imply a zero-cost retry. Paid generation was intentionally excluded from verification.

## Sources

- [OpenRouter video model catalog](https://openrouter.ai/api/v1/videos/models): exact route IDs, durations, resolutions, aspect ratios, frame capabilities and pricing SKUs.
- [OpenRouter chat model catalog](https://openrouter.ai/api/v1/models): chat-image output capabilities and JSON/image support for planning models.
- [OpenRouter image capability catalog](https://openrouter.ai/api/v1/images/models): aspect-ratio lists, reference limits and image resolutions.
- [Video generation API](https://openrouter.ai/docs/guides/overview/multimodal/video-generation): unified request contract, mode precedence, lifecycle and audio behavior.
- [Image generation API](https://openrouter.ai/docs/guides/overview/multimodal/image-generation): separate `/images` API and model discovery contract.
- [Seedance 2.5](https://openrouter.ai/bytedance/seedance-2.5), [Seedance 2.0 Mini](https://openrouter.ai/bytedance/seedance-2.0-mini), [Wan 3.0](https://openrouter.ai/alibaba/wan-3.0), [MiniMax H3 Max](https://openrouter.ai/minimax/hailuo-3-max), [Runway Gen-4.5](https://openrouter.ai/runway/gen-4.5): model descriptions and release dates.
- [Gemini 3.8 Flash](https://openrouter.ai/google/gemini-3.8-flash), [Gemini 3.5 Flash Lite](https://openrouter.ai/google/gemini-3.5-flash-lite): current planner routes.
- [Gemini 3.1 Flash Image](https://openrouter.ai/google/gemini-3.1-flash-image), [Gemini 3 Pro Image](https://openrouter.ai/google/gemini-3-pro-image): stable image routes and chat aspect-ratio configuration.

Some model-page pricing summaries derive hypothetical rates for resolutions the model does not accept. The app's allowed resolutions come from the dedicated capability API, not those summaries.
