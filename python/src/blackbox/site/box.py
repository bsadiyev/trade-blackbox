"""The site's secret key, for what must be stored encrypted (the second-factor secret).

32 random bytes in a file only the site's user can read, created at the first start. On the server
it is outside `app.db` and its backups (D61). Encryption: XSalsa20-Poly1305 (`PyNaCl` SecretBox).
"""

from __future__ import annotations

import os
from pathlib import Path

from nacl.exceptions import CryptoError
from nacl.secret import SecretBox
from nacl.utils import random


def load_key(path: Path) -> bytes:
    path = Path(path)
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as fh:
            fh.write(random(SecretBox.KEY_SIZE))
    key = path.read_bytes()
    if len(key) != SecretBox.KEY_SIZE:
        raise ValueError(f"{path}: not a key of this site")
    return key


class Unreadable(Exception):
    """Not sealed with this key, or damaged."""


class Box:
    def __init__(self, key: bytes) -> None:
        self._box = SecretBox(key)

    def __repr__(self) -> str:
        return "Box(***)"

    def seal(self, text: str) -> bytes:
        return bytes(self._box.encrypt(text.encode("utf-8")))

    def open(self, data: bytes) -> str:
        try:
            return self._box.decrypt(data).decode("utf-8")
        except (CryptoError, ValueError):
            raise Unreadable("this does not open with the site's key") from None

    def opens(self, data: bytes) -> bool:
        try:
            self.open(data)
        except Unreadable:
            return False
        return True
