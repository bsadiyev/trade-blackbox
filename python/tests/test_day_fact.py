"""D183: the sentence at the top of the day report about how the trader traded that day."""

from __future__ import annotations

import itertools
import json
from importlib import resources

import pytest
from random_days import Firm, whole_day
from test_env_accounts import DAY, SWITCH, entry, leave, live, on, rules, trade, write_day
from test_rebuild import fill, stop_order
from test_report_page import words
from test_report_view import BOTH, DATA, M, S, copied, report

from blackbox import day_fact as df
from blackbox.alerts import parse, replay
from blackbox.chronology import account_days
from blackbox.dashboard import report_html
from blackbox.rebuild import read_runs, rebuild_file
from blackbox.view import day_view

LOSS, RISK, HELD, PEAK, STOP = range(5)  # the turn of each question
OFF = '[rules.stop_within]\ntemplate = "stop_within"\nenabled = false\n'


def view_of(*trades, accounts=("lv_1",)):
    records = sorted((r for t in trades for r in t), key=lambda r: r["recv_ms"])
    return day_view(live(0, *records, accounts=accounts), DAY)


def asked(view, question, rows=None):
    """The answer to one question about a day of one account."""
    chronology = account_days(view, None, [])[1]
    return df.QUESTIONS[question](df._Day(view, chronology, df.one_action_sec(rows)))


def said(view, question, rows=None):
    answer = asked(view, question, rows)
    return answer and (answer["text"], answer["note"])


def one(at, usd, length=M, stop=None, stop_at=0, size=1.0, account="lv_1"):
    """A long trade from 100 with its stop `stop` below it, set `stop_at` ms after the entry."""
    name, seq, end = f"{account}-{at}", at // 1000, at + length
    out = [fill(seq, at, name + "e", "buy", size, 100.0, "long", size, fee=0.0)]
    if stop:
        order = (name + "s", "sell", size, 100.0 - stop)
        out.append(stop_order(seq, at + stop_at - (not stop_at), *order))
        out.append(stop_order(seq + 1, end + 1, *order, "canceled", "canceled"))
    price = 100.0 + usd / size
    out.append(fill(seq + 1, end, name + "x", "sell", size, price, "flat", 0.0, usd, fee=0.0))
    return [on(account, r) for r in sorted(out, key=lambda r: r["frame"]["time"])]


def chain(*steps, length=M, **more):
    """Trades one after another: (result, seconds from the exit before it)."""
    out, at = [], M
    for usd, wait in steps:
        at += int(wait * S)
        out.append(one(at, usd, length, **more))
        at += length
    return out


# ---- which question


def test_each_day_asks_the_next_question():
    view = view_of(*chain((4, 0), (-5, 90), (3, 60), (-2, 200), (6, 30), (-1, 80), (2, 70)))
    own = account_days(view, None, [])[1]
    keys = [df.day_fact(view, own, n, None)["key"] for n in range(10)]
    # no trade had a stop, so the day of the risk asks another one
    assert keys == ["after_loss", "stop", "held", "peak", "stop"] * 2
    assert df.day_fact(view, own, 5, None) == df.day_fact(view, own, 0, None)


def test_a_day_without_an_answer_does_not_take_the_question_of_tomorrow():
    """While the same questions have an answer every day, one seldom comes twice in a row."""

    def turn(can, n):
        return next(q for step in df.IN_TURN if (q := (n + step) % 5) in can)

    twice = 0
    for size in (3, 4, 5):
        for can in itertools.combinations(range(5), size):
            asks = [turn(can, n) for n in range(6)]
            assert set(asks) == set(can)  # each question that has an answer gets its day
            twice += sum(a == b for a, b in itertools.pairwise(asks))
    assert sorted(df.IN_TURN) == list(range(5)) and twice <= 2


def test_a_day_without_an_answer_has_no_line(tmp_path):
    html, v = report(tmp_path, live(0, *trade("lv_1", M, "a", -5.0)), rules(OFF))
    assert v["accounts"][0]["fact"] is None and v["fact"] is None
    assert words(html, "fact") == [[]]
    assert df.day_fact(view_of(), None, 0, None) is None


