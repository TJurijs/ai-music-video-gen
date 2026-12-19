"""OpenRouter API client — covers video, image, audio, music, and LLM calls."""

import asyncio
import base64
import os
import httpx
import json
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Optional
from urllib.parse import urlparse
from app.config import settings, OPENROUTER_BASE
from app.services.image_models import check_image_references, image_extension
from app.services.provider_io import log_provider, RemoteJobFailedError, download_result, retry_delay


class RemoteJobPendingError(RuntimeError):
    """The local poll failed, but the paid provider job may still be running."""


@dataclass
class ImageGenerationResult:
    data: bytes
    cost_usd: float | None
    generation_id: str | None
    usage: dict


class ImageGenerationError(ValueError):
    """A paid image response failed, retaining any reported billing."""

    def __init__(self, message, *, cost_usd=None, generation_id=None, usage=None):
        super().__init__(message)
        self.cost_usd = cost_usd
        self.generation_id = generation_id
        self.usage = usage or {}


_last_chat_billing: ContextVar[dict | None] = ContextVar(
    "openrouter_last_chat_billing",
    default=None,
)


def consume_chat_billing(
    fallback_cost: float,
    fallback_detail: str,
) -> tuple[float, str, str | None, str | None]:
    """Return authoritative billing from the latest chat call in this task.

    ContextVar keeps concurrent FastAPI requests isolated. Callers consume the
    snapshot immediately after the planner/expander returns, then persist it
    on GenerationJob. The fallback remains for providers that omit usage.
    """
    snapshot = _last_chat_billing.get()
    _last_chat_billing.set(None)
    if not snapshot:
        return fallback_cost, fallback_detail, None, None
    usage = snapshot.get("usage") if isinstance(snapshot.get("usage"), dict) else {}
    raw_cost = usage.get("cost")
    cost = (
        float(raw_cost)
        if isinstance(raw_cost, (int, float))
        else fallback_cost
    )
    detail = (
        f"{fallback_detail} · actual OpenRouter usage"
        if isinstance(raw_cost, (int, float))
        else fallback_detail
    )
    return (
        cost,
        detail,
        snapshot.get("generation_id"),
        json.dumps(snapshot, ensure_ascii=False),
    )


def _headers() -> dict:
    return {
        "Authorization": f"Bearer {settings.openrouter_api_key}",
        "HTTP-Referer": "http://localhost:3000",
        "X-Title": "Music Video Studio",
    }


# ---------------------------------------------------------------------------
# LLM
# ---------------------------------------------------------------------------

async def chat(messages: list, model: Optional[str] = None, json_mode: bool = False, timeout: int = 300) -> str:
    """Send a chat completion. Default timeout is 300s — large scene plans
    can produce 50KB+ JSON responses that take 60-120s on slower models."""
    _last_chat_billing.set(None)
    model = model or settings.default_llm_model
    payload: dict = {"model": model, "messages": messages}
    if json_mode:
        payload["response_format"] = {"type": "json_object"}

    async with httpx.AsyncClient(timeout=timeout) as client:
        r = await client.post(
            f"{OPENROUTER_BASE}/chat/completions",
            headers=_headers(),
            json=payload,
        )
        if r.status_code >= 400:
            raise RuntimeError(f"OpenRouter chat {r.status_code}: {r.text[:600]}")
        data = r.json()
        usage = data.get("usage") if isinstance(data.get("usage"), dict) else {}
        _last_chat_billing.set({
            "generation_id": data.get("id"),
            "model": data.get("model") or model,
            "usage": usage,
        })
        msg = data["choices"][0]["message"]
        content = msg.get("content")
        if content is None:
            # Gemini returns null content on safety refusals; surface the reason.
            refusal = msg.get("refusal") or data.get("error", {}).get("message") or ""
            raise RuntimeError(f"OpenRouter chat returned null content. Refusal: {refusal[:300] or '(no reason given)'}")
        return content


# ---------------------------------------------------------------------------
# Image generation (dedicated Images API and existing image-capable chat models)
# ---------------------------------------------------------------------------

