"""Workers per trader (stage H4 part B, D73): started, restarted and stopped by the supervisor."""

from __future__ import annotations

import asyncio
import base64
import io
import json
import os
import signal
import sys
from pathlib import Path

import pytest

pytest.importorskip("nacl")

from nacl.public import PrivateKey  # noqa: E402

from blackbox import __main__ as cli  # noqa: E402
from blackbox.site import supervisor as supervisor_module  # noqa: E402
from blackbox.site import workers as workers_module  # noqa: E402
from blackbox.site.keys import seal  # noqa: E402
from blackbox.site.supervisor import Supervisor  # noqa: E402
from blackbox.site.workers import (  # noqa: E402
    FAILED,
    REFUSED,
    RUNNING,
    WAITING,
    Adopted,
    LocalLauncher,
    Workers,
    worker_input,
)

KEY = "fp_test_" + "a1" * 20
KEY2 = "fp_test_" + "b2" * 20


async def fake_check(env: str, key: str) -> str:
    return "ok"


class FakeHandle:
    def __init__(self, user_id: int) -> None:
        self.user_id = user_id
        self.done: asyncio.Future[int] = asyncio.get_running_loop().create_future()
        self.terminated = False

    def pid(self) -> int:
        return 1000 + self.user_id

    def fd(self) -> int | None:
        return None

    async def wait(self) -> int:
        return await asyncio.shield(self.done)

    def end(self, code: int) -> None:
        if not self.done.done():
            self.done.set_result(code)

    def terminate(self) -> None:
        self.terminated = True
        self.end(0)

    def kill(self) -> None:
        self.end(-9)


class FakeLauncher:
    def __init__(self) -> None:
        self.started: list[tuple[int, str, str, Path]] = []
        self.handles: list[FakeHandle] = []
        self.inputs: list[Path | None] = []
        self.releases: list[str | None] = []
        self.places: list[tuple[int, int]] = []
        self.outputs: list = []

    async def start(self, user_id, env, key, folder, output, inputs=None, release=None, place=0):
        self.started.append((user_id, env, key, folder))
        self.places.append((user_id, place))
        self.inputs.append(inputs)
        self.releases.append(release)
        self.outputs.append(output)
        output("hello")
        handle = FakeHandle(user_id)
        self.handles.append(handle)
        return handle


class Clock:
    def __init__(self) -> None:
        self.t = 1_000_000.0

    def __call__(self) -> float:
        return self.t


def make(tmp_path, **kw):
    private = PrivateKey.generate()
    log: list[str] = []
    sup = Supervisor(private, tmp_path / "keys", ("sandbox",), check=fake_check, status=log.append)
    launcher = FakeLauncher()
    sleeps: list[float] = []

    async def sleep(seconds: float) -> None:
        sleeps.append(seconds)
        await asyncio.sleep(0)

    workers = Workers(
        sup.open_key,
        launcher,
        tmp_path / "traders",
        status=log.append,
        sleep=sleep,
        clock=kw.pop("clock", Clock()),
        **kw,
    )
    sup.workers = workers
    return sup, workers, launcher, log, sleeps


def put(sup: Supervisor, uid: int, key: str = KEY) -> dict:
    sealed = base64.b64encode(seal(sup._private.public_key, uid, "sandbox", key)).decode()
    return {"op": "put", "uid": uid, "env": "sandbox", "sealed": sealed}


async def settle() -> None:
    for _ in range(20):
        await asyncio.sleep(0)


def test_a_new_key_starts_a_worker_in_the_traders_own_folder(tmp_path):
    async def go():
        sup, workers, launcher, log, _ = make(tmp_path)
        assert await sup.handle(put(sup, 7)) == {"ok": True}
        await settle()
        assert launcher.started == [(7, "sandbox", KEY, tmp_path / "traders" / "7")]
        assert (tmp_path / "traders" / "7").is_dir()
        status = await sup.handle({"op": "status", "uid": 7})
        assert status["ok"] and status["key"] and status["worker"]["state"] == RUNNING
        assert (await sup.handle({"op": "ping"}))["recording"] == 1
        assert "trader 7: hello" in log
        assert not any(KEY in line for line in log)  # the key never reaches the log
        assert KEY not in json.dumps(status)
        await workers.stop_all()

    asyncio.run(go())


