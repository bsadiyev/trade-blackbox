"""The modes Flexible and Steady (D179): from when an edit counts, what the page says before a save
and after it, and what no mode allows. The answer "ends your day" is held against the alerts
themselves, counted again with the settings saved."""

from __future__ import annotations

import json
import random
from collections import Counter
from datetime import date

import pytest
from fakes import earlier_trade
from random_days import Firm, whole_day
from test_alerts import S, loss, win
from test_day_plan import timed
from test_midnight import DAY2, NIGHT
from test_over_midnight import held, night, of_market, out
from test_rebuild import T0, fill, heartbeat

from blackbox.alerts import modes, parse, replay, write_alerts
from blackbox.alerts.editor import _edits, form_data, page_state, read_page, settings_data
from blackbox.alerts.engine import TEMPLATES
from blackbox.alerts.held import held_before
from blackbox.alerts.live import read_alert_file, read_alert_rows
from blackbox.alerts.lock import apply_lock, lock_for_day, traded
from blackbox.alerts.modes import Moment, answer, today
from blackbox.alerts.params import compare
from blackbox.alerts.plan import page_state as plan_state
from blackbox.days import trading_day
from blackbox.rebuild import builder_for, read_log
from blackbox.view import day_view

DAY = trading_day(T0).isoformat()
MIN = 60 * S
LIMITS = ("daily_limit", "session_deadline", "state_limit")
SITE = Moment(site=True, demo=False, traded=True, recorded=True)
PC = Moment(site=False, demo=False, traded=True, recorded=True)


def limit(count, n, **more):
    return {"template": "daily_limit", "count": count, "max": n, **more}


def settings(steady=False, **own):
    return parse({"rules": own, "lock": {"enabled": steady}})


def changed(before, new):
    """The edits as the page gets them, and the settings in force after the save."""
    after, changes = apply_lock(before, new)
    return _edits(form_data(before), form_data(new), changes, None), after


def so_far(tmp_path, records, rules, now, plans=(), closed=False):
    """What the day has at `now`, as the server reads it: the view, the alert file and the plan."""
    rows, path = [], tmp_path / f"alerts_{DAY}.jsonl"
    # the clock of the live alerts goes on between the frames
    seen = [r for r in records if r["recv_ms"] <= now] + timed([heartbeat(now - T0)])
    replay(seen, rules, plans=plans, rows=rows)
    write_alerts(path, rules, rows)
    view = day_view(seen, DAY, pc_now_ms=now, alerts=read_alert_file(path))
    return today(view, read_alert_rows(path), plans[-1] if plans else None, closed, now)


def said(tmp_path, records, before, new, now, at=SITE, **more):
    edits, after = changed(before, new)
    day = so_far(tmp_path, records, before, now, **more)
    notes = answer(edits, before, after, new, False, at, day)
    return edits, notes


def day(*parts, end=20 * MIN):
    beats = [heartbeat(t) for t in range(7 * S, end, 15 * S)]
    return sorted(timed([r for p in parts for r in p] + beats), key=lambda r: r["recv_ms"])


# --------------------------------------------------------------------------- a number of the day


TWO_LOSSES = day(
    loss(0, "a"), loss(5 * MIN, "b"), win(9 * MIN, "c")
)  # three trades, two of them losing
AT = T0 + 15 * MIN


@pytest.mark.parametrize(
    ("rule", "have"),
    [
        (limit("trades", 3), "You already have 3 trades today."),
        (limit("losses", 2), "You already have 2 losing trades today."),
    ],
)
def test_a_limit_the_day_has_passed_ends_it_and_says_so_before(tmp_path, rule, have):
    off = settings(mine=limit(rule["count"], 50))
    (edit,), (note,) = said(tmp_path, TWO_LOSSES, off, settings(mine=rule), AT)
    assert edit["when"] == "ends" and note["head"] == have and note["limit"]
    assert note["text"] == (
        f"With a limit of {rule['max']} your day is over when you save, until {{tomorrow}}. "
        "Taking the limit off again does not open it."
    )
    roomy = settings(mine={**rule, "max": rule["max"] + 1})
    (edit,), notes = said(tmp_path, TWO_LOSSES, off, roomy, AT)
    assert edit["when"] == "now" and notes == []