def _image_payload(prompt: str, config: dict, references: list[str], aspect_ratio: str | None) -> dict:
    check_image_references(config, references)
    images = [
        {"type": "image_url", "image_url": {"url": _data_url_from_path(path)}}
        for path in references
    ]
    if config["route"] == "images":
        payload = {"model": config["model_id"], "prompt": prompt, "n": 1}
        if images:
            payload["input_references"] = images
        if aspect_ratio:
            payload["aspect_ratio"] = aspect_ratio
        for option in ("resolution", "quality"):
            if config.get(option):
                payload[option] = config[option]
        return payload

    if aspect_ratio:
        prompt += f"\n\nOUTPUT FORMAT: Render a single image filling the {aspect_ratio} frame."
    payload = {
        "model": config["model_id"],
        "modalities": ["image"],
        "messages": [{"role": "user", "content": [{"type": "text", "text": prompt}, *images] if images else prompt}],
    }
    if aspect_ratio:
        payload["image_config"] = {"aspect_ratio": aspect_ratio}
    return payload


def _image_http_error(response: httpx.Response, name: str) -> ImageGenerationError:
    """Keep request echoes, signed URLs and encoded images out of saved errors."""
    status = response.status_code
    try:
        body = response.json()
    except ValueError:
        body = {}
    error = body.get("error") if isinstance(body, dict) else None
    reason = str(error.get("message", "") if isinstance(error, dict) else "").casefold()
    if status == 401:
        action = "Check your OpenRouter key."
    elif status == 402:
        action = "Check your OpenRouter balance and account limits."
    elif status == 413:
        action = "Use smaller guide images or remove some references."
    elif status == 429:
        action = "The service is rate limited. Wait before submitting another request."
    elif any(term in reason for term in ("content_policy", "content filter", "moderation", "safety")):
        action = "The provider reported a content policy restriction. Review the image prompt and references."
    elif status in (400, 422):
        action = "The provider rejected the image settings. Check the prompt, aspect ratio and guide images."
    else:
        action = "Check OpenRouter request history before submitting another generation."
    return ImageGenerationError(f"{name} · OpenRouter HTTP {status}. {action}")


