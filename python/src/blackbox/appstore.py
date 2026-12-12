"""The app's own settings store (stage 9): settings from the setup page, kept on this PC.

Folder: ``%APPDATA%\\TradeBlackbox`` on Windows, ``~/.config/trade-blackbox`` elsewhere,
``BLACKBOX_HOME`` overrides both. Files:

- ``settings.json``: environment, markets, data folder, Telegram chat ids. No secrets.
- ``secrets.json``: the API key and the bot token. On Windows each value is encrypted with DPAPI
  for the current Windows user (``dpapi:`` prefix): only this user on this PC can read it back.
  Elsewhere there is no DPAPI; values are stored as ``plain:`` in a file readable by the owner only.
- ``alerts.toml``: the alert settings the app's recorder uses (the rules page comes in stage 9b).

Secrets never leave this module in a readable form except through `environ()`, which feeds
`load_config` and `load_telegram_config` exactly like a `.env` file would.
"""

from __future__ import annotations

import base64
import json
import os
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path

from .config import ConfigError, default_data_dir, load_config, load_telegram_config
from .market_stream import parse_market

SETTINGS_FILE = "settings.json"
SECRETS_FILE = "secrets.json"
ALERTS_FILE = "alerts.toml"
SCHEMA = 1
SECRET_NAMES = ("FP_API_KEY", "TG_BOT_TOKEN")

# Extra input to DPAPI: a value protected by another program for the same user does not open here.
_ENTROPY = b"trade-blackbox/app-store/1"


class SecretError(Exception):
    """A secret could not be stored or read back. Messages never contain the secret."""


def app_home(environ: dict[str, str] | None = None) -> Path:
    env = os.environ if environ is None else environ
    override = env.get("BLACKBOX_HOME", "").strip()
    if override:
        return Path(override).expanduser()
    if sys.platform == "win32" and env.get("APPDATA"):
        return Path(env["APPDATA"]) / "TradeBlackbox"
    return Path.home() / ".config" / "trade-blackbox"


# --------------------------------------------------------------------------- DPAPI (Windows)


def _dpapi(data: bytes, protect: bool) -> bytes:
    """CryptProtectData / CryptUnprotectData for the current user, no UI. Windows only."""
    import ctypes
    from ctypes import wintypes

    class Blob(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

    def blob(raw: bytes) -> tuple[Blob, ctypes.Array]:
        buf = ctypes.create_string_buffer(raw, len(raw))
        return Blob(len(raw), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char))), buf

    crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    kernel32.LocalFree.restype = ctypes.c_void_p
    pblob = ctypes.POINTER(Blob)
    common = [pblob, ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, pblob]
    crypt32.CryptProtectData.argtypes = [pblob, wintypes.LPCWSTR, pblob, *common[1:]]
    crypt32.CryptProtectData.restype = wintypes.BOOL
    crypt32.CryptUnprotectData.argtypes = [pblob, ctypes.c_void_p, pblob, *common[1:]]
    crypt32.CryptUnprotectData.restype = wintypes.BOOL
    ui_forbidden = 0x1

    blob_in, _keep_in = blob(data)
    blob_entropy, _keep_entropy = blob(_ENTROPY)
    blob_out = Blob()
    if protect:
        ok = crypt32.CryptProtectData(
            ctypes.byref(blob_in), "Trade Blackbox", ctypes.byref(blob_entropy),
            None, None, ui_forbidden, ctypes.byref(blob_out),
        )  # fmt: skip
    else:
        ok = crypt32.CryptUnprotectData(
            ctypes.byref(blob_in), None, ctypes.byref(blob_entropy),
            None, None, ui_forbidden, ctypes.byref(blob_out),
        )  # fmt: skip
    if not ok:
        what = "encrypt" if protect else "decrypt"
        raise SecretError(f"Windows could not {what} the value (error {ctypes.get_last_error()})")
    try:
        return ctypes.string_at(blob_out.pbData, blob_out.cbData)
    finally:
        kernel32.LocalFree(ctypes.cast(blob_out.pbData, ctypes.c_void_p))


def protect(value: str) -> str:
    raw = value.encode("utf-8")
    if sys.platform == "win32":
        return "dpapi:" + base64.b64encode(_dpapi(raw, True)).decode("ascii")
    return "plain:" + base64.b64encode(raw).decode("ascii")


