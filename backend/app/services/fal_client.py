"""Shared fal queue, media transport, and song input adapters.

Poll saved queue URLs directly, including those for retired endpoints.
"""

import asyncio
import json
import os
from typing import Optional
import httpx
from app.config import settings
from app.services.provider_io import log_provider, RemoteJobFailedError, download_result, retry_delay


class RemoteJobPendingError(RuntimeError):
    """The local poll failed, but the paid fal job may still be running."""


class RemoteJobCancelledError(asyncio.CancelledError):
    """fal confirmed the upstream cancellation, so the handle is terminal."""


def _headers() -> dict:
    if not settings.fal_api_key:
        raise RuntimeError("FAL_API_KEY is not set")
    return {"Authorization": f"Key {settings.fal_api_key}"}


# ---------------------------------------------------------------------------
# Storage upload
# ---------------------------------------------------------------------------

CONTENT_TYPES = {
    "mp4": "video/mp4", "mov": "video/quicktime", "webm": "video/webm",
    "mp3": "audio/mpeg", "wav": "audio/wav", "ogg": "audio/ogg", "m4a": "audio/mp4",
    "jpg": "image/jpeg", "jpeg": "image/jpeg", "png": "image/png", "webp": "image/webp",
}


async def upload_file(local_path: str) -> str:
    """Upload a local file to fal.storage and return the public URL."""
    with open(local_path, "rb") as f:
        data = f.read()
    filename = os.path.basename(local_path)
    ext = filename.rsplit(".", 1)[-1].lower()
    content_type = CONTENT_TYPES.get(ext, "application/octet-stream")

    async with httpx.AsyncClient(timeout=300) as client:
        init = await client.post(
            "https://rest.alpha.fal.ai/storage/upload/initiate",
            headers={**_headers(), "Content-Type": "application/json"},
            json={"file_name": filename, "content_type": content_type},
        )
        init.raise_for_status()
        info = init.json()

        put = await client.put(
            info["upload_url"],
            content=data,
            headers={"Content-Type": content_type},
        )
        put.raise_for_status()

    return info["file_url"]


# ---------------------------------------------------------------------------
# Generic queue submit + poll
# ---------------------------------------------------------------------------

async def submit(model_id: str, payload: dict) -> dict:
    """Submit a job to a fal model endpoint. Returns the full response —
    `request_id`, `status_url`, `response_url`, `cancel_url`.

    Why return the whole dict? Models with nested paths like
    `fal-ai/bytedance/seedance-2.0/reference-to-video` have their queue
    polling endpoints under the APP (`fal-ai/bytedance/seedance-2.0`), NOT
    the full route. Constructing the status URL by string-concatenation
    works for simple models (`fal-ai/whisper`) but 405s on the nested ones.
    Always trust the URLs fal returns instead.
    """
    async with httpx.AsyncClient(timeout=60) as client:
        r = await client.post(
            f"https://queue.fal.run/{model_id}",
            headers={**_headers(), "Content-Type": "application/json"},
            json=payload,
        )
        if r.status_code >= 400:
            body = r.text[:1500]
            # 422 at submit = schema rejection. fal returns Pydantic-style
            # detail arrays. Surface the body so the caller sees exactly
            # which field name / type is wrong.
            raise RuntimeError(
                f"fal submit failed ({r.status_code}) to {model_id}: {body}"
            )
        return r.json()


async def cancel_submission(submission: dict) -> bool:
    """Cancel through fal's queue-provided URL and report confirmation."""
    cancel_url = submission.get("cancel_url")
    if not cancel_url:
        return False
    try:
        async with httpx.AsyncClient(timeout=30) as client:
            response = await client.put(cancel_url, headers=_headers())
            if response.status_code < 400:
                return True
            if response.status_code >= 400:
                log_provider(
                    f"[fal cancel] upstream returned {response.status_code}: "
                    f"{response.text[:300]}"
                )
    except httpx.RequestError as exc:
        log_provider(f"[fal cancel] request failed: {type(exc).__name__}: {str(exc)[:200]}")
    return False


