"""Below a guarded folder only plain files are read (D175).

The website reads what the traders' workers write, and a worker reads what the website queues: an
entry there that is a link, a folder or a pipe counts as a file that does not exist.
"""

from __future__ import annotations

import gzip
import json
import os
import pathlib
import shutil
import socket
import sys
import threading
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from blackbox import files, inbox
from blackbox.companion import Companion
from blackbox.logfiles import log_file, open_log
from blackbox.rebuild import read_log

SAMPLE = Path(__file__).resolve().parents[2] / "examples" / "sample"
DAY = "2026-11-16"
linux = pytest.mark.skipif(sys.platform != "linux", reason="the hosted version runs on Linux")
KINDS = ("link", "pipe", "folder", "socket")


@pytest.fixture
def said(monkeypatch):
    monkeypatch.setattr(files, "_guarded", {})
    monkeypatch.setattr(files, "_reported", set())
    return []


@pytest.fixture
def root(tmp_path, said):
    folder = tmp_path / "traders"
    (folder / "1").mkdir(parents=True)
    files.guard(folder, said.append)
    return folder


def make(kind: str, path: Path, outside: Path) -> None:
    """`path` as something else than a file; a link leads to `outside`."""
    if kind == "link":
        path.symlink_to(outside)
    elif kind == "pipe":
        os.mkfifo(path)
    elif kind == "folder":
        path.mkdir()
    else:
        here = os.getcwd()
        os.chdir(path.parent)  # the name of a socket has at most 107 characters
        try:
            with socket.socket(socket.AF_UNIX) as s:
                s.bind(path.name)
        finally:
            os.chdir(here)


def in_time(call):
    """The result of `call`, which must not wait for a pipe."""
    out: list = []

    def run() -> None:
        try:
            out.append(call())
        except BaseException as exc:  # noqa: BLE001
            out.append(exc)

    t = threading.Thread(target=run, daemon=True)
    t.start()
    t.join(20)
    assert out, "it waits"
    if isinstance(out[0], BaseException):
        raise out[0]
    return out[0]


def test_a_plain_file_reads_as_ever(root, said):
    path = root / "1" / "a.txt"
    path.write_bytes("é\r\nb\n".encode())
    with files.open_file(path) as fh:
        assert fh.read() == "é\r\nb\n".encode()
    assert files.read_text(path) == path.read_text("utf-8") == "é\nb\n"
    with files.open_text(path, newline="") as fh:
        assert fh.read() == "é\r\nb\n"
    assert files.is_file(path) and files.stat_file(path).st_size == 6
    assert said == []


def test_a_missing_file_is_missing_and_not_reported(root, said):
    for path in (root / "1" / "none", root / "2" / "none"):
        assert not files.is_file(path)
        with pytest.raises(FileNotFoundError):
            files.open_file(path)
        with pytest.raises(FileNotFoundError):
            files.stat_file(path)
    assert said == []


@linux
@pytest.mark.parametrize("kind", KINDS)
def test_anything_else_counts_as_missing_and_is_reported_once(root, said, tmp_path, kind):
    outside = tmp_path / "outside"
    outside.write_text("somebody else's")
    path = root / "1" / "a.txt"
    make(kind, path, outside)
    for _ in range(2):
        assert not files.is_file(path)
        with pytest.raises(FileNotFoundError):
            in_time(lambda: files.open_file(path))
        with pytest.raises(FileNotFoundError):
            files.stat_file(path)
    assert said == ["'1/a.txt' is not a plain file: not read"]


@linux
def test_a_folder_on_the_way_is_not_followed_when_it_is_a_link(root, said, tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "a.txt").write_text("somebody else's")
    (root / "1" / "sub").symlink_to(outside, target_is_directory=True)
    (root / "2").symlink_to(outside, target_is_directory=True)
    for path in (
        root / "1" / "sub" / "a.txt",
        root / "2" / "a.txt",
        root / "1/../../outside/a.txt",
    ):
        assert not files.is_file(path)
        with pytest.raises(FileNotFoundError):
            files.open_file(path)
    assert len(said) == 3


@linux
def test_a_file_replaced_after_the_look_is_not_followed(root, tmp_path, monkeypatch):
    outside = tmp_path / "outside"
    outside.write_text("somebody else's")
    path = root / "1" / "a.txt"
    path.write_text("own")
    assert files.is_file(path)
    path.unlink()
    path.symlink_to(outside)
    with pytest.raises(FileNotFoundError):
        files.open_file(path)
    # replaced while it is opened: what was opened is read, whatever the name leads to by then
    path.unlink()
    path.write_text("own")
    real = os.fstat

    def swap(fd):
        if path.is_file() and not path.is_symlink():
            path.unlink()
            path.symlink_to(outside)
        return real(fd)

    monkeypatch.setattr(files.os, "fstat", swap)
    with files.open_file(path) as fh:
        assert fh.read() == b"own"


