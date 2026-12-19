# Video model review · 18 December 2026

The studio lists one row per model and lets you select an input mode. Read
the provider, supported lengths, references and price in that mode together.
The authoritative app contract is the `routes` array in `GET /api/models`,
computed by `backend/app/services/video_capabilities.py`.

## Choosing inputs

| What the shot needs | Connected choices | What to provide |
|---|---|---|
| Continue a shot with a planned ending | Wan 3.0, HappyWan, Grok 1.5, Seedance 2.x, MiniMax H3 Max or Veo 3.1 through OpenRouter | A first frame or a previous clip’s final frame. Add a last frame if needed. Put the cast in the stills. |
| Compose the shot around portraits or locations | HappyWan and Prime, Wan 3.0, Grok 1.5 or Seedance 2.x through OpenRouter, or HeyGen directly | Choose reference mode. Supply images or name characters with active portraits. Turn off chaining. |
| Show a character entering an established shot | Kling O3 through fal | First frame plus a single portrait or multi-view Element. An optional ending frame is available. The studio supports up to 4 combined inputs, including at most 3 Elements. |
| Keep a visible cast consistent in a planned shot | Kling 3.0 through fal | First frame and up to 3 Elements. Each needs a front view and 1–3 other views. A last frame is optional. |
| Drive a performance with the song, including an ending target | Wan 2.7 or H3 Max through fal, 2–15s. H3 Max Director for longer shots | First frame, optional last frame and the scene’s song excerpt. Check the rendered join and vocal timing. Director bills at least 60 seconds per session. |
| Drive a performance from one still | LTX 2.5 Fast or Pro through fal | Select **Song + first frame**. Both accept a motion prompt and output 1080p. Fast takes 2–20 seconds and Pro takes 2–10 seconds. |
| Animate one singer from a portrait | H3 Max Lip Sync through fal | One still and 5–900 seconds of song. The endpoint accepts no camera or motion prompt. Use a single visible face. Clips longer than 15s cost 20% more across the whole duration. |
| Test a short performance | H3 Max Turbo through fal | A 2–15s song excerpt, first still and optional last still. The 1080p option refines a 768p source. |
| Use the song and two composition guides | Seedance 2.6, 2.5 or 2.5 Flash through fal | A first still and optional ending still. These are instructions for composition and may differ from the actual first and last frames. |
| Use the song alongside a cast and setting | HappyWan and Prime, Wan 3.0 or Seedance 2.0 through fal, or HeyGen directly | The first image counts toward the reference limit. A chained frame also counts as a reference. The model chooses the opening composition. |

The studio sends one excerpt from the project song when song input is
enabled. `audioRole` distinguishes target audio (`drive`) from a looser
reference (`reference`). A separate voice sample or voice preset would
require `voiceReference` support. No current adapter sends one. Final assembly
uses the original project song in every mode. Lip timing can vary.

## Additional routes checked on 18 December

