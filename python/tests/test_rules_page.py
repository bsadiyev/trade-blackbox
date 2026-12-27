"""The Rules page (D139): its description covers every rule, and what it says of an edit, now or
from tomorrow, is what the settings lock does."""

from __future__ import annotations

import copy
import json
import random
import re
from importlib import resources

import pytest
from fakes import earlier_trade

from blackbox.alerts import layout
from blackbox.alerts.editor import form_data, form_schema, page_state, read_page, settings_data
from blackbox.alerts.engine import TEMPLATES
from blackbox.alerts.lock import lock_for_day
from blackbox.alerts.params import SEVERITIES
from blackbox.alerts.settings import OUTCOME_PARAMS, parse

SCRIPT = resources.files("blackbox").joinpath("web/rules.js").read_text("utf-8")


def lines():
    return [r for section in form_schema()["sections"] for r in section["rules"]]


def day_log(tmp_path, settings):
    """The log of a day that was recorded with `settings`, not the first one with a trade."""
    earlier_trade(tmp_path)
    _, record = lock_for_day(settings, tmp_path / "none.jsonl")
    log = tmp_path / "events.jsonl"
    frame = {"type": "alert_settings", **record}
    log.write_text(json.dumps({"recv_ms": 1, "src": "meta", "frame": frame}) + "\n", "utf-8")
    return log


def edited(saved, log=None, **rules):
    """`read_page` for the form with these settings of rules changed."""
    form = form_data(saved)
    for name, values in rules.items():
        form["rules"][name].update(values)
    return read_page({"settings": form}, saved, log)


# ---- the description


def test_every_setting_of_every_rule_is_on_the_page_once():
    for cls in TEMPLATES.values():
        for r in (r for r in lines() if r["template"] == cls.template):
            shown = [f["param"] for f in r["fields"]]
            shown += [f["units"][0] for f in r["fields"] if f["units"]]  # chosen beside the number
            missing = {p.name for p in cls.schema()} - set(shown) - {"enabled"}
            missing -= set(r["fixed"])
            # what ends the day has one level: a Limit, or red after the press (D168)
            # the firm's limit is a note (D176)
            one_level = cls.always or cls.template in ("daily_limit", "session_deadline")
            assert missing == ({"severity"} if one_level else set()), r["name"]
            assert len(shown) == len(set(shown)), r["name"]
    bands = [f["param"] for f in form_schema()["bands"]["fields"]]
    assert sorted(bands) == sorted(p.name for p in OUTCOME_PARAMS)


def test_the_texts_say_what_the_rules_do():
    """TB-56 and TB-58, D171. That a rest opens no second session on one day is held by
    `test_a_rest_within_one_day_opens_no_second_session`."""
    text = {r["name"]: r["text"] for r in lines()}
    by_level = text["size_vs_base"][1]
    assert set(by_level) == set(SEVERITIES)
    for level, words in by_level.items():
        assert "more than your “Alert above” threshold" in words
        assert ("without a pause" in words) == (level == "info"), level
    first = text["session_deadline"][1]["first_fill"]
    assert "One session a day" in first
    for words in (first, TEMPLATES["session_deadline"].description):
        assert "after midnight in New York, at least 4 hours after your last trade closes" in words


def test_every_kind_of_daily_limit_has_its_line():
    count = next(p for p in TEMPLATES["daily_limit"].schema() if p.name == "count")
    assert {r["fixed"]["count"] for r in lines() if r["fixed"]} == set(count.choices)


def test_a_field_offers_no_number_the_program_refuses():
    for r in lines():
        params = {p.name: p for p in TEMPLATES[r["template"]].schema()}
        for f in r["fields"]:
            if f["kind"] not in ("int", "float"):
                continue
            p = params[f["param"]]
            assert p.min is None or f["min"] >= p.min, (r["name"], f["param"])
            assert f["max"] is None or f["max"] == p.max, (r["name"], f["param"])
            assert f["whole"] or p.kind == "float", (r["name"], f["param"])


def test_the_page_has_the_words_of_every_rule():
    values = SCRIPT.split("const VALUE = {", 1)[1].split("\n  };", 1)[0]
    found = dict(re.findall(r"^    (\w+): (.*?(?=^    \w+: |\Z))", values, re.S | re.M))
    assert set(found) == {r["template"] for r in lines()}
    for name, words in found.items():
        params = {p.name for p in TEMPLATES[name].schema()}
        used = set(re.findall(r't\("(\w+)"\)', words)) | set(re.findall(r"\bv\.(\w+)", words))
        assert used <= params, name


# ---- what the lock does with the edits


def test_edits_say_what_waits_for_tomorrow(tmp_path):
    saved = parse({"rules": {"max_trades": {"template": "daily_limit", "max": 5}}})
    log = day_log(tmp_path, saved)
    _, preview = edited(
        saved, log, max_trades={"max": 3}, no_stop={"enabled": False}, loss_streak={"losses": 4}
    )
    assert {e["rule"]: (e["text"], e["waits"]) for e in preview["edits"]} == {
        "max_trades": ("Max trades per day: 5 → 3", False),
        "no_stop": ("Position without a stop: off", True),
        "loss_streak": ("Losing streak, losses in a row: 2 → 4", True),
    }


def test_a_rule_moves_as_a_whole(tmp_path):
    saved = parse({"rules": {"loss_streak": {"losses": 4}}})
    streak = {"losses": 3, "countdown_sec": 60}  # one stricter, one looser
    _, preview = edited(saved, day_log(tmp_path, saved), loss_streak=streak)
    assert [e["waits"] for e in preview["edits"]] == [True, True]


