"""An alert says a time as the day report does: seconds up to a minute, then minutes (D182)."""

from __future__ import annotations

import inspect
import re

import pytest
from test_alerts import S, long_trade, loss, run, with_stop
from test_alerts_beyond_loss import on_account, stopped
from test_page_scripts import piece, ran
from test_rebuild import fill, heartbeat, stop_order

from blackbox.alerts import rules

ENTRY = fill(1, 0, "a", "buy", 1.0, 100.0, "long", 1.0)
STREAK = [*loss(0, "a"), *loss(30 * S, "b")]  # the second loss closed at 35 s
FIVE = {"loss_streak": {"countdown_sec": 300}}


@pytest.mark.parametrize(
    "records, settings, code, said",
    [
        (
            [*loss(0, "a"), *long_trade(25 * S, "b", S)],
            {},
            "fast_reentry",
            "Entry 20 s after a loss",
        ),
        (
            [*loss(0, "a"), *long_trade(90 * S, "b", S)],
            {"fast_reentry": {"window_sec": 120}},
            "fast_reentry",
            "Entry 1 min 25 s after a loss",
        ),
        (STREAK, FIVE, "loss_streak", "Loss 2 in a row. Pause 5 min"),
        (
            STREAK,
            {"loss_streak": {"countdown_sec": 90}},
            "loss_streak",
            "Loss 2 in a row. Pause 1 min 30 s",
        ),
        (
            [*STREAK, *long_trade(60 * S, "c", S)],
            FIVE,
            "entry_in_countdown",
            "Entry during the pause, 4 min 35 s before it ended",
        ),
        (
            [*STREAK, *on_account(long_trade(60 * S, "c", S), "acc_2")],
            FIVE,
            "cross_account",
            "Entry on account 2 during a pause on account 1, 4 min 35 s left",
        ),
        (
            [ENTRY, heartbeat(200 * S)],
            {"no_stop": {"alert_sec": 180}},
            "no_stop",
            "Position without a stop for 3 min",
        ),
        (
            [ENTRY, with_stop(100 * S, "a")],
            {"no_stop": {"alert_sec": 180}},
            "no_stop_short",
            "1 min 40 s without a stop",
        ),
        (
            [ENTRY, heartbeat(200 * S)],
            {"late": {"template": "stop_within", "seconds": 150}},
            "stop_late",
            "No stop 2 min 30 s after the entry",
        ),
        (
            [ENTRY, with_stop(0, "a"), stop_order(0, 3700 * S, "as", "sell", 1.0, 98.0, "updated")],
            {},
            "stop_widened",
            "Stop moved away 1 h 1 min after entry: 2.00x the first distance",
        ),
        (
            [
                ENTRY,
                with_stop(0, "a", size=5),
                fill(2, 370 * S, "b", "buy", 1.0, 100.0, "long", 2.0),
            ],
            {},
            "size_increase",
            "Size raised 6 min 10 s after entry: 1 -> 2",
        ),
        (
            stopped(long_trade(0, "a", 200 * S, size=3.0), 0, "a", size=3.0),
            {"size_vs_base": {"base_usd": 1.0, "pause_sec": 600}},
            "risk_pause",
            "Above your usual risk. Pause 10 min",
        ),
        (
            [
                *stopped(long_trade(0, "a", 200 * S, size=3.0), 0, "a", size=3.0),
                *long_trade(210 * S, "b", S),
            ],
            {"size_vs_base": {"base_usd": 1.0, "pause_sec": 600}},
            "entry_in_countdown",
            "Entry during the pause, 9 min 50 s before it ended",
        ),
        (
            [*long_trade(0, "a", 5 * S), *long_trade(90 * S, "b", 5 * S)],
            {"scheduled_break": {"enabled": True, "after_min": 1, "minutes": 5}},
            "entry_in_break",
            "Entry during the scheduled break, 4 min 30 s before it ended",
        ),
    ],
)
def test_an_alert_says_minutes_from_a_minute_on(records, settings, code, said):
    records = sorted(records, key=lambda r: r["frame"]["time"])
    assert said in [a.message for a in run(records, settings) if a.code == code]


def test_no_rule_writes_seconds_by_itself():
    """`in_words` knows when they become minutes. A rule added later goes through it too."""
    assert re.findall(r".*\} s\b.*", inspect.getsource(rules)) == []


REPORT = "".join(
    piece("dashboard.html", start, end)
    for start, end in (
        ("const esc = ", "\n"),
        ("const LEVELS = ", "const BREAKS"),
        ("const LEVEL_NAME = ", "// why a trade's numbers"),
        ("const GRAVE = ", '$("trades")'),
    )
)


@pytest.mark.parametrize("length", ["10 min", "600 s"])  # 600 s: a day recorded before
def test_the_tag_of_a_large_risk_has_its_pause_as_recorded(length):
    said = ran(
        f"""
        return ruleTags({{tags: [
          {{code: "size_vs_base", severity: "violation", word: "Rule break", times: 1,
            message: "Risk $300, 3.0x your usual $100"}},
          {{code: "risk_pause", severity: "pause", word: "Pause", times: 1,
            message: "Above your usual risk. Pause {length}", data: {{countdown_sec: 600}}}},
        ]}});
        """,
        REPORT,
    )
    whole = length.replace(" ", "\u00a0")  # on one line
    assert len(said) == 1 and f"Risk $300, 3.0× your usual $100 · pause {whole}</span>" in said[0]


def test_a_time_stays_on_one_line_of_the_report():
    said = ran(
        'return ["Size raised 6 min 10 s after entry: 2.5 -> 3.5", "Pause 5 min",'
        ' "1 h 5 min"].map(say);',
        piece("dashboard.html", "const say = ", "\nconst "),
    )
    assert said == [
        "Size raised 6\u00a0min\u00a010\u00a0s after entry: 2.5\u00a0→\u00a03.5",
        "Pause 5\u00a0min",
        "1\u00a0h\u00a05\u00a0min",
    ]


def test_a_time_stays_on_one_line_of_the_session_screen():
    script = "const esc = (x) => x;" + piece("session.html", "const words = ", "\n")
    said = ran(
        'return ["Moved 3 min 8 s after entry", "1 h 5 min", "2 adds: 1 → 3, 37 s",'
        ' "Size raised 1 min 24–27 s after entry", "59 s to 1 min 1 s"].map(words);',
        script,
    )
    signal = piece("session.html", "function subs(", "// ---- today (D102)")
    assert "words(sig.phrase)" in signal and "map(words)" in signal  # the large signal too
    assert said == [
        "Moved 3\u00a0min\u00a08\u00a0s after\u00a0entry",
        "1\u00a0h\u00a05\u00a0min",
        '2\u00a0adds: <span class="tb-keep">1 → 3,</span> 37\u00a0s',
        "Size raised 1\u00a0min\u00a024–\u206027\u00a0s after\u00a0entry",
        "59\u00a0s to 1\u00a0min\u00a01\u00a0s",
    ]
