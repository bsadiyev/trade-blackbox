"""Updates that do not stop recording (D82): releases, the move of each worker, the hand-over."""

from __future__ import annotations

import asyncio
import json
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest

pytest.importorskip("nacl")

from nacl.public import PrivateKey  # noqa: E402
from test_workers import FakeLauncher, put, settle  # noqa: E402

from blackbox.days import trading_day  # noqa: E402
from blackbox.site import releases as rel  # noqa: E402
from blackbox.site.supervisor import Supervisor  # noqa: E402
from blackbox.site.workers import RUNNING, Workers  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "python" / "src"
A, B = "0.4.0-aaaaaaaaaaaa", "0.4.0-bbbbbbbbbbbb"
PY = f"{sys.version_info[0]}.{sys.version_info[1]}"


def release(root: Path, name: str, python: str = PY) -> Path:
    path = root / name
    path.mkdir(parents=True)
    (path / "PYTHON").write_text(python + "\n")
    return path


# ---- the volume of releases


def test_the_current_release_is_named_and_must_exist(tmp_path):
    assert rel.current(tmp_path) is None
    (tmp_path / "current").write_text(A + "\n")
    assert rel.current(tmp_path) is None  # named, not installed
    release(tmp_path, A)
    assert rel.current(tmp_path) == A
    (tmp_path / "current").write_text("../etc\n")
    assert rel.current(tmp_path) is None


def test_a_process_knows_its_release_from_its_path(tmp_path):
    assert rel.of_path(tmp_path, str(tmp_path / A)) == A
    assert rel.of_path(tmp_path, str(tmp_path / "x" / A)) is None
    assert rel.of_path(None, str(tmp_path / A)) is None
    assert rel.of_path(tmp_path, "") is None


def test_a_release_for_another_python_does_not_fit(tmp_path):
    release(tmp_path, A)
    release(tmp_path, B, python="2.7")
    assert rel.fits(tmp_path, A) and not rel.fits(tmp_path, B)


def test_workers_wait_at_most_until_the_next_new_york_midnight():
    now = int(time.time() * 1000)
    deadline = rel.next_midnight_ms(now)
    assert 0 < deadline - now <= 25 * 3600 * 1000
    assert trading_day(deadline) > trading_day(now)
    assert trading_day(deadline - 1) == trading_day(now)


def test_releases_nothing_runs_are_removed_but_the_newest(tmp_path):
    names = [f"0.4.0-{c * 12}" for c in "abcde"]
    for n, name in enumerate(names):
        path = release(tmp_path, name)
        os.utime(path, (1000 + n, 1000 + n))
    (tmp_path / "current").write_text(names[4])
    removed = rel.prune(tmp_path, {names[4], names[1]})
    assert sorted(removed) == [names[0], names[2]]  # names[3]: the newest unused, kept
    assert sorted(p.name for p in tmp_path.iterdir() if p.is_dir()) == [
        names[1],
        names[3],
        names[4],
    ]


def test_the_release_tool_names_and_installs(tmp_path):
    code = tmp_path / "code"
    (code / "blackbox").mkdir(parents=True)
    (code / "blackbox" / "__init__.py").write_text('__version__ = "9.8.7"\n')
    tool = ROOT / "docker" / "release.py"
    out = subprocess.run([sys.executable, str(tool), "name", str(code)], capture_output=True)
    assert out.returncode == 0, out.stderr
    name = (code / "RELEASE").read_text().strip()
    assert rel.NAME.fullmatch(name) and name.startswith("9.8.7-")
    assert (code / "PYTHON").read_text().strip() == PY
    again = subprocess.run([sys.executable, str(tool), "name", str(code)], capture_output=True)
    assert again.returncode == 0 and (code / "RELEASE").read_text().strip() == name  # stable
    root = tmp_path / "releases"
    root.mkdir()
    for _ in range(2):  # every `compose up` runs it: the second time changes nothing
        done = subprocess.run(
            [sys.executable, str(tool), "install", str(code), str(root)], capture_output=True
        )
        assert done.returncode == 0, done.stderr
    assert rel.current(root) == name
    assert (root / name / "blackbox" / "__init__.py").is_file()
    assert not any(p.name.endswith(".tmp") for p in root.iterdir())


# ---- the move of each worker


def make(tmp_path):
    private = PrivateKey.generate()
    log: list[str] = []
    sup = Supervisor(private, tmp_path / "keys", ("sandbox",), status=log.append)

    async def ok(env, key):
        return "ok"

    sup.check = ok
    launcher = FakeLauncher()
    clock = [1_000_000.0]

    async def sleep(seconds):
        await asyncio.sleep(0)

    workers = Workers(
        sup.open_key,
        launcher,
        tmp_path / "traders",
        status=log.append,
        sleep=sleep,
        clock=lambda: clock[0],
        start_gap_s=0,
    )
    workers.target = A
    sup.workers = workers
    sup.releases = tmp_path / "releases"
    sup.release = A
    return sup, workers, launcher, log, clock