def test_the_turn_is_the_number_of_days_recorded_before(tmp_path):
    records = live(0, *trade("lv_1", M, "a", 9.0), *trade("lv_1", 9 * M, "b", -5.0),
                   *trade("lv_1", 11 * M, "c", 2.0))  # fmt: skip
    _, v = report(tmp_path, records, rules(OFF))
    assert v["accounts"][0]["fact"]["key"] == "after_loss"
    rebuild_file(tmp_path / f"events_{DAY}.jsonl", tmp_path, DAY)
    table = (tmp_path / f"trades_{DAY}.csv").read_text("utf-8")
    (tmp_path / "trades_2026-01-02.csv").write_text(table, "utf-8")
    assert report(tmp_path, records, rules(OFF))[1]["accounts"][0]["fact"]["key"] == "peak"
    for day in ("2026-01-03", "2026-01-04", "2026-01-05", "2026-01-06"):
        (tmp_path / f"trades_{day}.csv").write_text(table, "utf-8")
    assert report(tmp_path, records, rules(OFF))[1]["accounts"][0]["fact"]["key"] == "after_loss"


# ---- after a loss


def test_the_demo_day():
    log = resources.files("blackbox") / "demo" / "scenario_2026-12-02.jsonl.gz"
    with resources.as_file(log) as path:
        view = day_view(read_runs(path), "2026-12-02")
    assert said(view, LOSS) == (
        "After a loss you entered again twice: in 41 s and in 31 s.",
        "One more entry came 3 s after a loss and counts as one action with the exit.",
    )
    assert said(view, RISK) == (
        "After a loss your risk went $52 → $206, then $9.30 → $39.",
        "Max risk at stop, of the trade that was lost and of the next one.",
    )


def test_few_cases_are_named_one_by_one():
    once = view_of(*chain((-5, 0), (3, 58), (2, 300)))
    assert said(once, LOSS) == ("After a loss you entered again once, in 58 s.", "")
    twice = view_of(*chain((-5, 0), (-3, 58), (2, 3725)))
    assert said(twice, LOSS)[0] == "After a loss you entered again twice: in 58 s and in 1 h 2 min."


def test_from_three_cases_on_the_median_stands_beside_the_other_trades():
    losing = chain((-5, 0), (-5, 40), (-5, 60), (4, 100), (4, 7), (4, 8))  # two after others
    assert said(view_of(*losing), LOSS) == (
        "After a loss you entered again in 1 min.", "Median of 3 entries after a loss.",
    )  # fmt: skip
    # 40, 60, 70 and 100 s after a loss; 200, 300 and 400 s after other trades
    both = view_of(
        *chain((-5, 0), (-5, 40), (-5, 60), (-5, 70), (4, 100), (4, 200), (0, 300), (4, 400))
    )
    assert said(both, LOSS) == (
        "After a loss you entered again in 1 min 5 s, after other trades in 5 min.",
        "Median of 4 entries after a loss and 3 after other trades.",
    )


def test_a_scratch_is_no_loss():
    assert said(view_of(*chain((0, 0), (3, 30), (3, 30))), LOSS) is None


def test_an_entry_within_the_first_seconds_is_not_a_new_one():
    quick = view_of(*chain((-5, 0), (-5, 3), (2, 50)))
    assert said(quick, LOSS) == (
        "After a loss you entered again once, in 50 s.",
        "One more entry came 3 s after a loss and counts as one action with the exit.",
    )
    more = view_of(*chain((-5, 0), (-5, 3), (-5, 4), (2, 50)))
    assert said(more, LOSS)[1] == (
        "2 more entries came within 5 s of a loss and count as one action with the exit."
    )
    assert said(view_of(*chain((-5, 0), (2, 3))), LOSS) is None  # that one alone is no fact
    # the trader's own time for it, the last one of the day
    row = {"type": "config", "rules": {"fast_reentry": {"params": {"min_sec": 2.5}}}}
    assert said(quick, LOSS, [row])[0].endswith("twice: in 3 s and in 50 s.")
    assert df.one_action_sec([{"type": "config", "rules": {}}]) == df.one_action_sec(None) == 5.0


