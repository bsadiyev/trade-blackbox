"""The first question of a new trader (D187), "Quick setup" and the settings lock that starts with
the first trade (D140)."""

from __future__ import annotations

import gzip
import io
import json
from datetime import UTC, date, datetime
from importlib import resources

import pytest
from fakes import earlier_trade
from test_app import TEST_KEY, _cookie, _post, _setup, _used, served  # noqa: F401
from test_own import mypost, own, recording, site_env  # noqa: F401
from test_rebuild import fill, rec
from test_site_keys import trader

from blackbox.alerts import first, modes
from blackbox.alerts.editor import form_data, form_schema, page_state, settings_data
from blackbox.alerts.lock import lock_for_day, traded
from blackbox.alerts.params import SettingsError
from blackbox.alerts.plan import asked
from blackbox.alerts.settings import load, parse
from blackbox.breaks import rules_on
from blackbox.inbox import InputError, apply, put, waits

WEB = resources.files("blackbox").joinpath("web")
DAY = "2026-12-09"
QUIET = [rec("meta", {"type": "recorder_start"}, 1)]
TRADE = [*QUIET, fill(1, 1_000, "o1", "buy", 1, 100.0, "long", 1)]
YES = {"after_loss": {"answer": "rarely", "chosen": True}}


def log_of(folder, records, day=DAY):
    folder.mkdir(exist_ok=True)
    path = folder / f"events_{day}.jsonl"
    path.write_text("".join(json.dumps(r) + "\n" for r in records), "utf-8")
    return path


# ---- the first trade


def test_no_trade_yet(tmp_path):
    assert not traded(tmp_path / "none" / f"events_{DAY}.jsonl")
    assert not traded(tmp_path / f"events_{DAY}.jsonl")
    assert not traded(log_of(tmp_path, QUIET))


def test_the_first_trade_is_seen_as_soon_as_it_is_in_the_log(tmp_path):
    path = log_of(tmp_path, QUIET)
    assert not traded(path)
    log_of(tmp_path, TRADE)
    assert traded(path)


def test_an_earlier_day_with_a_trade_counts_and_a_later_one_does_not(tmp_path):
    log_of(tmp_path, TRADE, "2026-12-08")
    assert traded(log_of(tmp_path, QUIET))
    assert not traded(log_of(tmp_path, QUIET, "2026-12-07"))


def test_a_closed_day_is_told_by_its_table(tmp_path):
    table = tmp_path / "fills_2026-12-08.csv"
    table.write_text("trading_day,symbol\n", "utf-8")
    # what the compressed log holds is not read again when its table is there
    with gzip.open(tmp_path / "events_2026-12-08.jsonl.gz", "wt", encoding="utf-8") as fh:
        fh.writelines(json.dumps(r) + "\n" for r in TRADE)
    today_log = log_of(tmp_path, QUIET)
    assert not traded(today_log)
    table.write_text("trading_day,symbol\n2026-12-08,BTC\n", "utf-8")
    assert traded(today_log)
    table.unlink()
    assert traded(today_log)  # no table: the compressed log is read


def test_a_damaged_log_is_no_trade(tmp_path):
    (tmp_path / "events_2026-12-08.jsonl.gz").write_bytes(b"\x1f\x8b broken")
    assert not traded(log_of(tmp_path, QUIET))


# ---- the lock


def test_the_lock_starts_with_the_first_trade(tmp_path):
    _, before = lock_for_day(parse({"rules": {"no_stop": {"alert_sec": 30}}}), tmp_path / "none")
    settings = rec("meta", {"type": "alert_settings", **before}, 2)
    path = log_of(tmp_path, [*QUIET, settings])
    # before it a looser rule applies at once and is nothing the day has to tell
    effective, record = lock_for_day(parse({}), path)
    assert settings_data(effective) == settings_data(parse({}))
    assert record["first"] and record["changes"] == []
    log_of(tmp_path, [*TRADE, settings])
    effective, record = lock_for_day(parse({}), path)
    held = {s.name: s.settings for s in effective.rules}["no_stop"]
    assert held["alert_sec"] == 30 and not record["first"]
    assert [c["applied"] for c in record["changes"]] == [False]