def test_a_worker_reports_its_open_positions(tmp_path):
    async def go():
        sup, workers, launcher, log, _ = make(tmp_path)
        await sup.handle(put(sup, 7))
        await settle()
        assert workers.workers[7].positions is None  # not known until it says
        launcher.outputs[0]("12:00:00 open positions: 2")
        assert workers.workers[7].positions == 2
        assert launcher.releases == [A]
        await workers.stop_all()

    asyncio.run(go())


def test_each_worker_moves_when_its_trader_is_flat(tmp_path):
    async def go():
        sup, workers, launcher, log, clock = make(tmp_path)
        for uid in (7, 8):
            await sup.handle(put(sup, uid))
        await settle()
        launcher.outputs[0]("open positions: 1")  # trader 7 holds a position
        launcher.outputs[1]("open positions: 0")
        deadline = int(clock[0] * 1000) + 3_600_000
        assert workers.move_to(B, deadline) == 2
        assert await workers.move_one() == 8  # flat: moves
        await settle()
        assert workers.workers[8].release == B and launcher.releases[-1] == B
        assert await workers.move_one() is None  # 7 waits for its position
        assert workers.workers[7].release == A
        launcher.outputs[0]("open positions: 0")
        assert await workers.move_one() == 7
        await settle()
        assert {w.release for w in workers.workers.values()} == {B}
        assert any("moves to release" in line and "no open position" in line for line in log)
        await workers.stop_all()

    asyncio.run(go())


def test_at_the_deadline_a_worker_moves_with_its_position(tmp_path):
    async def go():
        sup, workers, launcher, log, clock = make(tmp_path)
        await sup.handle(put(sup, 7))
        await settle()
        launcher.outputs[0]("open positions: 1")
        workers.move_to(B, int(clock[0] * 1000) + 1000)
        assert await workers.move_one() is None
        clock[0] += 2
        assert await workers.move_one() == 7
        assert any("deadline reached" in line for line in log)
        await workers.stop_all()

    asyncio.run(go())


def test_an_urgent_update_moves_every_worker_at_once(tmp_path):
    async def go():
        sup, workers, launcher, log, clock = make(tmp_path)
        await sup.handle(put(sup, 7))
        await settle()  # positions unknown
        workers.move_to(B, int(clock[0] * 1000) + 3_600_000, urgent=True)
        assert await workers.move_one() == 7
        await settle()
        assert await workers.move_one() is None and not workers.urgent
        await workers.stop_all()

    asyncio.run(go())


def test_a_worker_that_crashes_comes_back_on_the_new_release(tmp_path):
    async def go():
        sup, workers, launcher, log, clock = make(tmp_path)
        await sup.handle(put(sup, 7))
        await settle()
        launcher.outputs[0]("open positions: 1")
        workers.move_to(B, int(clock[0] * 1000) + 3_600_000)
        launcher.handles[0].end(1)
        await settle()
        assert launcher.releases == [A, B] and workers.workers[7].state == RUNNING
        await workers.stop_all()

    asyncio.run(go())


# ---- the control socket


def test_upgrade_names_the_release_and_the_workers_to_move(tmp_path):
    async def go():
        sup, workers, launcher, log, _ = make(tmp_path)
        root = sup.releases
        release(root, A)
        release(root, B)
        await sup.handle(put(sup, 7))
        await settle()
        state = await sup.control({"op": "state"})
        assert state["ok"] and state["release"] == A
        assert state["workers"][0]["uid"] == 7 and state["unknown"] == 1
        (root / "current").write_text(B)
        answer = await sup.control({"op": "upgrade"})
        assert answer == {
            "ok": True,
            "release": B,
            "supervisor_moves": True,
            "workers_to_move": 1,
        }
        assert workers.target == B and not workers.urgent
        assert workers.deadline_ms == rel.next_midnight_ms(int(workers.clock() * 1000))
        await workers.stop_all()

    asyncio.run(go())


def test_upgrade_refuses_what_it_cannot_run(tmp_path):
    async def go():
        sup, workers, *_ = make(tmp_path)
        sup.releases.mkdir()
        assert (await sup.control({"op": "upgrade"}))["reason"] == "no current release"
        release(sup.releases, B, python="2.7")
        (sup.releases / "current").write_text(B)
        assert "another Python" in (await sup.control({"op": "upgrade"}))["reason"]
        assert workers.target == A
        assert (await sup.control({"op": "drop", "uid": 7}))["ok"] is False  # not here
        assert (await sup.control("x"))["ok"] is False

    asyncio.run(go())


def test_the_website_socket_has_no_control_requests(tmp_path):
    async def go():
        sup, *_ = make(tmp_path)
        for op in ("upgrade", "state"):
            assert (await sup.handle({"op": op, "uid": 1}))["ok"] is False

    asyncio.run(go())


