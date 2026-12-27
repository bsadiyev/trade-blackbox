"""One dictionary of alert words and shapes on every screen (D138)."""

from __future__ import annotations

import json
import re
from importlib.resources import files

import pytest

from blackbox.alerts.editor import form_schema
from blackbox.alerts.engine import TEMPLATES
from blackbox.alerts.params import SEVERITIES
from blackbox.breaks import LEVEL_WORDS, PAUSE_CODES, STATE_CODES, alert_label, alert_word
from blackbox.telegram import SEVERITY_MARK

WEB = files("blackbox").joinpath("web")
PAGES = ("session.html", "dashboard.html", "sounds.js", "rules.js")  # each draws the levels itself


def _text(name):
    return WEB.joinpath(name).read_text("utf-8")


def _names(text):
    listed = re.search(r"const LEVEL_NAME = \{(.*?)\};", text)[1]
    return dict(re.findall(r'(\w+): "([^"]+)"', listed))


def _shapes(text):
    listed = re.search(r"const SHAPES = \{(.*?)\n\s*\};", text, re.S)[1]
    found = dict(re.findall(r"(\w+): '(<[^']+>)'", listed))
    found.setdefault("info", found.get("flat"))  # the session screen draws "nothing" the same way
    return {level: found[level] for level in LEVEL_WORDS}


def test_every_screen_has_the_same_names_and_shapes():
    assert list(LEVEL_WORDS) == list(SEVERITIES) == list(SEVERITY_MARK)
    first = _shapes(_text(PAGES[0]))
    assert len(set(first.values())) == 4
    for page in PAGES:
        assert _names(_text(page)) == LEVEL_WORDS, page
        assert _shapes(_text(page)) == first, page
    # the guide on the app page, and the limit's flag on the day plan
    guide = _text("app.html").split('<table class="signs"')[1].split("</table>")[0]
    for level, word in LEVEL_WORDS.items():
        sign = f'<svg class="tb-shape is-{level}" viewBox="0 0 12 12" aria-hidden="true">'
        assert f"<i>{sign}{first[level]}</svg></i>{word}</th>" in guide, level
    assert first["limit"] in _text("plan.html")
    legend = _text("dashboard.html").split("How to read it")[1]
    for level, word in LEVEL_WORDS.items():
        assert f'<div class="lvl {level}">${{icon("{level}", "{word}")}}<b>{word}</b>' in legend


def test_the_rules_page_offers_the_levels_by_the_same_names():
    rules = [r for section in form_schema()["sections"] for r in section["rules"]]
    levels = [
        f for r in rules if not r["always"] for f in r["fields"] if f["param"] == "severity"
    ]  # fmt: skip
    assert len(levels) > 15
    (reminder,) = [
        f for r in rules if r["name"] == "no_plan" for f in r["fields"] if f["param"] == "severity"
    ]  # fmt: skip
    for field in levels:
        words = {level: said for level, said, _ in field["choices"]}
        if field is reminder:  # nothing is broken: never red (D169)
            assert words == {level: LEVEL_WORDS[level] for level in ("info", "pause")}
        elif field["label"] == "Level":
            assert words == LEVEL_WORDS
        else:  # what the counter does at its limit
            assert words == {**LEVEL_WORDS, "limit": "End the day"}
    # a rule without a switch has one level: red after the press (D168), a note (D176, D186)
    always = [r for r in rules if r["always"]]
    assert [r["name"] for r in always] == ["day_closed", "resting_order", "firm_limit"]
    assert not [f for r in always for f in r["fields"] if f["param"] == "severity"]


def test_no_text_calls_a_rule_break_or_a_level_by_an_old_word():
    old = re.compile(r"\b(violations?|rules? broken)\b(?![\w-]*[:\"'`)}\]=])", re.I)
    for page in ("session.html", "plan.html", "checkout.html", "app.html", "dashboard.html"):
        text = re.sub(
            r"<style>.*?</style>|<!--.*?-->|/\*.*?\*/|(?<!:)//[^\n]*", "", _text(page), flags=re.S
        )
        text = re.sub(r"is-violation|--violation[\w-]*|_violations?", "", text)
        assert not old.findall(text), page
    for cls in TEMPLATES.values():
        for said in (cls.title, cls.description, *(p.help for p in cls.schema())):
            assert not re.search(r"violation", said, re.I), said
    schema = form_schema()
    rules = [r for section in schema["sections"] for r in section["rules"]]
    for said in re.findall(r'"([^"]*)"(?!:)', json.dumps([[r["title"], r["text"]] for r in rules])):
        assert not re.search(r"violation", said, re.I), said


@pytest.mark.parametrize(
    "code, level, word",
    [
        ("no_stop", "violation", "Rule break"),
        ("no_stop", "info", "Quiet note"),  # a short time without a stop
        ("fast_reentry", "pause", "Rule break"),
        ("fast_reentry", "limit", "Rule break"),  # the level is the trader's choice
        ("entry_over_limit", "violation", "Rule break"),
        ("entry_in_countdown", "violation", "Rule break"),
        ("loss_streak", "pause", "Pause"),
        ("scheduled_break", "pause", "Pause"),
        ("loss_streak", "violation", "Red alert"),  # another level starts no countdown
        ("daily_limit", "limit", "Limit"),
        ("state_limit", "info", "Quiet note"),  # the day goes on
        ("peak_giveback", "pause", "Amber alert"),
        ("no_plan", "pause", "Reminder"),
        ("no_plan", "info", "Reminder"),
    ],
)
def test_the_word_says_what_the_alert_is(code, level, word):
    assert alert_word({"code": code, "severity": level}) == word
    assert alert_label({"code": code, "severity": level}).startswith(f"{word} · ")


def test_a_pause_is_no_rule_break():
    assert set(PAUSE_CODES) < STATE_CODES
