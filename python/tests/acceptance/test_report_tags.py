"""Acceptance (D121): a rule that fired more than once in a trade is one tag, and the day names the
limit that closed it, which need not be the first limit reached."""

from __future__ import annotations

import json

import pytest
from test_limit_closes_day import closes
from test_live_alerts import Clock, arrived, make, run_live
from test_rebuild import T0, heartbeat
from test_rule_break_limit import DAY, MIN, limit, trade

from blackbox.checkout import facts
from blackbox.chronology import chronology
from blackbox.dashboard import LiveView, write_report
from blackbox.session import fold_alerts, trade_rows

TRADES = {"max_trades": {"template": "daily_limit", "count": "trades", "max": 2}}
# the second trade reaches the limit of 2 trades; the entry of the third is the second rule break,
# which closes the day, and its three adds come after the close
RECORDS = [
    *trade(0, "a", adds=3),
    *trade(5 * MIN, "b"),
    *trade(10 * MIN, "c", adds=3),
    *trade(15 * MIN, "d"),
]


@pytest.fixture
def folder(tmp_path):
    records = [arrived(r, 0) for r in [*RECORDS, heartbeat(30 * MIN)]]
    text = "".join(json.dumps(r) + "\n" for r in records)
    (tmp_path / f"events_{DAY}.jsonl").write_text(text, encoding="utf-8")
    clock = Clock(T0 - 1)
    live, _ = make(tmp_path, limit(2) | TRADES, clock=clock)
    live.catch_up(tmp_path / "none.jsonl", DAY)
    run_live(live, clock, records)
    live.close()
    assert [c["server_ms"] for c in closes(tmp_path)] == [T0 + 10 * MIN]
    return tmp_path


@pytest.fixture
def view(folder):
    return LiveView(folder, clock=lambda: T0 + 30 * MIN).current()


def embedded(folder) -> dict:
    html = write_report(folder / f"events_{DAY}.jsonl", folder, DAY).read_text("utf-8")
    return json.loads(html.split('type="application/json">', 1)[1].split("</script>", 1)[0])


# --------------------------------------------------------------------------- the limits


def test_the_check_out_names_the_limit_that_closed_the_day(view):
    f = facts(view, [])
    assert (f["limit_text"], f["limit_ms"]) == ("2 trades", T0 + 5 * MIN)
    assert (f["closed_limit"], f["closed_ms"]) == ("2 rule breaks", T0 + 10 * MIN)
    assert f["late_entries"] == [T0 + 10 * MIN, T0 + 15 * MIN]  # one of them after the close


def test_a_day_the_trader_closed_names_no_limit(view):
    view["session"] |= {"closed_by": "you"}
    assert facts(view, [])["closed_limit"] == ""


def test_two_limits_at_one_moment_are_two_moments_in_the_report(view):
    for a in view["alerts"]:  # both limits reached by one entry
        if a["code"] == "daily_limit":
            a["time_ms"] = T0 + 10 * MIN
    said = [(e["title"], e["text"]) for e in chronology(view, view["alerts"], [])["events"]]
    assert any("your limit: 2 trades" in text for _, text in said)
    assert any(title == "Day closed by your limit on rule breaks" for title, _ in said)
    assert not any("day closed" in title for title, _ in said)


# --------------------------------------------------------------------------- the tags


def test_the_report_has_one_tag_for_a_rule_and_every_alert_in_the_list(folder):
    day = embedded(folder)
    third, fourth = day["trades"][2:]
    said = {a["message"]: a["times"] for a in third["tags"]}
    assert said["Added to a position after the day was closed"] == 3
    assert said["3 adds: 1 → 4 (×4.0), 10–12 s after entry"] == 1
    mine = [a["code"] for a in day["alerts"] if a["trade_no"] == 3]
    assert mine.count("add_after_close") == 3 and mine.count("size_increase") == 3
    over = [a["message"] for a in fourth["tags"] if a["code"] == "entry_over_limit"]
    assert len(over) == 2  # two limits are two tags


def test_a_report_without_alerts_has_no_tags(folder):
    (folder / f"alerts_{DAY}.jsonl").unlink()
    day = embedded(folder)
    assert day["alerts"] is None and [t["tags"] for t in day["trades"]] == [[]] * 4


def test_the_session_screen_counts_a_repeated_alert(view):
    tags = [t["text"] for t in trade_rows(view["trades"], view["alerts"])[1]["tags"]]
    assert "Added to a position after the day was closed ×3" in tags


def row(code: str, message: str, account: int = 1) -> dict:
    return {"code": code, "message": message, "severity": "violation", "account": account}


def test_adds_to_a_losing_position_are_counted_and_other_words_stay_apart():
    rows = [
        row("add_to_loser", "Added to a losing position at 99, average 100"),
        row("daily_limit", "Daily limit reached: 2 trades"),
        row("add_to_loser", "Added to a losing position at 98, average 99.5"),
        row("daily_limit", "Daily limit reached: 2 rule breaks"),
    ]
    assert [(a["message"], a["times"]) for a in fold_alerts(rows)] == [
        ("2 adds to a losing position", 1),
        ("Daily limit reached: 2 trades", 1),
        ("Daily limit reached: 2 rule breaks", 1),
    ]
    assert fold_alerts(rows[:1])[0]["message"] == rows[0]["message"]
    assert "times" not in rows[0]  # the alerts themselves are left as they are


def test_copies_of_one_trade_show_the_larger_count(view):
    third = view["trades"][2]
    copy = third | {"account": 2}
    late = "Added to a position after the day was closed"
    feed = [row("add_after_close", late, n) | {"trade_no": 3} for n in (1, 1, 2, 2, 2)]
    [line] = trade_rows([third, copy], feed)
    assert [t["text"] for t in line["tags"] if late in t["text"]] == [f"{late} ×3"]