def test_a_trader_without_a_key_has_no_worker(tmp_path):
    async def go():
        sup, *_ = make(tmp_path)
        assert await sup.handle({"op": "status", "uid": 3}) == {
            "ok": True,
            "key": False,
            "worker": None,
        }

    asyncio.run(go())


def test_drop_stops_the_worker_and_keeps_the_data(tmp_path):
    async def go():
        sup, workers, launcher, *_ = make(tmp_path)
        await sup.handle(put(sup, 7))
        await settle()
        (tmp_path / "traders" / "7" / "events_2026-12-14.jsonl").write_text("{}\n")
        assert await sup.handle({"op": "drop", "uid": 7}) == {"ok": True, "had": True}
        assert launcher.handles[0].terminated
        assert workers.describe(7) is None
        assert (tmp_path / "traders" / "7" / "events_2026-12-14.jsonl").exists()

    asyncio.run(go())


def test_a_new_key_restarts_the_worker(tmp_path):
    async def go():
        sup, workers, launcher, *_ = make(tmp_path)
        await sup.handle(put(sup, 7))
        await settle()
        await sup.handle(put(sup, 7, KEY2))
        await settle()
        assert launcher.handles[0].terminated
        assert [s[2] for s in launcher.started] == [KEY, KEY2]
        assert workers.describe(7)["state"] == RUNNING
        await workers.stop_all()

    asyncio.run(go())


def test_a_crashed_worker_starts_again_after_a_growing_pause(tmp_path):
    async def go():
        sup, workers, launcher, log, sleeps = make(tmp_path)
        await sup.handle(put(sup, 7))
        await settle()
        for n in range(3):
            launcher.handles[n].end(1)
            await settle()
        assert len(launcher.started) == 4
        assert sleeps[:3] == [5.0, 10.0, 20.0]
        assert any("ended (code 1); again in 5 s" in line for line in log)
        await workers.stop_all()

    asyncio.run(go())


def test_a_worker_that_ran_long_starts_again_after_the_first_pause(tmp_path):
    async def go():
        clock = Clock()
        sup, workers, launcher, _, sleeps = make(tmp_path, clock=clock)
        await sup.handle(put(sup, 7))
        await settle()
        launcher.handles[0].end(1)
        await settle()
        clock.t += 3600
        launcher.handles[1].end(1)
        await settle()
        assert sleeps[:2] == [5.0, 5.0]
        await workers.stop_all()

    asyncio.run(go())


def test_a_refused_key_stops_without_retries(tmp_path):
    async def go():
        sup, workers, launcher, log, sleeps = make(tmp_path)
        await sup.handle(put(sup, 7))
        await settle()
        launcher.handles[0].end(3)
        await settle()
        assert workers.describe(7)["state"] == REFUSED
        assert len(launcher.started) == 1 and sleeps == []
        assert (await sup.handle({"op": "status", "uid": 7}))["worker"]["state"] == REFUSED
        # a new key starts it again
        await sup.handle(put(sup, 7, KEY2))
        await settle()
        assert workers.describe(7)["state"] == RUNNING
        await workers.stop_all()

    asyncio.run(go())


def test_a_worker_that_cannot_run_with_its_settings_is_not_restarted(tmp_path):
    async def go():
        sup, workers, launcher, *_ = make(tmp_path)
        await sup.handle(put(sup, 7))
        await settle()
        launcher.handles[0].end(2)
        await settle()
        assert workers.describe(7)["state"] == FAILED
        assert len(launcher.started) == 1

    asyncio.run(go())