async def generate_image(
    prompt: str,
    model: Optional[str] = None,
    reference_image_paths: Optional[list[str]] = None,
    aspect_ratio: Optional[str] = None,
    _retry_count: int = 0,
    _accumulated_cost: float = 0.0,
    allow_text_retry: bool = False,
) -> ImageGenerationResult:
    """Return one image plus OpenRouter's authoritative billed usage.

    Never submit a second potentially billable request by default. The
    optional retry applies only to text-only legacy chat responses.
    """
    from app.config import IMAGE_MODELS
    model_key = model or settings.default_image_model
    model_cfg = IMAGE_MODELS.get(model_key)
    if not model_cfg or model_cfg.get("available") is False:
        raise ValueError(
            (model_cfg or {}).get("unavailable_reason")
            or f"Image model '{model_key}' is unavailable. Choose an available image model."
        )
    direct = model_cfg["route"] == "images"
    endpoint = "images" if direct else "chat/completions"
    payload = await asyncio.to_thread(_image_payload, prompt, model_cfg, reference_image_paths or [], aspect_ratio)
    async with httpx.AsyncClient(timeout=300 if direct else 120) as client:
        r = await client.post(
            f"{OPENROUTER_BASE}/{endpoint}",
            headers=_headers(),
            json=payload,
        )
        try:
            r.raise_for_status()
        except httpx.HTTPStatusError as exc:
            raise _image_http_error(r, model_cfg["name"]) from exc
        try:
            data = r.json()
        except ValueError:
            data = None
        if not isinstance(data, dict):
            raise ImageGenerationError("Invalid image response. Check OpenRouter history before submitting again.")

    usage = data.get("usage") if isinstance(data.get("usage"), dict) else {}
    response_cost_raw = usage.get("cost")
    response_cost = (
        float(response_cost_raw)
        if isinstance(response_cost_raw, (int, float))
        else 0.0
    )
    total_cost = _accumulated_cost + response_cost
    billed_cost = round(total_cost, 6) if isinstance(response_cost_raw, (int, float)) or _accumulated_cost > 0 else None
    generation_id = data.get("id") if isinstance(data.get("id"), str) else None
    if direct:
        # We request buffered inline data, avoiding expiring file URLs.
        try:
            pixels = base64.b64decode(data["data"][0]["b64_json"], validate=True)
            if not pixels:
                raise ValueError("Empty result")
        except (KeyError, IndexError, TypeError, ValueError) as exc:
            raise ImageGenerationError(
                f"{model_cfg['name']} returned no usable image. Check provider history before trying again.",
                cost_usd=billed_cost, generation_id=generation_id, usage=usage,
            ) from exc
        return ImageGenerationResult(pixels, billed_cost, generation_id, usage)
    try:
        msg = data["choices"][0]["message"]
        if not isinstance(msg, dict):
            raise TypeError("Expected an image response message")
    except (KeyError, IndexError, TypeError) as exc:
        raise ImageGenerationError("The image provider returned no usable response message.",
            cost_usd=billed_cost, generation_id=generation_id, usage=usage) from exc

    async def result_from_url(url: str) -> ImageGenerationResult:
        try:
            pixels = await _bytes_from_url(url)
        except Exception as exc:
            raise ImageGenerationError(f"Could not retrieve the generated image: {str(exc)[:200]}",
                cost_usd=billed_cost, generation_id=generation_id, usage=usage) from exc
        return ImageGenerationResult(
            data=pixels,
            cost_usd=billed_cost,
            generation_id=generation_id,
            usage=usage,
        )

    # Gemini & some OpenAI image models return images in a separate `images` array
    # on the message, not inside `content`. Check there first.
    images = msg.get("images")
    if isinstance(images, list):
        for part in images:
            if isinstance(part, dict):
                url = (part.get("image_url") or {}).get("url") or part.get("url")
                if url:
                    return await result_from_url(url)

    # Fallback: content is a list of parts (older format)
    content = msg.get("content")
    if isinstance(content, list):
        for part in content:
            if isinstance(part, dict) and part.get("type") == "image_url":
                url = (part.get("image_url") or {}).get("url")
                if url:
                    return await result_from_url(url)

    # Fallback: content is a base64 data URL string
    if isinstance(content, str) and content.startswith("data:"):
        return await result_from_url(content)

    # A missing image alone is insufficient evidence of moderation.
    if msg.get("refusal") or data["choices"][0].get("finish_reason") == "content_filter":
        raise ImageGenerationError(
            f"{model_cfg['name']} refused the content. Review the image prompt and references.",
            cost_usd=billed_cost, generation_id=generation_id, usage=usage,
        )
    is_text_only = isinstance(content, str) and content and not content.startswith("data:")
    if is_text_only and _retry_count < 1 and allow_text_retry:
        retry_prompt = (
            "OUTPUT IMAGE ONLY. Do not respond with any text. Generate the "
            "following as an image file:\n\n" + prompt
        )
        return await generate_image(
            retry_prompt,
            model=model,
            reference_image_paths=reference_image_paths,
            aspect_ratio=aspect_ratio,
            _retry_count=_retry_count + 1,
            _accumulated_cost=total_cost,
            allow_text_retry=allow_text_retry,
        )

    problem = "text only" if is_text_only else "no usable image"
    raise ImageGenerationError(
        f"{model_cfg['name']} returned {problem}. Review the image prompt or choose another model. "
        "Check provider history before submitting again.",
        cost_usd=billed_cost, generation_id=generation_id, usage=usage,
    )


async def _bytes_from_url(url: str) -> bytes:
    """Resolve a data: URL or remote URL to raw bytes."""
    if url.startswith("data:"):
        _, b64 = url.split(",", 1)
        return base64.b64decode(b64)
    async with httpx.AsyncClient(timeout=60) as dl:
        resp = await dl.get(url)
        resp.raise_for_status()
        return resp.content


# ---------------------------------------------------------------------------
# Video generation  (async job — submit → poll)
#
# Schema reference: GET https://openrouter.ai/openapi.yaml → VideoGenerationRequest
#   - prompt, model               (required)
#   - duration                    (must be in model.supported_durations)
#   - aspect_ratio, resolution
#   - frame_images[{frame_type, image}]   (first/last frame anchors)
#   - input_references[{...image_url}]    (character/style ref images)
# ---------------------------------------------------------------------------

