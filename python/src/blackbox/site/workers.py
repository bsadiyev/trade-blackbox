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
other code is a crash. Output lines are status lines, without the key; the supervisor reads two of
them: ``open positions: N`` (`prices.py`, D82) and ``account stream: up`` or ``account stream: down
since MS`` (`unattended.py`, D132).

On a server every worker runs under its trader's own user, isolated from the other workers and
from the keys (D81, `isolation.py`).
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import re
import signal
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
END_CHECK_S = 0.5  # how often an adopted worker is asked whether it has ended
LINE_MAX = 16_384  # of a worker's output; the rest of a longer line is left out
MOVE_CHECK_S = 5.0  # how often workers on an older release are looked at (D82)
POSITIONS = re.compile(r"(?:^|\s)open positions: (\d+)$")  # the worker's line (`prices.py`)
# whether the firm's account stream reaches the worker (`unattended.py`)
STREAM = re.compile(r"(?:^|\s)account stream: (?:up|down since (\d{1,15}))$")
DEFAULT_MAX = 20
DEFAULT_MEMORY_MB = 1024

# the only variables a worker inherits: no setting or secret of the supervisor
PASS_ENV = ("PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "TMPDIR", "LANG", "LC_ALL", "TZ")
PASS_ENV += ("BLACKBOX_CHECK_LOG",)  # the full copy of the log beside the price files (D128)

KeyOpener = Callable[[int], tuple[str, str]]
Status = Callable[[str], None]


class Handle(Protocol):
    """A started worker."""

    def pid(self) -> int | None: ...

    def fd(self) -> int | None: ...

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
        release: str | None = None,
        place: int = 0,
    ) -> Handle: ...


def worker_input(env: str, key: str, place: int = 0) -> bytes:
    return json.dumps({"env": env, "key": key, "place": place}).encode("utf-8") + b"\n"


async def _reader(stream: asyncio.StreamReader, output: Status) -> None:
    """Every line of a worker, a very long one cut: the reading must go on, or the worker would
    stand still once its pipe is full."""
    line, cut = b"", False
    while data := await stream.read(LINE_MAX):
        *whole, rest = data.split(b"\n")
        for part in whole:
            if not cut:
                output((line + part)[:LINE_MAX].decode("utf-8", "replace").rstrip())
            line, cut = b"", False
        if cut:
            continue
        line += rest
        if len(line) > LINE_MAX:
            output(line[:LINE_MAX].decode("utf-8", "replace").rstrip())
            line, cut = b"", True
    if line:
        output(line.decode("utf-8", "replace").rstrip())


async def _read_fd(fd: int, output: Status) -> tuple[asyncio.Task, Any]:
    """Read a worker's output from a pipe this process owns: it can be handed over by `exec`."""
    loop = asyncio.get_running_loop()
    reader = asyncio.StreamReader()
    pipe = os.fdopen(fd, "rb", buffering=0)  # from here on only `pipe` closes the descriptor
    try:
        await loop.connect_read_pipe(lambda: asyncio.StreamReaderProtocol(reader), pipe)
    except BaseException:
        pipe.close()
        raise
    return asyncio.create_task(_reader(reader, output)), pipe


class _Process:
    def __init__(
        self, proc: asyncio.subprocess.Process, reader: asyncio.Task, pipe: Any = None
    ) -> None:
        self.proc = proc
        self.reader = reader
        self.pipe = pipe  # the output pipe on Linux, kept open across a hand-over

    def pid(self) -> int | None:
        return self.proc.pid

    def fd(self) -> int | None:
        return self.pipe.fileno() if self.pipe is not None and not self.pipe.closed else None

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


