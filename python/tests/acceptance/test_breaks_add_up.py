"""Acceptance (D203, before it D184): the numbers a trader sees under "Rule breaks" on the card
"Today" add up to "Rule breaks today". On random days, together and for each account."""

from __future__ import annotations

from collections import Counter

from test_after_session import screen
from test_live_alerts import arrived
from test_many_accounts import random_day
from test_one_account import OWN_RULES, parts, written
from test_rebuild import T0

from blackbox.alerts import replay
from blackbox.breaks import alert_label, breaks, is_break
from blackbox.kept import kept
from blackbox.session import _in_common, break_list

GRAVEST = ["limit", "violation", "pause"]
MIN = 60_000


def total(facts: list[dict], label: str) -> int:
    (value,) = [f["value"] for f in facts if f["label"].startswith(label)]
    return int(value.split()[0].rstrip(","))


def shown(rows: list[dict], feed: list[dict]) -> int:
    """The sum of the numbers on the card; each rule once, the gravest first."""
    assert len({r["text"] for r in rows}) == len(rows)
    assert all(r["text"][0].isupper() and r["count"] > 0 for r in rows)
    order = [(GRAVEST.index(r["level"]), -r["count"]) for r in rows]
    assert order == sorted(order)
    assert {r["level"] for r in rows} <= {a["severity"] for a in feed if is_break(a)}
    return sum(r["count"] for r in rows)


def test_the_numbers_on_the_card_add_up_to_the_rule_breaks_of_the_day(tmp_path):
    seen: Counter = Counter()
    for seed in range(14):
        records, end = random_day(seed)
        written(tmp_path / f"{seed}", records, replay([arrived(r, 0) for r in records], OWN_RULES))
        view = screen(tmp_path / f"{seed}", T0 + end)
        today, feed = view["session"]["today"], view["alerts"]
        n = total(today["facts"], "Rule breaks")
        assert shown(today["breaks"], feed) == n == len(breaks(feed)), seed
        seen["rows"] += len(today["breaks"])
        seen["missed"] += sum(k["missed"] for k in today["kept"])
        for no, part in parts(view).items():
            mine = [a for a in feed if a["account"] == no]
            assert shown(part["breaks"], mine) == total(part["facts"], "Rule breaks"), (seed, no)
            seen["alone"] += bool(part["breaks"])
    assert seen["rows"] >= 15 and seen["missed"] >= 5 and seen["alone"] >= 10, seen


def alert(code: str, severity: str, minute: float, trade_no: int, message: str = "", **data):
    return {"code": code, "severity": severity, "time_ms": minute * MIN, "account": 1,
            "symbol": "X", "trade_no": trade_no, "message": message, "data": data}  # fmt: skip


def test_a_trade_without_a_stop_is_one_rule_break_and_not_two():
    """The day that was found: 8 rule breaks, and pills that said 10."""
    trades = [
        {"account": 1, "trade_no": n, "entry_ms": n * 10 * MIN, "symbol": "X", "side": "Long",
         "open": False, "risk_usd_max": 100.0}
        for n in range(1, 7)
    ]  # fmt: skip
    feed = [
        alert("fast_reentry", "pause", 9, 1),
        alert("no_stop", "violation", 11, 1),
        alert("no_stop", "violation", 21, 2),
        alert("size_increase", "violation", 31, 3),
        alert("size_increase", "violation", 41, 4),
        alert("stop_widened", "violation", 42, 4),
        alert("tilt_burst", "pause", 50, 5),
        alert("daily_limit", "limit", 60, 6, count="breaks"),
        alert("entry_after_deadline", "violation", 60, 6),
    ]
    rules = {"no_stop_alert_sec": 60, "risk_limit_usd": 300.0, "break_limit": 7}
    view = {"trades": trades, "alerts": feed, "rules": rules}
    rows = break_list(view)
    assert sum(r["count"] for r in rows) == len(breaks(feed)) == 8
    assert [(r["text"], r["count"], r["level"]) for r in rows] == [
        ("No stop", 2, "violation"),
        ("Size raised", 2, "violation"),
        ("Stop moved away", 1, "violation"),
        ("Entry after the session deadline", 1, "violation"),
        ("Fast re-entry", 1, "pause"),
        ("Burst of entries", 1, "pause"),
    ]
    assert {r["unit"] for r in rows} == {"trades"}
    facts = {k["label"]: k for k in kept(view, feed, None, 0.0, 99 * MIN, 60 * MIN, "limit")}
    assert facts["Stop within 1 min, also if removed"]["value"] == "4 of 6"
    risk = facts["Risk within $300"]
    assert (risk["value"], risk["why"]) == ("4 of 6", "2 had no stop for 1 min")
    # past the limit nothing says that it was kept, only that the day ended and no entry came
    assert "Limit kept" not in facts and facts["Day ended"]["since_ms"] == 60 * MIN


def test_a_break_outside_a_trade_is_not_said_as_a_trade():
    feed = [alert("same_side_chain", "pause", n, no) for n, no in ((1, 1), (9, None))]
    assert [(r["count"], r["unit"]) for r in break_list({"alerts": feed})] == [(2, "times")]


def test_a_large_loss_is_not_called_a_burst_of_entries():
    loss = alert("tilt_burst", "pause", 1, 1, "a loss of 3.3 R within 10 min")
    feed = [loss, alert("tilt_burst", "pause", 30, 5, "4 entries within 10 min")]
    assert [r["text"] for r in break_list({"alerts": feed})] == [
        "Loss of 3.3 R in 10 min",
        "Burst of entries",
    ]
    assert [b["text"] for b in breaks(feed)] == ["loss of 3.3 R in 10 min", "burst of entries"]
    assert alert_label(loss) == "Rule break · loss of 3.3 R in 10 min"
    # copies on many accounts, each with a loss of its own
    texts = [f"Loss of {x} R within 10 min" for x in ("3.3", "2.9", "10.1")]
    assert _in_common("tilt_burst", texts) == "Loss of 2.9 to 10.1 R within 10 min"
    assert _in_common("tilt_burst", [*texts, "4 entries within 10 min"]) == "Too much at once"


def test_a_rule_break_names_its_own_limit_or_threshold():
    feed = [
        alert("size_vs_base", "pause", 1, 1, risk_usd=450.0),
        alert("entry_over_limit", "violation", 2, 2, "Entry over the daily limit of 7 rule breaks"),
        alert("entry_over_limit", "violation", 3, 3, "Entry over the daily limit of 4 trades"),
        alert("cross_account", "violation", 4, 4, "Entry on account 1 after a limit on account 2"),
        alert("cross_account", "violation", 5, 5,
              "Entry on account 1 during a pause on account 2, 40 s left"),
        alert("cross_account", "violation", 6, 6, "in other words"),
        alert("loss_streak", "pause", 7, 6),  # a state of the day, no rule break
    ]  # fmt: skip
    view = {"alerts": feed, "rules": {"risk_limit_usd": 300.0}}
    assert [r["text"] for r in break_list(view)] == [
        "Entry after the day ended",
        "Entry over a daily limit",
        "Entry after a limit on another account",
        "Entry during a pause on another account",
        "Entry on another account during a pause or a limit",
        "Risk above $300",
    ]
    # a limit loosened after the trade is not the one it was above
    view["rules"]["risk_limit_usd"] = 600.0
    assert break_list(view)[-1]["text"] == "Above usual risk"
    assert break_list({"alerts": None}) == []