def test_the_bands_and_the_lock_wait(tmp_path):
    saved = parse({})
    form = form_data(saved)
    form["outcome"]["r_band"] = 0.2
    form["lock"]["enabled"] = False
    _, preview = read_page({"settings": form}, saved, day_log(tmp_path, saved))
    assert [(e["text"], e["waits"]) for e in preview["edits"]] == [
        ("Result bands, with a stop: ±0.1 R → ±0.2 R", True),
        ("Settings lock: off", True),
    ]
    assert preview["locked"]  # today it still holds


def test_random_edits_are_told_as_the_lock_holds_them(tmp_path):
    saved = parse(
        {
            "rules": {
                "max_loss_usd": {"template": "daily_limit", "count": "loss_usd", "max": 300},
                "stop_after_entry": {"template": "stop_within", "seconds": 60},
            }
        }
    )
    log, pick, moved = day_log(tmp_path, saved), random.Random(139), 0
    for _ in range(150):
        form = form_data(saved)
        for r in pick.sample(lines(), 4):
            values = form["rules"][r["name"]]
            if pick.random() < 0.3:
                values["enabled"] = not values["enabled"]
            for f in pick.sample(r["fields"], min(2, len(r["fields"]))):
                if f["kind"] in ("int", "float"):
                    top = f["max"] if f["max"] is not None else f["min"] + 50
                    values[f["param"]] = pick.randint(max(1, int(f["min"])), int(min(top, 900)))
                elif f["kind"] == "choice":
                    values[f["param"]] = pick.choice([c for c, _, ok in f["choices"] if ok])
        posted = copy.deepcopy(form)
        new, preview = read_page({"settings": form}, saved, log)
        assert form == posted  # the form is the page's: it is not changed here
        effective, record = lock_for_day(new, log)
        today = settings_data(effective)["rules"]
        after, before = settings_data(new)["rules"], settings_data(saved)["rules"]
        for e in preview["edits"]:
            name = e["rule"]
            moved += 1
            if e["waits"]:  # today stays as it was
                assert today.get(name, {"enabled": False}) != after[name]
            else:
                assert today[name] == after[name]
        told = {e["rule"] for e in preview["edits"]}
        changed = {n for n in after if after[n] != before.get(n)}
        assert changed <= told | {n for n in changed if not after[n]["enabled"]}
        assert [c["applied"] for c in record["changes"]] == [
            c["applied"] for c in preview["changes"]
        ]
    assert moved > 300


def test_a_zone_is_an_edit_only_when_the_trader_chose_it():
    saved = parse({"rules": {"trading_hours": {"template": "trading_hours", "enabled": False}}})
    form = form_data(saved)
    form["rules"]["trading_hours"]["enabled"] = True
    body = {"settings": form, "timezone": "Europe/Paris"}
    new, preview = read_page(body, saved, None, site=True)  # it gets the browser's zone (D137)
    assert settings_data(new)["rules"]["trading_hours"]["timezone"] == "Europe/Paris"
    assert [e["text"] for e in preview["edits"]] == ["Trading hours: on"]
    form["rules"]["trading_hours"].update(enabled=False, timezone="America/Chicago")
    _, preview = read_page(body, saved, None, site=True)
    assert [e["text"] for e in preview["edits"]] == [
        "Trading hours, time zone: local time → Chicago"
    ]


# ---- what is written


def test_an_untouched_line_of_the_page_is_not_written():
    saved = parse({})
    new, preview = read_page({"settings": form_data(saved)}, saved, None)
    assert settings_data(new) == settings_data(saved) and preview["edits"] == []
    new, preview = edited(saved, max_loss_usd={"enabled": True})
    added = set(settings_data(new)["rules"]) - set(settings_data(saved)["rules"])
    assert added == {"max_loss_usd"}
    assert [e["text"] for e in preview["edits"]] == ["Max loss per day, USD: on"]


def test_a_field_that_is_not_shown_goes_as_it_holds_today(tmp_path):
    saved = parse({})
    start = {"start": "11:11", "minutes": 90}  # counted from the first trade: no start is shown
    new, preview = edited(saved, day_log(tmp_path, saved), session_deadline=start)
    assert settings_data(new)["rules"]["session_deadline"]["start"] != "11:11"
    assert [(e["text"], e["waits"]) for e in preview["edits"]] == [
        ("Session length, ends after: 120 → 90 min", False)
    ]


def test_a_rule_removed_from_the_page_waits_like_one_turned_off(tmp_path):
    saved = parse({"rules": {"mine": {"template": "daily_limit", "max": 4}}})
    form = form_data(saved)
    del form["rules"]["mine"]
    new, preview = read_page({"settings": form}, saved, day_log(tmp_path, saved))
    assert "mine" not in settings_data(new)["rules"]
    assert [(e["rule"], e["waits"]) for e in preview["edits"]] == [("mine", True)]


def test_the_state_tells_today_from_what_is_saved(tmp_path):
    saved = parse({"rules": {"loss_streak": {"losses": 4}}})
    state = page_state(saved, None, day_log(tmp_path, parse({})))
    assert state["current"]["rules"]["loss_streak"]["losses"] == 4
    assert state["in_force"]["rules"]["loss_streak"]["losses"] == 2
    assert [c["rule"] for c in state["pending"]] == ["loss_streak"] and not state["first"]
    fresh = page_state(saved, None, tmp_path / "missing.jsonl")
    assert fresh["first"] and fresh["pending"] == [] and fresh["in_force"] == fresh["current"]


@pytest.mark.parametrize("sec, words", [(5, "5 s"), (60, "1 min"), (90, "90 s"), (600, "10 min")])
def test_a_length_of_time_reads_as_a_trader_says_it(sec, words):
    assert layout.duration(sec) == words
