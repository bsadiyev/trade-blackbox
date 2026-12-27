"""D161: a day is counted only by the rules that were on. Which rules can be broken, when the day
had one, what the screens say when it had none, and the rule that has no switch."""

from __future__ import annotations

import json
import random

import pytest
from random_days import Firm, whole_day
from test_alerts import S, long_trade, loss
from test_live_alerts import Clock, file_alerts, make, run_live
from test_lock_option import DAY, OFF, record
from test_rebuild import T0
from test_report_page import words
from test_report_view import DATA
from test_rule_while_on import MIN, day, limit
from test_session import view_of

from blackbox.alerts import parse, replay, write_alerts
from blackbox.alerts.editor import ONLY_AFTER, form_data, form_schema, silent_sounds
from blackbox.alerts.engine import TEMPLATES
from blackbox.alerts.live import read_alert_file, read_alert_rows, rules_view
from blackbox.alerts.lock import lock_for_day, settings_from_record
from blackbox.alerts.signals import KINDS, kind_of
from blackbox.breaks import can_break, is_break
from blackbox.checkout import facts
from blackbox.dashboard import report_html
from blackbox.presses import record_press
from blackbox.session import signal
from blackbox.view import day_view
from blackbox.watch import UNSET, said

NAMES = [r.name for r in parse({}).rules]


def rules(**own):
    """Only these rules are on, whatever a new trader starts with; none without arguments."""
    off = {name: {"enabled": False} for name in NAMES if name not in own}
    return parse({**OFF, "rules": {**off, **{k: {"enabled": True, **v} for k, v in own.items()}}})


def on(settings):
    return [(r.template, r.settings) for r in settings.rules if r.settings["enabled"]]


NONE = rules()
FAST = rules(fast_reentry={})


# --------------------------------------------------------------------------- can it be broken


@pytest.mark.parametrize(
    ("own", "can"),
    [
        ({}, False),  # "Entry after you ended the day" alone is the trader's own word
        ({"fast_reentry": {}}, True),
        ({"fast_reentry": {"severity": "info"}}, False),
        ({"size_vs_base": {}}, False),  # the usual risk is not set
        ({"size_vs_base": {"base_usd": 100.0}}, True),
        ({"no_plan": {}}, False),
        ({"no_plan": {"severity": "violation"}}, False),  # a reminder, however loud
        ({"peak_giveback": {"severity": "violation"}}, False),
        ({"tilt_burst": {"entries": 0, "loss_r": 0}}, False),
        ({"tilt_burst": {}}, True),
        ({"max": limit("trades", 5)}, True),
        ({"max": {**limit("trades", 5), "severity": "info"}}, True),  # an entry after it is a break
        ({"max": limit("breaks", 3)}, False),  # counts what others report
        ({"max": limit("breaks", 3), "fast_reentry": {}}, True),
        ({"state_counter": {}}, False),
        ({"state_counter": {}, "fast_reentry": {"severity": "info"}}, True),
        ({"state_counter": {}, "no_plan": {}}, False),  # not one of those it counts
        ({"cross_account": {}}, False),
        ({"cross_account": {}, "fast_reentry": {"severity": "info"}}, False),
        ({"scheduled_break": {"severity": "info"}}, False),  # and so is an entry in it (D169)
        ({"scheduled_break": {}}, True),  # an entry in it is a break
        ({"risk_zone": {"severity": "violation"}}, False),  # a good day is no rule broken (D169)
        ({"stop": {"template": "stop_within", "seconds": 30}}, True),
    ],
)
def test_a_note_a_reminder_or_a_rule_without_its_number_breaks_nothing(own, can):
    assert can_break(on(rules(**own))) is can


def test_a_rule_on_the_day_after_works_only_on_that_day():
    harsh = on(rules(after_violations={"action": "alert"}))
    assert not can_break(harsh) and can_break(harsh, marked=True)
    assert not can_break(on(rules(after_violations={"action": "reminder"})), marked=True)


NEEDS = {  # what a rule asks of the trader before it can report
    "size_vs_base": {"base_usd": 2.0},
    "risk_zone": {"threshold": 1.0},
    "scheduled_break": {"after_min": 2, "minutes": 5},
    "session_deadline": {"minutes": 10},
    "daily_limit": {"count": "trades", "max": 4},
    "stop_within": {"seconds": 10},
    "same_side_chain": {"reentries": 1, "window_min": 60},
    "trading_hours": {"start": "09:30", "end": "17:23", "timezone": "America/New_York"},
}