def test_a_reversal_in_one_order_is_one_action():
    turn = [
        entry("lv_1", 1, M, "a"),
        on("lv_1", fill(2, 2 * M, "b", "sell", 2.0, 95.0, "short", 1.0, -5.0, fee=0.0)),
        on("lv_1", fill(3, 3 * M, "c", "buy", 1.0, 90.0, "flat", 0.0, 5.0, fee=0.0)),
    ]
    view = view_of(turn, one(5 * M, -5), one(6 * M + 30 * S, 2))
    assert said(view, LOSS) == (
        "After a loss you entered again once, in 30 s.",
        "One more entry came within 1 s of a loss and counts as one action with the exit.",
    )
    row = {"type": "config", "rules": {"fast_reentry": {"params": {"min_sec": 0}}}}
    assert "once, in 30 s" in said(view, LOSS, [row])[0]  # also with no seconds set


def test_only_the_first_entry_after_an_exit_counts():
    """In another market a second trade can open while the first one after the loss is held."""

    def other_market(records):
        return [_named(r, "Y") for r in records]

    held = other_market(one(2 * M + 3 * S, 4, 30 * M))
    view = view_of(one(M, -5), held, one(3 * M, 2))
    assert len(view["trades"]) == 3 and said(view, LOSS) is None
    held = other_market(one(2 * M + 20 * S, 4, 30 * M))
    assert "once, in 20 s" in said(view_of(one(M, -5), held, one(3 * M, 2)), LOSS)[0]


def _named(record, symbol):
    names = {"symbol": symbol, "coin": symbol, "market_id": f"p|{symbol}"}
    return {**record, "frame": record["frame"] | {"fill": record["frame"]["fill"] | names}}


def test_what_is_not_known_is_no_case():
    steps = chain((-5, 0), (-5, 40), (2, 50))
    view = view_of(*steps)
    view["trades"][0].update(incomplete=["gap"], outcome="unknown")
    assert "once, in 50 s" in said(view, LOSS)[0]
    view = view_of(*steps)  # the second one closed while nobody watched
    view["trades"][1].update(exit_ms=None, open=True, unseen=True, outcome=None, incomplete=["gap"])
    assert "once, in 40 s" in said(view, LOSS)[0]
    # a result that is not sure makes the next entry neither: one more here would make three others
    view = view_of(*chain((-5, 0), (-5, 40), (-5, 60), (4, 100), (4, 90), (4, 90), (4, 90)))
    assert ", after other trades in" in said(view, LOSS)[0]
    view["trades"][3].update(incomplete=["restart"], outcome="unknown")
    assert ", after other trades in" not in said(view, LOSS)[0]
    view = view_of(*steps)  # held over midnight: no trade of this day
    view["trades"][0]["carried"] = True
    assert "once, in 50 s" in said(view, LOSS)[0]
    view = view_of(*steps)
    view["trades"][1]["entry_known"] = False
    assert said(view, LOSS)[0] == "After a loss you entered again once, in 2 min 30 s."


@pytest.mark.parametrize("seed", range(6))
def test_the_entries_after_a_loss_are_those_of_the_rule(seed):
    """On random days: what "Fast re-entry" would report with its longest time."""
    settings = parse({"rules": {"fast_reentry": {"window_sec": 600}}})
    records = whole_day(*(Firm(seed * 2 + i, 60, f"acc_{i + 1}") for i in range(1 + seed % 2)))
    alerts = [a for a in replay(records, settings) if a.code == "fast_reentry"]
    want = sorted((a.account, a.trade_no, round(a.data["after_sec"], 3)) for a in alerts)
    view, have = day_view(records, DAY), []
    for a in view["accounts"]:
        mine = [t for t in view["trades"] if t["account"] == a["no"]]
        day = df._Day({**view, "accounts": [a], "trades": mine}, None, 5.0)
        have += [(a["no"], x.trade["trade_no"], round(x.sec, 3))
                 for x in day.entries("loss") if x.sec < 600]  # fmt: skip
    assert sorted(have) == want and want


# ---- the risk


def test_the_risk_after_a_loss():
    few = view_of(one(M, -5, stop=6), one(3 * M, 2, stop=1250, size=2.0), one(9 * M, 2, stop=9))
    assert said(few, RISK)[0] == "After a loss your risk went $6.00 → $2 500."
    lost = [one((2 * n + 1) * M, -5, stop=10 + n) for n in range(4)]
    assert said(view_of(*lost), RISK) == (
        "After a loss you risked $12.", "Median of 3 trades after a loss. Max risk at stop.",
    )  # fmt: skip
    # 11, 12, 13 and 20 after a loss; the first one, 30 and 40 are the others
    rest = [one((9 + 2 * n) * M, 5, stop=x) for n, x in enumerate((20, 30, 40))]
    assert said(view_of(*lost, *rest), RISK) == (
        "After a loss you risked $12, on your other trades $30.",
        "Median of 4 trades after a loss and 3 others. Max risk at stop.",
    )