@linux
def test_no_descriptor_stays_open(root, tmp_path):
    (root / "1" / "a.txt").write_text("x")
    (root / "1" / "link").symlink_to(tmp_path)
    os.mkfifo(root / "1" / "pipe")
    with gzip.open(root / "1" / "a.gz", "wb") as fh:
        fh.write(b"x\n")
    before = len(os.listdir("/proc/self/fd"))
    for _ in range(5):
        for name in ("a.txt", "link", "pipe", "none", "link/x"):
            files.is_file(root / "1" / name)
            try:
                files.open_file(root / "1" / name).close()
            except FileNotFoundError:
                pass
        with open_log(root / "1" / "a.gz") as fh:
            assert fh.read() == b"x\n"
    assert len(os.listdir("/proc/self/fd")) == before


@linux
def test_other_folders_are_read_as_the_system_opens_them(tmp_path, said):
    """The program on a PC names no guarded folder: rules behind a link still read."""
    (tmp_path / "real.toml").write_text("x = 1")
    (tmp_path / "alerts.toml").symlink_to(tmp_path / "real.toml")
    assert files.is_file(tmp_path / "alerts.toml")
    assert files.read_text(tmp_path / "alerts.toml") == "x = 1"


def test_a_compressed_log_reads_the_same(tmp_path, said):
    plain = SAMPLE / f"events_{DAY}.jsonl"
    with gzip.open(tmp_path / f"events_{DAY}.jsonl.gz", "wb") as fh:
        fh.write(plain.read_bytes())
    log = log_file(tmp_path, DAY)
    assert log.suffix == ".gz"
    assert list(read_log(log)) == list(read_log(plain))
    with open_log(log) as fh:
        assert isinstance(fh, gzip.GzipFile)
    assert fh.closed and fh._under.closed


# ---- the queue, read by the worker


@linux
@pytest.mark.parametrize("kind", KINDS)
def test_the_worker_does_not_wait_at_its_queue(tmp_path, said, kind):
    inputs, data = tmp_path / "inputs" / "1", tmp_path / "data"
    Companion(data, inputs, status=said.append, reload_rules=lambda: None)
    good = inbox.put(inputs, {"kind": "display", "process_mode": False, "recv_ms": 2})
    secret = tmp_path / "secret"
    secret.write_text(json.dumps({"kind": "display", "day_plan": False, "recv_ms": 1}))
    bad = good.with_name("0000000000001-aaaaaaaa.json")
    make(kind, bad, secret)
    kinds = in_time(lambda: inbox.drain(inputs, data, today=DAY, status=said.append))
    assert kinds == {"display"} and not good.exists()
    assert json.loads((data / "display.json").read_text()) == {"process_mode": False}
    assert not in_time(lambda: inbox.waits(inputs, "display"))


@linux
def test_an_input_replaced_after_the_look_is_dropped(tmp_path, said, monkeypatch):
    inputs, data = tmp_path / "inputs" / "1", tmp_path / "data"
    Companion(data, inputs, status=said.append, reload_rules=lambda: None)
    path = inbox.put(inputs, {"kind": "display", "process_mode": False, "recv_ms": 1})
    listed = inbox.pending(inputs)
    path.unlink()
    os.mkfifo(path)
    monkeypatch.setattr(inbox, "pending", lambda _: listed)
    assert in_time(lambda: inbox.drain(inputs, data, today=DAY, status=said.append)) == set()
    assert not path.exists() and any("skipped" in line for line in said)


def test_a_large_input_is_not_taken(tmp_path):
    inputs, said = tmp_path / "in", []
    path = inbox.put(inputs, {"kind": "no_session", "recv_ms": 1})
    path.write_bytes(b" " * inbox.ITEM_MAX + b"{}")
    assert inbox.drain(inputs, tmp_path / "data", today=DAY, status=said.append) == set()
    assert "too large" in said[0]


# ---- every screen of the website


NOW = datetime.fromisoformat(f"{DAY}T17:00:00-05:00")
TODAY, BEFORE = DAY, (NOW - timedelta(days=1)).date().isoformat()