def alone(template):
    """The rule on its own, at each level."""
    own = {} if TEMPLATES[template].builtin else {"template": template}
    for level in ("info", "pause", "violation", "limit"):
        yield rules(**{template: {**own, "severity": level, **NEEDS.get(template, {})}})


def agrees(settings, days) -> int:
    """No rule break where the day "had nothing to break", and no sound in a row that says its rules
    are off. How many alerts there were."""
    off, seen = silent_sounds(settings, None)["off"], 0
    for records in days:
        alerts = replay(records, settings)
        seen += len(alerts)
        broken = [a.code for a in alerts if is_break({"code": a.code, "severity": a.severity})]
        assert not broken or can_break(on(settings)), (settings.rules, broken)
        kinds = {kind_of(a.code, a.severity, a.data) for a in alerts} - {None}
        assert not kinds & set(off), (settings.rules, kinds, off)
    return seen


def own(template, level):
    base = {} if TEMPLATES[template].builtin else {"template": template}
    return {template: {**base, "severity": level, **NEEDS.get(template, {})}}


LEVELS = ("info", "pause", "violation", "limit")
# in a replay there is no plan and no day before; the other two speak only of what others report
SILENT = ("no_plan", "after_violations", "cross_account", "state_counter")
RULES = sorted(name for name, rule in TEMPLATES.items() if not rule.always)


@pytest.mark.parametrize("template", RULES)
def test_what_a_rule_reports_agrees_with_what_is_said_of_it(template):
    """One rule on, on random days."""
    days = [whole_day(Firm(seed, actions=60)) for seed in range(3)]
    seen = sum(agrees(rules(**own(template, level)), days) for level in LEVELS)
    assert bool(seen) is (template not in SILENT)


@pytest.mark.parametrize("seeds", [range(n, n + 20) for n in (0, 20, 40)])
def test_what_any_rules_together_report_agrees_with_what_is_said_of_them(seeds):
    seen = set()
    for seed in seeds:
        rnd = random.Random(seed)
        some = {}
        for template in ("cross_account", "state_counter", *rnd.sample(RULES, rnd.choice((1, 2)))):
            some |= own(template, rnd.choice(LEVELS))
        if rnd.random() < 0.5:
            some["daily_limit"] = {**limit("breaks", 2), "severity": rnd.choice(LEVELS)}
        two = [whole_day(Firm(seed), Firm(seed + 100, account="acc_2"))]
        seen.add(agrees(rules(**some), two) > 0)
    assert seen == {True, False}


# --------------------------------------------------------------------------- the day on the screens


def three(*accounts):
    """The same three trades on each account: entries at minute 1, 5 and 12; the first one loses and
    the second one follows it after 235 s."""
    out = []
    for n, account in enumerate(accounts or ("acc_1",)):
        shift = n * 300
        mine = [
            *loss(MIN + shift, f"{account}a"),
            *long_trade(5 * MIN + shift, f"{account}b", 60 * S),
            *long_trade(12 * MIN + shift, f"{account}c", 60 * S),
        ]
        for r in mine:
            r["frame"]["account_id"] = r["frame"]["fill"]["account_id"] = account
        out += mine
    return out


def shown(*args, **more):
    """(the live view, the data of the report's page), as `written` makes them."""
    view, html = written(*args, **more)
    return view, json.loads(DATA.search(html)[1])


def written(tmp_path, records, first, *saves, until=20 * MIN, closed=None):
    """(the live view at `until`, the report of the day) with the rules `first` and those of each
    save, the day ended by the trader at `closed`."""
    start = {"recv_ms": T0, "src": "meta", "frame": {"type": "start"}}
    records = [start] + [r for r in day(records) if r["recv_ms"] <= T0 + until]
    rows: list = []
    closes = {} if closed is None else {DAY: float(T0 + closed)}
    versions = [(T0 + at, settings) for at, settings in saves]
    replay(records, first, versions=versions, closes=closes, rows=rows)
    path = tmp_path / f"alerts_{DAY}.jsonl"
    write_alerts(path, first, rows)
    presses = [] if closed is None else [press("close", closed)]
    view = day_view(iter(records), DAY, T0 + until, read_alert_file(path), presses)
    return view, report_html(iter(records), tmp_path, DAY, read_alert_rows(path), presses)


