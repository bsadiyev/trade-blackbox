"""Configuration from environment variables and an optional `.env` file.

The API key is never printed in full: `Config.__repr__` and `mask_key` hide it,
and error messages never include it.
"""

from __future__ import annotations

import os
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import find_dotenv, load_dotenv

ENVIRONMENTS = ("sandbox", "live")

KEY_PREFIX = {
    "sandbox": "fp_test_",
    "live": "fp_live_",
}

# Sandbox REST path prefix is assumed to match live; see docs/api-notes.md, open question 1.
REST_URL = {
    "sandbox": "https://sandbox.myfundedperpetuals.com/v1",
    "live": "https://developers.myfundedperpetuals.com/v1",
}

ACCOUNT_STREAM_URL = {
    "sandbox": "wss://account-stream.myfundedperpetuals.com/v1/sandbox/stream",
    "live": "wss://account-stream.myfundedperpetuals.com/v1/stream",
}

# Public feed, same for both environments. Never send the API key to it.
MARKET_DATA_URL = "wss://api-stream.myfundedperpetuals.com/v1/market-data"


class ConfigError(Exception):
    """Invalid or missing configuration. Messages never contain the API key."""


def mask_key(key: str) -> str:
    """Return the key prefix and its last four characters, e.g. ``fp_test_...a1b2``."""
    for prefix in KEY_PREFIX.values():
        if key.startswith(prefix):
            rest = key[len(prefix) :]
            tail = rest[-4:] if len(rest) >= 12 else ""
            return f"{prefix}...{tail}"
    return "***"


def default_data_dir() -> Path:
    return Path.home() / "Documents" / "TradeBlackbox"


@dataclass(frozen=True)
class Config:
    env: str
    api_key: str = field(repr=False)
    data_dir: Path

    @property
    def rest_url(self) -> str:
        return REST_URL[self.env]

    @property
    def account_stream_url(self) -> str:
        return ACCOUNT_STREAM_URL[self.env]

    @property
    def market_data_url(self) -> str:
        return MARKET_DATA_URL

    def masked_key(self) -> str:
        return mask_key(self.api_key)

    def __repr__(self) -> str:
        return (
            f"Config(env={self.env!r}, api_key={self.masked_key()!r}, "
            f"data_dir={str(self.data_dir)!r})"
        )

    __str__ = __repr__


_KEY = re.compile(r"[\x21-\x7e]+")


def load_config(environ: Mapping[str, str] | None = None) -> Config:
    """Build the configuration.

    With ``environ=None`` the process environment is used, after loading a `.env` file
    from the current directory or its parents (existing variables are not overridden).
    Passing a mapping skips `.env` entirely; tests rely on that.
    """
    if environ is None:
        load_dotenv(find_dotenv(usecwd=True), override=False)
        environ = os.environ

    env = environ.get("FP_ENV", "sandbox").strip().lower() or "sandbox"
    if env not in ENVIRONMENTS:
        raise ConfigError(f"FP_ENV must be one of {', '.join(ENVIRONMENTS)}, got {env!r}")

    key = environ.get("FP_API_KEY", "").strip()
    if not key:
        raise ConfigError("FP_API_KEY is not set (put it in .env, see .env.example)")

    expected = KEY_PREFIX[env]
    if not key.startswith(expected):
        raise ConfigError(
            f"key prefix does not match FP_ENV={env}: expected a key starting with {expected}"
        )

    if not _KEY.fullmatch(key):
        # such a key cannot be a request header, and the libraries' error for it quotes the header
        raise ConfigError("FP_API_KEY has a space or a character that no key has: copy it again")

    raw_dir = environ.get("FP_DATA_DIR", "").strip()
    data_dir = Path(raw_dir).expanduser() if raw_dir else default_data_dir()

    return Config(env=env, api_key=key, data_dir=data_dir)


# --------------------------------------------------------------------------- Telegram (stage 8)

_TOKEN = re.compile(r"^(\d{3,15}):[A-Za-z0-9_-]{30,}$")
_CHAT_ID = re.compile(r"^-?\d{1,20}$")
NAME_MAX = 40


def mask_token(token: str) -> str:
    """Only the bot number before the colon, e.g. ``123456:***``. Never the secret part."""
    m = _TOKEN.match(token)
    return f"{m.group(1)}:***" if m else "***"


@dataclass(frozen=True)
class TelegramConfig:
    """Bot token and chat ids from `.env`. The token is a secret like the API key; chat ids are
    personal data. `__repr__` shows neither."""

    token: str = field(repr=False)
    chat_id: str = field(default="", repr=False)
    second_chat_id: str = field(default="", repr=False)
    name: str = field(default="", repr=False)  # the trader's name for the second recipient

    def masked_token(self) -> str:
        return mask_token(self.token)

    def __repr__(self) -> str:
        return (
            f"TelegramConfig(token={self.masked_token()!r}, chat_id={bool(self.chat_id)}, "
            f"second_chat_id={bool(self.second_chat_id)}, name={bool(self.name)})"
        )

    __str__ = __repr__


def load_telegram_config(environ: Mapping[str, str] | None = None) -> TelegramConfig | None:
    """Telegram settings, or None when `TG_BOT_TOKEN` is not set (Telegram is off).

    Like `load_config`, ``environ=None`` reads the process environment after `.env`.
    Raises ConfigError for a malformed value; the message never contains the token.
    """
    if environ is None:
        load_dotenv(find_dotenv(usecwd=True), override=False)
        environ = os.environ
    token = environ.get("TG_BOT_TOKEN", "").strip()
    if not token:
        return None
    if not _TOKEN.match(token):
        raise ConfigError(
            "TG_BOT_TOKEN does not look like a bot token from @BotFather (digits, a colon, "
            "then letters, digits, - or _)"
        )
    ids = {}
    for name in ("TG_CHAT_ID", "TG_SECOND_CHAT_ID"):
        value = environ.get(name, "").strip()
        if value and not _CHAT_ID.match(value):
            raise ConfigError(
                f"{name} must be a number (see `python -m blackbox telegram chat-id`)"
            )
        ids[name] = value
    name = " ".join(environ.get("TG_YOUR_NAME", "").split())
    if len(name) > NAME_MAX:
        raise ConfigError(f"TG_YOUR_NAME: at most {NAME_MAX} characters")
    return TelegramConfig(token, ids["TG_CHAT_ID"], ids["TG_SECOND_CHAT_ID"], name)