def test_two_traders_two_workers_two_folders(tmp_path):
    async def go():
        sup, workers, launcher, *_ = make(tmp_path)
        await sup.handle(put(sup, 7))
        await sup.handle(put(sup, 8, KEY2))
        await settle()
        assert {(s[0], s[2], s[3].name) for s in launcher.started} == {
            (7, KEY, "7"),
            (8, KEY2, "8"),
        }
        launcher.handles[0].end(3)  # one trader's refused key touches nobody else
        await settle()
        assert workers.describe(7)["state"] == REFUSED
        assert workers.describe(8)["state"] == RUNNING
        await sup.handle({"op": "drop", "uid": 8})
        assert workers.describe(7)["state"] == REFUSED
        await workers.stop_all()

    asyncio.run(go())


def test_the_server_takes_no_more_keys_than_its_limit(tmp_path):
    async def go():
        sup, workers, *_ = make(tmp_path, max_workers=1)
        assert await sup.handle(put(sup, 7)) == {"ok": True}
        assert await sup.handle(put(sup, 8)) == {"ok": False, "reason": "full"}
        assert await sup.handle(put(sup, 7, KEY2)) == {"ok": True}  # a new key of the same trader
        await workers.stop_all()

    asyncio.run(go())


def slow_check(sup: Supervisor) -> asyncio.Event:
    """The firm answers when the event is set."""
    go_on = asyncio.Event()

    async def check(_env: str, _key: str) -> str:
        await go_on.wait()
        return "ok"

    sup.check = check
    return go_on


def test_a_key_dropped_during_its_check_does_not_come_back(tmp_path):
    async def go():
        sup, workers, launcher, *_ = make(tmp_path)
        go_on = slow_check(sup)
        taking = asyncio.create_task(sup.handle(put(sup, 7)))
        await settle()
        dropping = asyncio.create_task(sup.handle({"op": "drop", "uid": 7}))
        await settle()
        # another trader does not wait for this one
        assert (await sup.handle({"op": "drop", "uid": 8}))["ok"]
        go_on.set()
        assert await taking == {"ok": True}
        assert await dropping == {"ok": True, "had": True}
        await settle()
        assert not sup.has(7) and workers.describe(7) is None
        assert not list((tmp_path / "keys").iterdir())
        assert len(sup._locks) == 0  # none is kept once nobody asks

    asyncio.run(go())


def test_two_keys_checked_at_once_take_one_last_place(tmp_path):
    async def go():
        sup, workers, *_ = make(tmp_path, max_workers=1)
        go_on = slow_check(sup)
        both = [asyncio.create_task(sup.handle(put(sup, uid))) for uid in (7, 8)]
        await settle()
        go_on.set()
        answers = await asyncio.gather(*both)
        assert sorted(a["ok"] for a in answers) == [False, True]
        assert {"ok": False, "reason": "full"} in answers and sup.count() == 1
        await workers.stop_all()

    asyncio.run(go())


def test_a_connection_that_asks_nothing_is_closed(tmp_path, monkeypatch):
    monkeypatch.setattr(supervisor_module, "CLIENT_TIMEOUT_S", 0.05)

    async def go():
        sup, *_ = make(tmp_path)
        server = await asyncio.start_server(sup._client, "127.0.0.1", 0)
        async with server:
            reader, writer = await asyncio.open_connection(*server.sockets[0].getsockname())
            try:
                assert await asyncio.wait_for(reader.read(), 5) == b""
            finally:
                writer.close()

    asyncio.run(go())


class Children:
    """The system's side of adopted workers: an exit code is taken once."""

    def __init__(self, monkeypatch) -> None:
        self.ended: dict[int, int] = {}
        self.signals: list[tuple[int, int]] = []
        monkeypatch.setattr(os, "WNOHANG", 1, raising=False)
        monkeypatch.setattr(signal, "SIGKILL", 9, raising=False)
        monkeypatch.setattr(os, "waitpid", self.waitpid)
        monkeypatch.setattr(os, "waitstatus_to_exitcode", lambda status: status)
        monkeypatch.setattr(os, "kill", lambda pid, number: self.signals.append((pid, number)))
        monkeypatch.setattr(workers_module, "END_CHECK_S", 0.01)

    def waitpid(self, pid: int, options: int) -> tuple[int, int]:
        assert options == os.WNOHANG, "a wait that blocks its thread"
        if self.ended.get(pid) == -1:
            raise ChildProcessError
        if pid not in self.ended:
            return 0, 0
        code, self.ended[pid] = self.ended[pid], -1
        return pid, code