def press(kind, at):
    return {"kind": kind, "recv_ms": float(T0 + at), "server_ms": float(T0 + at)}


def figures(view):
    return [
        (f["label"], f["value"], f.get("note"))
        for f in view["session"]["today"]["facts"]
        if "rule" in f["label"].lower()
    ]


def test_a_day_without_rules_is_recorded_and_not_praised(tmp_path):
    view, report = shown(tmp_path, three(), NONE)
    sig = view["session"]["signal"]
    assert (sig["level"], sig["phrase"]) == ("rec", "Recording your day")
    assert sig["label"] == "Process mode · recording"
    assert sig["sub"][0] == "No rule is on, so nothing counts as a rule break."
    assert "No open positions." in sig["sub"][1]
    assert figures(view) == [] and view["session"]["today"]["kept"] == []
    f = facts(view, [press("urge", 6 * MIN)])
    assert f["kept"] == [] and f["watch"]["ever"] is False
    assert f["watch"]["day"] == "No rule was on this day."
    assert (f["urges_calm"], f["urges_over"]) == (0, 1)  # an entry 6 min after the press
    (account,) = report["accounts"]
    assert account["breaks"] is None and account["chronology"]["counted"]["of"] == 0
    # the alerts did not run: nothing is known, as before
    view = day_view(iter(day(three())), DAY, T0 + 20 * MIN)
    assert view["rules"]["watch"] is None
    assert view["session"]["signal"]["phrase"] == "Your day so far"  # no frame for minutes (D170)
    assert facts(view, [])["watch"] is None


def test_without_the_recording_the_day_is_not_said_to_be_recorded():
    watch = said(rules_view([NONE.config_record()])["watch"], 0.0)
    view = view_of(()) | {"rules": {"watch": watch}, "status": {"recording": False}}
    sig = signal(view, [], set(), T0 + MIN)
    assert (sig["phrase"], sig["label"]) == ("Your day so far", "Process mode · not recording")
    assert sig["sub"] == ["No rule is on, so nothing counts as a rule break."]


@pytest.mark.parametrize("why", [{"stopped": True}, {"account_age_sec": 120}])
def test_with_rules_on_a_day_nobody_records_is_not_in_order(why):
    """Recording stopped, or no frame from the firm for 45 s (D170). What was seen stays."""
    live = {"mode": "live", "recording": False, **why}
    view = view_of(()) | {"status": live}
    sig = signal(view, [], set(), T0 + MIN)
    assert (sig["level"], sig["phrase"]) == ("rec", "Your day so far")
    assert sig["label"] == "Process mode · not recording"
    assert sig["sub"] == ["Your rules are not checked while nothing is recorded."]
    ended = signal(view, [], set(), T0 + MIN, closed_ms=T0)
    assert ended["phrase"] == "Day ended"
    broken = {"code": "no_stop", "severity": "violation", "time_ms": T0, "message": "x"}
    late = {"code": "fast_reentry", "severity": "violation", "time_ms": T0, "message": "too soon"}
    for alert in (broken | {"code": "stop_widened"}, late):
        assert signal(view | {"alerts": [alert]}, [], set(), T0 + 1000)["level"] == "violation"
    pause = {"start_ms": T0, "end_ms": T0 + 5 * MIN, "released_ms": None, "streak": 2}
    assert signal(view, [pause], set(), T0 + MIN)["level"] == "pause"
    # a finished day and the replay of the demo are no recorder that stopped
    for calm in ({"mode": "report", "recording": False}, live | {"replay": True}):
        assert signal(view | {"status": calm}, [], set(), T0 + MIN)["phrase"] == "In order"


def test_a_rule_turned_on_at_noon_counts_from_there(tmp_path):
    view, report = shown(tmp_path, three(), NONE, (10 * MIN, FAST))
    assert view["session"]["signal"]["phrase"] == "In order"
    assert figures(view) == [
        ("Trades within your rules", "1 of 1", "since 17:30"),
        ("Rule breaks today", "0", None),
    ]
    f = facts(view, [])
    assert f["watch"]["head"] == "Your rules were on from 17:30." and f["watch"]["outside"] == 2
    assert f["kept"][0]["note"] == "since 17:30"
    (account,) = report["accounts"]
    assert account["chronology"]["counted"] == {"clean": 1, "of": 1, "breaks": 0, "late": 0}
    assert account["breaks"] == 0


