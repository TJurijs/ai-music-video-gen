"""Local Suno MCP client. Only the explicit creation route can generate songs."""

import asyncio
import json
import re
import secrets
from typing import Literal

from mcp.client import Client
from mcp.client.oauth import FileOAuthStore, OAuthApp, ServerSettings, authorize_in_browser
from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.services import local_credentials as vault

SERVER = "https://api.suno.com/mcp"
ISSUER = "https://studio-api-prod.suno.com/api/v2/external/oauth"
STORE_KEY = "Suno/key.json"
SCOPES = ["api:v0", "credits:spend", "library:read", "profile:read", "offline_access"]


class SunoError(Exception):
    """Only raise text intended for Studio users."""


def _auth(*, create: bool = False, workspaces: bool = False):
    with vault.lock:
        key = vault.read(STORE_KEY)
        if not key:
            if not create:
                return None
            key = {"secret": secrets.token_hex(32)}
            vault.write(STORE_KEY, key)
    store = FileOAuthStore(vault.ROOT / "Suno", encryption_key=key["secret"])
    scopes = [*SCOPES, "library:write"] if workspaces else SCOPES
    settings = ServerSettings(issuer=ISSUER, resource=SERVER, scopes=scopes)
    app = OAuthApp("Music Video Studio", store=store, server_settings={SERVER: settings})
    return app.auth(SERVER, user_id="studio")


_login: asyncio.Task | None = None
_issue: str | None = None


async def status():
    auth = _auth()
    grant = await auth.status() if auth else None
    state = grant.state if grant else "not_authorized"
    return {
        "connected": state == "authorized",
        "workspace_access": bool(grant and state == "authorized" and "library:write" in grant.scopes),
        "pending": bool(_login and not _login.done()),
        "issue": _issue or ("Sign in to Suno again." if state == "expired" else None),
    }


async def connect(workspaces: bool = False) -> str:
    global _login, _issue
    if _login and not _login.done():
        raise SunoError("Suno sign-in is already open. Finish or cancel it first.")
    _issue = None
    auth = _auth(create=True, workspaces=workspaces)
    ready = asyncio.get_running_loop().create_future()

    async def open_url(url):
        # The SDK supplies a short-lived, random loopback URL. OAuth codes
        # and tokens never pass through the Studio frontend or request logs.
        if not ready.done():
            ready.set_result(url)

    async def login():
        global _issue
        try:
            await authorize_in_browser(auth, open_url=open_url, timeout=300)
        except Exception:
            _issue = "Suno sign-in failed, expired or was cancelled. Try connecting again."
            if not ready.done():
                ready.set_exception(SunoError(_issue))

    _login = asyncio.create_task(login())
    try:
        return await asyncio.wait_for(ready, timeout=45)
    except TimeoutError:
        _login.cancel()
        raise SunoError("Suno did not respond. Try connecting again.") from None


async def disconnect():
    global _issue
    if _login and not _login.done():
        _login.cancel()
        await asyncio.gather(_login, return_exceptions=True)
    auth = _auth()
    if auth:
        await auth.delete_tokens()
    _issue = None


def _payload(result) -> dict:
    data = result.structured_content
    if not isinstance(data, dict):
        for part in result.content:
            if part.type != "text":
                continue
            try:
                data = json.loads(part.text)
            except ValueError:
                continue
            if isinstance(data, dict):
                break
    if not isinstance(data, dict):
        raise SunoError("Suno did not return song details. Check your Suno library before retrying.")
    if result.is_error or data.get("error"):
        code = data.get("code")
        messages = {
            "insufficient_credits": "No song credits available. Check your balance in Suno.",
            "forbidden": "Reconnect Suno and allow access to song generation.",
            "insufficient_scope": "Enable workspace access in Connections to organize Suno takes.",
            "feature_not_on_plan": "Your Suno plan does not include that feature.",
            "invalid_request": "Suno rejected these settings. Check the style, lyrics and selected model.",
            "rate_limited": "Suno is busy. Wait before trying again.",
            "prompt_refused": "Suno declined this prompt. Review your lyrics and style.",
        }
        raise SunoError(messages.get(str(code), "Suno could not complete the request. Check your Suno library."))
    return data


async def _call(name: str, arguments: dict) -> dict:
    auth = _auth()
    if not auth or (await auth.status()).state != "authorized":
        raise SunoError("Connect your Suno account in Connections first.")
    try:
        async with asyncio.timeout(90):
            async with Client(SERVER, auth=auth, read_timeout_seconds=70) as client:
                # Match Suno's advertised names, including clients which expose
                # hyphens as underscores. Never accept a tool name from the UI.
                page = await client.list_tools()
                while True:
                    tool = next((t for t in page.tools if t.name.replace("_", "-") == name), None)
                    if tool:
                        result = await client.call_tool(tool.name, arguments)
                        break
                    if not page.next_cursor:
                        raise SunoError("This Suno account does not expose " + name + ". Check your permissions.")
                    page = await client.list_tools(cursor=page.next_cursor)
    except SunoError:
        raise
    except Exception:
        raise SunoError("Could not reach Suno. Check the connection and your Suno library before retrying.") from None
    return _payload(result)


async def usage():
    data = await _call("account-usage", {})
    account = data.get("suno_account")
    if not isinstance(account, dict):
        raise SunoError("Sign in with a Suno subscription account to use Studio.")
    return {
        "plan": (account.get("plan") or {}).get("name"),
        "credits": account.get("credits_remaining"),
        "models": data.get("allowed_models") or [],
        "features": data.get("features") or [],
    }


