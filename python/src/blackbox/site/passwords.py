"""Passwords: Argon2id hashes (`argon2-cffi`, D66) and the rules a new password must meet."""

from __future__ import annotations

import threading
from collections.abc import Iterator
from contextlib import contextmanager

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError

MIN_LEN = 10
MAX_LEN = 200  # a longer one only costs the server time

# The most used passwords of at least 10 characters in published leak lists, and words of this site.
COMMON = {
    "1234567890",
    "0123456789",
    "1234567890a",
    "qwertyuiop",
    "qwertyuiop1",
    "1q2w3e4r5t",
    "1qaz2wsx3edc",
    "password12",
    "password123",
    "password1234",
    "passw0rd123",
    "iloveyou12",
    "abcdefghij",
    "abc1234567",
    "aaaaaaaaaa",
    "0987654321",
    "1111111111",
    "1234qwerasdf",
    "qwerty1234",
    "qwerty12345",
    "asdfghjkl1",
    "zaq12wsxcde",
    "administrator",
    "letmein123",
    "welcome123",
    "football12",
    "baseball12",
    "superman12",
    "trustno1234",
    "monkey12345",
    "tradeblackbox",
    "trade blackbox",
    "blackbox123",
    "trading123",
    "trader12345",
}


class PasswordError(ValueError):
    pass


def check_new(password: str, email: str) -> None:
    """Raise PasswordError with a message for the page when the password must not be used."""
    if len(password) < MIN_LEN:
        raise PasswordError(f"Use at least {MIN_LEN} characters.")
    if len(password) > MAX_LEN:
        raise PasswordError(f"Use at most {MAX_LEN} characters.")
    lowered = password.lower()
    if lowered in COMMON or len(set(lowered)) < 3:
        raise PasswordError("This password is too common. A phrase of a few words is better.")
    local = email.split("@", 1)[0].lower()
    if len(local) >= 4 and local in lowered:
        raise PasswordError("Do not use your email address in the password.")


class Busy(Exception):
    """Too many passwords are being checked at this moment."""


class Hasher:
    """Argon2id with the library's defaults (64 MiB, 3 passes). Tests pass cheaper settings.
    At most `AT_ONCE` at the same time, whoever asks: each takes 64 MiB of the server's memory."""

    AT_ONCE = 4
    WAIT_S = 10.0

    def __init__(self, **params) -> None:
        self._turns = threading.BoundedSemaphore(self.AT_ONCE)
        self.ph = PasswordHasher(**params)
        self._dummy = self.ph.hash("not a password of anyone")

    @contextmanager
    def _turn(self) -> Iterator[None]:
        if not self._turns.acquire(timeout=self.WAIT_S):
            raise Busy
        try:
            yield
        finally:
            self._turns.release()

    def hash(self, password: str) -> str:
        with self._turn():
            return self.ph.hash(password)

    def verify(self, pw_hash: str | None, password: str) -> bool:
        """Takes as long for an unknown address as for a known one: the dummy hash is checked."""
        try:
            with self._turn():
                return self.ph.verify(pw_hash or self._dummy, password) and pw_hash is not None
        except (VerificationError, InvalidHashError):
            return False

    def needs_rehash(self, pw_hash: str) -> bool:
        return self.ph.check_needs_rehash(pw_hash)