| Model and provider | Seconds | Inputs in the studio |
|---|---:|---|
| [Kling 4](https://fal.ai/models/kling/v4/image-to-video/api) · fal | 3–30 | First and optional last frame, SDR through 4K. The separate O3 and 3.0 routes provide Elements. |
| [Kling 4 Flash](https://fal.ai/models/kling/v4/flash/image-to-video/api) · fal | 3–20 | First frame, 720p. |
| [Gemini Omni 1.2 Flash](https://fal.ai/models/google/gemini-omni-flash/v1.2/image-to-video/api) · fal | 3–15 | First frame, optional last through 10s. Landscape or portrait only. |
| [FLUX 3.1 Video](https://fal.ai/models/blackforestlabs/flux-3.1/image-to-video/api) · fal | 5–20 | Single frame, up to 4K. |
| LTX 2.5 Pro · fal | 6, 8, 10 for frames or 2–10 for song | [Frame mode](https://fal.ai/models/lightricks/ltx-2.5/image-to-video/pro/api) allows a closing still at 720p or 1080p. [Song mode](https://fal.ai/models/lightricks/ltx-2.5/audio-to-video/pro/api) uses the opening still and a song excerpt at 1080p. |
| [Wan 3.0 Prime](https://openrouter.ai/alibaba/wan-3.0-prime) · OpenRouter | 2–30 | First and optional last frame. |
| [HappyHorse 1.1](https://openrouter.ai/alibaba/happyhorse-1.1) · OpenRouter | 3–15 | A single first frame or a separate set of references. |

[Seedance 2.6](https://fal.ai/models/bytedance/seedance-2.6/reference-to-video)
and [2.5 Flash](https://fal.ai/models/bytedance/seedance-2.5/flash/reference-to-video)
each have a dedicated fal choice for song guidance. The OpenRouter entries
retain their original frame and reference modes. The fal estimates assume
16:9 at 24 fps, a song excerpt and no input video.
[H3 Max Turbo](https://fal.ai/models/minimax/h3-max-turbo/image-to-video/api)
receives a motion prompt and target audio. The [Lip Sync endpoint](https://fal.ai/models/minimax/h3-max/lip-sync/image-to-video/api)
uses the duration of the supplied song slice. Transcription is disabled for singing.
Export uses the original track for every model.

The review also considered [Muse Video 2](https://openrouter.ai/meta/muse-video-2).
The public catalog lists no dedicated first-frame input for it. A reference-only
or text-only workflow needs a separate default mode before it can join this list.
Editing, upscaling and avatar services require different input contracts.

## Writing assistants

The Planning assistant and compact text selectors share a per-plan browser
preference. It covers prompts, continuation from a previous frame, visual
style, character suggestions and revisions, and lyric theme analysis.
Transcription, music generation and the image and video models are separate.
OpenRouter's [chat catalog](https://openrouter.ai/api/v1/models) lists the
input and output rates, image inputs and JSON support. The studio offers
Gemini Helium and Gemini 4 Neon, Hydrogen, Argon and Carbon alongside the
prior choices. Set the assistant on a new project to carry it into the first
plan. The default stays Gemini 3 Flash Preview unless configured differently.

## Changes and evidence

- [OpenRouter’s public video catalog](https://openrouter.ai/api/v1/videos/models)
  supplies current model IDs, prices and supported parameters. The offline
  contract tests use a subset in
  `backend/tests/fixtures/openrouter_video_2026_12_18.json`. The app uses
  [OpenRouter’s video request format](https://openrouter.ai/docs/guides/overview/multimodal/video-generation)
  to send either frame images or independent references.
- [HappyWan](https://openrouter.ai/alibaba/happywan) and
  [HappyWan Prime](https://openrouter.ai/alibaba/happywan-prime) offer 2–45s
  shots and up to 50 image references. The song modes use separate
  [fal standard](https://fal.ai/models/alibaba/happy-wan/reference-to-video/api)
  and [fal Prime](https://fal.ai/models/alibaba/happy-wan/prime/reference-to-video/api)
  endpoints. Prime adds 4K. Estimates use standard rates before temporary discounts.
- [Seedance 2.6 and 2.5 Flash](https://openrouter.ai/bytedance) support 4–30s
  through OpenRouter. Flash goes up to 720p and 2.6 up to 4K.
  [Seedance 2.0](https://fal.ai/models/bytedance/seedance-2.0/reference-to-video)
  and [2.0 Fast](https://fal.ai/models/bytedance/seedance-2.0/fast/reference-to-video)
  have separate fal rates for song input. Token estimates assume 16:9 at 24 fps.
- [Grok Imagine Video 1.5](https://openrouter.ai/x-ai/grok-imagine-video-1.5)
  can use a first and last frame, or up to
  [14 references](https://docs.x.ai/developers/model-capabilities/video/reference-to-video).
  [Lite](https://openrouter.ai/x-ai/grok-imagine-video-1.5-lite) takes one
  opening frame and upscales its 1080p option. Estimates include $0.01 per input image.
- [Wan 2.7](https://fal.ai/models/fal-ai/wan/v2.7/image-to-video/api),
  [H3 Max](https://fal.ai/models/minimax/h3-max/image-to-video/api) and
  [Director](https://fal.ai/models/minimax/h3-max/director) have separate fal
  contracts. The studio supports 5–900s for Director. Review the minimum charge
  even on short tests. [HeyGen](https://developers.heygen.com/docs/reference/create-heygen-video)
  remains limited to 5–15s with prompt rewriting disabled.

OpenRouter no longer listed the prior Kling 3.0, Seedance 1.5 Pro and Wan 2.7
models at review time. Their historical IDs remain readable. Changing a model
requires an explicit selection. Wan 2.7 scenes that already used fal can keep
that song mode. New projects default to Wan 3.0 on OpenRouter. Pending jobs
continue to use their saved request.

The review used public provider specifications and offline request tests.
There were no paid test renders. Provider availability, model output and final
charges can vary by account and request.