async def adopted(pid: int) -> Adopted:
    async def no_output() -> None:
        return None

    return Adopted(pid, asyncio.create_task(no_output()), io.BytesIO())


def test_the_end_of_every_adopted_worker_is_noticed(monkeypatch):
    """However many there are: none waits in a thread of the pool."""
    children = Children(monkeypatch)

    async def go():
        handles = [await adopted(pid) for pid in range(100, 200)]
        waiting = [asyncio.create_task(h.wait()) for h in handles]
        await asyncio.sleep(0.05)
        assert not any(t.done() for t in waiting)
        children.ended[199] = 3
        assert await asyncio.wait_for(waiting[-1], 5) == 3
        assert not any(t.done() for t in waiting[:-1])
        children.ended.update({pid: 0 for pid in range(100, 199)})
        assert set(await asyncio.wait_for(asyncio.gather(*waiting[:-1]), 5)) == {0}

    asyncio.run(go())


def test_an_adopted_worker_tells_its_end_to_all_who_wait(monkeypatch):
    children = Children(monkeypatch)

    async def go():
        handle = await adopted(100)
        # the worker's own task and `stop` wait for it together
        both = [asyncio.create_task(handle.wait()) for _ in range(2)]
        await asyncio.sleep(0.03)
        handle.terminate()
        children.ended[100] = 5
        assert await asyncio.wait_for(asyncio.gather(*both), 5) == [5, 5]
        handle.kill()  # its number may belong to another process by now
        assert children.signals == [(100, signal.SIGTERM)]
        gone = await adopted(100)  # taken before
        assert await asyncio.wait_for(gone.wait(), 5) == -1

    asyncio.run(go())


def test_every_stored_key_starts_with_the_supervisor_a_pause_apart(tmp_path):
    async def go():
        sup, workers, launcher, _, sleeps = make(tmp_path)
        workers_off, sup.workers = sup.workers, None
        for uid in (9, 7, 8):
            await sup.handle(put(sup, uid))
        sup.workers = workers_off
        assert sup.stored() == [7, 8, 9]
        await workers.start_all(sup.stored())
        await settle()
        assert [s[0] for s in launcher.started] == [7, 8, 9]
        assert sleeps == [2.0, 2.0]
        await workers.stop_all()

    asyncio.run(go())


def test_a_key_removed_while_the_others_start_gets_no_worker(tmp_path):
    async def go():
        sup, workers, launcher, _, _ = make(tmp_path)
        workers.lock_of, workers.has_key = sup._lock, sup.has
        workers_off, sup.workers = sup.workers, None
        for uid in (7, 8):
            await sup.handle(put(sup, uid))
        sup.workers = workers_off
        workers.start(7)  # as one taken over from the supervisor before
        await settle()
        go_on, held = asyncio.Event(), launcher.handles[0]
        real = held.wait

        async def slow() -> int:
            await go_on.wait()
            return await real()

        held.wait = slow
        drop = asyncio.create_task(sup.handle({"op": "drop", "uid": 7}))
        await settle()
        starting = asyncio.create_task(workers.start_all([7, 8]))
        await settle()
        go_on.set()
        assert (await drop)["had"]
        await starting
        await settle()
        assert [s[0] for s in launcher.started] == [7, 8]  # 7 only as before the drop
        assert list(workers.workers) == [8]
        await workers.stop_all()

    asyncio.run(go())


def test_a_worker_over_the_memory_limit_is_restarted(tmp_path):
    async def go():
        sup, workers, launcher, log, _ = make(tmp_path, memory_mb=500, memory_of=lambda pid: 800.0)
        await sup.handle(put(sup, 7))
        await settle()
        workers.check_memory()
        await settle()
        assert launcher.handles[0].terminated
        assert any("800 MB, over 500 MB" in line for line in log)
        assert workers.describe(7)["state"] in (WAITING, RUNNING)
        await workers.stop_all()

    asyncio.run(go())