class Controls(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    style_influence: float | None = Field(default=None, ge=0, le=1)
    weirdness: float | None = Field(default=None, ge=0, le=1)
    variety: int | None = Field(default=None, ge=0, le=4)


class SongRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)
    confirmed: Literal[True]
    idempotency_key: str = Field(pattern=r"^[a-zA-Z0-9_-]{16,80}$")
    title: str | None = Field(default=None, min_length=1, max_length=256)
    description: str | None = Field(default=None, min_length=1, max_length=3000)
    lyrics: str | None = Field(default=None, min_length=1, max_length=5000)
    style: str | None = Field(default=None, min_length=1, max_length=1000)
    negative_style: str | None = Field(default=None, min_length=1, max_length=1000)
    instrumental: bool = False
    vocal_gender: Literal["male", "female"] | None = None
    duration: int | None = Field(default=None, ge=15, le=360)
    duration_strict: bool = False
    model: str | None = Field(default=None, pattern=r"^[a-zA-Z0-9._-]{1,60}$")
    controls: Controls | None = None

    @model_validator(mode="after")
    def check_modes(self):
        if self.description and (self.lyrics or self.style or self.instrumental):
            raise ValueError("Use a single description or custom lyrics and style.")
        if self.negative_style and not self.style:
            raise ValueError("Add a style before excluding sounds.")
        if self.instrumental and (self.vocal_gender or self.lyrics or not self.style):
            raise ValueError("Instrumentals need a style without lyrics or vocals.")
        if not (self.description or self.lyrics or self.instrumental):
            raise ValueError("Provide lyrics, an idea or an instrumental style.")
        if self.duration_strict and not self.duration:
            raise ValueError("Enter a duration before choosing strict length.")
        return self

    def arguments(self):
        args = self.model_dump(exclude={"confirmed"}, exclude_none=True, exclude_defaults=True)
        if self.duration:
            args["duration_guidance"] = True
            # Suno defaults to a hard cutoff when omitted. Preserve the user's
            # explicit soft target as well as a strict cap.
            args["duration_strict"] = self.duration_strict
        return args


CLIP_ID = r"^[a-zA-Z0-9_-]{1,100}$"


class Takes(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    ids: list[str] = Field(min_length=1, max_length=2)

    @model_validator(mode="after")
    def check_ids(self):
        if not all(re.fullmatch(CLIP_ID, i) for i in self.ids):
            raise ValueError("Invalid Suno song identifier.")
        return self


async def generate(song: SongRequest, workspace_id: str | None = None):
    args = song.arguments()
    if workspace_id:
        args["workspace_id"] = workspace_id
    data = await _call("audio-create", args)
    ids = data.get("clip_ids") or [data.get("id")]
    try:
        return Takes(ids=ids)
    except ValueError:
        raise SunoError("Check your Suno library. Suno did not return the new song IDs.") from None


async def takes(request: Takes):
    data = await _call("audio-wait", request.model_dump())
    clips = {clip.get("id"): clip for clip in data.get("clips") or [data]}
    result = []
    for identifier in request.ids:
        item = clips.get(identifier, {})
        status = "error" if item.get("error") else item.get("status", "pending")
        result.append({
            "id": identifier,
            "status": status,
            "title": item.get("title"),
            "warning": item.get("moderation_warning"),
            "url": f"https://suno.com/song/{identifier}" if status in ("complete", "streaming") else None,
        })
    return result


DRAFTS = "Studio Drafts"
KEEPERS = "Studio Keepers"
_setup_lock = asyncio.Lock()


async def _find_workspace(name: str) -> str | None:
    args = {"query": name}
    matches = []
    for _ in range(50):
        page = await _call("workspaces-list", args)
        if not isinstance(page.get("workspaces"), list):
            raise SunoError("Could not verify the Suno workspaces.")
        for item in page["workspaces"]:
            if item.get("name") != name:
                continue
            if item.get("shared") is not False or not re.fullmatch(CLIP_ID, item.get("id") or ""):
                raise SunoError(f"Use a private, unshared workspace named {name}.")
            matches.append(item["id"])
        cursor = page.get("next_cursor")
        if not cursor:
            break
        args["cursor"] = cursor
    else:
        raise SunoError("Could not check every matching Suno workspace.")
    if len(matches) > 1:
        raise SunoError(f"Multiple workspaces named {name}. Rename duplicates in Suno.")
    return matches[0] if matches else None


async def workspace(name: str) -> str:
    identifier = await _find_workspace(name)
    if not identifier:
        raise SunoError(f"Set up {name} in Connections first.")
    return identifier


async def setup_workspaces():
    # Creation is explicit. Never fall back to unfiled or shared generations.
    async with _setup_lock:
        for name in (DRAFTS, KEEPERS):
            if not await _find_workspace(name):
                await _call("workspaces-create", {"name": name})
                await workspace(name)
    return {"ready": True}


async def move_to_keepers(clip: str):
    target = await workspace(KEEPERS)
    result = await _call("workspaces-update-clips", {"id": target, "add": [clip]})
    added = result.get("added")
    if result.get("skipped") or not (added == [clip] or (type(added) is int and added == 1)):
        raise SunoError("Could not verify the move. Check Studio Keepers in Suno before trying again.")