def test_with_a_position_open_the_note_says_that_it_can_be_closed(tmp_path):
    """D187: the day is over for entries, the position stays the trader's to manage."""
    still = day(loss(0, "a"), loss(5 * MIN, "b"), win(9 * MIN, "c")[:-1])
    held = so_far(tmp_path, still, settings(mine=limit("trades", 50)), AT).open
    (_,), (note,) = said(
        tmp_path, still, settings(mine=limit("trades", 50)), settings(mine=limit("trades", 3)), AT
    )
    assert held == 1 and note["text"].endswith("You can still close your open position.")


def test_a_day_that_is_over_stays_over_whatever_the_limit_is(tmp_path):
    before = settings(mine=limit("trades", 3))
    for new in (
        settings(mine=limit("trades", 9)),
        settings(mine=limit("trades", 3, enabled=False)),
    ):
        (edit,), (note,) = said(tmp_path, TWO_LOSSES, before, new, AT)
        assert edit["when"] == "tomorrow" and note["head"] == "Today is over."
    # no second end of the day
    new = settings(mine=limit("trades", 3), other=limit("losses", 1))
    before = settings(mine=limit("trades", 3), other=limit("losses", 9))
    (edit,), notes = said(tmp_path, TWO_LOSSES, before, new, AT)
    assert edit["when"] == "now" and notes == []


def test_a_pause_that_runs_keeps_its_numbers(tmp_path):
    lost = day(loss(0, "a"), loss(5 * MIN, "b"))
    end = 5 * MIN + 60 * S  # inside the pause of two minutes
    before = settings(loss_streak={"countdown_sec": 300})
    for new in ({"countdown_sec": 30}, {"countdown_sec": 300, "enabled": False}):
        (edit,), (note,) = said(tmp_path, lost, before, settings(loss_streak=new), T0 + end)
        assert edit["when"] == "pause" and note["head"] == "A pause is running."
    # where it is heard counts at once, and so does everything once the pause is over
    quiet = settings(loss_streak={"countdown_sec": 300, "channels": ["dashboard"]})
    (edit,), notes = said(tmp_path, lost, before, quiet, T0 + end)
    assert edit["when"] == "now" and notes == []
    new = settings(loss_streak={"countdown_sec": 30})
    (edit,), notes = said(tmp_path, lost, before, new, T0 + 15 * MIN)
    assert edit["when"] == "now" and notes == []


def test_a_session_that_is_over_goes_on_with_the_next_one(tmp_path):
    before = settings(session_deadline={"minutes": 10})
    new = settings(session_deadline={"minutes": 200})
    (edit,), (note,) = said(tmp_path, TWO_LOSSES, before, new, AT)
    assert edit["when"] == "session" and note["head"] == "Today's session is over."


@pytest.mark.parametrize("start", ["first_fill", "time"])
def test_a_session_already_longer_than_the_new_length_ends(tmp_path, start):
    clock = {} if start == "first_fill" else {"mode": "time", "start": "00:10", "timezone": "UTC"}
    before = settings(session_deadline={"minutes": 1440, **clock})
    new = settings(session_deadline={"minutes": 10, **clock})
    (edit,), (note,) = said(tmp_path, TWO_LOSSES, before, new, AT)
    assert edit["when"] == "ends" and note["head"].startswith("Your session has been running for")


def test_on_the_pc_nothing_counts_before_the_next_start(tmp_path):
    before, new = settings(mine=limit("trades", 50)), settings(mine=limit("trades", 3))
    (edit,), (note,) = said(tmp_path, TWO_LOSSES, before, new, AT, PC)
    assert edit["when"] == "ends" and "your day is over from the next start" in note["text"]
    assert modes.saved_words([edit], new, PC) == (
        "Saved. Your day is over from the next start, until {tomorrow}."
    )


def test_in_steady_a_looser_rule_waits_and_a_stricter_one_can_end_the_day(tmp_path):
    before = settings(True, mine=limit("trades", 5), max_loss_usd=limit("loss_usd", 500))
    new = settings(True, mine=limit("trades", 2), max_loss_usd=limit("loss_usd", 900))
    edits, notes = said(tmp_path, TWO_LOSSES, before, new, AT)
    assert {e["rule"]: e["when"] for e in edits} == {"mine": "ends", "max_loss_usd": "tomorrow"}
    assert [n["limit"] for n in notes] == [True]