def test_a_key_that_does_not_open_starts_nothing(tmp_path):
    async def go():
        sup, workers, launcher, log, _ = make(tmp_path)
        await sup.handle(put(sup, 7))
        await settle()
        await workers.stop(7)
        (tmp_path / "keys" / "7.sealed").write_bytes(b"damaged" * 20)
        workers.start(7)
        await settle()
        assert workers.describe(7)["state"] == FAILED
        assert len(launcher.started) == 1
        assert any("does not open" in line for line in log)

    asyncio.run(go())


# ---- a real process: the key on stdin only

PROBE = """
import json, os, sys
line = sys.stdin.readline()
folder = sys.argv[sys.argv.index("--data-dir") + 1]
with open(os.path.join(folder, "probe.json"), "w") as fh:
    json.dump({"stdin": line, "argv": sys.argv, "env": dict(os.environ)}, fh)
print("probe ran")
sys.exit(3)
"""


def test_the_local_launcher_hands_the_key_over_stdin_only(tmp_path, monkeypatch):
    monkeypatch.setenv("BLACKBOX_KEYS", "sandbox")
    monkeypatch.setenv("CREDENTIALS_DIRECTORY", str(tmp_path / "creds"))
    folder = tmp_path / "7"
    folder.mkdir()
    lines: list[str] = []

    async def go() -> int:
        launcher = LocalLauncher([sys.executable, "-c", PROBE])
        handle = await launcher.start(7, "sandbox", KEY, folder, lines.append, tmp_path / "in")
        return await handle.wait()

    assert asyncio.run(go()) == 3
    probe = json.loads((folder / "probe.json").read_text())
    assert probe["argv"][-2:] == ["--inputs-dir", str(tmp_path / "in")]  # the website's inputs
    assert json.loads(probe["stdin"]) == {"env": "sandbox", "key": KEY, "place": 0}
    assert KEY not in " ".join(probe["argv"])
    assert not any(KEY in v for v in probe["env"].values())
    # nothing of the supervisor's own settings reaches the worker
    assert "CREDENTIALS_DIRECTORY" not in probe["env"] and "BLACKBOX_KEYS" not in probe["env"]
    assert lines == ["probe ran"]


def test_a_worker_stopped_during_its_start_does_not_go_on(tmp_path, monkeypatch):
    real, made = asyncio.create_subprocess_exec, []

    async def spawn(*args, **kw):
        made.append(await real(*args, **kw))
        return made[-1]

    async def go() -> None:
        reached = asyncio.Event()

        async def stuck(_self) -> None:
            reached.set()
            await asyncio.sleep(60)

        monkeypatch.setattr(asyncio, "create_subprocess_exec", spawn)
        monkeypatch.setattr(asyncio.StreamWriter, "drain", stuck)
        launcher = LocalLauncher([sys.executable, "-c", "import time; time.sleep(60)"])
        start = asyncio.create_task(launcher.start(7, "sandbox", KEY, tmp_path, print))
        await asyncio.wait_for(reached.wait(), 20)
        start.cancel()
        with pytest.raises(asyncio.CancelledError):
            await start
        assert made[0].returncode is not None

    asyncio.run(go())


# ---- the turn to close a day (D131)


def test_each_worker_has_a_turn_of_its_own_to_close_the_day(tmp_path):
    async def go():
        sup, workers, launcher, _, _ = make(tmp_path)
        for uid in (7, 3, 9):
            assert await sup.handle(put(sup, uid)) == {"ok": True}
        await settle()
        assert launcher.places == [(7, 0), (3, 1), (9, 2)]
        assert await workers.stop(3)
        await sup.handle(put(sup, 12))  # the turn of the one that left
        await sup.handle(put(sup, 13))
        await settle()
        assert launcher.places[3:] == [(12, 1), (13, 3)]
        launcher.handles[2].end(1)  # started again by itself: the same turn
        await settle()
        assert launcher.places[5:] == [(9, 2)]
        await workers.stop_all()

    asyncio.run(go())