# ---- the hand-over: a real process replaces its code and keeps its worker

FAKE_WORKER = """
import sys, time
sys.stdin.readline()
n = 1
while True:  # never flat; a growing number shows its output is still read
    print(f"open positions: {n}", flush=True)
    n += 1
    time.sleep(0.2)
"""

RUNNER = """
import sys
from blackbox import __main__ as cli
from blackbox.site import workers
original = workers.LocalLauncher.__init__
def init(self, command=None, uid_base=None, releases=None):
    original(self, [sys.executable, "-c", FAKE], uid_base, releases)
workers.LocalLauncher.__init__ = init
sys.exit(cli.main(sys.argv[1:]))
"""


def ask(path: Path, request: dict) -> dict:
    with socket.socket(socket.AF_UNIX) as s:
        s.settimeout(10)
        s.connect(str(path))
        s.sendall(json.dumps(request).encode() + b"\n")
        return json.loads(s.makefile("rb").readline())


def wait_for(check, timeout=20.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        try:
            found = check()
        except (OSError, ValueError):
            found = None
        if found:
            return found
        time.sleep(0.2)
    raise AssertionError("timed out")


@pytest.mark.skipif(sys.platform == "win32", reason="the hand-over is for Linux servers")
def test_the_supervisor_moves_to_a_new_release_and_keeps_its_worker(tmp_path):
    import signal

    from blackbox.site.keys import keygen, load_public, seal

    base = Path(f"/tmp/bbx-{os.getpid()}")  # socket paths stay short
    base.mkdir()
    try:
        private, public = keygen(base / "pair")
        keys = base / "keys"
        keys.mkdir()
        sealed = seal(load_public(public), 7, "sandbox", "fp_test_" + "c3" * 20)
        (keys / "7.sealed").write_bytes(sealed)
        root = base / "rel"
        for name in (A, B):
            release(root, name)
            (root / name / "blackbox").symlink_to(SRC / "blackbox")
        (root / "current").write_text(A)
        runner = base / "runner.py"
        runner.write_text(f"FAKE = {FAKE_WORKER!r}\n" + RUNNER)
        control = base / "ctl.sock"
        env = {
            **os.environ,
            "PYTHONPATH": str(root / A),
            "BLACKBOX_RELEASES": str(root),
            "BLACKBOX_KEYS": "sandbox",
            "BLACKBOX_SUPERVISOR": str(base / "sup.sock"),
        }
        args = [
            sys.executable,
            str(runner),
            "supervisor",
            "--private-key",
            str(private),
            "--keys-dir",
            str(keys),
            "--traders-dir",
            str(base / "traders"),
            "--control",
            str(control),
        ]
        proc = subprocess.Popen(
            args, env=env, cwd=base, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True
        )
        try:
            first = wait_for(
                lambda: (
                    (s := ask(control, {"op": "state"}))["workers"]
                    and s["workers"][0]["positions"]
                    and s
                )
            )
            pid = first["workers"][0]["pid"]
            assert first["release"] == A and first["workers"][0]["release"] == A
            (root / "current").write_text(B)
            answer = ask(control, {"op": "upgrade"})
            assert answer["supervisor_moves"] is True and answer["workers_to_move"] == 1
            after = wait_for(lambda: (s := ask(control, {"op": "state"}))["release"] == B and s)
            row = after["workers"][0]
            assert row["pid"] == pid  # the same worker, never stopped
            assert row["release"] == A and row["positions"] >= 1  # waits for its position
            seen = row["positions"]
            # the new code reads the worker's output: its number keeps growing
            wait_for(lambda: ask(control, {"op": "state"})["workers"][0]["positions"] > seen + 2)
            assert after["target"] == B
            assert ask(Path(env["BLACKBOX_SUPERVISOR"]), {"op": "ping"})["ok"]  # same socket
            assert proc.poll() is None
        finally:
            proc.send_signal(signal.SIGTERM)
            out, _ = proc.communicate(timeout=30)
        assert f"now on release {B}; 1 workers go on" in out
        assert "1 running workers taken over" in out
        with pytest.raises(ProcessLookupError):
            os.kill(pid, 0)  # stopped with the supervisor
    finally:
        subprocess.run(["rm", "-rf", str(base)], check=False)


def test_the_worker_says_its_open_positions_when_they_change(tmp_path):
    from blackbox.prices import Prices

    lines: list[str] = []
    prices = Prices(tmp_path, stream=None, status=lines.append)
    prices.tell_positions()
    assert lines == []  # not known before the logs are read

    class Builder:
        open: dict = {}
        batch: list = []

    prices.builder = Builder()
    prices.tell_positions()
    prices.tell_positions()
    Builder.open = {"a": 1}
    Builder.batch = [{}]
    prices.tell_positions()  # a batch still coming in: not yet
    Builder.batch = []
    prices.tell_positions()
    assert lines == ["open positions: 0", "open positions: 1"]