def test_the_page_knows_whether_the_lock_has_started(tmp_path):
    path, new = log_of(tmp_path / "logs", QUIET), tmp_path / "home"
    new.mkdir()
    off = first.none(parse({}))
    state = page_state(off, None, path, new)
    assert (state["traded"], state["first_rules"]) == (False, True)
    log_of(tmp_path / "logs", TRADE)
    state = page_state(off, None, path, new)
    assert (state["traded"], state["first_rules"]) == (True, True)
    assert page_state(off, None, path)["first_rules"] is False  # the demo
    assert page_state(off, "unreadable", path, new)["first_rules"] is False
    # the program keeps the days in another folder: with days there the home is not new
    assert page_state(off, None, path, new, logs=path.parent)["first_rules"] is False


# ---- what the page is told


def test_the_questions_and_numbers_are_real_rules():
    data = form_data(parse({}))["rules"]
    page = json.loads(json.dumps(form_schema()["quick"]))
    fields = {r["name"]: r for s in form_schema()["sections"] for r in s["rules"]}
    for n in page["numbers"]:
        assert n["param"] in data[n["rule"]]
        assert n["param"] in [f["param"] for f in fields[n["rule"]]["fields"]]
    asked = [name for q in page["questions"] for name in q["rules"]]
    numbers = [n["rule"] for n in page["numbers"]]
    everything = [*numbers, *asked]
    assert len(everything) == len(set(everything)) == 9 and set(everything) <= set(data)
    # "Rarely" makes a note of it, so the usual level has to be louder than a note
    assert all(data[name]["severity"] != "info" for name in asked)
    assert [a[0] for a in page["answers"]] == [first.RARELY, first.HAPPENS]


def test_answers_are_kept_and_the_newer_one_wins(tmp_path):
    assert first.read(tmp_path) == {}
    first.save(tmp_path, first.check(YES), 5)
    first.save(tmp_path, {"good_start": {"answer": "happens", "chosen": False}}, 9)
    first.save(tmp_path, {"after_loss": {"answer": "happens", "chosen": True}}, 11)
    assert first.read(tmp_path) == {
        "chosen_ms": 5,
        "answers": {
            "after_loss": {"answer": "happens", "chosen": True},
            "good_start": {"answer": "happens", "chosen": False},
        },
    }


@pytest.mark.parametrize(
    "bad",
    [
        None,
        [],
        {"other": {"answer": "rarely", "chosen": True}},
        {"after_loss": "rarely"},
        {"after_loss": {"answer": "often", "chosen": True}},
        {"after_loss": {"answer": ["rarely"], "chosen": True}},
        {"after_loss": {"answer": "rarely", "chosen": 1}},
        {"after_loss": {"answer": "rarely"}},
        {"after_loss": {"answer": "rarely", "chosen": True, "more": 1}},
    ],
)
def test_other_answers_are_refused(bad):
    with pytest.raises(SettingsError):
        first.check(bad)


def words_of(rule: str) -> str:
    """What the defaults of a rule do, as the ticks of the first step say it."""
    v = next(r.settings for r in parse({}).rules if r.name == rule)
    return {
        "no_stop": lambda: f"after {v['alert_sec'] // 60} min",
        "fast_reentry": lambda: f"within {v['window_sec'] // 60} min",
        "loss_streak": lambda: (
            f"after {v['losses']} losses in a row, a {v['countdown_sec'] // 60} min pause"
        ),
        "stop_widened": lambda: f"more than {v['tolerance_pct']:g}% of its distance",
        "peak_giveback": lambda: f"once it was {v['min_peak']:g} R",
    }[rule]()