class Adopted:
    """A worker started by this process before it replaced its code (`exec`, D82): still its
    child, its output pipe handed over by number."""

    def __init__(self, pid: int, reader: asyncio.Task, pipe: Any) -> None:
        self._pid = pid
        self.reader = reader
        self.pipe = pipe
        self._code: int | None = None  # its exit code, once it was taken

    @classmethod
    async def take(cls, pid: int, fd: int, output: Status) -> Adopted:
        reader, pipe = await _read_fd(fd, output)
        return cls(pid, reader, pipe)

    def pid(self) -> int | None:
        return self._pid

    def fd(self) -> int | None:
        return self.pipe.fileno() if not self.pipe.closed else None

    async def wait(self) -> int:
        """Its exit code. Asked again and again instead of waiting in a thread: a thread for each
        adopted worker would use up the pool, and an end would then go unnoticed (D159)."""
        while self._code is None:
            try:
                pid, status = os.waitpid(self._pid, os.WNOHANG)
            except ChildProcessError:
                self._code = -1  # not this process's child: it ended and was taken before
            else:
                if pid:
                    self._code = os.waitstatus_to_exitcode(status)
                else:
                    await asyncio.sleep(END_CHECK_S)
        with contextlib.suppress(Exception):
            await self.reader
        return self._code

    def _signal(self, number: int) -> None:
        if self._code is None:  # once taken, its number may belong to another process
            with contextlib.suppress(ProcessLookupError):
                os.kill(self._pid, number)

    def terminate(self) -> None:
        self._signal(signal.SIGTERM)

    def kill(self) -> None:
        self._signal(signal.SIGKILL)