def _data_url_from_path(path: str) -> str:
    with open(path, "rb") as f:
        data = f.read()
    ext = image_extension(data, os.path.splitext(path)[1].lstrip(".").lower())
    mime = {"png": "png", "webp": "webp"}.get(ext, "jpeg")
    b64 = base64.b64encode(data).decode()
    return f"data:image/{mime};base64,{b64}"


def _audio_data_url_from_path(path: str) -> str:
    ext = path.rsplit(".", 1)[-1].lower() if "." in path else "mp3"
    mime = {
        "mp3": "mpeg", "mpeg": "mpeg",
        "wav": "wav", "ogg": "ogg",
        "m4a": "mp4", "aac": "aac", "flac": "flac",
    }.get(ext, "mpeg")
    with open(path, "rb") as f:
        b64 = base64.b64encode(f.read()).decode()
    return f"data:audio/{mime};base64,{b64}"


def _is_image_filter_error(error_text: str) -> bool:
    """Detect provider image-content / likeness rejections so we can degrade
    the payload and retry. Different models surface this with different
    error codes:
      - Seedance: 'InputImageSensitiveContentDetected.PrivacyInformation' /
        'input image may contain real person'
      - Kling: 'image contains sensitive content' (varies)
      - Veo: usually accepts photoreal portraits; if it rejects, message
        mentions 'safety' or 'personGeneration'
    Substring-matching against a few common signals keeps this resilient
    to error-message wording drift.
    """
    t = (error_text or "").lower()
    return any(
        sig in t for sig in (
            "inputimagesensitivecontentdetected",
            "privacyinformation",
            "real person",
            "real-person",
            "image may contain",
            "image contains sensitive",
            "persongeneration",
            "person generation",
            "celebrity",
            "likeness",
        )
    )


