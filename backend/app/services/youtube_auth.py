"""Desktop OAuth. A short-lived loopback listener keeps codes out of app/proxy logs."""
import base64
import hashlib
from http.server import BaseHTTPRequestHandler, HTTPServer
import re
import secrets
from threading import Thread
import time
from urllib.parse import parse_qs, urlencode, urlsplit

import httpx

from app.services import local_credentials as vault

AUTH = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN = "https://oauth2.googleapis.com/token"
CHANNELS = "https://www.googleapis.com/youtube/v3/channels"
SCOPES = "https://www.googleapis.com/auth/youtube.upload https://www.googleapis.com/auth/youtube.readonly"
PLAYLIST_SCOPE = "https://www.googleapis.com/auth/youtube.force-ssl"
_pending = None


class YouTubeError(Exception):
    """Only raise messages suitable for displaying to the user."""


def parse_client(data: dict) -> dict:
    item = data.get("installed")
    if not isinstance(item, dict):
        raise YouTubeError("Import a Google Desktop app JSON file, not a Web client or an API key.")
    client_id, secret = item.get("client_id"), item.get("client_secret")
    if (not isinstance(client_id, str)
            or not re.fullmatch(r"[a-zA-Z0-9._-]{1,250}\.apps\.googleusercontent\.com", client_id)
            or not isinstance(secret, str) or not secret.strip() or len(secret) > 1024):
        raise YouTubeError("The Desktop app JSON is missing a valid client ID or secret.")
    # Imported URLs are untrusted. Only contact the Google endpoints above.
    return {"client_id": client_id, "client_secret": secret}


def desktop() -> dict:
    return parse_client(vault.read(vault.CLIENT) or {})


def status() -> dict:
    result = {"configured": False, "channel": None, "issue": None, "switch_pending": False,
              "playlist_access": False}
    try:
        if vault.read(vault.CLIENT):
            client = desktop()
            result["configured"] = True
            saved = vault.read(vault.GRANT)
            if saved:
                result["channel"] = saved["channel"]
                result["playlist_access"] = bool(saved.get("playlist_access"))
                result["switch_pending"] = saved.get("installed", client) != client
                if saved.get("expired"):
                    result["issue"] = "Google authorization expired. Reconnect your channel."
    except (vault.CredentialError, YouTubeError, KeyError):
        result["issue"] = "Saved YouTube credentials could not be read. Disconnect or import your desktop client again."
    return result


def disconnect(remove_client=False):
    global _pending
    with vault.lock:
        _pending = None
        vault.write(vault.GRANT, None)
        if remove_client:
            vault.write(vault.CLIENT, None)


def import_client(value: dict, *, stage: bool = False):
    global _pending
    client = parse_client(value)
    with vault.lock:
        grant = vault.read(vault.GRANT)
        if grant:
            if not stage:
                raise YouTubeError("Confirm the client change in Connections first.")
            if "installed" not in grant:
                # Keep the existing refresh token paired with its issuing client.
                # A successful callback replaces this whole record atomically.
                vault.write(vault.GRANT, {**grant, "installed": desktop()})
        _pending = None
        vault.write(vault.CLIENT, {"installed": client})


def cancel_switch():
    global _pending
    with vault.lock:
        grant = vault.read(vault.GRANT) or {}
        if "installed" not in grant:
            raise YouTubeError("No replacement is pending.")
        _pending = None
        vault.write(vault.CLIENT, {"installed": grant.pop("installed")})
        vault.write(vault.GRANT, grant)


def exchange(client: dict, **fields) -> dict:
    response = httpx.post(TOKEN, data={**client, **fields}, timeout=20)
    if response.is_error:
        if response.status_code == 400 and fields.get("grant_type") == "refresh_token":
            raise YouTubeError("Google authorization is no longer valid. Reconnect YouTube in Connections.")
        raise YouTubeError("Google refused authorization. Check the desktop client and reconnect.")
    return response.json()


def identify(token: str) -> dict:
    response = httpx.get(
        CHANNELS, params={"part": "snippet", "mine": "true", "fields": "items(id,snippet/title)"},
        headers={"Authorization": f"Bearer {token}"}, timeout=20,
    )
    if response.is_error:
        raise YouTubeError("Could not verify the channel. Enable YouTube Data API v3 and allow both permissions.")
    items = response.json().get("items", [])
    if len(items) != 1 or not items[0].get("id"):
        raise YouTubeError("Choose a Google account with one YouTube channel when connecting.")
    return {"id": items[0]["id"], "name": items[0]["snippet"]["title"]}