def test_the_ticks_say_what_the_defaults_do():
    page = json.loads(json.dumps(form_schema()["quick"]))
    known = form_data(parse({}))["rules"]
    for tick in page["warn"]:
        assert set(tick["rules"]) <= set(known)
        for rule in tick["rules"]:
            if rule != "no_add_to_loser":  # every add, whatever its numbers
                assert words_of(rule) in tick["note"], rule
    back = next(r.settings for r in parse({}).rules if r.name == "peak_giveback")
    assert (back["unit"], back["giveback_pct"]) == ("r", 50.0)  # "half", "twice the risk"


# ---- a folder nobody has used yet: no rule judges before the answer


def on(settings) -> int:
    return rules_on((r.template, r.settings) for r in settings.rules)


def test_a_new_folder_gets_rules_that_are_all_off(tmp_path):
    folder = tmp_path / "7"
    assert first.fresh(folder) and on(first.current(folder / "alerts.toml")[0]) == 0
    assert first.prepare(folder, 5) is True
    saved = load(folder / "alerts.toml")
    # this file is also what an older version reads after a way back: nothing turns on by itself
    assert on(saved) == 0 and saved.locked is False
    left = {r.name for r in saved.rules if r.settings["enabled"]}
    assert left == {"day_closed", "firm_limit", "resting_order"}  # always on (D161)
    assert first.read(folder) == {"offered_ms": 5} and first.due(folder, saved)
    before = (folder / "alerts.toml").read_bytes()
    assert first.prepare(folder, 9) is False  # at the next start nothing is written again
    assert first.read(folder) == {"offered_ms": 5}
    assert (folder / "alerts.toml").read_bytes() == before


def test_a_stop_between_the_mark_and_the_rules_is_made_good(tmp_path):
    (tmp_path / first.FILE).write_text('{"offered_ms": 5}', "utf-8")
    log_of(tmp_path, QUIET)  # recording began meanwhile
    settings, error = first.current(tmp_path / "alerts.toml")
    assert error is None and on(settings) == 0
    assert first.prepare(tmp_path, 9) is True
    assert on(load(tmp_path / "alerts.toml")) == 0 and first.read(tmp_path) == {"offered_ms": 5}


OLD = {
    "the first rules were chosen": {
        first.FILE: '{"chosen_ms": 5, "answers": {}}',
        "alerts.toml": "[rules.no_stop]\nalert_sec = 30\n",
    },
    "set by hand": {"alerts.toml": "[rules.no_stop]\nenabled = false\n[lock]\nenabled = false\n"},
    "every rule turned off": {
        "alerts.toml": "[lock]\nenabled = false\n"
        + "".join(f"[rules.{r.name}]\nenabled = false\n" for r in parse({}).rules)
        .replace("[rules.day_closed]\nenabled = false\n", "")
        .replace("[rules.firm_limit]\nenabled = false\n", "")
        .replace("[rules.resting_order]\nenabled = false\n", "")
    },
    "only the defaults": {f"events_{DAY}.jsonl": ""},
    "chosen without a file": {first.FILE: '{"chosen_ms": 5, "answers": {}}'},
}


@pytest.mark.parametrize("name", OLD)
def test_a_folder_from_before_the_question_keeps_its_rules(tmp_path, name):
    for file, text in OLD[name].items():
        (tmp_path / file).write_text(text, "utf-8")
    path = tmp_path / "alerts.toml"
    before = load(path)
    assert first.prepare(tmp_path, 9) is False
    settings, error = first.current(path)
    assert error is None and settings_data(settings) == settings_data(before)
    assert not first.due(tmp_path, settings)
    assert {p.name: p.read_text("utf-8") for p in tmp_path.iterdir()} == OLD[name]


def test_the_question_never_takes_the_place_of_rules_set_another_way(tmp_path):
    first.prepare(tmp_path, 1)
    # a sound is no choice of rules
    assert first.due(tmp_path, first.none(parse({"sound": {"volume": 40}})))
    assert not first.due(tmp_path, parse({"lock": {"enabled": False}}))
    first.save(tmp_path, {}, 2)
    assert first.read(tmp_path) == {"offered_ms": 1, "chosen_ms": 2, "answers": {}}
    assert not first.due(tmp_path, load(tmp_path / "alerts.toml"))