def test_rules_taken_off_keep_what_was_counted_until_then(tmp_path):
    strict = rules(fast_reentry={"window_sec": 240})
    view, report = shown(tmp_path, three(), strict, (10 * MIN, NONE))
    sig = view["session"]["signal"]
    assert sig["phrase"] == "Recording your day"
    assert sig["sub"][0] == (
        "No rule has been on since 17:30, so nothing counts as a rule break now."
    )
    assert figures(view) == [
        ("Trades within your rules", "1 of 2", "until 17:30"),
        ("Rule breaks today", "1", None),
    ]
    assert report["accounts"][0]["breaks"] == 1
    # on again: the parts between are not told one by one
    view, _ = shown(tmp_path, three(), strict, (3 * MIN, NONE), (10 * MIN, strict))
    assert figures(view)[0] == ("Trades within your rules", "2 of 2", "while your rules were on")


def test_the_usual_risk_that_is_not_set_is_said(tmp_path):
    both = rules(fast_reentry={}, size_vs_base={})
    view, report = shown(tmp_path, three(), both)
    sig = view["session"]["signal"]
    assert sig["phrase"] == "In order" and sig["sub"][-1] == UNSET
    assert report["rules"]["watch"]["unset"] and report["rules"]["watch"]["signs"] == [
        "fast re-entry"
    ]
    view, _ = shown(tmp_path, three(), rules(size_vs_base={}))
    sig = view["session"]["signal"]
    assert sig["phrase"] == "Recording your day" and sig["sub"][0] == UNSET
    assert sig["sub"].count(UNSET) == 1
    view, _ = shown(tmp_path, three(), rules(fast_reentry={}, size_vs_base={"base_usd": 50.0}))
    assert UNSET not in view["session"]["signal"]["sub"]


CLOSED = 11 * MIN  # "End the day", and an entry a minute later


@pytest.mark.parametrize(
    ("first", "at", "then", "counted"),
    [
        (NONE, 11.5, FAST, {"clean": 0, "of": 1, "breaks": 1, "late": 0}),  # on before the entry
        (NONE, 12.5, FAST, {"clean": 0, "of": 0, "breaks": 0, "late": 1}),  # on after it
        (FAST, 11.5, NONE, {"clean": 2, "of": 2, "breaks": 0, "late": 1}),  # off before the entry
        (FAST, 12.5, NONE, {"clean": 2, "of": 3, "breaks": 1, "late": 0}),  # off after it
    ],
)
def test_rules_switched_around_the_end_of_the_day(tmp_path, first, at, then, counted):
    _, report = shown(tmp_path, three(), first, (int(at * MIN), then), closed=CLOSED)
    (account,) = report["accounts"]
    assert account["chronology"]["counted"] == counted
    assert account["breaks"] == 1


def kpi(html, title):
    """The figure under this title and the line below it."""
    text = words(html, "kpis")[0]
    return text[text.index(title) + 1 :][:2]


def test_the_page_of_the_report_says_when_the_rules_were_on(tmp_path):
    mine = "Trades within your rules"
    _, html = written(tmp_path, three(), NONE)
    day, kpis = words(html, "day", "kpis")
    assert kpi(html, mine) == ["—", "no rule was on this day"]
    assert not {"Kept", "First rule break", "Entries during a pause", "no sign"} & set(day)
    assert "Urge presses" in day and "Rule breaks" not in " ".join(day + kpis)

    _, html = written(tmp_path, three(), NONE, closed=CLOSED)
    assert kpi(html, mine) == ["—", "no rule was on this day · 1 entry after you ended the day"]

    _, html = written(tmp_path, three(), NONE, (10 * MIN, FAST))
    assert kpi(html, mine) == ["1 / 1", "since 17:30 · no rule breaks"]
    day = words(html, "day")[0]
    assert day[day.index("no sign") + 1] == "no fast re-entry since 17:30"
    assert day[day.index("First rule break") + 1] == "none"
    kept = day.index("Kept")
    assert day[kept + 2 : kept + 5] == [mine, "since 17:30", "1 of 1"]

    _, html = written(tmp_path, three("acc_1", "acc_2"), NONE, (10 * MIN, FAST))
    assert "Your rules were on from 17:30." in words(html, "accounts")[0][1]
    _, html = written(tmp_path, three("acc_1", "acc_2"), NONE)
    assert "No rule was on this day." in words(html, "accounts")[0][1]