def test_the_turns_are_kept_when_the_supervisor_replaces_its_code(tmp_path, monkeypatch):
    async def go():
        sup, workers, _, _, _ = make(tmp_path)
        for uid in (7, 8, 9):
            await sup.handle(put(sup, uid))
        await settle()
        await workers.stop(7)
        monkeypatch.setattr(FakeHandle, "fd", lambda self: 5)
        monkeypatch.setattr("os.set_inheritable", lambda fd, on: None)
        states = workers.handoff()
        assert [(s["uid"], s["place"]) for s in states] == [(8, 1), (9, 2)]
        del states[1]["place"]  # handed over by a release before D131

        async def take(pid, fd, output):
            return FakeHandle(pid - 1000)

        monkeypatch.setattr("blackbox.site.workers.Adopted.take", take)
        _, after, launcher, _, _ = make(tmp_path / "new")
        for state in states:
            await after.adopt(state)
        assert {uid: w.place for uid, w in after.workers.items()} == {8: 1, 9: 0}
        await after.stop_all()
        await workers.stop_all()

    asyncio.run(go())


# ---- whether the firm's stream reaches it (D132)


def test_a_worker_records_from_its_first_frame_until_the_stream_is_silent(tmp_path):
    async def go():
        clock = Clock()
        sup, workers, launcher, _, _ = make(tmp_path, clock=clock)
        await sup.handle(put(sup, 7))
        await settle()

        def now() -> tuple[bool, int]:
            d = workers.describe(7)
            return d["recording"], d["changed_ms"]

        start = int(clock.t * 1000)
        clock.t += 3
        assert workers.describe(7)["state"] == RUNNING and now() == (False, start)
        launcher.outputs[0]("12:00:00 account stream: up")
        assert now() == (True, start + 3_000)
        clock.t += 1000
        launcher.outputs[0]("12:00:00 an account stream: up and running")  # not the line
        launcher.outputs[0](f"12:00:00 account stream: down since {start + 700_000}")
        assert now() == (False, start + 700_000)
        # it ends and starts again without a frame: the same interruption
        launcher.handles[0].end(1)
        await settle()
        assert len(launcher.started) == 2 and now() == (False, start + 700_000)
        launcher.outputs[1]("account stream: up")
        assert now() == (True, start + 1_003_000)
        launcher.outputs[1]("account stream: down since 99999999999999")  # never in the future
        assert now() == (False, start + 1_003_000)
        await workers.stop_all()

    asyncio.run(go())


def test_the_stream_is_known_after_the_supervisor_replaces_its_code(tmp_path, monkeypatch):
    async def go():
        sup, workers, launcher, _, _ = make(tmp_path)
        for uid in (7, 8, 9):
            await sup.handle(put(sup, uid))
        await settle()
        launcher.outputs[0]("account stream: up")
        monkeypatch.setattr(FakeHandle, "fd", lambda self: 5)
        monkeypatch.setattr("os.set_inheritable", lambda fd, on: None)
        states = workers.handoff()
        for name in ("recording", "changed_ms"):  # handed over by a release before D132
            del states[2][name]

        async def take(pid, fd, output):
            return FakeHandle(pid - 1000)

        monkeypatch.setattr("blackbox.site.workers.Adopted.take", take)
        _, after, _, _, _ = make(tmp_path / "new")
        for state in states:
            await after.adopt(state)
        for uid in (7, 8):
            for name in ("recording", "changed_ms"):
                assert after.describe(uid)[name] == workers.describe(uid)[name]
        assert after.describe(9)["recording"] is None  # not known, so no interruption
        await after.stop_all()
        await workers.stop_all()

    asyncio.run(go())


# ---- the worker command


