"""Stage 10d (D58): the chronology of a day and where past days ended, in the day report."""

from __future__ import annotations

import csv
import json
from pathlib import Path

import pytest

from blackbox.chronology import chronology, day_end, day_ends, limit_set
from blackbox.dashboard import write_report
from blackbox.rebuild import TRADE_COLUMNS

MIN = 60_000
T0 = 1_796_900_000_000
DAY = "2026-12-11"


def trade(no, entry, exit_, net, account=1, side="long", flags=()):
    """One trade; times in minutes from `T0`."""
    return {
        "account": account,
        "trade_no": no,
        "symbol": "BTC",
        "side": side,
        "entry_ms": T0 + entry * MIN,
        "exit_ms": None if exit_ is None else T0 + exit_ * MIN,
        "result_usd_net": net,
        "no_stop_sec": 0.0,
        "open": exit_ is None,
        "incomplete": list(flags),
        "pause_entry": False,
    }


def alert(minute, code, severity="pause", message="", account=1, trade_no=None, **data):
    return {
        "time_ms": T0 + minute * MIN,
        "account": account,
        "rule": code,
        "code": code,
        "severity": severity,
        "message": message,
        "trade_no": trade_no,
        "data": data,
    }


def limit(minute, account=1, text="300 USD loss"):
    return alert(minute, "daily_limit", "limit", f"Daily limit reached: {text}", account)


def view(trades, closed=None):
    numbers = sorted({t["account"] for t in trades})
    return {
        "trades": trades,
        "alerts": [],
        "status": {"clock_offset_ms": 0.0},
        "session": {"closed_ms": closed},
        "accounts": [{"no": n, "summary": {"closed": 0}} for n in numbers],
    }


def press(minute, kind="urge"):
    ms = T0 + minute * MIN
    return {"kind": kind, "recv_ms": int(ms), "server_ms": float(ms)}


def events(c):
    return {e["kind"]: e for e in c["events"]}


# --------------------------------------------------------------------------- one day


def test_a_day_that_reached_the_limit():
    trades = [
        trade(1, 0, 18, 180),
        trade(2, 31, 57, 240),
        trade(3, 74, 83, -200),
        trade(4, 85, 94, -200),
        trade(5, 100, 112, -210),
        trade(6, 193, 211, -420),
        trade(7, 218, 226, -190),
        trade(8, 237, 250, -150),
    ]
    feed = [
        alert(85, "fast_reentry", trade_no=4, after_sec=102),
        alert(94, "loss_streak", trade_no=4, countdown_sec=900),
        alert(100, "entry_in_countdown", trade_no=5),
        limit(211),
        alert(218, "entry_over_limit", "violation", trade_no=7),
    ]
    c = chronology(view(trades), feed, [press(192), press(270)])
    e = events(c)
    # the fast re-entry is the first sign and, a rule broken (D91), the first break: one event
    assert [x["kind"] for x in c["events"]] == ["peak", "sign", "limit", "last"]
    assert c["peak"] == 420 and e["peak"]["time_ms"] == T0 + 57 * MIN
    assert e["sign"]["text"] == "fast re-entry, 1 min 42 s after a loss"
    assert e["limit"]["text"] == "your limit: 300 USD loss"
    assert e["last"]["text"] == "26 min after the limit"
    assert c["sign_to_last_sec"] == 152 * 60
    assert c["pause_entries"] == [T0 + 100 * MIN] and c["break_entries"] == []
    # no press of "I'm back": the pause was held until the limit ended the day (D142)
    assert c["pauses"] == [{"start_ms": T0 + 94 * MIN, "end_ms": T0 + 211 * MIN, "kind": "streak"}]
    assert c["urges"]["followed"] == [True, False]
    assert c["urges"]["entries"] == [T0 + 193 * MIN]
    lim = c["limit"]
    assert (lim["result_then"], lim["entries_after"], lim["result_after"]) == (-610, 2, -340)
    assert lim["first_after_sec"] == 7 * 60 and c["result"] == -950


def test_seconds_between_moments_are_the_ones_the_clocks_show():
    """13:49:46.1 to 13:52:07.9 is 141.8 s, but the clocks on the page say 2 min 21 s."""
    late = trade(2, 0, 9, -10)
    late["entry_ms"] = T0 + 141_900
    feed = [alert(-5, "size_vs_base", trade_no=1, ratio=4.3), limit(0)]
    feed[1]["time_ms"] = T0 + 100
    c = chronology(view([trade(1, -5, -1, 40), late]), feed, [])
    assert events(c)["last"]["text"] == "2 min 21 s after the limit"
    assert c["limit"]["first_after_sec"] == 141
    assert events(c)["sign"]["text"] == "risk above the base, 4.3× your base"


def test_one_entry_that_is_the_sign_and_the_last_is_one_event():
    trades = [trade(1, 0, 20, -100), trade(2, 21, 30, -5)]
    feed = [alert(21, "fast_reentry", trade_no=2, after_sec=60)]
    c = chronology(view(trades, closed=T0 + 31 * MIN), feed, [press(31, "close")])
    assert [x["title"] for x in c["events"]] == [
        "First sign, also the first rule break, also the last entry",
        "Day closed by you",
    ]
    assert c["events"][0]["level"] == "violation" and c["sign_to_last_sec"] == 0
    assert c["events"][1]["text"] == "no entry after it"
    assert c["peak"] < 0  # never above zero: no peak in the list