async def submit_video_job(
    prompt: str,
    model_id: str,
    duration: int = 8,
    aspect_ratio: str = "16:9",
    resolution: str = "720p",
    first_frame_path: Optional[str] = None,
    last_frame_path: Optional[str] = None,
    reference_image_paths: Optional[list[str]] = None,
) -> str:
    """Submit a video generation job. Returns the job ID for polling.

    On image-content-filter rejection, raises RuntimeError with actionable
    recovery instructions. We DELIBERATELY do not auto-degrade the payload —
    silently stripping the first_frame to get a render to succeed produces
    text-to-video output that breaks downstream chaining and confuses the
    user (the clip appears, but doesn't start on the expected pixel). The
    user picks the recovery path explicitly: switch to a permissive model
    (Kling / Veo) or activate a less-recognizable portrait variant.

    Note on audio: we explicitly set `generate_audio=False`. OpenRouter's
    current video API may default this to the endpoint capability (often
    true), while this app always muxes the original song at assembly time.
    Explicitly disabling invented audio keeps billing and behavior aligned.
    """
    payload: dict = {
        "model": model_id,
        "prompt": prompt,
        "duration": duration,
        "aspect_ratio": aspect_ratio,
        "resolution": resolution,
        "generate_audio": False,
    }

    if (first_frame_path or last_frame_path) and reference_image_paths:
        raise ValueError(
            "frame_images and input_references are mutually exclusive. "
            "Choose frame mode or character-reference mode before submitting."
        )

    # OpenRouter wraps Google Vertex options under an extra parameters object.
    if model_id.startswith("google/veo"):
        payload["provider"] = {"options": {"google-vertex": {"parameters": {"personGeneration": "allow_adult"}}}}

    for path in (first_frame_path, last_frame_path, *(reference_image_paths or [])):
        if path is not None and not os.path.isfile(path):
            raise RuntimeError("A selected frame or reference image is missing. Replace it before submitting.")

    # FrameImage extends ContentPartImage: needs type="image_url" + image_url{url}
    # and adds frame_type alongside.
    frame_images: list = []
    if first_frame_path and os.path.exists(first_frame_path):
        frame_images.append({
            "type": "image_url",
            "image_url": {"url": _data_url_from_path(first_frame_path)},
            "frame_type": "first_frame",
        })
    if last_frame_path and os.path.exists(last_frame_path):
        frame_images.append({
            "type": "image_url",
            "image_url": {"url": _data_url_from_path(last_frame_path)},
            "frame_type": "last_frame",
        })
    if frame_images:
        payload["frame_images"] = frame_images

    refs: list = []
    for ref in (reference_image_paths or []):
        if ref and os.path.exists(ref):
            refs.append({
                "type": "image_url",
                "image_url": {"url": _data_url_from_path(ref)},
            })
    if refs:
        payload["input_references"] = refs

    # Log payload shape so we can confirm WHAT was actually sent. Doesn't
    # log the base64 image bytes — just the count + dimensions so it's
    # readable. Useful for "did the character ref actually go through?"
    # A hidden Windows launcher can leave Python's inherited stdout handle in
    # an invalid state. Diagnostic output must never abort a paid provider
    # request with ``OSError: [Errno 22] Invalid argument`` before submission.
    try:
        log_provider(
            f"[openrouter video] submit model={model_id} duration={duration}s "
            f"resolution={resolution} aspect={aspect_ratio} "
            f"first_frame={'yes' if first_frame_path else 'no'} "
            f"last_frame={'yes' if last_frame_path else 'no'} "
            f"input_references={len(refs)} ref(s) "
            f"prompt[:120]={prompt[:120]!r}"
        )
    except OSError:
        pass

    async with httpx.AsyncClient(timeout=60) as client:
        r = await client.post(
            f"{OPENROUTER_BASE}/videos",
            headers=_headers(),
            json=payload,
        )
        if r.status_code >= 400:
            error_text = r.text or ""

            # Image-content filter: previously this auto-degraded — dropping
            # character refs, then dropping first_frame, then falling back to
            # pure text-to-video. The user couldn't tell from the rendered
            # clip that the chain anchor had been dropped, so chained scenes
            # silently broke. Now we surface the rejection with actionable
            # text instead of silently degrading. The user picks the recovery
            # path: swap to a permissive model, activate a less-recognizable
            # portrait variant, etc.
            if _is_image_filter_error(error_text):
                what_was_rejected = []
                if reference_image_paths:
                    what_was_rejected.append(f"{len(refs)} character portrait(s)")
                if first_frame_path:
                    what_was_rejected.append("first_frame")
                if last_frame_path:
                    what_was_rejected.append("last_frame")
                payload_summary = " + ".join(what_was_rejected) or "image input(s)"

                raise RuntimeError(
                    f"Image content filter refused: {payload_summary}. "
                    f"Review the selected images and the provider's content requirements for {model_id}. "
                    "No reference was removed and no automatic retry was made."
                )
            # Other 4xx/5xx — surface as before.
            raise RuntimeError(
                f"OpenRouter video submit {r.status_code}: {error_text[:600]} "
                f"(model={model_id}, duration={duration}, resolution={resolution}, "
                f"aspect={aspect_ratio}, refs={len(refs)}, frames={len(frame_images)})"
            )
        # 2xx response — expect {"id": "..."} per OpenRouter docs. If the
        # shape changed (e.g., they renamed the field, or the body is empty,
        # or they return a list), the previous code raised bare KeyError('id')
        # which surfaced in the UI as just "'id'" — useless. Surface the
        # actual body so we can diagnose the schema drift.
        try:
            body = r.json()
        except Exception as e:
            raise RuntimeError(
                f"OpenRouter video submit returned 2xx but body wasn't JSON "
                f"({type(e).__name__}: {str(e)[:200]}). Raw: {r.text[:400]}"
            )
        # Try common shapes: {"id": ...}, {"data": {"id": ...}}, {"job_id": ...}
        if isinstance(body, dict):
            job_id = body.get("id") or body.get("job_id") or (
                body.get("data", {}).get("id") if isinstance(body.get("data"), dict) else None
            )
            if job_id:
                return job_id
        raise RuntimeError(
            f"OpenRouter video submit returned 2xx but no job id in the response. "
            f"Tried keys: 'id', 'job_id', 'data.id'. "
            f"Model: {model_id}. Response body: {str(body)[:600]}"
        )


