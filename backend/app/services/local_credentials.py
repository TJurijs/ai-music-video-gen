"""Credentials belong to the local OS user, separate from media, DB and Git."""
import ctypes
import json
import os
from pathlib import Path
import tempfile
from threading import RLock


class CredentialError(Exception):
    pass


def _directory() -> Path:
    if os.name == "nt":
        return Path(os.environ["LOCALAPPDATA"]) / "MusicVideoStudio"
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "music-video-studio"


ROOT = _directory()
CLIENT = "YouTube/desktop-client.json"
GRANT = "YouTube/channel.json"
PROVIDERS = {"openrouter": "openrouter_api_key", "fal": "fal_api_key", "zernio": "zernio_api_key"}
lock = RLock()


def _path(name: str) -> Path:
    return ROOT / (name + (".dpapi" if os.name == "nt" else ""))


def _protect(data: bytes, decrypt: bool) -> bytes:
    if os.name != "nt":
        return data

    class Blob(ctypes.Structure):
        _fields_ = [("length", ctypes.c_uint32), ("data", ctypes.c_void_p)]

    buffer = ctypes.create_string_buffer(data)
    source = Blob(len(data), ctypes.addressof(buffer))
    output = Blob()
    crypt = ctypes.windll.crypt32
    operation = crypt.CryptUnprotectData if decrypt else crypt.CryptProtectData
    # Current-user DPAPI; no prompts in the server process.
    if not operation(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(output)):
        raise CredentialError("Could not access a credential with this Windows account.")
    try:
        return ctypes.string_at(output.data, output.length)
    finally:
        ctypes.windll.kernel32.LocalFree(ctypes.c_void_p(output.data))


def read(name: str) -> dict | None:
    try:
        data = _protect(_path(name).read_bytes(), decrypt=True)
        result = json.loads(data)
        if not isinstance(result, dict):
            raise ValueError()
        return result
    except FileNotFoundError:
        return None
    except (ValueError, OSError) as exc:
        raise CredentialError("Could not read the saved credential. Replace it in Connections.") from exc


def write(name: str, value: dict | None) -> None:
    path = _path(name)
    try:
        if value is None:
            path.unlink(missing_ok=True)
            return
        data = _protect(json.dumps(value).encode(), decrypt=False)
        ROOT.mkdir(mode=0o700, parents=True, exist_ok=True)
        path.parent.mkdir(mode=0o700, exist_ok=True)
        # mkstemp uses 0600 on POSIX. Never truncate a working credential on a failed write.
        fd, tmp = tempfile.mkstemp(dir=path.parent)
        try:
            with os.fdopen(fd, "wb") as stream:
                stream.write(data)
            os.replace(tmp, path)
        finally:
            Path(tmp).unlink(missing_ok=True)
    except OSError as exc:
        raise CredentialError("Cannot update the local credential store. Check folder permissions.") from exc


def provider_key(value: object) -> str:
    if not isinstance(value, str):
        raise ValueError()
    key = value.strip()
    if not (8 <= len(key) <= 1024 and key.isascii() and key.isprintable() and " " not in key):
        raise ValueError()
    return key


class ProviderSettings:
    def __init__(self, settings):
        self.settings = settings
        self.defaults = {name: getattr(settings, attr, "") for name, attr in PROVIDERS.items()}
        self.sources = {}
        for name, attr in PROVIDERS.items():
            try:
                entry = read(f"{name}.json")
                if entry is not None:
                    setattr(settings, attr, provider_key(entry.get("key")))
                    self.sources[name] = "local"
                else:
                    self.sources[name] = self.fallback(name)
            except (CredentialError, ValueError):
                self.sources[name] = "unreadable"
                setattr(settings, attr, "")

    def fallback(self, name):
        return "environment" if self.defaults[name].strip() else "missing"

    def update(self, name: str, key: str | None):
        with lock:
            write(f"{name}.json", {"key": key} if key else None)
            setattr(self.settings, PROVIDERS[name], key or self.defaults[name])
            self.sources[name] = "local" if key else self.fallback(name)
