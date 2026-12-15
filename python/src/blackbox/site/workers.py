"""Workers of the hosted version (stage H4 part B, D73): one recording process per trader.

The supervisor starts a worker for every stored key, restarts one that ended, and stops it when the
key is disconnected. How a worker is started is the launcher's business: the contract is the same
for a local process, a process under another user or a container on another machine.

**The worker contract.** `blackbox worker --data-dir FOLDER [--inputs-dir INPUTS]` reads one JSON
line on stdin,
``{"env": "sandbox", "key": "..."}``, and records as `record --unattended` does into its own folder;
with INPUTS it also applies what the website queued there and writes the day view (D75).
The key comes only that way: never in the command line, the environment, a file or the output.
Exit codes: 0 stopped (SIGTERM), 2 a setting it cannot run with, 3 the firm refused the key; any
other code is a crash. Output lines are status lines, without the key.

On a server every worker runs under its trader's own user, isolated from the other workers and
from the keys (D81, `isolation.py`).
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from ..record import EXIT_KEY_REFUSED
from . import isolation

EXIT_SETTINGS = 2

# what a trader's recording is doing, as the website shows it
STARTING, RUNNING, WAITING, REFUSED, FAILED = "starting", "running", "waiting", "refused", "failed"

START_GAP_S = 2.0  # between workers started together: the firm's per-address GET limit (D60)
RETRY_FIRST_S = 5.0
RETRY_MAX_S = 300.0
STABLE_S = 600.0  # a worker that ran this long starts again after the first pause
STOP_TIMEOUT_S = 15.0
MEMORY_CHECK_S = 30.0
DEFAULT_MAX = 20
DEFAULT_MEMORY_MB = 1024

# the only variables a worker inherits: no setting or secret of the supervisor
PASS_ENV = ("PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "TMPDIR", "LANG", "LC_ALL", "TZ")

KeyOpener = Callable[[int], tuple[str, str]]
Status = Callable[[str], None]


class Handle(Protocol):
    """A started worker."""

    def pid(self) -> int | None: ...

    async def wait(self) -> int: ...

    def terminate(self) -> None: ...

    def kill(self) -> None: ...


class Launcher(Protocol):
    async def start(
        self,
        user_id: int,
        env: str,
        key: str,
        folder: Path,
        output: Status,
        inputs: Path | None = None,
    ) -> Handle: ...


def worker_input(env: str, key: str) -> bytes:
    return json.dumps({"env": env, "key": key}).encode("utf-8") + b"\n"


class _Process:
    def __init__(self, proc: asyncio.subprocess.Process, reader: asyncio.Task) -> None:
        self.proc = proc
        self.reader = reader

    def pid(self) -> int | None:
        return self.proc.pid

    async def wait(self) -> int:
        code = await self.proc.wait()
        with contextlib.suppress(Exception):
            await self.reader
        return code

    def terminate(self) -> None:
        with contextlib.suppress(ProcessLookupError):
            self.proc.terminate()

    def kill(self) -> None:
        with contextlib.suppress(ProcessLookupError):
            self.proc.kill()


class LocalLauncher:
    """A worker as a child process of the supervisor.

    With `uid_base` (a server, D81) each worker runs under its trader's own user and group, with no
    capability, in folders made its own first (`isolation.py`); without it (a PC, the tests) under
    the supervisor's user."""

    def __init__(self, command: list[str] | None = None, uid_base: int | None = None) -> None:
        self.command = command or [sys.executable, "-m", "blackbox", "worker"]
        self.uid_base = uid_base

    async def start(
        self,
        user_id: int,
        env: str,
        key: str,
        folder: Path,
        output: Status,
        inputs: Path | None = None,
    ) -> Handle:
        environ = {name: os.environ[name] for name in PASS_ENV if name in os.environ}
        environ["PYTHONUNBUFFERED"] = "1"
        extra = ["--inputs-dir", str(inputs)] if inputs is not None else []
        options: dict[str, Any] = {}
        if self.uid_base is not None:
            if user_id in isolation.PROBES:
                raise isolation.IsolationError(f"trader {user_id} is reserved for the check")
            uid, gid = isolation.prepare(self.uid_base, user_id, folder, inputs)
            options = isolation.spawn_options(uid, gid)
            options["cwd"] = str(folder)
        proc = await asyncio.create_subprocess_exec(
            *self.command,
            "--data-dir",
            str(folder),
            *extra,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
            env=environ,
            **options,
        )
        assert proc.stdin is not None and proc.stdout is not None
        try:
            proc.stdin.write(worker_input(env, key))
            await proc.stdin.drain()
        except (BrokenPipeError, ConnectionResetError):
            pass  # it ended at once; its exit code tells why
        finally:
            proc.stdin.close()

        async def read(stream: asyncio.StreamReader) -> None:
            while line := await stream.readline():
                output(line.decode("utf-8", "replace").rstrip())

        return _Process(proc, asyncio.create_task(read(proc.stdout)))