def test_copies_on_two_accounts_are_one_entry_and_results_are_summed():
    trades = [
        trade(1, 0, 10, -100),
        trade(1, 0.02, 10.02, -110, account=2),
        trade(2, 20, 30, -50),
        trade(2, 20.02, 30.02, -60, account=2),
    ]
    c = chronology(view(trades), [limit(10), limit(10.02, 2)], None)
    assert c["trades"] == 2 and c["accounts"] == [1, 2] and c["result"] == -320
    assert c["limit"]["time_ms"] == T0 + 10 * MIN
    assert c["limit"]["result_then"] == -210  # the copy closed a second later counts too
    assert c["limit"]["entries_after"] == 1 and c["limit"]["result_after"] == -110


def test_a_copy_of_the_entry_that_reached_a_trade_limit_is_not_an_entry_after_it():
    trades = [trade(1, 0, 10, 50), trade(1, 0.02, 10, 50, account=2)]
    c = chronology(view(trades), [limit(0, text="1 trades")], None)
    assert c["limit"]["entries_after"] == 0 and c["limit"]["result_after"] is None


def test_what_was_not_recorded_is_unknown_not_zero():
    c = chronology(view([trade(1, 0, 10, 80, flags=["gap"])]), None, None)
    assert c["alerts_known"] is False
    assert c["pause_entries"] is None and c["break_entries"] is None and c["urges"] is None
    assert c["sign_to_last_sec"] is None and c["limit"] is None
    assert c["flagged"] == [{"account": 1, "name": "account 1", "trade_no": 1}]
    # a flag about prices only (MAE) says nothing about the result
    c = chronology(view([trade(1, 0, 10, 80, flags=["tick_gap", "no_ticks"])]), [], [])
    assert c["flagged"] == [] and c["pause_entries"] == [] and c["urges"]["times"] == []


def test_no_trades_and_an_open_trade():
    assert chronology(view([]), [], []) is None
    c = chronology(view([trade(1, 0, None, None)]), [], [])
    assert c["result"] is None and c["path"] == [] and c["open"] == 1
    assert [x["kind"] for x in c["events"]] == ["last"]


# --------------------------------------------------------------------------- past days


def config(enabled=True):
    params = {"enabled": enabled, "channels": ["dashboard"], "count": "loss_usd", "max": 300}
    return {"type": "config", "rules": {"max_loss": {"template": "daily_limit", "params": params}}}


def limit_row(time_utc):
    return {
        "type": "alert",
        "time_utc": time_utc,
        "account": 1,
        "rule": "max_loss",
        "code": "daily_limit",
        "severity": "limit",
        "message": "Daily limit reached: 300 USD loss",
    }


def iso(minute):
    from datetime import UTC, datetime

    return datetime.fromtimestamp((T0 + minute * MIN) / 1000, UTC).isoformat()


def test_categories():
    def category(trades, rows):
        return day_end(DAY, trades, rows)["category"]

    lost, won = [trade(1, 0, 10, -40)], [trade(1, 0, 10, 40)]
    assert category(lost, [config()]) == "loss"
    assert category(won, [config()]) == "plus"
    assert category([trade(1, 0, 10, 0)], [config()]) == "plus"
    # nothing to reach: alerts did not run, or no daily limit was on
    assert category(lost, None) == "unknown"
    assert category(lost, [config(enabled=False)]) == "unknown"
    assert limit_set([]) is False
    # the limit decides, whatever the result
    rows = [config(), limit_row(iso(10))]
    assert category(won, rows) == "kept"
    assert category([*won, trade(2, 20, 30, 5)], rows) == "after"
    assert day_end(DAY, [trade(1, 0, None, None)], rows) is None


def write_trades(folder: Path, day: str, net: float, incomplete: str = "") -> None:
    with open(folder / f"trades_{day}.csv", "w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=TRADE_COLUMNS)
        writer.writeheader()
        writer.writerow(
            {
                "account_id": "acc_secret",
                "symbol": "BTC",
                "side": "long",
                "entry_time_utc": iso(0),
                "exit_time_utc": iso(10),
                "result_usd_net": net,
                "incomplete": incomplete,
            }
        )


def test_past_days_stop_at_the_report_day(tmp_path):
    write_trades(tmp_path, "2026-12-08", -35)
    (tmp_path / "alerts_2026-12-08.jsonl").write_text(json.dumps(config()), "utf-8")
    write_trades(tmp_path, "2026-12-09", 60, "gap,tick_gap")
    write_trades(tmp_path, "2026-12-12", 500)  # after the report's day
    (tmp_path / "events_2026-12-07.jsonl").write_text("", "utf-8")  # never rebuilt
    (tmp_path / "events_2026-12-08.jsonl").write_text("", "utf-8")
    ends = day_ends(tmp_path, DAY, [trade(1, 0, 10, -40)], [config()])
    assert ends["missing"] == ["2026-12-07"]
    assert [(d["day"], d["result"], d["category"], d["flagged"]) for d in ends["days"]] == [
        ("2026-12-08", -35, "loss", False),
        ("2026-12-09", 60, "unknown", True),
        (DAY, -40, "loss", False),
    ]
    assert "acc_secret" not in json.dumps(ends)
    assert day_ends(tmp_path, "scenario_1", [], None) is None


def test_the_report_carries_both(tmp_path):
    sample = Path(__file__).resolve().parents[2] / "examples/sample/events_2026-11-16.jsonl"
    html = write_report(sample, tmp_path, "2026-11-16").read_text(encoding="utf-8")
    key = '<script id="data" type="application/json">'
    start = html.index(key) + len(key)
    data = json.loads(html[start : html.index("</script>", start)])
    c = data["chronology"]
    assert c["trades"] == 4 and c["result"] == pytest.approx(35.53, abs=0.005)
    assert c["path"][-1]["result"] == pytest.approx(c["result"])
    assert events(c)["sign"]["text"].startswith("size increase")
    assert [d["day"] for d in data["day_ends"]["days"]] == ["2026-11-16"]
    assert data["day_ends"]["days"][0]["category"] == "unknown"  # the defaults set no daily limit