def test_the_day_plan_has_something_to_agree_on_only_with_a_number_or_its_reminder():
    off = first.none(parse({}))
    assert not asked(off.rules)

    def with_rule(name, **more):
        rules = {r.name: {"enabled": False} for r in off.rules if not r.name.startswith("day_")}
        for always in ("firm_limit", "resting_order"):
            rules.pop(always)
        return parse({"rules": rules | {name: {"enabled": True, **more}}}).rules

    assert asked(with_rule("size_vs_base", base_usd=100)) and asked(with_rule("no_plan"))
    assert not asked(with_rule("no_stop"))
    assert asked(parse({}).rules)


def test_the_day_of_the_choice_ends_at_midnight_in_new_york(tmp_path):
    at = int(datetime(2026, 12, 10, 4, 59, tzinfo=UTC).timestamp() * 1000)  # 23:59 on the 9th
    first.save(tmp_path, {}, at)
    assert first.chosen_on(tmp_path, date(2026, 12, 9))
    assert not first.chosen_on(tmp_path, date(2026, 12, 10))
    assert not first.chosen_on(tmp_path / "none", date(2026, 12, 9))


@pytest.mark.parametrize(
    ("at", "flexible", "steady"),
    [
        (
            modes.Moment(True, False, False, False),
            "It counts at once.",
            "From your first trade on,",
        ),
        (modes.Moment(True, False, True, True), "It counts at once.", "From now on a rule"),
        (modes.Moment(False, False, True, False), "at the next start.", "From the next start on,"),
    ],
)
def test_the_two_cards(at, flexible, steady):
    a, b = modes.cards(at)
    assert (a["door"], b["door"]) == ("Show me how I trade", "Hold me to what I set")
    assert (a["name"], b["name"]) == ("Flexible", "Steady")
    assert a["says"].endswith(flexible) and "even at your worst moment" in a["says"]
    assert b["says"].startswith(steady) and "looser only from tomorrow" in b["says"]


# ---- the website and its worker


def test_the_worker_writes_the_choice(tmp_path):
    inputs, data = tmp_path / "in", tmp_path / "data"
    item = {"kind": "first_rules", "answers": YES, "recv_ms": 7}
    put(inputs, item)
    assert waits(inputs, "first_rules") and not waits(inputs, "rules")
    assert apply(data, item, today=DAY) == "first_rules"
    assert first.read(data) == {"chosen_ms": 7, "answers": YES}
    with pytest.raises(InputError):
        apply(data, {**item, "answers": {"other": 1}}, today=DAY)


def choice(c, *rules, mode="flexible", **numbers):
    """What the first step sends: every rule off but these, `max_trades=3` with its number."""
    state = c.get("/my/api/rules").json() if hasattr(c, "cookies") else c
    form = state["defaults"]
    for name, v in form["rules"].items():
        v["enabled"] = name in rules or name in ("day_closed", "firm_limit", "resting_order")
    for name, value in numbers.items():
        param = {"size_vs_base": "base_usd", "session_deadline": "minutes"}.get(name, "max")
        form["rules"][name] |= {"enabled": True, param: value}
    return {"settings": form, "mode": mode, "first": True}


def on_site(c) -> set[str]:
    saved = c.get("/my/api/rules").json()["current"]["rules"]
    always = {"day_closed", "firm_limit", "resting_order"}
    return {name for name, v in saved.items() if v["enabled"]} - always


