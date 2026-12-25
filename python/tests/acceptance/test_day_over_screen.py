"""Acceptance: the screens of a day that the limit on rule breaks closed, with a position open."""

from __future__ import annotations

import pytest
from test_alerts import S
from test_limit_closes_day import OPEN, REACHED, screen
from test_rebuild import T0
from test_rule_break_limit import MIN, TWO, trade
from test_session import T, position, view_of
from test_session import trade as closed_trade

from blackbox.alerts.editor import form_schema
from blackbox.alerts.engine import TEMPLATES
from blackbox.alerts.words import PARAM_TITLES, change_text
from blackbox.checkout import facts
from blackbox.session import position_rows, signal


@pytest.fixture
def view(tmp_path):
    return screen(tmp_path, OPEN, 5 * MIN + 30 * S)  # before its missing stop is reported


def test_the_open_risk_stays_in_today_when_the_limit_closes_the_day(view):
    s = view["session"]
    assert s["signal"]["phrase"] == "Day over." and view["positions"]
    labels = [f["label"] for f in s["today"]["facts"]]
    assert labels[0] == "Open risk at stop"
    assert "Trades within your rules" in labels and "Since the last loss" not in labels


def test_the_close_stands_above_the_alerts_that_led_to_it(view):
    rows = view["session"]["alerts"]
    assert rows[0]["text"] == "Ended by your limit on rule breaks"
    assert rows[0]["time_ms"] == rows[1]["time_ms"] == REACHED
    assert rows[1]["text"].startswith("Daily limit reached")


def test_the_check_out_has_the_limit_and_the_entries_after_it(tmp_path):
    f = facts(screen(tmp_path, [*TWO, *trade(10 * MIN, "c")], 30 * MIN), [])
    assert (f["limit_text"], f["limit_ms"], f["closed_ms"]) == ("2 rule breaks", REACHED, REACHED)
    assert f["late_entries"] == [T0 + 10 * MIN]


def test_a_day_without_a_limit_has_no_late_entries():
    f = facts(view_of(feed=[], trades=[closed_trade(1, 1, T) | {"no_stop_sec": 0.0}]), [])
    assert (f["limit_text"], f["late_entries"]) == ("", [])


def alert(code: str, severity: str) -> dict:
    return {"time_ms": T, "account": 1, "trade_no": 1, "code": code, "severity": severity,
            "message": "Something"}  # fmt: skip


@pytest.mark.parametrize(
    ("code", "severity", "label"),
    [
        ("size_vs_base", "pause", "Rule break · above your usual risk"),
        ("size_increase", "violation", "Rule break · size increase"),
        (
            "peak_giveback",
            "pause",
            "Amber alert · peak giveback",
        ),  # a state of the day, not a break
    ],
)
def test_the_signal_names_the_rule_in_words(code, severity, label):
    sig = signal(view_of(feed=[alert(code, severity)]), [], set(), T + S)
    assert sig["label"] == label


def test_the_result_of_an_open_position_says_what_it_paid_in_fees():
    [row] = position_rows([position(1, fees_usd=2.20)], [], set(), T)
    assert row["fees"] == "after $2.20 fees"
    [row] = position_rows([position(1)], [], set(), T)
    assert row["fees"] == ""


# --------------------------------------------------------------------------- the rules in words


def test_every_setting_has_a_name_in_words():
    schema = form_schema()
    for p in schema["telegram"]:  # the sounds have their own card
        assert p["name"] in PARAM_TITLES, p["name"]
        assert "_" not in p["title"] + p["help"], p["name"]
    rules = [r for s in schema["sections"] for r in s["rules"]]
    for f in [f for r in [*rules, schema["bands"]] for f in r["fields"]]:
        for text in (f["label"], f["note"], *(words for _, words, _ in f["choices"])):
            assert "_" not in text, text
    for cls in TEMPLATES.values():
        assert "_" not in cls.title + cls.description, cls.template


def change(rule, param, old, new, **more) -> dict:
    c = {"rule": rule, "param": param, "old": old, "new": new}
    return c | {"direction": "looser", "applied": False} | more


LATER = " (looser): from the next trading day"


@pytest.mark.parametrize(
    ("c", "text"),
    [
        (change("max_rule_breaks", "max", 3.0, 4.0), "Max rule breaks per day: 3 → 4"),
        (change("loss_streak", "enabled", True, False), "Losing streak: on → off"),
        (change("loss_streak", "countdown_sec", 120, 60),
         "Losing streak, pause: 2 → 1 min"),
        (change("my_rule", "max", 5, 6), "my rule: 5 → 6"),
        (change("my_rule", None, "present", "removed"), "my rule: removed"),
        (change("trading_hours", "end", "16:00", "17:00"), "Trading hours, to: 16:00 → 17:00"),
        (change(None, "second_recipient", True, False, section="telegram"),
         "Telegram, second recipient: on → off"),
        (change(None, "enabled", True, False, section="lock"), "Settings lock off"),
        (change(None, "r_band", 0.1, 0.2), "Result bands, with a stop: ±0.1 R → ±0.2 R"),
    ],
)  # fmt: skip
def test_a_waiting_change_reads_in_words(c, text):
    assert change_text(c) == text + LATER