def test_a_risk_that_is_not_known_is_not_said():
    assert said(view_of(one(M, -5, stop=6), one(3 * M, 2)), RISK) is None  # no stop
    # one step of two would look like the only one
    steps = view_of(one(M, -5, stop=6), one(3 * M, -5, stop=7), one(5 * M, 2))
    assert said(steps, RISK) is None
    view = view_of(one(M, -5, stop=6), one(3 * M, 2, stop=7))
    assert said(view, RISK)[0] == "After a loss your risk went $6.00 → $7.00."
    view["trades"][1]["incomplete"] = ["restart"]
    assert said(view, RISK) is None


# ---- how long, the peak, the stop


def test_how_long_trades_were_held():
    won = [one((1 + 20 * n) * M, 5, (3 + n) * M) for n in range(3)]
    lost = [one((10 + 20 * n) * M, -5, (6 + n) * M) for n in range(4)]
    assert said(view_of(*won, *lost), HELD) == (
        "You held winning trades for 4 min and losing ones for 7 min 30 s.",
        "Median of 3 winning trades and 4 losing ones.",
    )
    assert said(view_of(*won, *lost[:2]), HELD) is None
    view = view_of(*won, *lost)
    view["trades"][0].update(incomplete=["gap"], outcome="unknown")
    assert said(view, HELD) is None  # two are left


def test_what_came_after_the_peak():
    steps = chain((4, 0), (6, 90), (-3, 90), (2, 90))
    answer = asked(view_of(*steps), PEAK)
    assert answer["text"] == "The peak of the day came at {t}. After it you opened 2 more trades."
    assert answer["note"] == "Of 4 trades that day."
    assert answer["time_ms"] == view_of(*steps)["trades"][1]["exit_ms"]
    assert "opened 1 more trade." in said(view_of(*steps[:3]), PEAK)[0]
    last = asked(view_of(*steps[:2]), PEAK)
    assert last["text"] == "The peak of the day came with your last trade, at {t}."


def test_a_day_without_a_peak_to_speak_of():
    assert said(view_of(*chain((-4, 0), (3, 90))), PEAK) is None  # never above zero
    assert said(view_of(*chain((4, 0))), PEAK) is None  # one trade
    open_now = [entry("lv_1", 9, 9 * M, "o")]
    assert said(view_of(*chain((4, 0), (3, 90)), open_now), PEAK) is None
    view = view_of(*chain((4, 0), (3, 90)))
    view["trades"][0]["incomplete"] = ["gap"]  # its result is not sure
    assert said(view, PEAK) is None


def test_a_stop_within_a_minute():
    good = [one((1 + 9 * n) * M, 5, 4 * M, stop=5, stop_at=n * 30 * S) for n in range(3)]
    assert said(view_of(*good), STOP) == ("3 of 3 trades had a stop within 1 min.", "")
    late = one(40 * M, 5, 4 * M, stop=5, stop_at=61 * S)
    never = one(50 * M, 5, 4 * M)
    short = one(60 * M, 5, 30 * S)  # closed before the minute was over
    assert said(view_of(*good, late, never, short), STOP) == (
        "3 of 5 trades had a stop within 1 min.",
        "One more closed within 1 min without a stop.",
    )
    shorter = one(70 * M, 5, 20 * S)
    assert said(view_of(*good, short, shorter), STOP)[1] == (
        "2 more closed within 1 min without a stop."
    )
    just_open = [entry("lv_1", 1, 80 * M, "o")]
    assert said(view_of(*good, just_open), STOP) == ("3 of 3 trades had a stop within 1 min.", "")
    assert said(view_of(*good[:2]), STOP) is None
    view = view_of(*good, never)
    assert said(view, STOP)[0].startswith("3 of 4 ")
    view["trades"][3]["incomplete"] = ["gap"]  # a stop there may have been missed
    assert said(view, STOP)[0].startswith("3 of 3 ")


