"""The note about the firm's daily loss limit after midnight (D176): told from the account frame
with the new floor, once a day for each account that held a position, the same live and in a
replay."""

from __future__ import annotations

import pytest
from test_midnight import DAY2, NIGHT, S
from test_over_midnight import RULES, M, held, on_account, out
from test_rebuild import T0, fill, heartbeat, hello_rec, stop_order

from blackbox.alerts import parse, replay
from blackbox.alerts.held import held_before
from blackbox.alerts.live import LiveAlerts
from blackbox.breaks import alert_label, breaks, is_break
from blackbox.logfiles import log_file
from blackbox.rawlog import RawLog
from blackbox.rebuild import builder_for, read_log
from blackbox.view import day_view

OLD, NEW = 9_700.0, 9_703.0


def limits(floor: float | None, balance: float = 10_000.0) -> dict:
    needs = {"daily_loss_pct": 3.0, "max_drawdown_pct": 6.0, "profit_target_pct": 8.0}
    found = floor and {"daily_loss_floor": floor, "requirements": needs}
    return {"balance": balance, "starting_balance": 10_000.0, "risk_limits": found}


def account(t: float, floor: float | None, name: str = "acc_1", **more) -> dict:
    frame = {
        "seq": 90, "type": "account", "event": "updated", "account_id": name,
        "changes": ["risk_limits"], "time": T0 + t, "account": limits(floor, **more),
    }  # fmt: skip
    return {"src": "account", "frame": frame}


def night(folder, records) -> list:
    """The day after midnight, live through midnight and as a replay of its log: the same notes."""
    settings = parse({"rules": {n: {"enabled": False} for n in ("no_plan", "session_deadline")}})
    log = RawLog(folder, clock=lambda: now[0])
    now = [T0]
    live = LiveAlerts(settings, folder / "live", status=lambda s: None, clock=lambda: now[0])
    live.notify_from = 0
    log.listener = live.on_record
    log.meta("start")
    for rec in sorted(records, key=lambda r: time_of(r["frame"])):
        now[0] = int(time_of(rec["frame"]))
        log.write_obj(rec["src"], rec["frame"])
    log.close()
    live.session.flush_batch()
    assert not live.failed
    found = notes(live.session.engine.alerts)
    live.close()
    path = log_file(folder, DAY2)
    again = replay(read_log(path), settings, before=held_before(path, settings))
    assert [a.as_dict() for a in notes(again)] == [a.as_dict() for a in found if day2(a)]
    return found


def day2(alert) -> bool:
    return alert.as_dict()["trading_day"] == str(DAY2)


def time_of(frame: dict) -> float:
    return frame["events"][0]["time"] if "events" in frame else frame["time"]


def notes(alerts) -> list:
    return [a for a in alerts if a.code == "firm_limit"]


BEGIN = (
    "New trading day, position still open. Room to the firm's daily loss limit at midnight: $300. "
)


def test_the_note_comes_with_the_new_limit(tmp_path):
    """Entry at 100, the stop at 90: 10 less than the balance at the stop."""
    records = [account(-S, OLD), *held(), account(NIGHT + 92 * S, NEW), heartbeat(NIGHT + 2 * M)]
    (note,) = night(tmp_path, records)
    assert note.message == BEGIN + "At your stop: about $287 left"
    assert (note.severity, note.time, note.trade_no) == ("info", T0 + NIGHT + 92 * S, None)
    assert note.data["left_at_stop"] == 287.0


def test_past_the_limit_at_the_stop_is_amber_and_no_rule_break(tmp_path):
    records = [
        account(-S, OLD), *held(size=30.0), account(NIGHT + 92 * S, NEW), heartbeat(NIGHT + 2 * M),
    ]  # fmt: skip
    (note,) = night(tmp_path, records)
    assert note.message.endswith(
        "Your stop is past the firm's daily loss limit: the account would fail before it fills"
    )
    row = {**note.as_dict(), "time_ms": note.time}
    assert row["severity"] == "pause" and not is_break(row) and breaks([row]) == []
    assert alert_label(row) == "Amber alert · the firm's daily loss limit"
    feed = [{k: row[k] for k in ("time_ms", "account", "code", "severity", "message", "data")}]
    log = log_file(tmp_path, DAY2)
    view = day_view(
        read_log(log), str(DAY2), pc_now_ms=note.time + S,
        alerts={**RULES, "feed": feed}, builder=builder_for(log),
    )  # fmt: skip
    shown = view["session"]["signal"]
    assert shown["level"] == "pause" and shown["sub"][-1] == "Not a rule break."
    assert shown["label"] == "Amber alert · the firm's daily loss limit"


