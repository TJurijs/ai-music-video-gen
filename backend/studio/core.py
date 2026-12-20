"""Shared actions and a loopback-only client. Provider keys stay in the API process."""
import mimetypes
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import httpx


class StudioError(Exception):
    """An actionable failure suitable for both command line and tool responses."""


@dataclass(frozen=True)
class Action:
    fn: Callable
    read_only: bool
    paid: bool


ACTIONS: dict[str, Action] = {}


def tool(fn=None, *, read_only=False, paid=False):
    """Register one typed function for both front ends."""
    def register(func):
        if func.__name__ in ACTIONS:
            raise ValueError(f"Duplicate action {func.__name__}")
        ACTIONS[func.__name__] = Action(func, read_only, paid)
        return func

    return register if fn is None else register(fn)


def pick(row: dict, *keys: str) -> dict:
    return {key: row[key] for key in keys if key in row}


def fields(**kwargs):
    return {k: v for k, v in kwargs.items() if v is not None}


def scene_selection(rows: list[dict], selector: str) -> list[dict]:
    """Resolve visible scene numbers atomically, never treating a bad list as 'all'."""
    by_number = {s["order"]: s for s in rows}
    if len(by_number) != len(rows):
        raise StudioError("Duplicate scene numbers. Check the plan in the studio.")
    if selector == "all":
        return sorted(rows, key=lambda s: s["order"])
    selected = set()
    for part in selector.split(","):
        match = re.fullmatch(r"([1-9][0-9]{0,8})(?:-([1-9][0-9]{0,8}))?", part.strip())
        if not match:
            raise StudioError("Use scene numbers like 2,5-8 or 'all'.")
        start, end = int(match[1]), int(match[2] or match[1])
        if end < start or end - start >= max(1, len(rows)):
            raise StudioError(f"Invalid scene range {part!r} in this plan.")
        for n in range(start, end + 1):
            if n not in by_number:
                raise StudioError(f"Scene {n} is missing in this plan version.")
            selected.add(n)
    return [by_number[n] for n in sorted(selected)]


class Studio:
    def __init__(self, port: int = 8010, *, transport=None):
        if not 1 <= port <= 65535:
            raise StudioError("Use a valid local API port.")
        self.client = httpx.Client(
            base_url=f"http://127.0.0.1:{port}/api/", trust_env=False, follow_redirects=False,
            transport=transport, timeout=httpx.Timeout(90, connect=3),
        )

    def close(self):
        self.client.close()

    def _request(self, method, path, **kwargs):
        try:
            r = self.client.request(method, path, **kwargs)
        except httpx.ConnectError as exc:
            raise StudioError(f"Cannot reach {self.client.base_url}. Start the studio with start.bat or ./start.sh.") from exc
        except httpx.HTTPError as exc:
            raise StudioError("Studio request interrupted. Check status before retrying any paid call.") from exc
        try:
            payload = r.json()
        except ValueError as exc:
            raise StudioError(f"Studio returned HTTP {r.status_code} without JSON. Check the API port and job status.") from exc
        if not r.is_success:
            detail = payload.get("detail", "Studio request failed") if isinstance(payload, dict) else "Studio request failed"
            if isinstance(detail, list):
                detail = "; ".join(str(item.get("msg", "")) for item in detail if isinstance(item, dict))
            raise StudioError(f"HTTP {r.status_code} — {str(detail)[:500]}")
        return payload

    def get(self, path, **query):
        return self._request("GET", path, params=query)

    def post(self, path, **body):
        return self._request("POST", path, json=body)

    def patch(self, path, **body):
        return self._request("PATCH", path, json=body)

    def upload(self, path, file, *, query=None, **form):
        media = Path(file).expanduser()
        extensions = {".mp3", ".wav", ".m4a", ".aac", ".ogg", ".flac"} if path == "songs/upload" else {
            ".png", ".jpg", ".jpeg", ".webp",
        }
        try:
            if str(media).startswith(("\\\\", "//")):
                raise StudioError("Use a local file.")
            media = media.resolve(strict=True)
            if not media.is_file() or media.suffix.lower() not in extensions:
                raise StudioError("Expected a local media file with extension " + ", ".join(sorted(extensions)))
            with media.open("rb") as stream:
                return self._request("POST", path, params=query, data=form, files={
                    "file": (media.name, stream, mimetypes.guess_type(media.name)[0] or "application/octet-stream"),
                })
        except OSError as exc:
            raise StudioError(f"Could not open {media.name}. Check the local file path.") from exc

    def project(self, project: int) -> dict:
        if project < 1:
            raise StudioError("Specify a positive project or plan version ID.")
        data = self.get(f"projects/{project}")
        if data.get("id") != project:
            raise StudioError("Studio returned the wrong project version.")
        return data

    def scene(self, project: int, scene: int) -> dict:
        rows = self.project(project)["scenes"]
        row = scene_selection(rows, str(scene))[0]
        if row.get("project_id") != project:
            raise StudioError("Scene does not belong to this version.")
        return row
