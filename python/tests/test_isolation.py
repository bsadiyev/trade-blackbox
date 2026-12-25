"""Workers isolated from each other and from the keys (D81).

The real change of user needs root and runs in CI on the server installs (`--check-isolation`);
here the folder preparation, the launcher's options and the refusals are checked without root.
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import sys
from pathlib import Path

import pytest

pytest.importorskip("nacl")

from blackbox import __main__ as cli  # noqa: E402
from blackbox.site import isolation  # noqa: E402
from blackbox.site.workers import FAILED, LocalLauncher, Workers  # noqa: E402

BASE = 300_000


@contextlib.contextmanager
def by_name(path, uid, gid):
    yield path


class Owners:
    """Records lchown and chmod in place of the real ones, which need root."""

    def __init__(self, monkeypatch) -> None:
        self.owner: dict[Path, tuple[int, int]] = {}
        self.mode: dict[Path, int] = {}
        monkeypatch.setattr(isolation.os, "lchown", self.lchown, raising=False)
        monkeypatch.setattr(isolation.os, "chmod", self.chmod)
        monkeypatch.setattr(isolation, "_opened", by_name)  # the owners above are not real

    def lchown(self, path, uid, gid) -> None:
        self.owner[Path(path)] = (uid, gid)

    def chmod(self, path, mode) -> None:
        self.mode[Path(path)] = mode


def layout(tmp_path: Path) -> tuple[Path, Path]:
    traders, inputs = tmp_path / "traders", tmp_path / "inputs"
    traders.mkdir()
    inputs.mkdir()
    return traders, inputs


def test_each_trader_has_its_own_user_and_group():
    assert isolation.ids(BASE, 1) == (300_001, 300_001)
    assert isolation.ids(BASE, 7) != isolation.ids(BASE, 8)
    for outside in (0, -1, isolation.SPAN, isolation.SPAN + 5):
        with pytest.raises(isolation.IsolationError):
            isolation.ids(BASE, outside)


def test_the_probe_traders_are_never_real_ones():
    assert all(0 < p < isolation.SPAN for p in isolation.PROBES)
    assert len(set(isolation.PROBES)) == 2


def test_the_worker_keeps_no_other_group_and_no_wide_umask():
    options = isolation.spawn_options(300_007, 300_007)
    assert options == {"user": 300_007, "group": 300_007, "extra_groups": [], "umask": 0o027}


def test_prepare_gives_the_folder_to_the_trader_and_the_inputs_to_the_website(
    tmp_path, monkeypatch
):
    traders, inputs = layout(tmp_path)
    (inputs / "7").mkdir()
    (inputs / "7" / "watching").write_text("")
    for parent in (traders, inputs):
        os.chmod(parent, 0o750)
    owners = Owners(monkeypatch)
    site_uid, site_gid = inputs.stat().st_uid, traders.stat().st_gid
    uid, gid = isolation.prepare(BASE, 7, traders / "7", inputs / "7")
    assert (uid, gid) == (300_007, 300_007)
    assert owners.owner[traders / "7"] == (300_007, site_gid)  # the website's group reads it
    assert owners.mode[traders / "7"] == 0o2750
    for part in (inputs / "7", inputs / "7" / "inbox"):
        assert owners.owner[part] == (site_uid, 300_007)  # the trader's group takes the inputs
    assert owners.mode[inputs / "7" / "inbox"] == 0o2770
    assert owners.mode[inputs / "7"] == 0o2750  # nothing but the inbox is the worker's to change
    assert owners.owner[inputs / "7" / "watching"] == (site_uid, 300_007)
    if os.name != "posix":
        return  # the parents' modes are a Linux matter
    # the parents: others pass through, never list
    for parent in (traders, inputs):
        mode = owners.mode[parent]
        assert mode & 0o001 and not mode & 0o006


def test_a_folder_of_an_earlier_worker_moves_to_its_trader_whole(tmp_path, monkeypatch):
    traders, inputs = layout(tmp_path)
    old = traders / "7"
    (old / "logs").mkdir(parents=True)
    (old / "logs" / "events.jsonl").write_text("{}\n")
    (old / "alerts.toml").write_text("")
    owners = Owners(monkeypatch)
    isolation.prepare(BASE, 7, old, None)
    for path in (old, old / "logs", old / "logs" / "events.jsonl", old / "alerts.toml"):
        assert owners.owner[path][0] == 300_007


@pytest.mark.skipif(sys.platform == "win32", reason="symlinks need rights on Windows")
def test_a_link_is_never_followed(tmp_path, monkeypatch):
    traders, inputs = layout(tmp_path)
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret").write_text("x")
    (traders / "7").mkdir()
    os.symlink(outside, traders / "7" / "link")
    owners = Owners(monkeypatch)
    isolation.prepare(BASE, 7, traders / "7", None)
    assert traders / "7" / "link" in owners.owner  # the link itself
    assert outside / "secret" not in owners.owner  # never what it points to
    os.symlink(outside, traders / "8")
    with pytest.raises(isolation.IsolationError):
        isolation.prepare(BASE, 8, traders / "8", None)


def test_the_launcher_starts_the_worker_as_its_trader(tmp_path, monkeypatch):
    seen: dict = {}

    def fake_prepare(base, user_id, folder, inputs):
        seen["prepared"] = (base, user_id, folder, inputs)
        return 300_000 + user_id, 300_000 + user_id

    async def fake_exec(*args, **kw):
        seen["args"], seen["kw"] = args, kw
        raise OSError("stop here")

    monkeypatch.setattr(isolation, "prepare", fake_prepare)
    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_exec)
    launcher = LocalLauncher(["worker"], uid_base=BASE)
    with pytest.raises(OSError):
        asyncio.run(launcher.start(7, "sandbox", "k", tmp_path / "7", print, tmp_path / "in"))
    assert seen["prepared"] == (BASE, 7, tmp_path / "7", tmp_path / "in")
    kw = seen["kw"]
    assert (kw["user"], kw["group"], kw["extra_groups"]) == (300_007, 300_007, [])
    assert kw["umask"] == 0o027 and kw["cwd"] == str(tmp_path / "7")
    assert "k" not in seen["args"]


def test_without_a_base_the_launcher_changes_no_user(tmp_path, monkeypatch):
    seen: dict = {}

    async def fake_exec(*args, **kw):
        seen.update(kw)
        raise OSError("stop here")

    monkeypatch.setattr(isolation, "prepare", lambda *a: pytest.fail("no preparation"))
    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_exec)
    with pytest.raises(OSError):
        asyncio.run(LocalLauncher(["worker"]).start(7, "sandbox", "k", tmp_path, print))
    assert "user" not in seen and "group" not in seen


def test_a_trader_outside_the_range_is_stopped_not_retried(tmp_path):
    class Refusing:
        async def start(self, *a, **k):
            raise isolation.IsolationError("outside the range")

    log: list[str] = []

    async def go():
        workers = Workers(lambda uid: ("sandbox", "k"), Refusing(), tmp_path, status=log.append)
        workers.start(7)
        for _ in range(20):
            await asyncio.sleep(0)
        return workers.describe(7)["state"]

    assert asyncio.run(go()) == FAILED
    assert any("cannot start isolated" in line for line in log)


def test_the_supervisor_refuses_isolation_it_cannot_give(tmp_path, monkeypatch, capsys):
    from blackbox.site.keys import keygen

    private, _ = keygen(tmp_path / "pair")
    monkeypatch.setenv("BLACKBOX_KEYS", "sandbox")
    monkeypatch.setattr(isolation, "available", lambda: False)
    args = [
        "supervisor",
        "--private-key",
        str(private),
        "--keys-dir",
        str(tmp_path / "keys"),
        "--traders-dir",
        str(tmp_path / "traders"),
        "--worker-uid-base",
        str(BASE),
    ]
    assert cli.main(args) == 2
    assert "needs the supervisor to run as root" in capsys.readouterr().err


def test_the_check_says_when_workers_cannot_change_user(tmp_path, monkeypatch):
    monkeypatch.setattr(isolation, "available", lambda: False)
    problems = isolation.check(BASE, tmp_path, tmp_path, tmp_path / "k", tmp_path, None)
    assert problems and "root" in problems[0]


def test_the_probe_reports_what_it_reached(tmp_path):
    """Without a change of user everything is reachable: the check would fail, as it must."""
    for name in ("own", "other", "keys", "own_inputs/inbox", "other_inputs"):
        (tmp_path / name).mkdir(parents=True)
    (tmp_path / "private").write_text("x")
    found = isolation.probe(
        {
            "private": str(tmp_path / "private"),
            "keys": str(tmp_path / "keys"),
            "other": str(tmp_path / "other"),
            "other_inputs": str(tmp_path / "other_inputs"),
            "own": str(tmp_path / "own"),
            "own_inputs": str(tmp_path / "own_inputs"),
            "socket": "",
        }
    )
    assert found["private key"] and found["keys folder"] and found["other trader's folder"]
    assert found["own folder"] and found["own inputs"]
    assert set(found) >= {"capabilities", "write to other trader's folder"}
    assert found["folder of its inputs for writing"]


def test_the_folders_of_the_install_let_workers_pass_but_not_list():
    root = Path(__file__).resolve().parents[2]
    for script in ("docker/setup.sh", "server/install.sh"):
        text = (root / script).read_text(encoding="utf-8")
        assert '-m 2751 "$DATA/traders"' in text, script
        assert '-m 2771 "$DATA/inputs"' in text, script


class OldXfs:
    """A file system that drops the set-group-id bit on every chown (XFS on kernel 3.10, D83)."""

    def __init__(self, monkeypatch) -> None:
        self.mode: dict[Path, int] = {}
        self.ids: dict[Path, tuple[int, int]] = {}
        monkeypatch.setattr(isolation.os, "lchown", self.lchown, raising=False)
        monkeypatch.setattr(isolation.os, "chmod", self.chmod)
        monkeypatch.setattr(isolation, "_opened", by_name)  # the owners above are not real

    def lchown(self, path, uid, gid) -> None:
        path = Path(path)
        old = self.ids.get(path, (-1, -1))
        self.ids[path] = (old[0] if uid == -1 else uid, old[1] if gid == -1 else gid)
        self.mode[path] = self.mode.get(path, 0o750) & ~0o2000

    def chmod(self, path, mode) -> None:
        self.mode[Path(path)] = mode  # the supervisor has CAP_FSETID: the bit is kept


def test_the_set_group_id_bit_survives_a_file_system_that_drops_it_on_chown(tmp_path, monkeypatch):
    traders, inputs = layout(tmp_path)
    fs = OldXfs(monkeypatch)
    isolation.prepare(BASE, 7, traders / "7", inputs / "7")
    assert fs.mode[traders / "7"] == 0o2750
    assert fs.mode[inputs / "7"] == 0o2750
    assert fs.mode[inputs / "7" / "inbox"] == 0o2770


def test_a_file_the_worker_made_with_its_own_group_goes_back_to_the_website(tmp_path, monkeypatch):
    """Only what has another owner or group is changed; the rest is left alone."""
    traders, inputs = layout(tmp_path)
    folder = traders / "7"
    folder.mkdir()
    for name in ("events_2026-12-15.jsonl", "markets.json"):
        (folder / name).write_text("{}")
    site_gid = traders.stat().st_gid
    right = (300_007, site_gid)
    ids = {folder: right, folder / "events_2026-12-15.jsonl": right}
    ids[folder / "markets.json"] = (300_007, 300_007)  # made while the bit was lost
    monkeypatch.setattr(isolation, "_ids_of", lambda p: ids[Path(p)])
    owners = Owners(monkeypatch)
    isolation.prepare(BASE, 7, folder, None)
    changed = {p for p in owners.owner if p.parent == folder}
    assert changed == {folder / "markets.json"}
    assert owners.owner[folder / "markets.json"] == right


def _stats(table):
    from types import SimpleNamespace

    return lambda p: SimpleNamespace(**table[Path(p)])


def test_the_check_fails_when_a_folder_lost_its_set_group_id_bit(tmp_path, monkeypatch):
    traders, inputs = tmp_path / "t", tmp_path / "i"
    for d in (traders / "5", inputs / "5" / "inbox"):
        d.mkdir(parents=True)
    (traders / "5" / "probe-write").write_text("x")
    good = {
        traders: {"st_mode": 0o42751, "st_gid": 10001},
        traders / "5": {"st_mode": 0o42750, "st_gid": 10001},
        inputs / "5": {"st_mode": 0o42750, "st_gid": 300005},
        inputs / "5" / "inbox": {"st_mode": 0o42770, "st_gid": 300005},
        traders / "5" / "probe-write": {"st_mode": 0o100640, "st_gid": 10001},
    }
    monkeypatch.setattr(isolation, "_stat", _stats(good))
    assert isolation.kept_groups(traders, inputs, 5) == []
    lost = dict(good)
    lost[traders / "5"] = {"st_mode": 0o40750, "st_gid": 10001}
    lost[traders / "5" / "probe-write"] = {"st_mode": 0o100640, "st_gid": 300005}
    monkeypatch.setattr(isolation, "_stat", _stats(lost))
    problems = isolation.kept_groups(traders, inputs, 5)
    assert len(problems) == 2
    assert "set-group-id" in problems[0] and "website cannot read" in problems[1]


def test_the_probe_runs_the_supervisors_own_code(tmp_path, monkeypatch):
    """In Docker the code is a release found by PYTHONPATH only (D82): the probe needs it too."""
    import json as _json
    import subprocess

    seen: dict = {}

    def fake_prepare(base, user_id, folder, inputs):
        folder.mkdir(parents=True, exist_ok=True)
        return isolation.ids(base, user_id)

    def fake_run(args, **kw):
        seen.update(kw)
        found = dict.fromkeys(["private key", "keys folder", "capabilities"], False)
        found.update({"own folder": True, "own inputs": True})
        return subprocess.CompletedProcess(args, 0, stdout=_json.dumps(found), stderr="")

    monkeypatch.setattr(isolation, "available", lambda: True)
    monkeypatch.setattr(isolation, "prepare", fake_prepare)
    monkeypatch.setattr(isolation.os, "lchown", lambda *a: None, raising=False)
    monkeypatch.setattr(isolation.subprocess, "run", fake_run)
    monkeypatch.setattr(isolation, "kept_groups", lambda *a: [])
    monkeypatch.setattr(isolation, "kernel_guards", lambda: [])
    monkeypatch.setenv("PYTHONPATH", "/releases/0.4.0-aaaaaaaaaaaa")
    monkeypatch.setenv("BLACKBOX_KEYS", "sandbox")  # a setting of the supervisor: not passed
    problems = isolation.check(BASE, tmp_path / "t", tmp_path / "i", tmp_path / "k", tmp_path, None)
    assert problems == []
    assert seen["env"]["PYTHONPATH"] == "/releases/0.4.0-aaaaaaaaaaaa"
    assert set(seen["env"]) <= {"PATH", "PYTHONPATH"}
    assert not (tmp_path / "t" / str(isolation.PROBES[0])).exists()  # cleaned up


@pytest.mark.skipif(sys.platform == "win32", reason="no descriptors of folders on Windows")
def test_a_mode_is_set_only_on_the_folder_just_given_to_the_trader(tmp_path):
    folder = tmp_path / "7"
    folder.mkdir()
    st = folder.stat()
    with isolation._opened(folder, st.st_uid, st.st_gid) as fd:
        assert isinstance(fd, int)
    with pytest.raises(isolation.IsolationError, match="changed"):
        with isolation._opened(folder, st.st_uid + 1, st.st_gid):
            pass  # another owner: the name now leads elsewhere
    link = tmp_path / "link"
    link.symlink_to(folder, target_is_directory=True)
    with pytest.raises(isolation.IsolationError, match="not a folder"):
        with isolation._opened(link, st.st_uid, st.st_gid):
            pass


def test_the_check_reads_the_kernel_guards_of_links(tmp_path):
    for name in isolation.KERNEL_GUARDS:
        (tmp_path / name).write_text("1\n")
    assert isolation.kernel_guards(tmp_path) == []
    (tmp_path / "protected_hardlinks").write_text("0\n")
    (tmp_path / "protected_symlinks").unlink()
    problems = isolation.kernel_guards(tmp_path)
    assert len(problems) == 2 and "fs.protected_hardlinks is 0" in problems[0]
    assert "fs.protected_symlinks cannot be read" in problems[1]