def test_without_a_stop_nothing_bounds_the_loss(tmp_path):
    entry = fill(1, NIGHT - 5 * M, "b1", "buy", 1.0, 100.0, "long", 1.0, fee=0.0)
    start = [account(-S, OLD), entry, heartbeat(NIGHT - S), heartbeat(NIGHT + S)]
    end = [account(NIGHT + 92 * S, NEW), heartbeat(NIGHT + 2 * M)]
    (note,) = night(tmp_path / "bare", [*start, *end])
    assert note.message == BEGIN + "No stop: nothing bounds the loss before the firm's limit"
    part = stop_order(2, NIGHT - 5 * M, "s1", "sell", 0.4, 90.0)
    (note,) = night(tmp_path / "part", [*start, part, *end])
    assert "Not all of it has a stop" in note.message and "left_at_stop" not in note.data


def test_once_a_day_and_only_for_a_new_floor(tmp_path):
    """A trade right after midnight brings a frame with the old floor, a later one the same new
    one."""
    records = [
        account(-S, OLD), *held(),
        account(NIGHT + 30 * S, OLD, balance=9_990.0),
        account(NIGHT + 92 * S, NEW), account(NIGHT + 5 * M, NEW, balance=9_990.0),
        account(NIGHT + 6 * M, NEW + 1), heartbeat(NIGHT + 7 * M),
    ]  # fmt: skip
    (note,) = night(tmp_path, records)
    assert note.time == T0 + NIGHT + 92 * S


@pytest.mark.parametrize(
    "records",
    [
        [account(-S, OLD), *held(), out(NIGHT + M, 101.0), account(NIGHT + 92 * S, NEW)],  # closed
        [account(-S, None), *held(), account(NIGHT + 92 * S, None)],  # a plan without the limit
        [*held(), account(NIGHT + 92 * S, NEW)],  # the old floor is not known
        [account(-S, OLD), *held(), account(NIGHT + 92 * S, NEW, "acc_2")],  # another account
    ],
)
def test_no_note(tmp_path, records):
    assert night(tmp_path, [*records, heartbeat(NIGHT + 3 * M)]) == []


def test_every_account_by_itself(tmp_path):
    two = on_account(held(size=2.0), "acc_2")
    records = [
        account(-2 * S, OLD), account(-S, OLD, "acc_2"), *held(), *two,
        account(NIGHT + 92 * S, NEW), account(NIGHT + 93 * S, NEW, "acc_2"),
        heartbeat(NIGHT + 2 * M),
    ]  # fmt: skip
    found = night(tmp_path, records)
    assert [(a.account, a.data["left_at_stop"]) for a in found] == [(1, 287.0), (2, 277.0)]


def test_the_limit_in_the_snapshot_of_a_new_stream(tmp_path):
    """The stream broke after midnight and could not go on: the snapshot has the new floor."""
    position = {
        "market_id": "p|X", "provider": "p", "symbol": "X", "side": "long", "size": 1.0,
        "entry_price": 100.0, "opened_at": T0 + NIGHT - 5 * M, "fees": 0.0, "realized_pnl": 0.0,
    }  # fmt: skip
    order = stop_order(2, NIGHT - 5 * M, "s1", "sell", 1.0, 90.0)["frame"]["order"]
    records = [account(-S, OLD), *held()]
    path = tmp_path / "log"
    now = [T0]
    log = RawLog(path, clock=lambda: now[0])
    live = LiveAlerts(parse({}), tmp_path / "live", status=lambda s: None, clock=lambda: now[0])
    live.notify_from = 0
    log.listener = live.on_record
    log.meta("start")
    for rec in sorted(records, key=lambda r: time_of(r["frame"])):
        now[0] = int(time_of(rec["frame"]))
        log.write_obj(rec["src"], rec["frame"])
    now[0] = T0 + int(NIGHT) + 3 * M
    for frame in (
        hello_rec(NIGHT + 3 * M)["frame"],
        {"type": "snapshot", "account_id": "acc_1", "positions": [position], "orders": [order],
         "account": limits(NEW), "seq": 1},
        {"type": "snapshot_end", "seq": 2, "time": T0 + NIGHT + 3 * M, "accounts": 1},
        heartbeat(NIGHT + 3 * M + 15 * S)["frame"],
    ):  # fmt: skip
        log.write_obj("account", frame)
    log.close()
    assert not live.failed
    (note,) = notes(live.session.engine.alerts)
    assert note.message == BEGIN + "At your stop: about $287 left"


def test_it_has_no_switch_and_no_other_level():
    rule = {r.name: r for r in parse({"rules": {"firm_limit": {"enabled": False}}}).rules}
    assert rule["firm_limit"].settings["enabled"] is True
    assert rule["firm_limit"].settings["severity"] == "info"
