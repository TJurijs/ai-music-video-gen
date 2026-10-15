"""Direct HeyGen Video API. Persist an idempotency key before paid submission."""
import asyncio
import os
from collections.abc import Callable

import httpx

from app.config import settings
from app.services.provider_io import RemoteJobFailedError, download_result, retry_delay

BASE_URL = "https://api.heygen.com"


class RemoteJobPendingError(RuntimeError):
    """The provider handle or idempotent request must be kept for recovery."""


def _headers(idempotency_key: str | None = None) -> dict:
    if not settings.heygen_api_key.strip():
        raise RuntimeError("HEYGEN_API_KEY is missing. Add it to backend/.env before generating.")
    headers = {"x-api-key": settings.heygen_api_key.strip()}
    if idempotency_key:
        headers["Idempotency-Key"] = idempotency_key
    return headers


def _checked(response: httpx.Response) -> dict:
    if response.is_error:
        try:
            error = response.json().get("error", {})
            message = error.get("message", "Request failed")
        except (ValueError, AttributeError):
            message = "Request failed"
        message = str(message)
        if settings.heygen_api_key.strip():
            message = message.replace(settings.heygen_api_key.strip(), "[redacted]")
        # A clear submission rejection permits a fresh attempt. Server errors
        # and missing polling responses never prove that a paid render failed.
        terminal = response.status_code in (400, 401, 402, 403, 422)
        error_type = RemoteJobFailedError if terminal else RemoteJobPendingError
        raise error_type(f"HeyGen HTTP {response.status_code}: {message[:500]}")
    data = response.json().get("data")
    if not isinstance(data, dict):
        raise RemoteJobPendingError("HeyGen returned an incomplete response; resume the saved request.")
    return data


async def upload_file(path: str, idempotency_key: str) -> str:
    if not os.path.isfile(path) or os.path.getsize(path) > 32 * 1024 * 1024:
        raise RuntimeError("HeyGen reference files must exist and be at most 32 MB.")
    async with httpx.AsyncClient(timeout=120) as client:
        with open(path, "rb") as source:
            response = await client.post(f"{BASE_URL}/v3/assets", headers=_headers(idempotency_key),
                                         files={"file": (os.path.basename(path), source)})
        data = _checked(response)
    asset_id = data.get("asset_id")
    if not asset_id:
        raise RuntimeError("HeyGen did not return an asset ID. No video was submitted.")
    return asset_id


async def submit_video(payload: dict, idempotency_key: str) -> str:
    """Every retry reuses the exact saved request and provider idempotency key."""
    async with httpx.AsyncClient(timeout=120) as client:
        response = await client.post(f"{BASE_URL}/v3/models/videos", json=payload,
                                     headers=_headers(idempotency_key))
    data = _checked(response)
    if not data.get("video_id"):
        raise RemoteJobPendingError("HeyGen accepted no readable video ID; resume the saved idempotent request.")
    return data["video_id"]


async def poll_video_job(video_id: str, is_cancelled: Callable | None = None, *, attempts: int = 180) -> str:
    async with httpx.AsyncClient(timeout=60) as client:
        for attempt in range(attempts):
            if is_cancelled and is_cancelled():
                # HeyGen jobs run to completion. Stopping local polling must
                # retain the paid job, which can be resumed without resubmitting.
                raise asyncio.CancelledError()
            try:
                response = await client.get(f"{BASE_URL}/v3/models/videos/{video_id}", headers=_headers())
                if response.status_code in (408, 429) or response.status_code >= 500:
                    await asyncio.sleep(retry_delay(response, attempt))
                    continue
                # Even an auth error is a recoverable local polling problem;
                # only terminal job states establish a failed remote render.
                if response.is_error:
                    raise RemoteJobPendingError(f"HeyGen status HTTP {response.status_code}; the paid job is saved.")
                data = _checked(response)
            except httpx.RequestError:
                await asyncio.sleep(retry_delay(None, attempt))
                continue
            status = data.get("status")
            if status == "completed":
                if not data.get("video_url"):
                    raise RemoteJobPendingError("HeyGen completed the render without a download URL; resume to retrieve it.")
                return data["video_url"]
            if status in ("failed", "cancelled"):
                message = str(data.get("failure_message") or data.get("failure_code") or status)
                if settings.heygen_api_key.strip():
                    message = message.replace(settings.heygen_api_key.strip(), "[redacted]")
                raise RemoteJobFailedError("HeyGen video " + status + ": " + message[:500])
            await asyncio.sleep(5)
    raise RemoteJobPendingError("HeyGen is still rendering; resume this saved job without another render charge.")


download_file = download_result