def resident_mb(pid: int | None) -> float | None:
    """Resident memory of a process in MB, where the system tells it without a dependency."""
    if pid is None:
        return None
    try:
        text = Path(f"/proc/{pid}/status").read_text(encoding="ascii")
    except OSError:
        return None
    for line in text.splitlines():
        if line.startswith("VmRSS:"):
            return int(line.split()[1]) / 1024
    return None


@dataclass
class Worker:
    user_id: int
    state: str = STARTING
    since_ms: int = 0
    starts: int = 0
    memory_mb: float | None = None
    handle: Handle | None = None
    task: asyncio.Task | None = None
    stopping: bool = False


class Workers:
    def __init__(
        self,
        open_key: KeyOpener,
        launcher: Launcher,
        traders_dir: Path,
        *,
        inputs_dir: Path | None = None,
        status: Status = print,
        max_workers: int = DEFAULT_MAX,
        memory_mb: int = DEFAULT_MEMORY_MB,
        memory_of: Callable[[int | None], float | None] = resident_mb,
        sleep: Callable[[float], Any] = asyncio.sleep,
        clock: Callable[[], float] = time.time,
        start_gap_s: float = START_GAP_S,
    ) -> None:
        self.open_key = open_key
        self.launcher = launcher
        self.traders_dir = Path(traders_dir)
        self.inputs_dir = Path(inputs_dir) if inputs_dir is not None else None
        self.status = status
        self.max_workers = max_workers
        self.memory_mb = memory_mb
        self.memory_of = memory_of
        self.sleep = sleep
        self.clock = clock
        self.start_gap_s = start_gap_s
        self.workers: dict[int, Worker] = {}

    def __repr__(self) -> str:
        return f"Workers(traders_dir={str(self.traders_dir)!r}, running={self.running()})"

    def folder(self, user_id: int) -> Path:
        return self.traders_dir / str(int(user_id))

    def running(self) -> int:
        return sum(1 for w in self.workers.values() if w.state == RUNNING)

    def describe(self, user_id: int) -> dict[str, Any] | None:
        w = self.workers.get(user_id)
        if w is None:
            return None
        return {
            "state": w.state,
            "since_ms": w.since_ms,
            "starts": w.starts,
            "memory_mb": None if w.memory_mb is None else round(w.memory_mb),
        }

    def _set(self, w: Worker, state: str) -> None:
        w.state = state
        w.since_ms = int(self.clock() * 1000)

    # ---- starting and stopping

    async def start_all(self, user_ids: list[int]) -> None:
        """Every stored key at the start of the supervisor, a pause between them."""
        for n, user_id in enumerate(sorted(user_ids)):
            if n:
                await self.sleep(self.start_gap_s)
            self.start(user_id)

    def start(self, user_id: int) -> None:
        w = self.workers.get(user_id)
        if w is not None and w.task is not None and not w.task.done():
            return
        w = Worker(user_id)
        self._set(w, STARTING)
        self.workers[user_id] = w
        w.task = asyncio.create_task(self._run(w), name=f"worker-{user_id}")

    async def stop(self, user_id: int) -> bool:
        """Stop a trader's worker and wait for it; True when there was one."""
        w = self.workers.pop(user_id, None)
        if w is None:
            return False
        w.stopping = True
        if w.handle is not None:
            w.handle.terminate()
            try:
                await asyncio.wait_for(w.handle.wait(), STOP_TIMEOUT_S)
            except TimeoutError:
                self.status(f"trader {user_id}: the worker did not stop in time, killed")
                w.handle.kill()
                with contextlib.suppress(Exception):
                    await w.handle.wait()
        if w.task is not None:
            w.task.cancel()
            with contextlib.suppress(BaseException):
                await w.task
        return True

    async def restart(self, user_id: int) -> None:
        await self.stop(user_id)
        self.start(user_id)

    async def stop_all(self) -> None:
        await asyncio.gather(*(self.stop(uid) for uid in list(self.workers)))

    # ---- one worker's life

    async def _run(self, w: Worker) -> None:
        uid = w.user_id
        failures = 0
        while not w.stopping:
            try:
                env, key = self.open_key(uid)
            except Exception as exc:  # a missing or damaged file: nothing to start with
                self._set(w, FAILED)
                self.status(f"trader {uid}: the key does not open ({type(exc).__name__})")
                return
            folder = self.folder(uid)
            folder.mkdir(parents=True, exist_ok=True)
            if os.name == "posix":
                os.chmod(folder, 0o750)
            self._set(w, STARTING)
            w.starts += 1
            started = self.clock()
            try:
                inputs = self.inputs_dir / str(uid) if self.inputs_dir is not None else None
                w.handle = await self.launcher.start(
                    uid, env, key, folder, self._output(uid), inputs
                )
            except isolation.IsolationError as exc:
                self._set(w, FAILED)
                self.status(f"trader {uid}: the worker cannot start isolated ({exc}); stopped")
                return
            except OSError as exc:
                code: int | None = None
                self.status(f"trader {uid}: the worker did not start ({type(exc).__name__})")
            else:
                self._set(w, RUNNING)
                self.status(f"trader {uid}: worker started ({env})")
                code = await w.handle.wait()
                w.handle = None
            finally:
                del key
            if w.stopping:
                return
            if code == EXIT_KEY_REFUSED:
                self._set(w, REFUSED)
                self.status(f"trader {uid}: the firm refused the key; recording stopped")
                return
            if code == EXIT_SETTINGS:
                self._set(w, FAILED)
                self.status(f"trader {uid}: the worker cannot run with its settings; stopped")
                return
            failures = 0 if self.clock() - started >= STABLE_S else failures + 1
            delay = min(RETRY_FIRST_S * 2 ** max(failures - 1, 0), RETRY_MAX_S)
            self._set(w, WAITING)
            self.status(f"trader {uid}: the worker ended (code {code}); again in {delay:.0f} s")
            await self.sleep(delay)

    def _output(self, user_id: int) -> Status:
        return lambda line: self.status(f"trader {user_id}: {line}")

    # ---- memory

    def check_memory(self) -> None:
        """Note each worker's memory; stop one above the limit (it starts again after a pause)."""
        for w in list(self.workers.values()):
            if w.handle is None:
                continue
            w.memory_mb = self.memory_of(w.handle.pid())
            if self.memory_mb and w.memory_mb is not None and w.memory_mb > self.memory_mb:
                self.status(
                    f"trader {w.user_id}: the worker uses {w.memory_mb:.0f} MB, over "
                    f"{self.memory_mb} MB; restarted"
                )
                w.handle.terminate()

    async def watch_memory(self) -> None:
        while True:
            await self.sleep(MEMORY_CHECK_S)
            self.check_memory()