async def get_video_status(job_id: str) -> dict:
    """One-shot poll: returns the raw video job status dict from OpenRouter."""
    async with httpx.AsyncClient(timeout=30) as client:
        r = await client.get(
            f"{OPENROUTER_BASE}/videos/{job_id}",
            headers=_headers(),
        )
        r.raise_for_status()
        return r.json()


async def poll_video_job(
    job_id: str,
    timeout: int = 600,
    interval: int = 15,
    is_cancelled = None,
) -> str:
    """Poll until video is ready; returns the download URL.

    is_cancelled is an optional sync callable returning True to abort polling
    (e.g. user pressed Stop). When triggered we raise asyncio.CancelledError so
    the surrounding pipeline can mark the scene cancelled.

    Transient network failures during polling (DNS blip, OpenRouter edge
    briefly unreachable, local Wi-Fi reconnect) used to kill the whole
    video gen — even though the job was still running on OpenRouter's side.
    We now absorb up to MAX_CONSECUTIVE_NETWORK_FAILS in a row before giving
    up. Real terminal errors (job failed, malformed response) still surface
    immediately.
    """
    MAX_CONSECUTIVE_NETWORK_FAILS = 4   # ~1 minute of failures at 15s interval
    consecutive_network_fails = 0
    deadline = asyncio.get_event_loop().time() + timeout
    while asyncio.get_event_loop().time() < deadline:
        if is_cancelled is not None and is_cancelled():
            raise asyncio.CancelledError(f"Video job {job_id} cancelled by user")
        try:
            data = await get_video_status(job_id)
            consecutive_network_fails = 0  # any success resets the counter
        except (httpx.RequestError, httpx.HTTPStatusError, ValueError) as net_err:
            response = net_err.response if isinstance(net_err, httpx.HTTPStatusError) else None
            if response is not None and response.status_code not in (408, 429) and response.status_code < 500:
                raise RemoteJobPendingError(
                    f"Cannot read OpenRouter job {job_id} (HTTP {response.status_code}). "
                    "Its provider handle is preserved; resolve the connection or account "
                    "issue and resume without submitting another render."
                ) from net_err
            consecutive_network_fails += 1
            log_provider(
                f"[poll {job_id}] transient network error "
                f"({type(net_err).__name__}: {str(net_err)[:120]}) — "
                f"attempt {consecutive_network_fails}/{MAX_CONSECUTIVE_NETWORK_FAILS}, "
                f"sleeping {interval}s and retrying"
            )
            if consecutive_network_fails >= MAX_CONSECUTIVE_NETWORK_FAILS:
                raise RemoteJobPendingError(
                    f"OpenRouter polling failed: {MAX_CONSECUTIVE_NETWORK_FAILS} consecutive "
                    f"network errors. Job {job_id} is preserved; retry this scene "
                    f"to resume polling without submitting another paid render."
                ) from net_err
            await asyncio.sleep(max(interval, retry_delay(response, consecutive_network_fails - 1)))
            continue
        if not isinstance(data, dict):
            raise RemoteJobPendingError(
                f"OpenRouter returned an invalid status for {job_id}; the saved job can be resumed."
            )
        status = data.get("status")
        if status == "completed":
            urls = data.get("unsigned_urls") or data.get("urls") or []
            if isinstance(urls, list) and urls and isinstance(urls[0], str):
                return urls[0]
            raise RemoteJobPendingError(
                f"OpenRouter completed {job_id} but has not returned a video URL. "
                "Resume to retrieve the same render."
            )
        if status in ("failed", "error", "cancelled", "expired"):
            raise RemoteJobFailedError(f"Video job {status}: {data.get('error', 'unknown')}")
        await asyncio.sleep(interval)
    raise RemoteJobPendingError(
        f"Video job {job_id} exceeded the local {timeout}s polling window. "
        "Retry this scene to resume polling without submitting another paid render."
    )


