# Studio model guide

[Music Video Studio](../README.md) · [Project guide](GUIDE.md) · [Publishing](PUBLISHING.md)

Open **Models** in Studio and filter by the inputs you need together. A model
that supports two inputs in separate modes may only allow one at a time.
The tables describe Studio’s [built-in catalog](../backend/app/config.py).
They show example estimates for planning. Check the provider's price before
you commit to a full video.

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
| [Grok Imagine 1.5 Lite](https://openrouter.ai/x-ai/grok-imagine-video-1.5-lite) | Quick motion tests | 1–15 | First only | No | Off | $0.25 at 720p including one input image |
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
  supplies rates for the OpenRouter choices. Seedance pricing depends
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
input and a reasoning selector for supported levels. Each request uses a fresh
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
