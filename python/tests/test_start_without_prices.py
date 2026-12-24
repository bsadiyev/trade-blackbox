"""A start reads the day so far before it records anything. The prices are most of a day and no rule
reads them, so a start leaves them out (D128): the alerts and the settings in force are the same."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest
from fakes import FakeRest, FakeWs, wait_for
from test_live_alerts import Clock, file_alerts, make
from test_price_files import RECORDED, lines_of, put
from test_record import FAKE_KEY, handshake, idle, no_sleep, rest_ok, stop

from blackbox import __main__ as program
from blackbox.alerts import live as live_module
from blackbox.alerts import parse
from blackbox.alerts.live import LiveAlerts
from blackbox.alerts.lock import LOCK_META, lock_for_day
from blackbox.alerts.plan import save
from blackbox.logfiles import PriceReader, price_parts
from blackbox.rawlog import RawLog
from blackbox.rebuild import read_log
from blackbox.record import Endpoints, record

LIMIT = {"max_trades": {"template": "daily_limit", "count": "trades", "max": 50}}


def recorded(folder: Path, name: str) -> tuple[Path, list[int]]:
    """A recorded day in the files of today, and the arrival times of its lines."""
    folder.mkdir(exist_ok=True)
    log, lines = RawLog(folder), lines_of(name)
    for line in lines:
        put(log, line)
    log.close()
    path = folder / f"events_{name[-10:]}.jsonl"
    assert price_parts(path)
    return path, [json.loads(line)["recv_ms"] for line in lines]


def started(path: Path, end: int) -> tuple[list[dict], str]:
    """The alerts found by a start after the last line, and what still stands."""
    live, _ = make(path.parent, LIMIT, Clock(end + 1000))
    live.catch_up(path, path.name[7:17])
    live.close()
    assert not live.failed
    return file_alerts(path.parent), repr(live.session.engine.causes())


@pytest.mark.parametrize("planned", [False, True], ids=["no plan", "a plan made during the day"])
@pytest.mark.parametrize("name", RECORDED)
def test_a_start_finds_the_same_alerts_without_the_prices(tmp_path, monkeypatch, name, planned):
    path, times = recorded(tmp_path / "day", name)
    if planned:  # it holds from its own moment, whichever line comes next
        plan = {"rules": {"max_trades": {"max": 1}}, "state": {}}
        save(path.parent, plan, times[len(times) // 2])
    without = started(path, times[-1])
    monkeypatch.setattr(live_module, "read_log", lambda log, market: read_log(log))
    assert without == started(path, times[-1])
    codes = [r["code"] for r in without[0]]
    assert ("daily_limit" in codes) == planned  # the plan's limit of one trade is reached
    assert codes or name.startswith("btc")  # the other days raise alerts of their own


@pytest.fixture
def no_prices(monkeypatch):
    def refuse(self):
        raise AssertionError("a start read the prices")

    monkeypatch.setattr(PriceReader, "blocks", refuse)


def test_no_price_is_read_before_the_recording_starts(tmp_path, no_prices):
    path, times = recorded(tmp_path / "day", "scenario_2026-12-05")
    with pytest.raises(AssertionError, match="read the prices"):
        list(read_log(path))  # the day does have them
    clock, statuses = Clock(times[-1] + 1000), []
    settings, lock_record = lock_for_day(parse({}), path)
    live = LiveAlerts(
        settings, path.parent, status=statuses.append, clock=clock, lock_record=lock_record
    )

    async def account_script(ws, n):
        await handshake(ws)
        await idle(ws)

    async def main():
        with FakeRest(rest_ok()) as rest:
            async with FakeWs(account_script) as account:
                task = asyncio.create_task(
                    record(
                        env="sandbox",
                        api_key=FAKE_KEY,
                        data_dir=path.parent,
                        markets=[],
                        endpoints=Endpoints(
                            account_stream=account.url, market_data="ws://unused", rest=rest.url
                        ),
                        status=statuses.append,
                        sleep=no_sleep,
                        alerts=live,
                        prices=True,
                        clock=clock,
                    )
                )
                await wait_for(lambda: any(s.startswith("recording to") for s in statuses))
                await stop(task)

    asyncio.run(main())
    assert any("replayed from the log" in s for s in statuses) and not live.failed


def test_the_settings_in_force_are_found_without_the_prices(tmp_path, no_prices, monkeypatch):
    """The lock at the next start, rules saved on the website, and a start with --no-alerts."""
    path, times = recorded(tmp_path / "day", "scenario_2026-12-05")
    first, lock_record = lock_for_day(parse({"rules": LIMIT}), path)
    log = RawLog(path.parent, lambda: times[-1] + 1000)
    log.meta(LOCK_META, **lock_record)
    log.close()
    looser = parse({"rules": {"max_trades": {**LIMIT["max_trades"], "max": 60}}})
    held, again = lock_for_day(looser, path)
    assert [(c["param"], c["applied"]) for c in again["changes"]] == [("max", False)]
    assert held.config_record()["rules"] == first.config_record()["rules"]

    live, _ = make(path.parent, LIMIT, Clock(times[-1] + 2000))
    found = live.catch_up(path, path.name[7:17])
    assert live.reload(held, again, path) == found > 0
    live.close()

    monkeypatch.setattr(program, "_alert_settings", lambda *a: None)  # the file does not read
    monkeypatch.setattr(program.time, "time", lambda: (times[-1] + 2000) / 1000)
    assert program._telegram_settings(None, path.parent) == first.telegram