def test_the_first_question_on_the_website(own):  # noqa: F811
    c, folder = recording(own, "a@example.com")
    first.prepare(folder, 1)  # as its worker does
    other, _ = recording(own, "b@example.com")
    site = c.get("/my/api/state").json()["site"]
    assert site["first_rules"] is True and site["choose"] is True and site["plan_first"] is False
    state = c.get("/my/api/rules").json()
    assert state["first_rules"] is True and state["traded"] is False and state["exists"] is False
    assert on_site(c) == set() and state["saved_mode"] == "flexible"
    assert c.get("/api/key").json()["rules"] is False  # nothing chosen yet that would stay
    assert mypost(c, "rules/save", {**choice(c), "answers": {"x": 1}}).status_code == 400
    assert first.offered(folder)
    done = mypost(c, "rules/save", choice(c, "no_stop", mode="steady", max_trades=3)).json()
    assert done["ok"] and done["applied"] is True
    assert first.read(folder)["chosen_ms"] and first.read(folder)["offered_ms"] == 1
    assert on_site(c) == {"no_stop", "max_trades"}
    state = c.get("/my/api/rules").json()
    assert state["first_rules"] is False and state["saved_mode"] == "steady"
    site = c.get("/my/api/state").json()["site"]
    assert site["first_rules"] is False and site["choose"] is False
    assert other.get("/my/api/state").json()["site"]["first_rules"] is True


def test_the_second_tab_does_not_replace_the_answer(own):  # noqa: F811
    c, folder = recording(own, "a@example.com")
    first.prepare(folder, 1)
    late = choice(c, max_loss_usd=300)
    assert mypost(c, "rules/save", choice(c, max_trades=3)).json()["ok"]
    for path, body in (("rules/save", late), ("rules/none", {})):
        r = mypost(c, path, body)
        assert r.status_code == 409 and r.json()["chosen"] is True
        assert r.json()["message"] == first.CHOSEN
    assert on_site(c) == {"max_trades"}


def test_just_record_is_an_answer_too(own):  # noqa: F811
    c, folder = recording(own, "a@example.com")
    first.prepare(folder, 1)
    assert mypost(c, "sounds", {"volume": 40}).json()["ok"]
    assert c.get("/my/api/state").json()["site"]["choose"] is True  # a sound is no choice
    done = mypost(c, "rules/none").json()
    assert done["ok"] and done["applied"] is True
    assert first.read(folder)["chosen_ms"] and on_site(c) == set()
    state = c.get("/my/api/rules").json()
    assert state["first_rules"] is False and state["exists"] is True
    assert state["saved_mode"] == "flexible"
    assert load(folder / "alerts.toml").sound["volume"] == 40


@pytest.mark.parametrize("numbers", [{"max_trades": 3}, {}])
def test_the_day_plan_goes_by_the_rules_from_the_day_after_the_choice(
    own,  # noqa: F811
    numbers,
):
    c, folder = recording(own, "a@example.com")
    first.prepare(folder, 1)
    says = lambda: c.get("/my/api/state").json()  # noqa: E731
    assert says()["settings"]["day_plan"] is False
    assert mypost(c, "rules/save", choice(c, "no_stop", **numbers)).json()["ok"]
    assert says()["settings"]["day_plan"] is bool(numbers)
    assert says()["site"]["plan_first"] is False  # the numbers were given a moment ago
    yesterday = first.read(folder) | {"chosen_ms": 1}
    (folder / first.FILE).write_text(json.dumps(yesterday), "utf-8")
    assert says()["site"]["plan_first"] is bool(numbers)
    # the trader's own switch wins, also on the first day
    first.save(folder, {}, 1)
    assert mypost(c, "display", {"day_plan": not numbers}).json()["ok"]
    assert says()["settings"]["day_plan"] is (not numbers)
    assert says()["site"]["plan_first"] is (not numbers)


def test_after_a_trade_the_question_waits_as_a_card(own):  # noqa: F811
    """A trader in a trade is not led away; the session screen and the Rules tab still ask."""
    b, folder = recording(own, "b@example.com")
    first.prepare(folder, 1)
    earlier_trade(folder)
    site = b.get("/my/api/state").json()["site"]
    assert site["first_rules"] is False and site["choose"] is True
    state = b.get("/my/api/rules").json()
    assert state["first_rules"] is True and state["traded"] is True
    assert state["modes"][1]["says"].startswith("From now on a rule")
    # nothing was on, so nothing gets looser and nothing waits
    preview = mypost(b, "rules/preview", choice(b, mode="steady", max_trades=3)).json()["preview"]
    assert not any(e["waits"] for e in preview["edits"])
    assert mypost(b, "rules/save", choice(b, mode="steady", max_trades=3)).json()["applied"]
    assert on_site(b) == {"max_trades"}