def test_a_stop_taken_off_later_was_there_in_time():
    """The time without a stop alone would say otherwise."""
    gone = one(40 * M, 5, 4 * M, stop=5)
    assert gone[3]["frame"]["event"] == "canceled"
    gone[3]["frame"]["time"] = gone[3]["recv_ms"] = gone[0]["frame"]["time"] + 30 * S
    good = [one((1 + 9 * n) * M, 5, 4 * M, stop=5) for n in range(2)]
    view = view_of(*good, sorted(gone, key=lambda r: r["recv_ms"]))
    assert view["trades"][2]["no_stop_sec"] > 60 and view["trades"][2]["first_stop_sec"] == 0
    assert said(view, STOP)[0] == "3 of 3 trades had a stop within 1 min."


def test_the_stop_is_left_to_kept_where_that_has_it(tmp_path):
    view = view_of(*(one((1 + 9 * n) * M, 5, 4 * M, stop=5) for n in range(3)))
    kept = {"kept": [{"key": "stop"}], "flagged": [], "open": 0, "trades": 3, "peak": None}
    assert df._stop(df._Day(view, kept, 5.0)) is None
    assert df._stop(df._Day(view, {**kept, "kept": [{"key": "size"}]}, 5.0)) is not None


# ---- a rule made looser


def change(at, text_new=5, applied=True, rule="max_trades", param="max", **more):
    return {"time_ms": at, "rule": rule, "param": param, "old": 2, "new": text_new,
            "direction": "looser", "applied": applied, **more}  # fmt: skip


def looser(*changes, plan=()):
    """The fact of a day with a loss at minute 2 and these changes, their times after it."""
    view = view_of(*chain((-5, 0), (3, 90)))
    lost = view["trades"][0]["exit_ms"]
    view["settings"]["changes"] = [{**c, "time_ms": lost + c["time_ms"]} for c in changes]
    view["settings"]["loosened"] = [{**c, "time_ms": lost + c["time_ms"]} for c in plan]
    found = df.day_fact(view, None, 0, None)
    return (found["text"], found["note"]) if found["key"] == "looser" else None


def test_a_rule_made_looser_after_a_loss_comes_first():
    note = "Max trades per day: 2 → 5."
    assert looser(change(124 * S)) == (
        "At {t} you made a rule looser, 2 min 4 s after a loss.", note,
    )  # fmt: skip
    assert looser(change(124 * S, applied=False)) == (
        "At {t} you tried to make a rule looser, 2 min 4 s after a loss.",
        f"{note} It waits until the next trading day.",
    )
    assert looser(change(10 * M)) and not looser(change(10 * M + 1)) and not looser(change(-1))


def test_several_rules_in_one_save():
    two = [change(M), change(M, 9, rule="max_losses")]
    assert looser(*two) == (
        "At {t} you made 2 rules looser, 1 min after a loss.",
        "Max trades per day: 2 → 5. Max losing trades per day: 2 → 9.",
    )
    more = [*two, change(M, 90, rule="no_stop", param="alert_sec")]
    assert looser(*more)[1].endswith("2 → 9. And 1 more.")
    waits = [{**c, "applied": False} for c in two]
    assert looser(*waits)[1].endswith("2 → 9. They wait until the next trading day.")
    # another save later is not a part of it
    assert looser(change(M), change(2 * M, 9))[0].startswith("At {t} you made a rule looser, 1 min")


def test_the_mode_and_the_day_plan_can_be_made_looser_too():
    mode = change(M, False, applied=False, rule=None, param="enabled", section="lock")
    assert looser(mode) == (
        "At {t} you tried to make your rules looser, 1 min after a loss.",
        "Steady → Flexible. It waits until the next trading day.",
    )
    plan = {"time_ms": 30 * S, "by": "plan", "text": "Max trades per day: 2 → 4"}
    assert looser(change(M), plan=[plan]) == (
        "At {t} you made a rule looser, 30 s after a loss.",
        "Max trades per day: 2 → 4 (day plan).",
    )
    assert not looser(plan=[{**plan, "by": "settings"}])  # it is among the changes


def test_what_is_no_rule_or_not_looser_is_not_told():
    assert not looser(change(M, rule=None, param="r_band"))  # what counts as a scratch
    assert not looser(change(M, rule=None, param="enabled", section="telegram"))
    assert not looser({**change(M), "direction": "tighter"})


# ---- several accounts, two environments, the page