def test_back_in_steady_the_looser_plan_of_the_day_no_longer_holds(tmp_path):
    """In Flexible the plan may be looser than the rules; in Steady it may not, so the day can be
    over with the change of the mode alone."""
    plan = {
        "recv_ms": T0 - 1,
        "day": DAY,
        "rules": {"mine": {"max": 9}},
        "start": None,
        "state": {},
    }
    before, new = settings(False, mine=limit("trades", 3)), settings(True, mine=limit("trades", 3))
    (edit,), notes = said(tmp_path, TWO_LOSSES, before, new, AT, plans=[plan])
    assert edit["section"] == "lock" and edit["when"] == "ends" and notes[-1]["limit"]


# --------------------------------------------------------------------------- against the alerts


def random_rules(rnd, steady, wide=False):
    """Every kind of rule that can end the day, some off, and a pause after losses. wide: limits
    that a day seldom reaches."""

    def pick(numbers):
        return rnd.choice(numbers[len(numbers) // 2 :] if wide else numbers)

    def on():
        return rnd.random() < (0.4 if wide else 0.6)

    return settings(
        steady,
        trades=limit("trades", pick((2, 3, 5, 8, 12)), enabled=on()),
        losses=limit("losses", pick((1, 2, 3, 6)), enabled=on()),
        usd=limit("loss_usd", pick((5, 20, 60, 150)), enabled=on()),
        r=limit("loss_r", pick((0.5, 1, 2, 4)), enabled=on()),
        breaks=limit("breaks", pick((1, 2, 4, 9)), enabled=on()),
        session_deadline={"minutes": pick((10, 12, 20, 60)), "enabled": on()},
        state_counter={
            "threshold": pick((1, 2, 4, 20)),
            "counts": ["fast_reentry", "no_stop", "size_increase", "entry_in_countdown"],
            "severity": "limit",
            "enabled": on(),
        },
        loss_streak={"countdown_sec": pick((30, 120, 600)), "enabled": on()},
    )


def ended(records, before, now, plans, *versions):
    """The rules that ended the day by `now`, by the alerts of the program."""
    records = [r for r in records if r["recv_ms"] <= now] + timed([heartbeat(now - T0 + 50)])
    alerts = replay(records, before, plans=plans, versions=versions)
    return {
        a.rule for a in alerts
        if a.code in LIMITS and (a.severity == "limit" or a.data.get("count") == "breaks")
    }  # fmt: skip


def held_against_the_alerts(tmp_path, seed):
    """One random day, a save in it and the answers before it, against the alerts after it. Returns
    what the save did."""
    rnd = random.Random(seed)
    firm = Firm(seed, 40)
    records = whole_day(firm, prices=False)
    busy = [r["recv_ms"] for r in records if "heartbeat" not in json.dumps(r["frame"])]
    now = T0 + rnd.randrange(60 * S, firm.end // 2)
    while any(abs(t - now) < 1500 for t in busy):
        now += 700  # not in the middle of an order's frames: those are judged once they are all in
    before = random_rules(rnd, rnd.random() < 0.5, wide=True)
    new = random_rules(rnd, rnd.random() < 0.5)
    plans = []
    if rnd.random() < 0.4:
        values = {"trades": {"max": rnd.choice((4, 9, 30))}, "losses": {"max": 5}}
        plans = [{"recv_ms": T0 - 5, "day": DAY, "rules": values, "start": None, "state": {}}]
    edits, after = changed(before, new)
    day = so_far(tmp_path, records, before, now, plans)
    notes = answer(edits, before, after, new, False, SITE, day)
    had = ended(records, before, now, plans)
    got = ended(records, before, now, plans, (int(now), after))
    ends = {e["rule"] for e in edits if e["when"] == "ends"}
    texts = [e["text"] for e in edits]
    assert day.closed == bool(had), (seed, had)
    assert had <= got, (seed, "what is over stays over")
    if had:
        assert not ends, (seed, ends)
        return "over"
    assert bool(ends) == bool(got), (seed, ends, got, texts)
    assert any(n["limit"] for n in notes) == bool(ends), (seed, texts)
    return "ends" if ends else "goes on"


@pytest.mark.parametrize("part", range(4))
def test_what_is_said_before_a_save_is_what_the_alerts_do_after_it(tmp_path, part):
    found = Counter(held_against_the_alerts(tmp_path, seed) for seed in range(part, 80, 4))
    assert min(found["ends"], found["goes on"]) > 2, found  # both happen


def test_money_since_midnight_counts_as_the_alerts_count_it(tmp_path):
    """A position held over midnight brings the new day only what it made after it (D168): a limit
    set after its close ends the day exactly when the alerts say so."""
    found = Counter()
    for seed in range(40):
        rnd, folder = random.Random(seed), tmp_path / str(seed)
        records = [
            *held(rnd.choice((None, 80.0, 97.0, 103.0))),
            out(NIGHT + MIN, rnd.choice((75.0, 96.0, 101.0, 106.0))),
        ]
        if rnd.random() < 0.5:
            lost = rnd.choice((-3.0, 2.0))
            records += [
                of_market(fill(7, NIGHT + 2 * MIN, "c1", "buy", 1.0, 50.0, "long", 1.0), "Y"),
                of_market(
                    fill(8, NIGHT + 3 * MIN, "c2", "sell", 1.0, 50 + lost, "flat", 0.0, pnl=lost),
                    "Y",
                ),
            ]
        records.append(heartbeat(NIGHT + 5 * MIN))
        night(folder, records, settings())
        path, alerts = folder / f"events_{DAY2}.jsonl", folder / f"alerts_{DAY2}.jsonl"
        lines, now = list(read_log(path)), T0 + NIGHT + 5 * MIN
        view = day_view(
            lines, DAY2.isoformat(), pc_now_ms=now, alerts=read_alert_file(alerts),
            builder=builder_for(path),
        )  # fmt: skip
        so_far = today(view, read_alert_rows(alerts), None, False, now)
        for count, most in (("loss_usd", (1, 4, 7, 12)), ("loss_r", (0.1, 0.4, 0.9))):
            n = rnd.choice(most)
            before, new = (
                settings(mine=limit(count, n, enabled=False)),
                settings(mine=limit(count, n)),
            )
            edits, after = changed(before, new)
            answer(edits, before, after, new, False, SITE, so_far)
            told = replay(lines, new, before=held_before(path, new))
            ends = any(a.code == "daily_limit" for a in told)
            assert (edits[0]["when"] == "ends") == ends, (seed, count, edits)
            found[ends] += 1
    assert min(found[True], found[False]) > 10, found


# --------------------------------------------------------------------------- what no mode allows


@pytest.mark.parametrize("seed", range(12))
def test_whatever_is_saved_steady_loosens_nothing_today(tmp_path, seed):
    """A walk of random saves with the mode changed in between: while Steady is in force no rule of
    today gets looser and Flexible does not begin."""
    rnd, log = random.Random(seed), tmp_path / f"events_{DAY}.jsonl"
    earlier_trade(tmp_path)
    assert traded(log)
    tight = {name: {p.name: p for p in cls.schema()} for name, cls in TEMPLATES.items()}
    held = None
    for step in range(12):
        new = random_rules(rnd, rnd.random() < 0.6)
        now, record = lock_for_day(new, log)
        line = {"recv_ms": T0 + step, "src": "meta", "frame": {"type": "alert_settings", **record}}
        with open(log, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(line) + "\n")
        if held is not None and held.locked:
            assert now.locked
            after = {r.name: r for r in now.rules}
            for old in held.rules:
                params = tight[old.template]
                for name, value in old.settings.items():
                    if old.settings["enabled"] and name != "channels":
                        got = after[old.name].settings[name]
                        assert compare(params[name], value, got) != "looser", (old.name, name)
        held = now


# --------------------------------------------------------------------------- the words


def state(saved, log=None, **more):
    return page_state(saved, None, log, **more)


def test_the_page_gets_the_mode_by_its_id_and_posts_it_back(tmp_path):
    log = tmp_path / f"events_{DAY}.jsonl"
    page = state(parse({}), log, site=True)
    assert page["saved_mode"] == page["mode"]["id"] == "steady"
    assert [m["id"] for m in page["modes"]] == ["flexible", "steady"]
    assert page["renamed"] is None  # never traded: there was no switch to know
    body = {"settings": page["current"], "mode": "flexible"}
    new, preview = read_page(body, parse({}), log, site=True)
    assert new.locked is False
    (edit,) = preview["edits"]
    assert (edit["text"], edit["section"]) == ("Steady → Flexible", "lock")
    # a page opened before the update posts the switch, and no page can post a mode nobody has
    old = {"settings": {**page["current"], "lock": {"enabled": False}}}
    assert read_page(old, parse({}), log)[0].locked is False
    assert read_page({**body, "mode": "strict"}, parse({}), log)[0].locked is True


def test_the_sign_says_how_long_it_holds():
    steady, flexible = parse({}), parse({"lock": {"enabled": False}})

    def term(locked, saved, on=3, **at):
        return modes.sign(locked, saved, Moment(**{**vars(SITE), **at}), on)

    assert term(False, flexible)["term"] == "change any time"
    assert term(True, steady)["term"] == "holds until tomorrow" and term(True, steady)["timed"]
    leaving = term(True, flexible)
    assert leaving["term"] == "until tomorrow, then Flexible" and leaving["stay"]
    assert term(True, steady, traded=False)["term"] == "holds from your first trade"
    assert term(True, steady, recorded=False)["term"] == "holds from today's first start"
    nothing = term(True, steady, on=0)
    assert "nothing to hold" in nothing["text"] and not nothing["timed"]
    assert term(True, steady, demo=True)["term"] == "nothing waits in the demo"


def test_the_note_after_the_update_says_what_became_of_the_switch():
    off = parse({"rules": {r.name: {"enabled": False} for r in parse({}).rules}})
    head, text = modes.renamed(True, parse({}))
    assert "Yours was on, so you are in Steady." in head and "as you left them" in text
    assert "no rule is on, as before" in modes.renamed(True, off)[1]
    leaving = modes.renamed(True, parse({"lock": {"enabled": False}}))[1]
    assert leaving.endswith("Flexible starts tomorrow, as you chose.")


def test_taking_the_choice_of_flexible_back_says_that_steady_stays():
    before, new = parse({}), parse({})
    edits = _edits(form_data(parse({"lock": {"enabled": False}})), form_data(new), [], None)
    (note,) = answer(edits, before, new, new, False, SITE, None)
    assert edits[0]["text"] == "Steady stays" and edits[0]["when"] == "stays"
    assert note["text"] == "Flexible does not start tomorrow."
    assert modes.saved_words(edits, new, SITE) == "Saved. Steady stays."


def test_in_the_demo_nothing_waits_and_steady_shows_what_it_would_hold():
    saved = parse({})
    form = settings_data(saved)
    form["rules"]["loss_streak"]["countdown_sec"] = 30
    _, preview = read_page({"settings": form}, saved, None, site=True)
    (edit,) = preview["edits"]
    assert edit["when"] == "" and edit["would"] and preview["notes"] == []
    assert preview["saved"] == "Saved. Replay the day to see what changes."


def test_the_plan_page_knows_the_numbers_the_day_has_passed(tmp_path):
    rules = settings(mine=limit("trades", 5), session_deadline={"minutes": 60})
    day = so_far(tmp_path, TWO_LOSSES, rules, AT)
    ceiling = [r for r in rules.rules if r.settings["enabled"]]
    args = ceiling, False, date.fromisoformat(DAY), tmp_path / "plan.jsonl", None, T0, None
    inputs = {i["rule"]: i for r in plan_state(*args, day)["rows"] for i in r["inputs"]}
    assert inputs["mine"]["used"] == 3 and inputs["mine"]["have"].endswith("3 trades today")
    assert 14.9 < inputs["session_deadline"]["used"] < 15.1
    assert "used" not in inputs["loss_streak"]
    assert not any("used" in i for r in plan_state(*args)["rows"] for i in r["inputs"])


def test_a_new_rule_of_the_program_comes_switched_off():
    """What a release adds is for the trader to turn on: a saved file must not come to judge more
    than it did (D179). These are the built-in rules that are on without a file; `firm_limit` and
    `resting_order` are notes that judge nothing."""
    built = {name: cls for name, cls in TEMPLATES.items() if cls.builtin}
    on = {r.name for r in parse({}).rules if r.settings["enabled"]}
    assert len(built) == 20
    assert on == {
        "cross_account", "day_closed", "fast_reentry", "firm_limit", "loss_streak",
        "no_plan", "no_stop", "peak_giveback", "resting_order", "same_side_chain",
        "session_deadline", "size_increase", "size_vs_base", "state_counter", "stop_widened",
        "tilt_burst",
    }  # fmt: skip


def test_one_trade_is_said_as_one(tmp_path):
    one = day(loss(0, "a"))
    before, new = settings(mine=limit("trades", 9)), settings(mine=limit("trades", 1))
    _, (note,) = said(tmp_path, one, before, new, AT)
    assert note["head"] == "You already have 1 trade today."