def test_the_question_can_be_answered_on_a_day_that_is_ended(own):  # noqa: F811
    c, folder = recording(own, "a@example.com")
    first.prepare(folder, 1)
    assert mypost(c, "press", {"kind": "close"}).json()["ok"]
    assert c.get("/my/api/state").json()["site"]["choose"] is True
    assert mypost(c, "rules/save", choice(c, max_trades=3)).json()["applied"]
    assert on_site(c) == {"max_trades"} and not first.offered(folder)


def test_another_key_asks_no_second_time(own):  # noqa: F811
    """From the sandbox to a live account the folder stays, and so does the answer, or the lack of
    one."""
    c, folder = recording(own, "a@example.com")
    first.prepare(folder, 1)
    log_of(folder, QUIET)
    assert first.prepare(folder, 9) is False  # the worker starts again with the other key
    assert c.get("/my/api/state").json()["site"]["choose"] is True
    assert mypost(c, "rules/none").json()["ok"]
    assert first.prepare(folder, 9) is False
    assert c.get("/my/api/state").json()["site"]["choose"] is False
    assert c.get("/api/key").json()["rules"] is True


def test_a_choice_that_waits_for_the_recorder_is_not_asked_again(own):  # noqa: F811
    c, folder = recording(own, "a@example.com")
    folder.rmdir()  # the worker has not started yet
    assert c.get("/my/api/rules").json()["first_rules"] is True and on_site(c) == set()
    done = mypost(c, "rules/save", choice(c, max_trades=3)).json()
    assert done["ok"] and done["applied"] is False
    assert c.get("/my/api/rules").json()["first_rules"] is False
    assert mypost(c, "rules/none").status_code == 409


def test_an_old_folder_never_sees_the_question(own):  # noqa: F811
    for n, files in enumerate(OLD.values()):
        c, folder = recording(own, f"t{n}@example.com")
        for file, text in files.items():
            (folder / file).write_text(text, "utf-8")
        site = c.get("/my/api/state").json()["site"]
        assert site["choose"] is False and site["first_rules"] is False
        assert c.get("/my/api/rules").json()["first_rules"] is False
        assert mypost(c, "rules/none").status_code == 409
        assert {p.name for p in folder.iterdir()} == set(files)


def test_the_worker_prepares_a_new_folder_before_it_records(tmp_path, monkeypatch):
    from blackbox import __main__ as main

    seen = []

    def record(*_args, **_more):
        seen.append(on(load(tmp_path / "7" / "alerts.toml")))
        return 0

    monkeypatch.setattr(main, "_record", record)
    key = json.dumps({"env": "sandbox", "key": TEST_KEY})  # as D73 hands it over
    monkeypatch.setattr(main.sys, "stdin", io.StringIO(key + "\n"))
    main.main(["worker", "--data-dir", str(tmp_path / "7")])
    assert seen == [0] and first.offered(tmp_path / "7")


def test_without_a_key_and_in_the_demo_there_are_none(own):  # noqa: F811
    c = trader(own, "nokey@example.com")
    assert c.get("/my/api/state").json()["site"]["first_rules"] is False
    assert c.get("/my/api/rules").json()["first_rules"] is False


def test_the_key_form_tells_a_trader_with_rules_that_they_stay(own):  # noqa: F811
    c, folder = recording(own, "a@example.com")
    assert c.get("/api/key").json()["rules"] is False
    (folder / "alerts.toml").write_text("", "utf-8")
    assert c.get("/api/key").json()["rules"] is True
    assert 'id="keyRules" hidden' in c.get("/app").text


# ---- the program on the PC