async def poll(
    submission: dict,
    timeout: int = 900,
    interval: int = 8,
    is_cancelled=None,
) -> dict:
    """Poll a fal submission until completion. `submission` is the dict
    returned by `submit()` — its `status_url` / `response_url` are used
    directly so nested-path models work without URL-construction tricks.

    Returns the final response body (which `extract_video_url()` knows
    how to dig the asset URL out of). On non-2xx from status or response
    endpoints, raises RuntimeError with the actual response body included
    so the actionable error makes it to the user (instead of httpx's
    `Client error '422 Unprocessable Entity'` that hides the JSON detail).
    """
    status_url = submission.get("status_url")
    response_url = submission.get("response_url")
    if not status_url or not response_url:
        raise RuntimeError(
            f"fal submit response missing status_url/response_url: {submission}"
        )
    request_id = submission.get("request_id", "?")

    deadline = asyncio.get_event_loop().time() + timeout
    consecutive_network_failures = 0
    result_failures = 0
    async with httpx.AsyncClient(timeout=30) as client:
        while asyncio.get_event_loop().time() < deadline:
            if is_cancelled is not None and is_cancelled():
                if await cancel_submission(submission):
                    raise RemoteJobCancelledError(
                        f"fal job {request_id} cancelled by user"
                    )
                raise RemoteJobPendingError(
                    f"Cancellation could not be confirmed for fal request "
                    f"{request_id}. The provider handle was preserved; retry "
                    "the scene to check or resume it without another submission."
                )
            try:
                status = await client.get(status_url, headers=_headers())
            except httpx.RequestError as exc:
                consecutive_network_failures += 1
                if consecutive_network_failures >= 4:
                    raise RemoteJobPendingError(
                        f"fal polling lost contact with request {request_id}; "
                        "the remote job is preserved and can be resumed by retrying."
                    ) from exc
                await asyncio.sleep(interval)
                continue
            if status.status_code in (408, 429) or status.status_code >= 500:
                consecutive_network_failures += 1
                if consecutive_network_failures >= 4:
                    raise RemoteJobPendingError(
                        f"fal status endpoint repeatedly returned HTTP "
                        f"{status.status_code} for request {request_id}; the "
                        "remote job was preserved and can be resumed."
                    )
                await asyncio.sleep(max(interval, retry_delay(status, consecutive_network_failures - 1)))
                continue
            if status.status_code >= 400:
                body = status.text[:600]
                raise RemoteJobPendingError(
                    f"fal status check failed ({status.status_code}) for request "
                    f"{request_id}: {body}"
                )
            consecutive_network_failures = 0
            try:
                sd = status.json()
            except ValueError as exc:
                raise RemoteJobPendingError(
                    f"fal returned malformed status JSON for request {request_id}; "
                    "the remote job was preserved and can be resumed."
                ) from exc
            if not isinstance(sd, dict):
                raise RemoteJobPendingError(
                    f"fal returned invalid status data for {request_id}; the saved job can be resumed."
                )
            state = sd.get("status")

            if state == "COMPLETED":
                try:
                    result = await client.get(response_url, headers=_headers())
                except httpx.RequestError as exc:
                    result_failures += 1
                    if result_failures < 4:
                        await asyncio.sleep(interval)
                        continue
                    raise RemoteJobPendingError(
                        f"fal completed request {request_id}, but the result "
                        "download endpoint is temporarily unreachable. Retry "
                        "to fetch the same result."
                    ) from exc
                if result.status_code in (408, 429) or result.status_code >= 500:
                    result_failures += 1
                    if result_failures < 4:
                        await asyncio.sleep(max(interval, retry_delay(result, result_failures - 1)))
                        continue
                    raise RemoteJobPendingError(
                        f"fal completed request {request_id}, but result fetch "
                        f"returned HTTP {result.status_code}. Retry to fetch "
                        "the same result."
                    )
                if result.status_code >= 400:
                    body = result.text[:1500]
                    # 422 here typically means the model failed at inference
                    # time (no face detected, audio too short, etc.) and fal
                    # surfaces the reason in the body's `detail` field.
                    error_type = RemoteJobFailedError if result.status_code == 422 else RemoteJobPendingError
                    raise error_type(
                        f"fal result fetch failed ({result.status_code}) for request "
                        f"{request_id} — the model accepted the job and reported "
                        f"COMPLETED but the result endpoint refused. "
                        f"Most likely the model errored at inference time (e.g. "
                        f"no face detected in the video, audio too short, audio/video "
                        f"format unsupported). Full response: {body}"
                    )
                try:
                    payload = result.json()
                except ValueError as exc:
                    raise RemoteJobPendingError(
                        f"fal result JSON for {request_id} was unreadable; resume to fetch the same render."
                    ) from exc
                if not isinstance(payload, dict):
                    raise RemoteJobPendingError(
                        f"fal returned invalid result data for {request_id}; the saved job can be resumed."
                    )
                return payload

            if state in ("FAILED", "CANCELLED"):
                # `sd` typically carries the failure reason — surface it raw.
                raise RemoteJobFailedError(f"fal job {state}: {json.dumps(sd)[:600]}")

            await asyncio.sleep(interval)
    raise RemoteJobPendingError(
        f"fal job {request_id} exceeded the local {timeout}s polling window; "
        "the remote job is preserved and can be resumed by retrying."
    )


# ---------------------------------------------------------------------------
# Result shape: pulling the rendered video URL out of fal's response
# ---------------------------------------------------------------------------