def unprotect(stored: str) -> str:
    kind, _, payload = stored.partition(":")
    try:
        raw = base64.b64decode(payload.encode("ascii"), validate=True)
    except (ValueError, UnicodeEncodeError) as exc:
        raise SecretError("stored value is damaged") from exc
    if kind == "plain":
        return raw.decode("utf-8")
    if kind == "dpapi":
        if sys.platform != "win32":
            raise SecretError("value was encrypted by Windows and can be read only there")
        try:
            return _dpapi(raw, False).decode("utf-8")
        except SecretError as exc:
            raise SecretError(
                "stored value cannot be decrypted: it was saved by another Windows user or PC"
            ) from exc
    raise SecretError("stored value has an unknown format")


def protection_name() -> str:
    return (
        "Windows DPAPI (this Windows user)" if sys.platform == "win32" else "none (owner-only file)"
    )


# --------------------------------------------------------------------------- store


@dataclass
class AppSettings:
    env: str = "sandbox"
    markets: list[str] = field(default_factory=list)
    data_dir: str = ""
    tg_chat_id: str = ""
    tg_second_chat_id: str = ""
    tg_name: str = ""  # the trader's name in the message to the second recipient (stage 10c)
    process_mode: bool = True  # session screen: the state large, the day result small (stage 10a)
    day_plan: bool = True  # the day plan before the first start of a trading day (stage 10b)

    def data_path(self) -> Path:
        return Path(self.data_dir).expanduser() if self.data_dir else default_data_dir()


def _write_private(path: Path, text: str) -> None:
    """Write via a temporary file, then replace: a crash never leaves half a file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)
    os.replace(tmp, path)


class AppStore:
    def __init__(self, home: Path) -> None:
        self.home = home

    @property
    def alerts_path(self) -> Path:
        return self.home / ALERTS_FILE

    # settings.json
    def settings(self) -> AppSettings:
        path = self.home / SETTINGS_FILE
        if not path.is_file():
            return AppSettings()
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return AppSettings()
        known = {k: raw[k] for k in AppSettings.__dataclass_fields__ if k in raw}
        try:
            return AppSettings(**known)
        except TypeError:
            return AppSettings()

    def save_settings(self, settings: AppSettings) -> None:
        body = {"schema": SCHEMA, **asdict(settings)}
        _write_private(self.home / SETTINGS_FILE, json.dumps(body, indent=2) + "\n")

    # secrets.json
    def _secrets_raw(self) -> dict[str, str]:
        path = self.home / SECRETS_FILE
        if not path.is_file():
            return {}
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return {k: v for k, v in raw.items() if k in SECRET_NAMES and isinstance(v, str)}

    def has_secret(self, name: str) -> bool:
        return name in self._secrets_raw()

    def secret(self, name: str) -> str:
        stored = self._secrets_raw().get(name)
        return unprotect(stored) if stored else ""

    def set_secret(self, name: str, value: str | None) -> None:
        """Store `value`; an empty value or None removes the secret."""
        if name not in SECRET_NAMES:
            raise ValueError(f"unknown secret {name}")
        raw = self._secrets_raw()
        if value:
            raw[name] = protect(value)
        else:
            raw.pop(name, None)
        _write_private(self.home / SECRETS_FILE, json.dumps(raw, indent=2) + "\n")

    # the environment the recorder reads, as from a `.env` file
    def environ(self) -> dict[str, str]:
        s = self.settings()
        return {
            "FP_ENV": s.env,
            "FP_API_KEY": self.secret("FP_API_KEY"),
            "FP_DATA_DIR": str(s.data_path()),
            "TG_BOT_TOKEN": self.secret("TG_BOT_TOKEN"),
            "TG_CHAT_ID": s.tg_chat_id,
            "TG_SECOND_CHAT_ID": s.tg_second_chat_id,
            "TG_YOUR_NAME": s.tg_name,
        }

    def problems(self) -> list[str]:
        """What stops the recorder from starting, in plain words; empty when it can start."""
        found = []
        try:
            load_config(self.environ())
        except ConfigError as exc:
            found.append(str(exc))
        except SecretError as exc:
            return [f"API key: {exc}"]
        try:
            load_telegram_config(self.environ())
        except ConfigError as exc:
            found.append(str(exc))
        except SecretError as exc:
            found.append(f"Telegram token: {exc}")
        for text in self.settings().markets:
            try:
                parse_market(text)
            except ValueError as exc:
                found.append(str(exc))
        return found
