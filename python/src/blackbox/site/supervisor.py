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

In Docker (D82) a second socket, the control socket, is reachable by root of the supervisor's
container only (`docker compose exec`): `state` (each worker's release and open positions) and
`upgrade` (move to the current release: the supervisor replaces its own code at once and keeps its
workers running, each worker moves when its trader has no open position, all by midnight in New
York, or at once with `now`), and `erase` (a deleted trader, D112: the worker stopped, the key and
the trader's folders removed). Only this socket erases: the website can drop a key, never data.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import json
import os
import shutil
import signal
import socket
import sys
import weakref
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import TYPE_CHECKING, Any

from nacl.public import PrivateKey

from ..config import REST_URL
from ..rest import is_allowed
from . import releases as rel
from .keys import SealError, unseal

if TYPE_CHECKING:
    from .workers import Workers

LINE_MAX = 16_384
CHECK_PATH = "/accounts"
CHECK_TIMEOUT_S = 15.0  # for each step of the request
CHECK_WHOLE_S = 20.0  # and for all of them: the website waits CLIENT_TIMEOUT_S for the answer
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
        # Docker (D82): the volume of releases, the one this process runs, its own arguments
        self.releases: Path | None = None
        self.release: str | None = None
        self.argv: list[str] = []
        self.exec_into: str | None = None  # set by `upgrade`: replace this process's code
        self._stop: asyncio.Event | None = None
        # one per trader, kept while a request uses it
        self._locks: weakref.WeakValueDictionary[int, asyncio.Lock] = weakref.WeakValueDictionary()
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

    def _lock(self, user_id: int) -> asyncio.Lock:
        """What changes a trader's key, worker or folders happens one after the other, in the order
        it was asked: a key disconnected while the firm is checking it does not come back."""
        lock = self._locks.get(user_id)
        if lock is None:
            lock = self._locks[user_id] = asyncio.Lock()
        return lock

    async def handle(self, request: Any) -> dict[str, Any]:
        if not isinstance(request, dict):
            return {"ok": False, "reason": "bad"}
        op = request.get("op")
        if op == "ping":
            answer: dict[str, Any] = {"ok": True, "keys": self.count()}
            if self.workers is not None:
                answer["recording"] = self.workers.running()
                answer["max"] = self.workers.max_workers
            return answer
        user_id = request.get("uid")
        if not isinstance(user_id, int) or isinstance(user_id, bool) or user_id <= 0:
            return {"ok": False, "reason": "bad"}
        if op == "put":
            async with self._lock(user_id):
                return await self._put(user_id, request)
        if op == "status":
            worker = self.workers.describe(user_id) if self.workers is not None else None
            return {"ok": True, "key": self.has(user_id), "worker": worker}
        if op == "drop":
            async with self._lock(user_id):
                return await self._drop(user_id)
        return {"ok": False, "reason": "bad"}

    async def _drop(self, user_id: int) -> dict[str, Any]:
        if self.workers is not None:
            await self.workers.stop(user_id)
        path = self._path(user_id)
        had = path.exists()
        path.unlink(missing_ok=True)
        if had:
            self.status(f"key of trader {user_id} removed")
        return {"ok": True, "had": had}

    def _full(self, user_id: int) -> bool:
        """Whether a key of this trader would be one more than the workers there may be."""
        if self.workers is None or self.has(user_id) or self.count() < self.workers.max_workers:
            return False
        self.status(f"key of trader {user_id}: not taken, {self.count()} keys is the limit")
        return True

    async def _put(self, user_id: int, request: dict) -> dict[str, Any]:
        env = request.get("env")
        if env not in self.allowed:
            return {"ok": False, "reason": "env"}
        if self._full(user_id):
            return {"ok": False, "reason": FULL}
        try:
            sealed = base64.b64decode(str(request.get("sealed", "")), validate=True)
            _env, key = unseal(self._private, sealed, user_id, env)
        except (ValueError, SealError):
            self.status(f"key of trader {user_id}: does not open")
            return {"ok": False, "reason": "bad"}
        try:
            result = await asyncio.wait_for(self.check(env, key), CHECK_WHOLE_S)
        except TimeoutError:
            result = UNREACHABLE
        del key
        self.status(f"key of trader {user_id} ({env}) checked with the firm: {result}")
        if result != OK:
            return {"ok": False, "reason": result}
        if self._full(user_id):  # another trader's key took the last place during the check
            return {"ok": False, "reason": FULL}
        path = self._path(user_id)
        tmp = path.with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "wb") as fh:
            fh.write(sealed)
        os.replace(tmp, path)
        if self.workers is not None:
            await self.workers.restart(user_id)
        return {"ok": True}

    # ---- the control socket (D82)

    async def control(self, request: Any) -> dict[str, Any]:
        if not isinstance(request, dict) or self.workers is None:
            return {"ok": False, "reason": "bad"}
        op = request.get("op")
        if op == "state":
            return {"ok": True, **self.state()}
        if op == "erase":
            return await self.erase(request.get("uid"))
        if op != "upgrade":
            return {"ok": False, "reason": "bad"}
        if self.releases is None:
            return {"ok": False, "reason": "no releases here"}
        name = rel.current(self.releases)
        if name is None:
            return {"ok": False, "reason": "no current release"}
        if not rel.fits(self.releases, name):
            return {"ok": False, "reason": "release built for another Python: rebuild the keeper"}
        now_ms = int(self.workers.clock() * 1000)
        urgent = request.get("now") is True
        moving = self.workers.move_to(name, rel.next_midnight_ms(now_ms), urgent)
        restarts = name != self.release
        self.status(
            f"supervisor: release {name}: {moving} workers to move "
            + ("at once" if urgent else "when flat, by midnight in New York")
            + ("; the supervisor moves now" if restarts else "")
        )
        if restarts and self._stop is not None:
            self.exec_into = name
            asyncio.get_running_loop().call_later(0.2, self._stop.set)
        return {
            "ok": True,
            "release": name,
            "supervisor_moves": restarts,
            "workers_to_move": moving,
        }

    async def erase(self, user_id: Any) -> dict[str, Any]:
        """Everything of a deleted trader on this side: the worker, the key, `traders/<id>/` and
        `inputs/<id>/`. The account itself is deleted by `blackbox users delete` on the website."""
        if not isinstance(user_id, int) or isinstance(user_id, bool) or user_id <= 0:
            return {"ok": False, "reason": "bad"}
        async with self._lock(user_id):
            return await self._erase(user_id)

    async def _erase(self, user_id: int) -> dict[str, Any]:
        assert self.workers is not None
        await self.workers.stop(user_id)
        removed = []
        if self.has(user_id):
            self._path(user_id).unlink(missing_ok=True)
            removed.append("key")
        folders = [self.workers.folder(user_id)]
        if self.workers.inputs_dir is not None:
            folders.append(self.workers.inputs_dir / str(user_id))
        for folder in folders:
            if folder.is_dir() and not folder.is_symlink():
                shutil.rmtree(folder)
                removed.append(folder.parent.name)
        self.status(f"trader {user_id} erased: {', '.join(removed) or 'nothing was left'}")
        return {"ok": True, "removed": removed}

    def state(self) -> dict[str, Any]:
        w = self.workers
        rows = [
            {
                "uid": x.user_id,
                "state": x.state,
                "release": x.release,
                "positions": x.positions,
                "pid": x.handle.pid() if x.handle is not None else None,
            }
            for x in (w.workers.values() if w is not None else [])
        ]
        return {
            "release": self.release,
            "target": w.target if w is not None else None,
            "deadline_ms": w.deadline_ms if w is not None else None,
            "workers": sorted(rows, key=lambda r: r["uid"]),
            "open": sum(r["positions"] or 0 for r in rows),
            "unknown": sum(1 for r in rows if r["positions"] is None and r["state"] == "running"),
        }

    async def _control_client(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        await self._answer(reader, writer, self.control)

    async def _tidy_releases(self) -> None:
        while True:
            await asyncio.sleep(60)
            if self.releases is None or self.workers is None:
                continue
            keep = {self.release, self.workers.target}
            keep |= {w.release for w in self.workers.workers.values()}
            try:
                for name in rel.prune(self.releases, keep):
                    self.status(f"supervisor: release {name} removed, nothing runs it")
            except OSError as exc:
                self.status(f"supervisor: releases not tidied ({type(exc).__name__})")

    def _exec(self, listen: int, control: int | None) -> None:
        """Replace this process's code with the new release; the workers stay its children."""
        assert self.releases is not None and self.exec_into is not None and self.workers is not None
        state = {
            "listen": listen,
            "control": control,
            "target": self.workers.target,
            "deadline_ms": self.workers.deadline_ms,
            "urgent": self.workers.urgent,
            "workers": self.workers.handoff(),
        }
        for fd in (listen, control):
            if fd is not None:
                os.set_inheritable(fd, True)
        env = dict(os.environ)
        env["PYTHONPATH"] = str(self.releases / self.exec_into)
        env[rel.HANDOFF_ENV] = json.dumps(state)
        going = len(state["workers"])
        self.status(f"supervisor: now on release {self.exec_into}; {going} workers go on")
        sys.stdout.flush()
        os.execve(sys.executable, [sys.executable, "-m", "blackbox", *self.argv], env)

    # ---- the socket

    async def _client(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        await self._answer(reader, writer, self.handle)

    async def _answer(self, reader, writer, handler) -> None:
        try:
            try:
                line = await asyncio.wait_for(reader.readline(), CLIENT_TIMEOUT_S)
            except TimeoutError:
                return  # connected and asked nothing
            if not line.endswith(b"\n") or len(line) > LINE_MAX:
                answer: dict[str, Any] = {"ok": False, "reason": "bad"}
            else:
                try:
                    request = json.loads(line)
                except ValueError:
                    answer = {"ok": False, "reason": "bad"}
                else:
                    answer = await handler(request)
            writer.write(json.dumps(answer).encode("utf-8") + b"\n")
            await writer.drain()
        except (ConnectionError, asyncio.LimitOverrunError, ValueError):
            pass
        finally:
            writer.close()

    async def serve(
        self, address: str, control: str | None = None, handoff: dict[str, Any] | None = None
    ) -> None:
        """Until SIGTERM or SIGINT; `handoff`: what the supervisor's earlier code left running."""
        kind, where = parse_address(address)
        if handoff is not None:
            listening = socket.socket(fileno=int(handoff["listen"]))
            server = await asyncio.start_unix_server(self._client, sock=listening, limit=LINE_MAX)
        elif kind == "unix":
            path = Path(where)
            path.unlink(missing_ok=True)
            server = await asyncio.start_unix_server(self._client, str(path), limit=LINE_MAX)
            os.chmod(path, 0o660)  # the website's group may connect, nobody else
        else:
            server = await asyncio.start_server(self._client, *where, limit=LINE_MAX)
        ctl_server = None
        if handoff is not None and handoff.get("control") is not None:
            ctl_sock = socket.socket(fileno=int(handoff["control"]))
            ctl_server = await asyncio.start_unix_server(
                self._control_client, sock=ctl_sock, limit=LINE_MAX
            )
        elif control is not None:
            Path(control).unlink(missing_ok=True)
            ctl_server = await asyncio.start_unix_server(
                self._control_client, control, limit=LINE_MAX
            )
            os.chmod(control, 0o600)  # root of this container only
        stop = asyncio.Event()
        self._stop = stop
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
            self.workers.lock_of, self.workers.has_key = self._lock, self.has
            if handoff is not None:
                await self._adopt(handoff)
            helpers.append(asyncio.create_task(self.workers.start_all(self.stored())))
            helpers.append(asyncio.create_task(self.workers.watch_memory()))
            helpers.append(asyncio.create_task(self.workers.watch_moves()))
            if self.releases is not None:
                helpers.append(asyncio.create_task(self._tidy_releases()))
        try:
            async with server:
                await stop.wait()
                if self.exec_into is not None:
                    listen = server.sockets[0].fileno()
                    ctl = ctl_server.sockets[0].fileno() if ctl_server is not None else None
                    self._exec(listen, ctl)  # does not return
        finally:
            for task in helpers:
                task.cancel()
            if ctl_server is not None:
                ctl_server.close()
            if self.workers is not None:
                # each worker closes its log before the supervisor ends
                await asyncio.shield(self.workers.stop_all())
            self.status("supervisor: stopped")

    async def _adopt(self, handoff: dict[str, Any]) -> None:
        assert self.workers is not None
        self.workers.target = handoff.get("target")
        self.workers.deadline_ms = handoff.get("deadline_ms")
        self.workers.urgent = bool(handoff.get("urgent"))
        for item in handoff.get("workers") or []:
            try:
                await self.workers.adopt(item)
            except (OSError, KeyError, ValueError, TypeError) as exc:
                self.status(f"supervisor: a running worker not taken over ({type(exc).__name__})")
        self.status(f"supervisor: {len(self.workers.workers)} running workers taken over")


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