def extract_video_url(result: dict) -> Optional[str]:
    """Find the rendered video URL in a fal response.

    Different fal model variants surface the URL at different paths:
      - Most: result["video"]["url"]
      - Some: result["output"][0]["url"]
      - Some: result["video_url"]
    Rather than coding all of them, recursively search for the first
    .mp4 / .mov / .webm URL in the response dict.
    """
    return _find_first_url(result, suffixes=(".mp4", ".mov", ".webm"))


def _find_first_url(obj, suffixes: tuple[str, ...]) -> Optional[str]:
    """Walk a nested dict/list and return the first string value that looks
    like a URL ending in one of `suffixes`. Used by extract_video_url."""
    if isinstance(obj, str):
        if obj.startswith(("http://", "https://")) and any(obj.lower().split("?")[0].endswith(s) for s in suffixes):
            return obj
        return None
    if isinstance(obj, dict):
        for v in obj.values():
            found = _find_first_url(v, suffixes)
            if found:
                return found
        return None
    if isinstance(obj, list):
        for v in obj:
            found = _find_first_url(v, suffixes)
            if found:
                return found
    return None


async def submit_h3_max_video(
    fal_model_id: str,
    prompt: str,
    image_url: str,
    audio_url: str,
    duration: float,
    resolution: str = "1080p",
    end_image_url: str | None = None,
) -> dict:
    """Submit H3 Max I2V with a song segment and optional ending image."""
    if not 2 <= duration <= 15:
        raise ValueError("H3 Max song input supports durations from 2 to 15 seconds.")
    provider_resolution = resolution.upper()
    if provider_resolution not in ("480P", "768P", "1080P"):
        raise ValueError("H3 Max on fal requires 480p, 768p or 1080p.")
    if not image_url or not audio_url:
        raise ValueError("H3 Max song input requires an opening image and a song clip.")

    payload = {
        "prompt": prompt,
        "image_url": image_url,
        "target_audio_url": audio_url,
        "duration": duration,
        "resolution": provider_resolution,
        "prompt_expansion_mode": "disabled",
        "enable_safety_checker": True,
    }
    if end_image_url:
        payload["end_image_url"] = end_image_url
    return await submit(fal_model_id, payload)


async def submit_wan_reference_audio_video(
    fal_model_id: str,
    prompt: str,
    image_urls: list[str],
    audio_urls: list[str],
    duration: int,
    resolution: str = "720p",
    aspect_ratio: str = "16:9",
) -> dict:
    """HappyWan takes visual references and one song excerpt."""
    from app.config import VIDEO_MODELS, video_durations
    from app.services.video_capabilities import WAN_REFERENCE_LIMIT
    model = next((cfg for cfg in VIDEO_MODELS.values()
                  if cfg.get("fal_r2v_model_id") == fal_model_id and cfg.get("audio_input_mode") == "wan_r2v"), None)
    if not model:
        raise ValueError("Unknown Wan reference endpoint.")
    maximum = model.get("max_reference_images", WAN_REFERENCE_LIMIT)
    if not 1 <= len(image_urls) <= maximum:
        raise ValueError(f"{model['name']} accepts 1–{maximum} reference images in this app.")
    if len(audio_urls) != 1:
        raise ValueError("Send one song excerpt for this scene.")
    if type(duration) is not int or duration not in video_durations(model, True):
        raise ValueError(f"{model['name']} requires a supported whole-second duration.")
    if resolution not in model["audio_resolutions"]:
        raise ValueError(f"{model['name']} song reference does not support this resolution.")
    if aspect_ratio not in (model.get("audio_aspects") or model["aspects"]):
        raise ValueError(f"{model['name']} song reference does not support this aspect ratio.")
    payload = {
        "prompt": prompt,
        "reference_image_urls": image_urls,
        "reference_audio_urls": audio_urls,
        "duration": duration,
        "resolution": resolution.lower(),
        "aspect_ratio": aspect_ratio,
        "audio": True,
        "enable_safety_checker": True,
    }
    return await submit(fal_model_id, payload)


async def submit_ltx_audio_video(
    fal_model_id: str,
    prompt: str,
    image_url: str,
    audio_url: str,
    aspect_ratio: str = "16:9",
) -> dict:
    """LTX 2.5 Fast and Pro A2V use the audio duration and output 1080p.

    Unlike LTX's I2V schema, this endpoint does not accept duration,
    resolution, fps, end_image_url or generate_audio fields.
    """
    return await submit(fal_model_id, {
        "prompt": prompt,
        "image_url": image_url,
        "audio_url": audio_url,
        "aspect_ratio": aspect_ratio,
    })


async def download_file(url: str, dest_path: str) -> None:
    """Stream-download a remote file to dest_path. Used for the rendered
    Seedance R2V .mp4. Idempotent: overwrites dest_path."""
    await download_result(url, dest_path)