def test_an_entry_after_the_day_is_a_rule_break_without_any_rule(tmp_path):
    """And no trade within the rules or not: there were none."""
    view, report = shown(tmp_path, three(), NONE, until=12 * MIN + 30 * S, closed=CLOSED)
    sig, (tile,) = view["session"]["signal"], view["session"]["accounts"]
    assert sig["phrase"] == "Entry after you ended the day."
    assert (sig["level"], tile["level"]) == ("violation", "violation")  # off, and red
    assert figures(view) == [("Rule breaks today", "1", None)]
    assert report["accounts"][0]["breaks"] == 1
    red = rules(day_closed={})
    view, _ = shown(tmp_path, three(), red, until=12 * MIN + 30 * S, closed=CLOSED)
    sig, (tile,) = view["session"]["signal"], view["session"]["accounts"]
    assert (sig["level"], tile["level"]) == ("violation", "violation")


def test_each_account_has_its_own_count(tmp_path):
    records = [
        r for r in three("acc_1", "acc_2", "acc_3")
        if not (r["frame"]["account_id"] == "acc_3" and r["frame"]["fill"]["id"][5] == "b")
    ]  # fmt: skip
    strict = rules(fast_reentry={"window_sec": 240})
    view, report = shown(tmp_path, records, strict, (11 * MIN, NONE))
    assert [
        (a["no"], a["breaks"], *(a["chronology"]["counted"][k] for k in ("clean", "of")))
        for a in report["accounts"]
    ] == [(1, 1, 1, 2), (2, 1, 1, 2), (3, 0, 1, 1)]  # fmt: skip
    assert figures(view)[0] == ("Trades within your rules", "1 of 2", "until 17:31")  # copies


@pytest.mark.parametrize("then", [NONE, rules(peak_giveback={})])
def test_a_pause_or_a_limit_that_holds_is_shown_though_its_rule_was_taken_off(tmp_path, then):
    twice = [*loss(MIN, "a"), *loss(2 * MIN, "b")]
    pause = rules(loss_streak={"losses": 2, "countdown_sec": 600})
    view, _ = shown(tmp_path, twice, pause, (3 * MIN, then), until=5 * MIN)
    assert view["session"]["signal"]["level"] == "pause"
    view, _ = shown(tmp_path, twice, rules(max=limit("trades", 2)), (3 * MIN, then), until=5 * MIN)
    assert view["session"]["signal"]["phrase"] == "Day over."


def test_what_was_on_is_said_as_it_was():
    def words(*settings):
        rows = [settings[0].config_record()]
        for n, s in enumerate(settings[1:], 1):
            rows.append({**s.config_record(), "type": "settings", "recv_ms": T0 + n * 5 * MIN})
        w = said(rules_view(rows)["watch"], 0.0)
        return w["day"], w["reason"]

    notes = rules(peak_giveback={}, size_vs_base={})
    assert words(notes) == (
        "Only notes and reminders were on this day, and usual risk was not set.",
        "Only notes and reminders are on, so nothing counts as a rule break.",
    )
    assert words(rules(max=limit("breaks", 3))) == (
        "The rules that were on this day depended on others that were off.",
        "The rules that are on depend on others that are off, so nothing counts as a rule break.",
    )
    assert words(rules(size_vs_base={})) == (
        "Usual risk was not set, so your only rule could not work.", UNSET,
    )  # fmt: skip
    assert words(FAST, notes)[1].startswith("Only notes and reminders have been on since 17:25")
    assert words(FAST) == (None, None)


def test_the_time_of_the_rules_in_words():
    def words(*spans):
        w = {"spans": spans, "now": True, "signs": [], "last": {"unset": False}}
        got = said(w, 0.0)
        return got["when"], got["head"]

    m = 60_000
    assert words([None, None]) == (None, None)
    assert words([T0, None]) == ("since 17:20", "Your rules were on from 17:20.")
    assert words([None, T0]) == ("until 17:20", "Your rules were on until 17:20.")
    assert words([T0, T0 + 5 * m]) == ("17:20 to 17:25", "Your rules were on from 17:20 to 17:25.")
    assert words([T0, T0 + 1]) == ("at 17:20", "Your rules were on only for a moment at 17:20.")
    assert words([None, T0], [T0 + m, None]) == (
        "while your rules were on", "Your rules were on for a part of the day.",
    )  # fmt: skip