def rules_of(app, client):
    return client.get("/api/rules", headers=_cookie(app)).json()


def test_the_first_question_in_the_program(served):  # noqa: F811
    app, client, run, tmp_path = served
    _setup(app, client, tmp_path)
    home = app.store.alerts_path.parent
    state = rules_of(app, client)
    assert state["first_rules"] is True and state["traded"] is False
    # nothing to plan yet: the first start asks for no plan, and no rule is on
    assert _post(app, client, "/api/record/start").json()["ok"] is True
    assert run.started.wait(5)
    assert first.offered(home) and on(load(app.store.alerts_path)) == 0
    app.recorder.stop(wait=5)
    assert _post(app, client, "/api/sounds", {"volume": 40}).json()["ok"]
    assert rules_of(app, client)["first_rules"] is True
    body = choice(rules_of(app, client), mode="steady", max_trades=3)
    assert not _post(app, client, "/api/rules/save", {**body, "answers": {"x": 1}}).json()["ok"]
    assert _post(app, client, "/api/rules/save", body).json()["ok"]
    assert first.read(home)["chosen_ms"] and not first.offered(home)
    saved = load(app.store.alerts_path)
    assert on(saved) == 1 and saved.locked and saved.sound["volume"] == 40
    assert rules_of(app, client)["first_rules"] is False
    late = _post(app, client, "/api/rules/save", body)
    assert late.status_code == 409 and late.json()["chosen"] is True
    # on the day of the choice the start asks for no plan either; the switch says what comes
    settings = client.get("/api/state", headers=_cookie(app)).json()["settings"]
    assert settings["day_plan"] is True
    assert _post(app, client, "/api/record/start").json()["ok"] is True


def test_just_record_in_the_program(served):  # noqa: F811
    app, client, _, tmp_path = served
    _setup(app, client, tmp_path)
    assert _post(app, client, "/api/rules/none").json()["ok"]
    assert rules_of(app, client)["first_rules"] is False
    assert on(load(app.store.alerts_path)) == 0
    assert _post(app, client, "/api/rules/none").status_code == 409


def test_a_used_home_of_the_program_never_sees_the_question(served):  # noqa: F811
    app, client, run, tmp_path = served
    _setup(app, client, tmp_path)
    _used(app)
    assert rules_of(app, client)["first_rules"] is False
    assert _post(app, client, "/api/record/start").json()["need_plan"] is True
    assert not app.store.alerts_path.exists() and first.read(app.store.home) == {}
    assert _post(app, client, "/api/rules/none").status_code == 409


def test_rules_brought_with_the_env_file_are_the_answer(served):  # noqa: F811
    app, client, _, tmp_path = served
    _setup(app, client, tmp_path)
    assert _post(app, client, "/api/sounds", {"volume": 40}).json()["ok"]  # the prepared file
    (tmp_path / "alerts.toml").write_text("[rules.no_stop]\nalert_sec = 30\n", "utf-8")
    assert app._import_alerts(tmp_path).startswith("alert rules copied")
    assert rules_of(app, client)["first_rules"] is False
    assert not first.offered(app.store.home)
    assert app._import_alerts(tmp_path).startswith("alert rules: kept")


# ---- the words of the pages


def test_the_pages_say_what_the_program_does():
    script = WEB.joinpath("rules.js").read_text("utf-8")
    for words in (
        "Your first rules",
        "Start with these rules",
        "Two ways to start",
        "Just record for now",
        "Quick setup",
    ):
        assert words in script, words
    # one flag from the account page to the home page, one line from the rules to the plan
    app, plan = (WEB.joinpath(n).read_text("utf-8") for n in ("app.html", "plan.html"))
    assert "tb-key-connected" in app
    assert "tb-key-connected" in WEB.joinpath("site/site.js").read_text("utf-8")
    assert "tb-first-rules" in app and "tb-first-rules" in plan
    assert "your answers about your habits" in WEB.joinpath("site/privacy.html").read_text("utf-8")