class LocalLauncher:
    """A worker as a child process of the supervisor.

    With `uid_base` (a server, D81) each worker runs under its trader's own user and group, with no
    capability, in folders made its own first (`isolation.py`); without it (a PC, the tests) under
    the supervisor's user. With `releases` (Docker, D82) a worker runs the code of the release it
    is started with, `releases/<name>`."""

    def __init__(
        self,
        command: list[str] | None = None,
        uid_base: int | None = None,
        releases: Path | None = None,
    ) -> None:
        self.command = command or [sys.executable, "-m", "blackbox", "worker"]
        self.uid_base = uid_base
        self.releases = Path(releases) if releases is not None else None

    async def start(
        self,
        user_id: int,
        env: str,
        key: str,
        folder: Path,
        output: Status,
        inputs: Path | None = None,
        release: str | None = None,
        place: int = 0,
    ) -> Handle:
        environ = {name: os.environ[name] for name in PASS_ENV if name in os.environ}
        environ["PYTHONUNBUFFERED"] = "1"
        if self.releases is not None and release is not None:
            environ["PYTHONPATH"] = str(self.releases / release)
        extra = ["--inputs-dir", str(inputs)] if inputs is not None else []
        options: dict[str, Any] = {}
        if self.uid_base is not None:
            if user_id in isolation.PROBES:
                raise isolation.IsolationError(f"trader {user_id} is reserved for the check")
            uid, gid = isolation.prepare(self.uid_base, user_id, folder, inputs)
            options = isolation.spawn_options(uid, gid)
            options["cwd"] = str(folder)
        own_pipe = os.name == "posix"
        if own_pipe:
            read_fd, write_fd = os.pipe()
            options["stdout"] = write_fd
            options["stderr"] = write_fd
        else:
            options["stdout"] = asyncio.subprocess.PIPE
            options["stderr"] = asyncio.subprocess.STDOUT
        try:
            proc = await asyncio.create_subprocess_exec(
                *self.command,
                "--data-dir",
                str(folder),
                *extra,
                stdin=asyncio.subprocess.PIPE,
                env=environ,
                **options,
            )
        except BaseException:
            if own_pipe:
                os.close(read_fd)
            raise
        finally:
            if own_pipe:
                os.close(write_fd)
        assert proc.stdin is not None
        unread = own_pipe  # `read_fd` is still this function's to close
        try:
            try:
                proc.stdin.write(worker_input(env, key, place))
                await proc.stdin.drain()
            except (BrokenPipeError, ConnectionResetError):
                pass  # it ended at once; its exit code tells why
            finally:
                proc.stdin.close()
            if own_pipe:
                unread = False
                reader, pipe = await _read_fd(read_fd, output)
                return _Process(proc, reader, pipe)
        except BaseException:  # also when stopped during the start: nobody would read or stop it
            if unread:
                os.close(read_fd)
            with contextlib.suppress(ProcessLookupError):
                proc.kill()
            await proc.wait()
            raise
        assert proc.stdout is not None
        return _Process(proc, asyncio.create_task(_reader(proc.stdout, output)))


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
    release: str | None = None  # the code it runs (D82)
    positions: int | None = None  # open positions it last reported; None: not known yet
    place: int = 0  # its turn to close a day (D131)
    # whether the account stream reaches it and since when (D132); None: a worker of a release that
    # does not say
    recording: bool | None = False
    changed_ms: int = 0
    told_to_stop: Handle | None = None  # over its memory: asked to end at the look before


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
        # the release a worker starts with, and the move of running ones to it (D82)
        self.target: str | None = None
        self.deadline_ms: int | None = None  # moved even with an open position from then on
        self.urgent = False  # moved at once, whatever their positions
        # what a change of a trader's key or worker waits for: the supervisor's lock of the trader
        self.lock_of: Callable[[int], Any] = lambda _user_id: contextlib.nullcontext()
        self.has_key: Callable[[int], bool] = lambda _user_id: True  # the supervisor's `has`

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
            "recording": w.recording,
            "changed_ms": w.changed_ms,
        }

    def _set(self, w: Worker, state: str) -> None:
        w.state = state
        w.since_ms = int(self.clock() * 1000)
        if state != RUNNING:  # a started worker records once the firm's stream reaches it
            self._recording(w, False)

    def _recording(self, w: Worker, on: bool, since_ms: int | None = None) -> None:
        """Note a change; an interruption keeps its beginning over the worker's restarts."""
        now_ms = int(self.clock() * 1000)
        if w.recording is not on or not w.changed_ms:
            w.recording = on
            w.changed_ms = now_ms if since_ms is None else min(since_ms, now_ms)

    # ---- starting and stopping

    async def start_all(self, user_ids: list[int]) -> None:
        """Every stored key at the start of the supervisor, a pause between them. A key may be
        removed before its turn: each one waits for a change under way and is looked at again."""
        for n, user_id in enumerate(sorted(user_ids)):
            if n:
                await self.sleep(self.start_gap_s)
            async with self.lock_of(user_id):
                if self.has_key(user_id):
                    self.start(user_id)

    def start(self, user_id: int) -> None:
        w = self.workers.get(user_id)
        if w is not None and w.task is not None and not w.task.done():
            return
        w = Worker(user_id, place=self._free_place())
        self._set(w, STARTING)
        self.workers[user_id] = w
        w.task = asyncio.create_task(self._run(w), name=f"worker-{user_id}")

    def _free_place(self) -> int:
        """The first turn to close a day that no other trader has (D131)."""
        taken = {w.place for w in self.workers.values()}
        return next(n for n in range(len(taken) + 1) if n not in taken)

    async def adopt(self, state: dict[str, Any]) -> None:
        """A worker still running from before the supervisor replaced its code (D82)."""
        user_id = int(state["uid"])
        w = Worker(user_id)
        handle = await Adopted.take(int(state["pid"]), int(state["fd"]), self._output(w))
        w.handle = handle
        w.state = RUNNING
        w.since_ms = int(state.get("since_ms") or self.clock() * 1000)
        w.starts = int(state.get("starts") or 1)
        w.release = state.get("release")
        positions = state.get("positions")
        w.positions = positions if isinstance(positions, int) else None
        place = state.get("place")
        w.place = place if isinstance(place, int) else self._free_place()
        recording = state.get("recording")
        w.recording = recording if isinstance(recording, bool) else None
        w.changed_ms = int(state.get("changed_ms") or 0)
        self.workers[user_id] = w
        w.task = asyncio.create_task(self._run(w, adopted=handle), name=f"worker-{user_id}")

    def handoff(self) -> list[dict[str, Any]]:
        """What a new supervisor needs to adopt the running workers: no key, no secret."""
        out = []
        for w in self.workers.values():
            if w.handle is None or w.stopping:
                continue
            pid, fd = w.handle.pid(), w.handle.fd()
            if pid is None or fd is None:
                continue
            os.set_inheritable(fd, True)
            out.append(
                {
                    "uid": w.user_id,
                    "pid": pid,
                    "fd": fd,
                    "since_ms": w.since_ms,
                    "starts": w.starts,
                    "release": w.release,
                    "positions": w.positions,
                    "place": w.place,
                    "recording": w.recording,
                    "changed_ms": w.changed_ms,
                }
            )
        return out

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

    async def _run(self, w: Worker, adopted: Handle | None = None) -> None:
        uid = w.user_id
        failures = 0
        if adopted is not None:  # running already: wait for its end, then as usual
            code = await adopted.wait()
            w.handle = None
            if w.stopping or not await self._after(w, code, 0):
                return
        while not w.stopping:
            try:
                env, key = self.open_key(uid)
            except Exception as exc:  # a missing or damaged file: nothing to start with
                self._set(w, FAILED)
                self.status(f"trader {uid}: the key does not open ({type(exc).__name__})")
                return
            folder = self.folder(uid)
            self._set(w, STARTING)
            w.starts += 1
            started = self.clock()
            try:
                folder.mkdir(parents=True, exist_ok=True)
                if os.name == "posix":
                    os.chmod(folder, 0o750)
                inputs = self.inputs_dir / str(uid) if self.inputs_dir is not None else None
                release = self.target
                w.release, w.positions = release, None
                w.handle = await self.launcher.start(
                    uid, env, key, folder, self._output(w), inputs, release, w.place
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
            failures = 0 if self.clock() - started >= STABLE_S else failures + 1
            if not await self._after(w, code, failures):
                return

    async def _after(self, w: Worker, code: int | None, failures: int) -> bool:
        """After a worker ended: False when it is not started again."""
        uid = w.user_id
        if code == EXIT_KEY_REFUSED:
            self._set(w, REFUSED)
            self.status(f"trader {uid}: the firm refused the key; recording stopped")
            return False
        if code == EXIT_SETTINGS:
            self._set(w, FAILED)
            self.status(f"trader {uid}: the worker cannot run with its settings; stopped")
            return False
        delay = min(RETRY_FIRST_S * 2 ** max(failures - 1, 0), RETRY_MAX_S)
        self._set(w, WAITING)
        self.status(f"trader {uid}: the worker ended (code {code}); again in {delay:.0f} s")
        await self.sleep(delay)
        return True

    def _output(self, w: Worker) -> Status:
        def line(text: str) -> None:
            found = POSITIONS.search(text)
            if found:
                w.positions = int(found.group(1))
            stream = STREAM.search(text)
            if stream:
                down = stream.group(1)
                self._recording(w, down is None, int(down) if down else None)
            self.status(f"trader {w.user_id}: {text}")

        return line

    # ---- moving to a new release (D82)

    def move_to(self, release: str, deadline_ms: int, urgent: bool = False) -> int:
        """Workers start with `release` from now on; running ones move when their trader has no
        open position, all of them at `deadline_ms`, or at once when urgent. Returns how many
        are to move."""
        self.target = release
        self.deadline_ms = deadline_ms
        self.urgent = urgent
        return len(self.behind())

    def behind(self) -> list[Worker]:
        return [
            w
            for w in self.workers.values()
            if w.handle is not None and not w.stopping and w.release != self.target
        ]

    async def move_one(self) -> int | None:
        """Restart one worker that runs an older release, when it may move; returns its trader."""
        now_ms = int(self.clock() * 1000)
        late = self.deadline_ms is not None and now_ms >= self.deadline_ms
        for w in sorted(self.behind(), key=lambda w: w.user_id):
            if w.state != RUNNING:
                continue
            if self.urgent or late or w.positions == 0:
                why = (
                    "at once"
                    if self.urgent
                    else "deadline reached, a trade open over the restart is flagged"
                    if late and w.positions != 0
                    else "no open position"
                )
                async with self.lock_of(w.user_id):
                    if self.workers.get(w.user_id) is not w or w.stopping:
                        continue  # its key was removed or changed while this waited
                    self.status(f"trader {w.user_id}: moves to release {self.target} ({why})")
                    await self.restart(w.user_id)
                return w.user_id
        if not self.behind():
            self.urgent = False
        return None

    async def watch_moves(self) -> None:
        while True:
            await self.sleep(MOVE_CHECK_S)
            if self.target is not None and await self.move_one() is not None:
                await self.sleep(self.start_gap_s)

    # ---- memory

    def check_memory(self) -> None:
        """Note each worker's memory; stop one above the limit (it starts again after a pause)."""
        for w in list(self.workers.values()):
            if w.handle is None:
                continue
            w.memory_mb = self.memory_of(w.handle.pid())
            if self.memory_mb and w.memory_mb is not None and w.memory_mb > self.memory_mb:
                if w.told_to_stop is w.handle:  # half a minute later it still runs
                    self.status(f"trader {w.user_id}: the worker did not stop, killed")
                    w.handle.kill()
                    continue
                self.status(
                    f"trader {w.user_id}: the worker uses {w.memory_mb:.0f} MB, over "
                    f"{self.memory_mb} MB; restarted"
                )
                w.told_to_stop = w.handle
                w.handle.terminate()

    async def watch_memory(self) -> None:
        while True:
            await self.sleep(MEMORY_CHECK_S)
            self.check_memory()