def test_the_plan_that_follows_new_settings_is_one_change_with_them():
    """Its line comes again after them, with the time it was saved."""
    settings = {**FAST.config_record(), "type": "settings", "recv_ms": T0 + 600 * S}
    plan = {"type": "plan", "recv_ms": T0 + 60 * S, "rules": {}}
    rows = [NONE.config_record(), plan, settings, plan]
    assert rules_view(rows)["watch"]["spans"] == [[T0 + 600 * S, None]]


# --------------------------------------------------------------------------- without a switch


@pytest.mark.parametrize(
    ("table", "level"),
    [
        ({}, "violation"),
        ({"enabled": False}, "pause"),
        ({"severity": "info"}, "pause"),
        ({"severity": "pause"}, "pause"),
        ({"severity": "limit"}, "violation"),
        ({"enabled": False, "severity": "violation"}, "pause"),
    ],
)
def test_an_older_file_is_read_as_on_and_nothing_was_loosened(tmp_path, table, level):
    """What the settings of the day said before the update is no change of the trader's."""
    new = parse({**OFF, "rules": {"day_closed": table}})
    (rule,) = [r for r in new.rules if r.name == "day_closed"]
    assert rule.settings["enabled"] is True and rule.settings["severity"] == "violation"
    before = parse(OFF)
    old = record(T0, before, first=True)  # as the version before this one wrote it
    old["frame"]["effective"]["rules"]["day_closed"]["params"] |= table
    then = settings_from_record(old["frame"]["effective"])  # the recorded day stays as it was
    assert [r.settings["severity"] for r in then.rules if r.name == "day_closed"] == [level]
    log = tmp_path / f"events_{DAY}.jsonl"
    log.write_text(json.dumps(old) + "\n", encoding="utf-8")
    effective, change = lock_for_day(new, log)
    assert form_data(effective)["rules"] == form_data(new)["rules"]
    assert not change.get("loosened")


def test_live_the_rule_reports_with_every_rule_off(tmp_path):
    clock = Clock(T0)
    off = {name: {"enabled": False} for name in NAMES}
    live, _ = make(tmp_path, off, clock)
    live.catch_up(tmp_path / "none.jsonl", DAY)
    live.notify_from = 0
    record_press(tmp_path, "close", T0 + 10 * S, float(T0 + 10 * S))
    run_live(live, clock, day(long_trade(30 * S, "a", 5 * S), end=60 * S))
    live.close()
    assert [(a["code"], a["severity"]) for a in file_alerts(tmp_path)] == [
        ("entry_after_close", "violation")
    ]


def test_the_rules_page_has_no_switch_for_it():
    fields = {r["name"]: r for s in form_schema()["sections"] for r in s["rules"]}
    assert [name for name, r in fields.items() if r["always"]] == [
        "day_closed", "resting_order", "firm_limit"
    ]  # fmt: skip
    assert "This rule has no switch" in fields["day_closed"]["text"]


# --------------------------------------------------------------------------- the sounds


def test_the_card_of_the_sounds_says_which_rules_are_off():
    every = {k.name for k in KINDS}
    got = silent_sounds(NONE, None)
    assert got["top"] == ["No rule is on.", ONLY_AFTER]
    assert set(got["off"]) == every
    assert got["off"]["no_stop"] == "Its rule is off." and got["off"]["limit"] == "No limit is on."
    assert got["off"]["after_limit"].startswith("No limit is on: this sounds only after you end")
    assert got["off"]["violation"] == "None of its rules is on."
    assert silent_sounds(rules(size_vs_base={}), None)["top"][0] == "Usual risk is not set."
    got = silent_sounds(rules(no_plan={}, no_stop={}), None)
    assert got["top"] is None and not {"no_plan", "no_stop"} & set(got["off"])
    assert "limit" in silent_sounds(rules(state_counter={}), None)["off"]
    assert "limit" not in silent_sounds(rules(state_counter={}, fast_reentry={}), None)["off"]
    assert not silent_sounds(rules(max=limit("trades", 5)), None)["off"].keys() & {
        "limit", "after_limit"
    }  # fmt: skip
