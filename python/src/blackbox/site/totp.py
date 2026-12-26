"""The second step at sign-in: time-based codes of RFC 6238 (HMAC-SHA1, 30 s, 6 digits).

Standard library only.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import struct
from urllib.parse import quote

STEP = 30
DIGITS = 6
DRIFT = 1  # one step before or after: clocks of phones are rarely exact


def new_secret() -> str:
    return base64.b32encode(secrets.token_bytes(20)).decode("ascii")


def code_at(secret: str, counter: int) -> str:
    key = base64.b32decode(secret.upper() + "=" * (-len(secret) % 8))
    mac = hmac.new(key, struct.pack(">Q", counter), hashlib.sha1).digest()
    offset = mac[-1] & 0x0F
    number = struct.unpack(">I", mac[offset : offset + 4])[0] & 0x7FFFFFFF
    return str(number % 10**DIGITS).zfill(DIGITS)


def check(secret: str, code: str, now_s: float, last_step: int = 0) -> int | None:
    """The step the code belongs to, or None. A step at or before `last_step` is refused: a code
    works once."""
    code = "".join(ch for ch in code if ch in "0123456789")
    if len(code) != DIGITS:
        return None
    now = int(now_s // STEP)
    for step in range(now - DRIFT, now + DRIFT + 1):
        if step > last_step and hmac.compare_digest(code_at(secret, step), code):
            return step
    return None


def uri(secret: str, email: str) -> str:
    label = quote(f"Trade Blackbox:{email}")
    return f"otpauth://totp/{label}?secret={secret}&issuer=Trade%20Blackbox&digits={DIGITS}&period={STEP}"


def grouped(secret: str) -> str:
    return " ".join(secret[i : i + 4] for i in range(0, len(secret), 4))
