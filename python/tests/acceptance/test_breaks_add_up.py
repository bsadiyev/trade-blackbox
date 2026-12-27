"""Acceptance (D184): the card "Today" says what every one of "Rule breaks today" was: a missed fact
of what was kept, or one of "Other rule breaks". On random days, together and for each account."""

from __future__ import annotations

from collections import Counter

from test_after_session import screen
from test_live_alerts import arrived
from test_many_accounts import random_day
from test_one_account import OWN_RULES, parts, written
from test_rebuild import T0

from blackbox.alerts import replay
from blackbox.breaks import breaks
from blackbox.session import KEPT_CODES, other_breaks, with_levels

GRAVEST = ("limit", "violation", "pause")


def total(facts: list[dict], label: str) -> int:
    (value,) = [f["value"] for f in facts if f["label"].startswith(label)]
    return int(value.split()[0])


def explained(kept: list[dict], others: list[dict], feed: list[dict]) -> int:
    """The breaks the pills are about, with their levels compared to the alerts themselves."""
    count = Counter(b["code"] for b in breaks(feed))
    missed = {c for k in kept if k["missed"] for c in KEPT_CODES[k["key"]]}
    for k in kept:
        levels = {a["severity"] for a in feed if a["code"] in KEPT_CODES[k["key"]]}
        if k["missed"] and (known := [lv for lv in GRAVEST if lv in levels]):
            assert k["level"] == known[0], k
    assert len({o["text"] for o in others}) == len(others)
    assert all(o["level"] in GRAVEST and o["text"][0].isupper() for o in others)
    return sum(count[c] for c in missed) + sum(o["count"] for o in others)


def test_the_pills_say_every_rule_break_of_the_day(tmp_path):
    seen: Counter = Counter()
    for seed in range(14):
        records, end = random_day(seed)
        written(tmp_path / f"{seed}", records, replay([arrived(r, 0) for r in records], OWN_RULES))
        view = screen(tmp_path / f"{seed}", T0 + end)
        today, feed = view["session"]["today"], view["alerts"]
        n = total(today["facts"], "Rule breaks")
        assert explained(today["kept"], today["others"], feed) == n == len(breaks(feed)), seed
        seen["others"] += len(today["others"])
        seen["missed"] += sum(k["missed"] for k in today["kept"])
        pause = [k for k in view["session"]["by_account"]["common"]["kept"] if k["key"] == "pause"]
        for no, part in parts(view).items():
            mine = [a for a in feed if a["account"] == no]
            here = explained([*part["kept"], *pause], part["others"], mine)
            assert here == total(part["facts"], "Rule breaks"), (seed, no)
            seen["alone"] += bool(part["others"])
    assert seen["others"] >= 10 and seen["missed"] >= 5 and seen["alone"] >= 10, seen


def alert(code: str, severity: str, t: float, trade_no: int) -> dict:
    return {"code": code, "severity": severity, "time_ms": t, "account": 1, "symbol": "X",
            "trade_no": trade_no, "message": ""}  # fmt: skip


def test_a_missed_fact_has_the_level_of_its_alert_and_names_its_breaks():
    feed = [
        alert("entry_in_countdown", "violation", 1e6, 1),
        alert("size_vs_base", "pause", 2e6, 1),
        alert("fast_reentry", "pause", 3e6, 2),
        alert("fast_reentry", "pause", 4e6, 3),
        alert("loss_streak", "pause", 5e6, 3),  # a state of the day, no rule break
    ]
    kept = [{"key": "pause", "missed": True}, {"key": "size", "missed": True},
            {"key": "stop", "missed": False}]  # fmt: skip
    shown = with_levels(kept, feed)
    assert [k.get("level") for k in shown] == ["violation", "pause", None]
    assert other_breaks(shown, feed) == [{"text": "Fast re-entry", "count": 2, "level": "pause"}]
    assert len(breaks(feed)) == 4
    # a fact that is not on the card names nothing: its breaks are among the others
    assert [o["text"] for o in other_breaks([], feed)][1:] == ["Above usual risk", "Fast re-entry"]
    assert with_levels(kept, None)[0]["level"] == "pause" and other_breaks(kept, None) == []