def upload_token(channel_id: str) -> str:
    """Check the destination again at upload time; never silently switch channels."""
    with vault.lock:
        grant = vault.read(vault.GRANT)
        if not grant or grant["channel"]["id"] != channel_id:
            raise YouTubeError("The connected channel changed. Refresh and check your destination.")
        client = parse_client(grant) if "installed" in grant else desktop()
    try:
        tokens = exchange(client, grant_type="refresh_token", refresh_token=grant["refresh_token"])
    except YouTubeError:
        with vault.lock:
            if vault.read(vault.GRANT) == grant:
                vault.write(vault.GRANT, {**grant, "expired": True})
        raise
    token = tokens["access_token"]
    if identify(token)["id"] != channel_id:
        raise YouTubeError("Channel mismatch. Reconnect YouTube before uploading.")
    with vault.lock:
        if grant != vault.read(vault.GRANT):
            raise YouTubeError("Your connection changed. Review the destination again.")
    return token


def begin(origin: str, *, playlists: bool = False) -> str:
    global _pending
    with vault.lock:
        client = desktop()
        scopes = SCOPES + (" " + PLAYLIST_SCOPE if playlists else "")
        previous = (vault.read(vault.GRANT) or {}).get("channel") if playlists else None
        state = secrets.token_urlsafe(32)
        verifier = secrets.token_urlsafe(64)
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
        deadline = time.monotonic() + 300

        class Callback(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass  # The query string contains the one-use authorization code.

            def do_GET(self):
                global _pending
                query = parse_qs(urlsplit(self.path).query)
                if (self.path.split("?")[0] != "/" or query.get("state") != [state]
                        or time.monotonic() >= deadline or _pending != state):
                    self.send_error(400, "Invalid or expired connection attempt.")
                    return
                result = "cancelled" if "error" in query else "failed"
                try:
                    if "code" in query and "error" not in query:
                        tokens = exchange(client, grant_type="authorization_code", code=query["code"][0],
                                          redirect_uri=redirect, code_verifier=verifier)
                        if not set(scopes.split()).issubset(tokens.get("scope", "").split()):
                            result = "permissions"
                        elif tokens.get("refresh_token"):
                            result = "channel"
                            channel = identify(tokens["access_token"])
                            if previous and channel["id"] != previous["id"]:
                                raise YouTubeError("Select the same channel to enable playlists.")
                            result = "failed"
                            with vault.lock:
                                if _pending == state and client == desktop():
                                    vault.write(vault.GRANT, {
                                        "refresh_token": tokens["refresh_token"], "channel": channel,
                                        **({"playlist_access": True} if playlists else {}),
                                    })
                                    result = "connected"
                except (YouTubeError, vault.CredentialError, httpx.HTTPError, ValueError, KeyError):
                    pass
                finally:
                    with vault.lock:
                        if _pending == state:
                            _pending = None
                self.send_response(303)
                self.send_header("Location", f"{origin}/connections?youtube={result}")
                self.send_header("Referrer-Policy", "no-referrer")
                self.send_header("Cache-Control", "no-store")
                self.end_headers()

        class Listener(HTTPServer):
            allow_reuse_address = False

            def get_request(self):
                sock, address = super().get_request()
                sock.settimeout(5)
                return sock, address

            def handle_error(self, *args):
                pass  # Do not log request content on socket or provider errors.

        server = Listener(("127.0.0.1", 0), Callback)
        server.timeout = 1
        redirect = f"http://127.0.0.1:{server.server_port}/"
        _pending = state

        def listen():
            with server:
                while _pending == state and time.monotonic() < deadline:
                    server.handle_request()

        Thread(target=listen, name="youtube-oauth", daemon=True).start()
        return AUTH + "?" + urlencode({
            "client_id": client["client_id"], "redirect_uri": redirect, "response_type": "code",
            "access_type": "offline", "scope": scopes, "prompt": "select_account consent",
            "state": state, "code_challenge": challenge, "code_challenge_method": "S256",
        })