def test_the_worker_reads_its_key_from_stdin(tmp_path, monkeypatch):
    seen = {}

    def fake_record(markets, **kw):
        seen.update(kw, markets=markets)
        return 0

    monkeypatch.setattr(cli, "_record", fake_record)
    monkeypatch.setattr(sys, "stdin", io.StringIO(worker_input("sandbox", KEY).decode()))
    assert cli.main(["worker", "--data-dir", str(tmp_path / "t")]) == 0
    assert seen["markets"] == [] and seen["unattended"] is True
    assert seen["environ"] == {
        "FP_ENV": "sandbox",
        "FP_API_KEY": KEY,
        "FP_DATA_DIR": str(tmp_path / "t"),
    }
    assert seen["alerts_default"] == tmp_path / "t" / "alerts.toml"
    assert seen["inputs_dir"] is None and seen["place"] == 0


def test_the_worker_takes_its_turn_from_the_supervisor(tmp_path, monkeypatch):
    seen = []
    monkeypatch.setattr(cli, "_record", lambda markets, **kw: seen.append(kw["place"]) or 0)
    older = json.dumps({"env": "sandbox", "key": KEY})  # a supervisor before D131
    for line in (worker_input("sandbox", KEY, 4).decode(), older):
        monkeypatch.setattr(sys, "stdin", io.StringIO(line))
        assert cli.main(["worker", "--data-dir", str(tmp_path / "t")]) == 0
    assert seen == [4, 0]
    bad = json.dumps({"env": "sandbox", "key": KEY, "place": "4"})
    monkeypatch.setattr(sys, "stdin", io.StringIO(bad))
    assert cli.main(["worker", "--data-dir", str(tmp_path / "t")]) == 2


def test_the_worker_takes_the_website_inputs_from_its_own_folder(tmp_path, monkeypatch):
    seen = {}
    monkeypatch.setattr(cli, "_record", lambda markets, **kw: seen.update(kw) or 0)
    monkeypatch.setattr(sys, "stdin", io.StringIO(worker_input("sandbox", KEY).decode()))
    args = ["worker", "--data-dir", str(tmp_path / "t"), "--inputs-dir", str(tmp_path / "i")]
    assert cli.main(args) == 0
    assert seen["inputs_dir"] == tmp_path / "i"


def test_each_worker_gets_the_inputs_of_its_trader(tmp_path):
    async def go():
        sup, workers, launcher, _, _ = make(tmp_path, inputs_dir=tmp_path / "inputs")
        for uid in (7, 8):
            assert await sup.handle(put(sup, uid)) == {"ok": True}
        await settle()
        assert launcher.inputs == [tmp_path / "inputs" / "7", tmp_path / "inputs" / "8"]
        await workers.stop_all()

    asyncio.run(go())


@pytest.mark.parametrize("given", ["", "not json\n", '{"env": "sandbox"}\n', '{"key": 5}\n'])
def test_the_worker_without_a_key_stops_with_code_2(tmp_path, monkeypatch, capsys, given):
    monkeypatch.setattr(cli, "_record", lambda *a, **k: pytest.fail("must not record"))
    monkeypatch.setattr(sys, "stdin", io.StringIO(given))
    assert cli.main(["worker", "--data-dir", str(tmp_path)]) == 2
    assert "no key on stdin" in capsys.readouterr().err


@pytest.mark.skipif(sys.platform == "win32", reason="SIGTERM handling is for Linux servers")
def test_the_supervisor_ends_by_the_signal_after_stopping_its_workers(tmp_path):
    """Docker's `on-failure` starts it again after Docker restarts only when it did not exit 0."""
    import os
    import signal
    import subprocess

    from blackbox.site.keys import keygen

    private, _public = keygen(tmp_path / "etc")
    env = dict(os.environ, BLACKBOX_KEYS="", BLACKBOX_SUPERVISOR=str(tmp_path / "s.sock"))
    proc = subprocess.Popen(
        [sys.executable, "-m", "blackbox", "supervisor", "--keys-dir", str(tmp_path / "keys")]
        + ["--private-key", str(private), "--traders-dir", str(tmp_path / "traders")],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        env=env,
        cwd=tmp_path,
    )
    try:
        assert proc.stdout is not None
        for line in proc.stdout:
            if "listening on" in line:
                break
        proc.send_signal(signal.SIGTERM)
        assert proc.wait(15) == -signal.SIGTERM
        assert "supervisor: stopped" in proc.stdout.read()
    finally:
        proc.kill()