def trader(folder: Path, inputs: Path, note: str):
    """A trader with a day before and a day under way, every file the website reads among them."""
    from blackbox import checkout, presses
    from blackbox.alerts import plan
    from blackbox.session_markets import record_start, write_markets
    from blackbox.site.own import Own

    folder.mkdir(parents=True, exist_ok=True)
    now = int(NOW.timestamp() * 1000)
    for path in SAMPLE.iterdir():
        for day in (TODAY, BEFORE):
            shutil.copyfile(path, folder / path.name.replace(DAY, day))
    for ms in (now - 86_400_000, now - 3_600_000):
        day = files_day(ms)
        presses.record_press(folder, "urge", ms, None, env="sandbox")
        record_start(folder, ["hyperliquid:BTC"], ms)
        plan.save(folder, {"rules": {}, "start": None, "state": {"sleep": 4}}, ms)
        checkout.save(folder, day, {"irritation": 2, "note": note}, ms)
    market = {"provider": "hyperliquid", "coin": "BTC", "symbol": note[:8]}
    write_markets(folder, [market], now)
    (folder / "alerts.toml").write_text("[outcome]\n")
    (folder / "display.json").write_text('{"process_mode": false}')
    (folder / "first_rules.json").write_text('{"chosen_ms": 1, "answers": {}}')
    inbox.write_view(folder, {"written_ms": now, "now_ms": now, "day": TODAY, "trades": []})
    inbox.put(inputs, {"kind": "no_session", "recv_ms": now})
    return Own(
        int(folder.name),
        folder,
        inputs,
        recording=lambda: {"state": "running"},
        key_env=lambda: "sandbox",
        clock=lambda: now / 1000,
        wait=0.0,
    )


def files_day(ms: int) -> str:
    from blackbox.days import trading_day

    return trading_day(ms).isoformat()


def screens(own) -> dict[str, str]:
    """The answer of every page, an error as its name."""
    from blackbox.site.demo import DemoError

    calls = {
        "state": own.state,
        "view": own.view,
        "plan": own.plan_state,
        "rules": own.rules_state,
        "sounds": own.sounds_state,
        "reports": lambda: own.report_days(own.reports()),
        "checkout": lambda: own.checkout_state(None),
        "checkout before": lambda: own.checkout_state(BEFORE),
        "report": lambda: own.report(f"report_{BEFORE}.html"),
        "preview": lambda: own.rules_action(False, {"settings": {}}),
        "markets": lambda: own.plan_markets({"markets": []}),
        "plan save": lambda: own.plan_save({"rules": {}}),
    }
    out = {}
    for name, call in calls.items():
        try:
            out[name] = json.dumps(in_time(call), sort_keys=True, default=str)
        except DemoError as exc:
            out[name] = f"DemoError {exc}"
    return out


def clear(own) -> None:
    """What the pages queued, taken as by the worker."""
    for path in inbox.pending(own.inputs):
        if b'"no_session"' not in path.read_bytes():
            path.unlink()


def names(folder: Path) -> list[str]:
    return sorted(p.name for p in folder.iterdir())


@linux
def test_every_read_of_the_website_goes_through_the_guard(tmp_path, said, monkeypatch):
    """Nothing in the folders is opened or looked at by its path: a new reader is found here."""
    traders, inputs = tmp_path / "traders", tmp_path / "inputs"
    own = trader(traders / "1", inputs / "1", "mine")
    for root in (traders, inputs):
        files.guard(root, said.append)
    direct: set[str] = set()
    watching = [True]

    def note(path) -> None:
        if not watching[0] or not isinstance(path, (str, Path)):
            return
        p = Path(path)
        if p.name != inbox.WATCHING and any(
            p.is_relative_to(r / "1") and p not in (r / "1", r / "1" / "inbox")
            for r in (traders, inputs)
        ):
            direct.add(p.name)

    def hook(event, args) -> None:
        if event in ("open", "os.listdir", "os.scandir") and args and watching[0]:
            if event == "open" and args[1] is None and args[2] & (os.O_WRONLY | os.O_RDWR):
                return  # the website queues an input
            note(args[0])

    sys.addaudithook(hook)  # stays until the process ends, silent after this test
    for name in ("is_file", "stat", "exists"):
        real = getattr(pathlib.Path, name)

        def look(self, *a, _real=real, _name=name, **kw):
            if _name == "exists" and self.parent.name == "inbox":
                return os.path.lexists(self)  # waits for the worker; before 3.14 it calls `stat`
            if kw.get("follow_symlinks", True):  # `is_symlink` comes here too before 3.14
                note(self)
            return _real(self, *a, **kw)

        monkeypatch.setattr(pathlib.Path, name, look)
    try:
        screens(own)
    finally:
        watching[0] = False
    assert direct == set()
    assert said == []


