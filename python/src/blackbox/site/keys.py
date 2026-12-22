"""API keys of traders on the hosted version (stage H4 part A, D70): their form, the notice before
them, and the encryption between the website and the supervisor.

The website seals a key with the supervisor's public key (`PyNaCl` SealedBox: X25519 and
XSalsa20-Poly1305) and cannot open it again; only the supervisor holds the private key. The
trader's id and the environment are sealed with the key and checked on opening, so a sealed key
moved to another trader does not open.
"""

from __future__ import annotations

import base64
import json
import os
import re
from pathlib import Path

from nacl.exceptions import CryptoError
from nacl.public import PrivateKey, PublicKey, SealedBox

from ..config import ENVIRONMENTS, KEY_PREFIX, mask_key

# The notice a trader confirms before connecting a key (docs/hosted.md). Its text is in
# web/site/app.html with this number in `data-notice`; a change of the text gets a new number, and
# a new number asks every trader again.
NOTICE_VERSION = 2

KEY_MAX = 256
# The firm documents only the prefixes; anything printable without spaces after them is accepted.
_KEY = re.compile(r"^[\x21-\x7e]+$")
PRIVATE_NAME = "supervisor.key"
PUBLIC_NAME = "supervisor.pub"


class KeyFormError(ValueError):
    """The text is not a key of the given environment. The message never holds the text."""


def parse_envs(text: str) -> tuple[str, ...]:
    """`BLACKBOX_KEYS`: keys that may be connected, "sandbox" or "sandbox,live"; empty = none."""
    envs = tuple(dict.fromkeys(p.strip().lower() for p in (text or "").split(",") if p.strip()))
    for env in envs:
        if env not in ENVIRONMENTS:
            raise ValueError(f"BLACKBOX_KEYS: {env!r} is not one of {', '.join(ENVIRONMENTS)}")
    return envs


def check_key(text: str, env: str) -> str:
    """The key without surrounding spaces; KeyFormError when it is not a key of `env`."""
    if env not in ENVIRONMENTS:
        raise KeyFormError("Choose sandbox or live.")
    key = (text or "").strip()
    if not key:
        raise KeyFormError("Paste the key.")
    other = next(e for e in ENVIRONMENTS if e != env)
    if key.startswith(KEY_PREFIX[other]):
        raise KeyFormError(f"This is a {other} key; you chose {env}.")
    if not key.startswith(KEY_PREFIX[env]) or len(key) > KEY_MAX or not _KEY.match(key):
        raise KeyFormError(
            f"This does not look like a {env} key: it starts with {KEY_PREFIX[env]}."
        )
    if len(key) < len(KEY_PREFIX[env]) + 12:
        raise KeyFormError("The key is too short: copy all of it.")
    return key


def masked(key: str) -> str:
    return mask_key(key)


# ---- the supervisor's key pair


def _write_new(path: Path, text: str, mode: int) -> None:
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode)
    with os.fdopen(fd, "w", encoding="ascii") as fh:
        fh.write(text + "\n")


def keygen(folder: Path) -> tuple[Path, Path]:
    """A new pair: `supervisor.key` (private, mode 600) and `supervisor.pub`. Never overwrites."""
    folder = Path(folder)
    private_path, public_path = folder / PRIVATE_NAME, folder / PUBLIC_NAME
    for path in (private_path, public_path):
        if path.exists():
            raise FileExistsError(
                f"{path} exists already: a new pair would lock out every stored key"
            )
    folder.mkdir(parents=True, exist_ok=True)
    private = PrivateKey.generate()
    _write_new(private_path, base64.b64encode(bytes(private)).decode("ascii"), 0o600)
    _write_new(public_path, base64.b64encode(bytes(private.public_key)).decode("ascii"), 0o644)
    return private_path, public_path


def _read32(path: Path, what: str) -> bytes:
    try:
        data = base64.b64decode(Path(path).read_text(encoding="ascii").strip(), validate=True)
    except (OSError, ValueError, UnicodeDecodeError) as exc:
        raise ValueError(f"{path}: cannot read the {what} ({type(exc).__name__})") from None
    if len(data) != 32:
        raise ValueError(f"{path}: not a {what} of the supervisor")
    return data


def load_public(path: Path) -> PublicKey:
    return PublicKey(_read32(path, "public key"))


def load_private(path: Path) -> PrivateKey:
    return PrivateKey(_read32(path, "private key"))


# ---- sealing


def seal(public: PublicKey, user_id: int, env: str, key: str) -> bytes:
    text = json.dumps({"v": 1, "uid": int(user_id), "env": env, "key": key})
    return bytes(SealedBox(public).encrypt(text.encode("utf-8")))


class SealError(ValueError):
    """The sealed key does not open, or belongs to another trader or environment."""


def unseal(
    private: PrivateKey, sealed: bytes, user_id: int, env: str | None = None
) -> tuple[str, str]:
    """(env, key) of a sealed key, checked against the trader it is opened for."""
    try:
        data = json.loads(SealedBox(private).decrypt(sealed).decode("utf-8"))
    except (CryptoError, ValueError, UnicodeDecodeError):
        raise SealError("the sealed key does not open with this private key") from None
    if not isinstance(data, dict) or data.get("v") != 1:
        raise SealError("unknown sealed key format")
    if data.get("uid") != user_id:
        raise SealError("the sealed key belongs to another trader")
    if env is not None and data.get("env") != env:
        raise SealError("the sealed key is for another environment")
    key_env, key = data.get("env"), data.get("key")
    if key_env not in ENVIRONMENTS or not isinstance(key, str):
        raise SealError("unknown sealed key format")
    return key_env, key
