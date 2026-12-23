"""Room on the disk (D130): the operator is told in time, and new keys wait when there is none."""

# ruff: noqa: F811 (the fixture `env` of test_site_keys, imported so that pytest finds it here)

from __future__ import annotations

from collections import namedtuple

import pytest

pytest.importorskip("starlette")
pytest.importorskip("argon2")
pytest.importorskip("nacl")

from test_site_keys import connect, env, trader  # noqa: E402, F401
from test_site_users import OWNER, mails_to  # noqa: E402

from blackbox.config import ConfigError  # noqa: E402
from blackbox.site.config import load_site_config  # noqa: E402
from blackbox.site.disk import AGAIN_S, GB, DiskGuard  # noqa: E402

Usage = namedtuple("Usage", "total used free")


class Disk:
    """A disk of 100 GB with `free` GB left, and a clock."""

    def __init__(self, free: float) -> None:
        self.free: float | None = free
        self.t = 1000.0
        self.told: list[tuple[str, str]] = []
        self.lines: list[str] = []

    def usage(self, _folder) -> Usage:
        if self.free is None:
            raise OSError("gone")
        return Usage(100 * GB, 0, int(self.free * GB))

    def guard(self, folder, **kw) -> DiskGuard:
        return DiskGuard(
            folder,
            lambda subject, text: self.told.append((subject, text)),
            status=self.lines.append,
            usage=self.usage,
            clock=lambda: self.t,
            **kw,
        )


def test_told_once_at_each_step_and_when_there_is_room_again(tmp_path):
    disk = Disk(50)
    guard = disk.guard(tmp_path)
    seen = []
    for free in (50, 11, 9.9, 9, 6, 4.9, 4, 5.2, 5.6, 9, 10.5, 11.5, 30):
        disk.free = free
        before = len(disk.told)
        guard.look()
        seen.append(disk.told[-1][0] if len(disk.told) > before else None)
    low, full, back = (
        "the disk is filling up",
        "the disk is nearly full, no new keys",
        "there is room on the disk again",
    )
    # 5.2 and 10.5 are a hair above a limit: no mail until there is a tenth more
    assert seen == [None, None, low, None, None, full, None, None, low, None, None, back, None]
    assert "9.9 GB of 100 GB" in disk.told[0][1] and "Below 5 GB" in disk.told[0][1]
    assert "waiting list" in disk.told[1][1]


def test_told_again_once_a_day_while_it_lasts(tmp_path):
    disk = Disk(3)
    guard = disk.guard(tmp_path)
    for _ in range(5):
        guard.look()
    assert len(disk.told) == 1
    disk.t += AGAIN_S
    guard.look()
    assert len(disk.told) == 2


def test_an_unknown_space_is_not_a_full_disk(tmp_path):
    disk = Disk(3)
    guard = disk.guard(tmp_path)
    assert guard.full()
    disk.free = None
    guard.look()
    assert not guard.full() and disk.told == []
    assert disk.lines == ["site: the free space is not known (OSError)"]


def test_the_limits_can_be_turned_off(tmp_path):
    disk = Disk(0.1)
    guard = disk.guard(tmp_path, warn_gb=0, stop_gb=0)
    guard.look()
    assert not guard.full() and disk.told == []


def test_the_folder_need_not_exist_yet(tmp_path):
    guard = DiskGuard(tmp_path / "data" / "traders", lambda *_: None, stop_gb=0, warn_gb=0)
    room = guard._room()
    assert room is not None and room[1] > 0


def test_a_new_key_waits_while_the_disk_is_full(env, tmp_path):
    env["accounts"].owner_email = OWNER
    disk = Disk(20)
    env["keys"].disk = disk.guard(tmp_path)
    a, b, c = (trader(env, f"{n}@example.com") for n in "abc")
    assert connect(a).status_code == 200
    disk.free = 4
    r = connect(b)
    assert r.status_code == 409 and "number 1 on the waiting list" in r.json()["error"]
    assert b.get("/api/key").json()["key"] is None
    assert a.get("/api/key").json()["key"]["env"] == "sandbox"  # goes on as before
    assert any("waiting list" in subject for _to, subject, _body in mails_to(env, OWNER))
    disk.free = 20
    assert connect(c).status_code == 409  # behind the one who waits
    assert connect(b).status_code == 200


def test_the_settings():
    cfg = load_site_config({})
    assert (cfg.disk_warn_gb, cfg.disk_stop_gb) == (10, 5)
    cfg = load_site_config({"BLACKBOX_DISK_WARN_GB": "2.5"})
    assert (cfg.disk_warn_gb, cfg.disk_stop_gb) == (2.5, 2.5)
    cfg = load_site_config({"BLACKBOX_DISK_WARN_GB": "0", "BLACKBOX_DISK_STOP_GB": "1"})
    assert (cfg.disk_warn_gb, cfg.disk_stop_gb) == (0, 1)
    for wrong in ("-1", "much", "nan", "inf"):
        with pytest.raises(ConfigError, match="BLACKBOX_DISK_WARN_GB"):
            load_site_config({"BLACKBOX_DISK_WARN_GB": wrong})
    with pytest.raises(ConfigError, match="must not be above"):
        load_site_config({"BLACKBOX_DISK_WARN_GB": "5", "BLACKBOX_DISK_STOP_GB": "6"})