def test_a_copied_entry_counts_once(tmp_path):
    parts = [copied(M, "a", -5.0, -9.0), copied(3 * M, "b", 2.0, 3.0), copied(9 * M, "c", 4.0, 1.0)]
    records = live(0, *sorted((r for p in parts for r in p), key=lambda r: r["recv_ms"]),
                   accounts=BOTH)  # fmt: skip
    html, v = report(tmp_path, records, rules(OFF))
    whole = v["fact"]
    assert whole["text"] == "After a loss you entered again once, in 1 min."
    assert whole["note"] == "A copied entry counts once."
    assert [a["fact"]["note"] for a in v["accounts"]] == ["", ""]
    assert words(html, "fact") == [
        ["How you traded", "After a loss you entered again once, in 1\u00a0min.", whole["note"]]
    ]


def test_money_and_the_peak_are_of_one_account(tmp_path):
    parts = [one(at, usd, stop=5, account=a) for at, usd in ((M, -5), (3 * M, 9)) for a in BOTH]
    records = sorted((r for p in parts for r in p), key=lambda r: r["recv_ms"])
    view = day_view(live(0, *records, accounts=BOTH), DAY)
    day = df._Day(view, {"kept": None}, 5.0)
    assert [q(day) is None for q in df.QUESTIONS] == [False, True, True, True, True]


def test_copies_that_ended_apart_are_not_one_case():
    results = ((5, 5), (5, 4), (5, -1), (-5, -5), (-5, -4), (-5, -3))
    parts = [
        one(n * 5 * M, usd, account=a)
        for n, pair in enumerate(results, 1)
        for a, usd in zip(BOTH, pair, strict=True)
    ]
    records = sorted((r for p in parts for r in p), key=lambda r: r["recv_ms"])
    view = day_view(live(0, *records, accounts=BOTH), DAY)
    assert df._held(df._Day(view, None, 5.0)) is None  # two won and three lost
    apart = next(t for t in view["trades"] if t["outcome"] == "loss")  # beside a win of 5
    apart.update(incomplete=["gap"], outcome="unknown")  # interrupted there: the other one knows
    note = df._held(df._Day(view, None, 5.0))["note"]
    assert note == "Median of 3 winning trades and 3 losing ones. A copied entry counts once."


def test_sandbox_and_live_have_their_own(tmp_path):
    write_day(tmp_path, SWITCH)
    log = read_runs(tmp_path / f"events_{DAY}.jsonl")
    v = json.loads(DATA.search(report_html(log, tmp_path, DAY, None, None))[1])
    [sandbox] = v["others"]
    assert v["env"] == "Live" and v["accounts"][0]["fact"] is None  # one trade
    assert sandbox["accounts"][0]["fact"]["text"].startswith("After a loss you entered again once")


def test_the_page_puts_the_time_of_day_in(tmp_path):
    records = live(0, *trade("lv_1", M, "a", 9.0), *trade("lv_1", 9 * M, "b", 5.0))
    html, v = report(tmp_path, records, rules(OFF))
    assert v["accounts"][0]["fact"]["key"] == "peak"
    [[_, text]] = words(html, "fact")
    head, time = text.rsplit(" ", 1)
    assert head == "The peak of the day came with your last trade, at"
    assert len(time) == 6 and time[2] == ":" and "{t}" not in html.split("const ")[-1]


def test_the_times_of_the_settings_are_by_the_server_clock():
    """The list beside the limits loosened and the trades has their clock."""
    records = live(0, entry("lv_1", 1, M, "a"), leave("lv_1", 2, 2 * M, "a", 1.0))
    pc_behind, made = 13_700, change(0)
    del made["time_ms"]  # it is the time of its record
    meta = {"type": "alert_settings", "first": False, "effective": {}, "changes": [made]}
    noon = records[-1]["recv_ms"]
    for r in records:
        r["recv_ms"] -= pc_behind
    records += [{"recv_ms": noon, "src": "meta", "frame": meta},
                {"recv_ms": noon + 1, "src": "meta", "frame": {"type": "alerts_off"}}]  # fmt: skip
    settings = day_view(records, DAY)["settings"]
    assert [c["time_ms"] for c in settings["changes"]] == [noon + pc_behind]
    assert settings["alerts_off"] == [noon + 1 + pc_behind]
