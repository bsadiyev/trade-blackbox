"""The supervisor of the hosted version (stage H4 part A, D70): the one process that opens keys.

It holds the private key (on the server a systemd credential), keeps the sealed keys in a folder of
its own, outside `app.db` and the backups, and answers the website on a local socket only:

- `ping`: it is up;
- `put`: open a sealed key, check it with the firm by one `GET /accounts`, and keep it only when the
  firm accepts it;
- `drop`: forget a trader's key;
- `status`: whether a trader's key is kept and what its recording is doing.

With workers (part B, D73), a stored key also records: a worker per trader starts with the
supervisor, again after a new key, and stops when the key is dropped (`workers.py`).

One JSON line asks, one JSON line answers. A key never travels back: no request returns one, and
neither the log nor an answer ever holds one.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import json
import os
import signal
import socket
import sys
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import TYPE_CHECKING, Any

from nacl.public import PrivateKey

from ..config import REST_URL
from ..rest import is_allowed
from .keys import SealError, unseal

if TYPE_CHECKING:
    from .workers import Workers

LINE_MAX = 16_384
CHECK_PATH = "/accounts"
CHECK_TIMEOUT_S = 15.0
CLIENT_TIMEOUT_S = 30.0
DEFAULT_POSIX = "/run/blackbox-keys/supervisor.sock"
DEFAULT_LOCAL = "127.0.0.1:8779"

# what the firm's answer to the check means for the trader
OK, REFUSED, BUSY, UNREACHABLE = "ok", "refused", "busy", "unreachable"
FULL = "full"  # the server takes no more keys

Checker = Callable[[str, str], Awaitable[str]]


def default_address() -> str:
    """A Unix socket on Linux; 127.0.0.1 where there is none (Windows, for trying it on a PC)."""
    return (
        DEFAULT_POSIX if hasattr(socket, "AF_UNIX") and sys.platform != "win32" else DEFAULT_LOCAL
    )


def parse_address(text: str) -> tuple[str, Any]:
    """("unix", path) or ("tcp", (host, port)); TCP only on this computer."""
    text = (text or "").strip()
    if text.startswith("/"):
        return "unix", text
    host, sep, port = text.rpartition(":")
    if not sep or host not in ("127.0.0.1", "localhost") or not port.isdigit():
        raise ValueError(
            "BLACKBOX_SUPERVISOR: a socket path such as /run/blackbox-keys/supervisor.sock, "
            "or 127.0.0.1:<port>"
        )
    return "tcp", (host, int(port))


async def firm_check(env: str, key: str) -> str:
    """One `GET /accounts` with the key. Nothing of the answer is kept or logged but its status."""
    import httpx

    if not is_allowed(CHECK_PATH):
        raise RuntimeError("the check path left the read-only allowlist")
    try:
        async with httpx.AsyncClient(timeout=CHECK_TIMEOUT_S) as client:
            resp = await client.get(
                REST_URL[env] + CHECK_PATH, headers={"Authorization": f"Bearer {key}"}
            )
    except httpx.HTTPError:
        return UNREACHABLE
    if resp.status_code == 200:
        return OK
    if resp.status_code in (401, 403):
        return REFUSED
    if resp.status_code == 429:
        return BUSY
    return UNREACHABLE


class Supervisor:
    def __init__(
        self,
        private: PrivateKey,
        keys_dir: Path,
        allowed: tuple[str, ...],
        *,
        check: Checker = firm_check,
        status: Callable[[str], None] = print,
    ) -> None:
        self._private = private
        self.keys_dir = Path(keys_dir)
        self.allowed = allowed
        self.check = check
        self.status = status
        self.workers: Workers | None = None  # set when keys also record (part B)
        self.stopped_by: int | None = None  # the signal that ended `serve`
        self.keys_dir.mkdir(parents=True, exist_ok=True)
        if os.name == "posix":
            os.chmod(self.keys_dir, 0o700)

    def __repr__(self) -> str:
        return f"Supervisor(keys_dir={str(self.keys_dir)!r}, allowed={self.allowed!r})"

    def _path(self, user_id: int) -> Path:
        return self.keys_dir / f"{int(user_id)}.sealed"

    def count(self) -> int:
        return sum(1 for _ in self.keys_dir.glob("*.sealed"))

    def has(self, user_id: int) -> bool:
        return self._path(user_id).exists()

    def stored(self) -> list[int]:
        found = []
        for path in self.keys_dir.glob("*.sealed"):
            with contextlib.suppress(ValueError):
                found.append(int(path.stem))
        return sorted(found)

    def open_key(self, user_id: int) -> tuple[str, str]:
        """(env, key) of a stored key: only for starting the trader's worker."""
        return unseal(self._private, self._path(user_id).read_bytes(), user_id)

    async def handle(self, request: Any) -> dict[str, Any]:
        if not isinstance(request, dict):
            return {"ok": False, "reason": "bad"}
        op = request.get("op")
        if op == "ping":
            answer: dict[str, Any] = {"ok": True, "keys": self.count()}
            if self.workers is not None:
                answer["recording"] = self.workers.running()
            return answer
        user_id = request.get("uid")
        if not isinstance(user_id, int) or isinstance(user_id, bool) or user_id <= 0:
            return {"ok": False, "reason": "bad"}
        if op == "put":
            return await self._put(user_id, request)
        if op == "status":
            worker = self.workers.describe(user_id) if self.workers is not None else None
            return {"ok": True, "key": self.has(user_id), "worker": worker}
        if op == "drop":
            if self.workers is not None:
                await self.workers.stop(user_id)
            path = self._path(user_id)
            had = path.exists()
            path.unlink(missing_ok=True)
            if had:
                self.status(f"key of trader {user_id} removed")
            return {"ok": True, "had": had}
        return {"ok": False, "reason": "bad"}

    async def _put(self, user_id: int, request: dict) -> dict[str, Any]:
        env = request.get("env")
        if env not in self.allowed:
            return {"ok": False, "reason": "env"}
        if (
            self.workers is not None
            and not self.has(user_id)
            and self.count() >= self.workers.max_workers
        ):
            self.status(f"key of trader {user_id}: not taken, {self.count()} keys is the limit")
            return {"ok": False, "reason": FULL}
        try:
            sealed = base64.b64decode(str(request.get("sealed", "")), validate=True)
            _env, key = unseal(self._private, sealed, user_id, env)
        except (ValueError, SealError):
            self.status(f"key of trader {user_id}: does not open")
            return {"ok": False, "reason": "bad"}
        result = await self.check(env, key)
        del key
        self.status(f"key of trader {user_id} ({env}) checked with the firm: {result}")
        if result != OK:
            return {"ok": False, "reason": result}
        path = self._path(user_id)
        tmp = path.with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "wb") as fh:
            fh.write(sealed)
        os.replace(tmp, path)
        if self.workers is not None:
            await self.workers.restart(user_id)
        return {"ok": True}

    # ---- the socket

    async def _client(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            line = await reader.readline()
            if not line.endswith(b"\n") or len(line) > LINE_MAX:
                answer: dict[str, Any] = {"ok": False, "reason": "bad"}
            else:
                try:
                    request = json.loads(line)
                except ValueError:
                    answer = {"ok": False, "reason": "bad"}
                else:
                    answer = await self.handle(request)
            writer.write(json.dumps(answer).encode("utf-8") + b"\n")
            await writer.drain()
        except (ConnectionError, asyncio.LimitOverrunError, ValueError):
            pass
        finally:
            writer.close()

    async def serve(self, address: str) -> None:
        kind, where = parse_address(address)
        if kind == "unix":
            path = Path(where)
            path.unlink(missing_ok=True)
            server = await asyncio.start_unix_server(self._client, str(path), limit=LINE_MAX)
            os.chmod(path, 0o660)  # the website's group may connect, nobody else
        else:
            server = await asyncio.start_server(self._client, *where, limit=LINE_MAX)
        stop = asyncio.Event()
        loop = asyncio.get_running_loop()

        def stop_on(sig: int) -> None:
            self.stopped_by = sig
            stop.set()

        for sig in (signal.SIGTERM, signal.SIGINT):
            with contextlib.suppress(NotImplementedError, RuntimeError, ValueError):
                loop.add_signal_handler(sig, stop_on, sig)  # not on Windows: Ctrl+C ends it there
        # announced once a stop signal is handled: from here on, SIGTERM stops the workers first
        self.status(f"supervisor: {self.count()} keys, listening on {address}")
        helpers: list[asyncio.Task] = []
        if self.workers is not None:
            helpers.append(asyncio.create_task(self.workers.start_all(self.stored())))
            helpers.append(asyncio.create_task(self.workers.watch_memory()))
        try:
            async with server:
                await stop.wait()
        finally:
            for task in helpers:
                task.cancel()
            if self.workers is not None:
                # each worker closes its log before the supervisor ends
                await asyncio.shield(self.workers.stop_all())
            self.status("supervisor: stopped")


class SupervisorDown(Exception):
    """The supervisor does not answer."""


class SupervisorClient:
    """What the website uses: one connection per request, from a worker thread."""

    def __init__(self, address: str, timeout: float = CLIENT_TIMEOUT_S) -> None:
        self.kind, self.where = parse_address(address)
        self.timeout = timeout

    def ask(self, request: dict[str, Any]) -> dict[str, Any]:
        try:
            if self.kind == "unix":
                sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                sock.settimeout(self.timeout)
                sock.connect(self.where)
            else:
                sock = socket.create_connection(self.where, timeout=self.timeout)
            with sock, sock.makefile("rwb") as stream:
                stream.write(json.dumps(request).encode("utf-8") + b"\n")
                stream.flush()
                line = stream.readline(LINE_MAX)
            answer = json.loads(line)
        except (OSError, ValueError):
            raise SupervisorDown from None
        if not isinstance(answer, dict):
            raise SupervisorDown
        return answer