@linux
@pytest.mark.parametrize("kind", KINDS)
def test_every_page_goes_on_as_without_the_file(tmp_path, said, kind):
    """Each file of the trader in turn is something else: the pages answer as when it is missing,
    and nothing of the other trader is on them."""
    traders, inputs = tmp_path / "traders", tmp_path / "inputs"
    own = trader(traders / "1", inputs / "1", "mine")
    trader(traders / "2", inputs / "2", "SOMEBODY ELSE")
    for root in (traders, inputs):
        files.guard(root, said.append)
    folder, other, kept = traders / "1", traders / "2", tmp_path / "kept"
    seen = 0
    for name in names(folder):
        if name.startswith("fills_") and kind != "link":
            continue  # read by one page only
        os.replace(folder / name, kept)
        missing = screens(own)
        clear(own)
        make(kind, folder / name, other / name)
        found = screens(own)
        clear(own)
        # a report is listed by its name; opened, it is not there
        if not name.startswith("report_"):
            assert found == missing, name
        assert found["report"] == "null" or name != f"report_{BEFORE}.html"
        assert not any("SOMEBODY" in text for text in found.values()), name
        (folder / name).rmdir() if kind == "folder" else (folder / name).unlink()
        os.replace(kept, folder / name)
        seen += 1
    assert seen > 8 and said
    assert all("is not a plain file" in line for line in said)


def test_the_website_guards_the_folders_it_reads(tmp_path, said, monkeypatch):
    pytest.importorskip("nacl")
    from types import SimpleNamespace

    from blackbox.site.connect import KeyService

    out: list[str] = []
    traders, inputs = tmp_path / "traders", tmp_path / "inputs"
    accounts = SimpleNamespace(store=None)
    KeyService(accounts, (), None, None, traders=traders, inputs=inputs, status=out.append)
    assert set(files._guarded) == {traders, inputs}
    files._guarded[traders]("x")
    assert out == ["site: x"]


@linux
def test_a_file_too_large_counts_as_missing_and_is_reported_once(root, said, monkeypatch):
    monkeypatch.setattr(files, "WHOLE_MAX", 100)
    path = root / "1" / "view.json"
    path.write_bytes(b"x" * 100)
    assert len(files.read_text(path)) == 100
    path.write_bytes(b"x" * 101)
    for _ in range(2):
        with pytest.raises(FileNotFoundError):
            files.read_text(path)
    assert said == ["'1/view.json' is too large: not read"]


@linux
def test_a_huge_file_does_not_take_the_memory(root, said):
    """The size alone, nothing on the disk; read whole, it would not fit in memory."""
    import resource

    path = root / "1" / "view.json"
    with open(path, "wb") as fh:
        fh.truncate(8 * 1024**3)
    before = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    with pytest.raises(FileNotFoundError):
        files.read_text(path)
    assert resource.getrusage(resource.RUSAGE_SELF).ru_maxrss - before < 100 * 1024  # KiB


@linux
@pytest.mark.parametrize("suffix", ["", ".gz"])
def test_a_log_is_read_up_to_a_line_too_long(root, said, monkeypatch, suffix):
    monkeypatch.setattr(files, "WHOLE_MAX", 100)  # a log as a whole may be larger
    monkeypatch.setattr(files, "LINE_MAX", 200)
    good = b'{"recv_ms": 1, "src": "account", "frame": {}}\n'
    path = root / "1" / f"events_{DAY}.jsonl{suffix}"
    data = good * 10 + b"x" * 300 + b"\n" + good
    path.write_bytes(gzip.compress(data) if suffix else data)
    assert len(list(read_log(path, market=False))) == 10
    assert said == [f"'1/{path.name}' has a line that is too long: read up to it"]


@linux
def test_rules_too_large_to_read_are_the_defaults(root, said, monkeypatch):
    from blackbox.alerts.settings import load

    monkeypatch.setattr(files, "WHOLE_MAX", 100)
    path = root / "1" / "alerts.toml"
    path.write_text("#" * 101)
    assert load(path).source == "defaults"


def test_on_a_pc_a_file_of_any_size_is_read(tmp_path, said, monkeypatch):
    monkeypatch.setattr(files, "WHOLE_MAX", 10)
    monkeypatch.setattr(files, "LINE_MAX", 10)
    path = tmp_path / "events_2026-11-16.jsonl"
    path.write_bytes(b"x" * 50 + b"\n")
    assert len(files.read_text(path)) == 51
    with open_log(path) as fh:
        assert [len(x) for x in files.lines_of(fh, path)] == [51]