# ---------------------------------------------------------------------------
# Audio transcription  (word-level timestamps via Whisper)
# ---------------------------------------------------------------------------

async def transcribe_audio(audio_path: str, model: str = "google/gemini-2.5-flash") -> dict:
    """Transcribe audio via OpenRouter chat completions (audio input modality).

    OpenRouter does NOT host a Whisper-style transcription endpoint. Audio is
    sent as a base64 part in a chat message, and the response is plain text
    lyrics (no word-level timestamps). For timing we rely on librosa beats +
    section boundaries, not per-word timestamps.

    Returns {"text": "...", "segments": [], "words": []} for compatibility
    with the previous shape.
    """
    with open(audio_path, "rb") as f:
        audio_b64 = base64.b64encode(f.read()).decode()

    filename = os.path.basename(audio_path)
    ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else "mp3"
    fmt = {"m4a": "m4a", "mp3": "mp3", "wav": "wav", "ogg": "ogg",
           "flac": "flac", "aac": "aac"}.get(ext, "mp3")

    payload = {
        "model": model,
        "messages": [{
            "role": "user",
            "content": [
                {"type": "text", "text":
                    "Transcribe this song's lyrics exactly as sung. "
                    "Output ONLY the lyrics, line by line, no commentary, no timestamps. "
                    "If the song is instrumental or you cannot make out lyrics, output the single word: instrumental"},
                {"type": "input_audio", "input_audio": {"data": audio_b64, "format": fmt}},
            ],
        }],
    }

    async with httpx.AsyncClient(timeout=300) as client:
        r = await client.post(
            f"{OPENROUTER_BASE}/chat/completions",
            headers={**_headers(), "Content-Type": "application/json"},
            json=payload,
        )
        if r.status_code >= 400:
            raise RuntimeError(f"Transcription HTTP {r.status_code}: {r.text[:600]}")
        data = r.json()

    text = data["choices"][0]["message"]["content"]
    if isinstance(text, list):
        # Some providers return content as parts
        text = " ".join(p.get("text", "") for p in text if isinstance(p, dict))

    text = (text or "").strip()
    if text.lower() in ("instrumental", "(instrumental)", "[instrumental]"):
        text = ""

    return {"text": text, "segments": [], "words": []}


# ---------------------------------------------------------------------------
# Music generation  (Google Lyria via OpenRouter)
# ---------------------------------------------------------------------------

async def generate_music_lyria(
    description: str,
    duration: str = "full",  # "full" = Lyria 3 Pro, "clip" = Lyria 3 Clip
) -> str:
    """Generate music with Lyria; returns a URL to the audio file."""
    model_id = "google/lyria-3-pro" if duration == "full" else "google/lyria-3-clip"

    # Lyria uses the audio generation endpoint (similar to TTS but for music)
    payload = {
        "model": model_id,
        "messages": [{"role": "user", "content": description}],
        "modalities": ["audio"],
    }

    async with httpx.AsyncClient(timeout=120) as client:
        r = await client.post(
            f"{OPENROUTER_BASE}/chat/completions",
            headers=_headers(),
            json=payload,
        )
        r.raise_for_status()
        data = r.json()

    content = data["choices"][0]["message"]["content"]
    if isinstance(content, list):
        for part in content:
            if isinstance(part, dict) and part.get("type") == "audio_url":
                return part["audio_url"]["url"]
    if isinstance(content, str):
        return content

    raise ValueError(f"Unexpected Lyria response: {str(content)[:200]}")


# ---------------------------------------------------------------------------
# Download helper
# ---------------------------------------------------------------------------

async def download_file(url: str, dest_path: str) -> str:
    """Download a URL to a local path; returns the path.

    OpenRouter's video content endpoint (/api/v1/videos/{id}/content) requires
    auth even though the response calls them "unsigned_urls". Send the bearer
    token whenever the URL is on the OpenRouter API host.
    """
    parsed = urlparse(url)
    headers = _headers() if (
        parsed.scheme == "https" and parsed.hostname == "openrouter.ai"
        and parsed.path.startswith("/api/")
    ) else {}
    return await download_result(url, dest_path, headers=headers)
