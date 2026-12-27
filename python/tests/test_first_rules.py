"""The first rules of a new trader, "Quick setup" and the settings lock that starts with the first
trade (D140)."""

from __future__ import annotations

import gzip
import json
from importlib import resources

import pytest
from fakes import earlier_trade
from test_app import _cookie, _post, _setup, served  # noqa: F401
from test_own import mypost, own, recording, site_env  # noqa: F401
from test_rebuild import fill, rec
from test_site_keys import trader

from blackbox.alerts import first
from blackbox.alerts.editor import form_data, form_schema, page_state, settings_data
from blackbox.alerts.lock import lock_for_day, traded
from blackbox.alerts.params import SettingsError
from blackbox.alerts.settings import parse
from blackbox.inbox import InputError, apply, put, waits

WEB = resources.files("blackbox").joinpath("web")
DAY = "2026-12-09"
QUIET = [rec("meta", {"type": "recorder_start"}, 1)]
TRADE = [*QUIET, fill(1, 1_000, "o1", "buy", 1, 100.0, "long", 1)]
YES = {"after_loss": {"answer": "rarely", "chosen": True}}


def log_of(folder, records, day=DAY):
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
    path = log_of(tmp_path, QUIET)
    state = page_state(parse({}), None, path, tmp_path)
    assert (state["traded"], state["first_rules"]) == (False, True)
    log_of(tmp_path, TRADE)
    state = page_state(parse({}), None, path, tmp_path)
    assert (state["traded"], state["first_rules"]) == (True, True)
    assert page_state(parse({}), None, path)["first_rules"] is False  # the demo
    assert page_state(parse({}), "unreadable", path, tmp_path)["first_rules"] is False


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
    everything = [*numbers, *asked, *page["baseline"]]
    assert len(everything) == len(set(everything)) == 12 and set(everything) <= set(data)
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


def test_the_first_rules_never_replace_the_traders_own(tmp_path):
    assert first.due(tmp_path, parse({}))
    # a sound is no choice of rules; a rule, a band and the lock are
    assert first.due(tmp_path, parse({"sound": {"volume": 40}}))
    assert not first.due(tmp_path, parse({"rules": {"fast_reentry": {"enabled": False}}}))
    assert not first.due(tmp_path, parse({"lock": {"enabled": False}}))
    first.save(tmp_path, {}, 1)  # "I'll set them myself"
    assert not first.due(tmp_path, parse({}))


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


def test_the_first_rules_on_the_website(own):  # noqa: F811
    c, folder = recording(own, "a@example.com")
    other, _ = recording(own, "b@example.com")
    assert c.get("/my/api/state").json()["site"]["first_rules"] is True
    state = c.get("/my/api/rules").json()
    assert state["first_rules"] is True and state["traded"] is False
    form = state["defaults"]
    for name in form["rules"]:
        form["rules"][name]["enabled"] = name in first.BASELINE
    assert mypost(c, "rules/save", {"settings": form, "answers": {"x": 1}}).status_code == 400
    assert first.read(folder) == {} and not (folder / "alerts.toml").exists()
    done = mypost(c, "rules/save", {"settings": form, "answers": YES}).json()
    assert done["ok"] and done["applied"] is True
    assert first.read(folder)["answers"] == YES
    saved = c.get("/my/api/rules").json()["current"]["rules"]
    on = {name for name, settings in saved.items() if settings["enabled"]}
    assert on == {*first.BASELINE, "day_closed", "firm_limit"}  # these two always are (D161)
    assert c.get("/my/api/state").json()["site"]["first_rules"] is False
    assert c.get("/my/api/rules").json()["first_rules"] is False
    assert other.get("/my/api/state").json()["site"]["first_rules"] is True


def test_setting_the_rules_oneself_and_a_trade_end_the_offer_at_home(own):  # noqa: F811
    a, folder = recording(own, "a@example.com")
    assert mypost(a, "rules/own").json()["ok"]
    assert first.read(folder)["answers"] == {} and not (folder / "alerts.toml").exists()
    assert a.get("/my/api/rules").json()["first_rules"] is False
    # a trader in a trade is not led away; the Rules tab still offers them
    b, folder = recording(own, "b@example.com")
    earlier_trade(folder)
    assert b.get("/my/api/state").json()["site"]["first_rules"] is False
    state = b.get("/my/api/rules").json()
    assert state["first_rules"] is True and state["traded"] is True


def test_a_choice_that_waits_for_the_recorder_is_not_asked_again(own):  # noqa: F811
    c, folder = recording(own, "a@example.com")
    folder.rmdir()  # the worker has not started yet
    assert c.get("/my/api/rules").json()["first_rules"] is True
    form = c.get("/my/api/rules").json()["defaults"]
    done = mypost(c, "rules/save", {"settings": form, "answers": YES}).json()
    assert done["ok"] and done["applied"] is False
    assert c.get("/my/api/rules").json()["first_rules"] is False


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


def test_the_first_rules_in_the_program(served):  # noqa: F811
    app, client, _, tmp_path = served
    _setup(app, client, tmp_path)
    state = client.get("/api/rules", headers=_cookie(app)).json()
    assert state["first_rules"] is True and state["traded"] is False
    body = {"settings": state["defaults"], "answers": {"after_loss": 1}}
    assert not _post(app, client, "/api/rules/save", body).json()["ok"]
    assert _post(app, client, "/api/rules/save", {**body, "answers": YES}).json()["ok"]
    assert first.read(app.store.alerts_path.parent)["answers"] == YES
    assert client.get("/api/rules", headers=_cookie(app)).json()["first_rules"] is False


def test_setting_the_rules_oneself_in_the_program(served):  # noqa: F811
    app, client, _, tmp_path = served
    _setup(app, client, tmp_path)
    assert _post(app, client, "/api/rules/own", {}).json()["ok"]
    assert client.get("/api/rules", headers=_cookie(app)).json()["first_rules"] is False
    assert not app.store.alerts_path.exists()


# ---- the words of the pages


def test_the_pages_say_what_the_program_does():
    script = WEB.joinpath("rules.js").read_text("utf-8")
    for words in (
        "Your first rules",
        "Start with these rules",
        "I'll set them myself",
        "Quick setup",
        "Starts with your first trade",
    ):
        assert words in script, words
    # one flag from the account page to the home page, one line from the rules to the plan
    app, plan = (WEB.joinpath(n).read_text("utf-8") for n in ("app.html", "plan.html"))
    assert "tb-key-connected" in app
    assert "tb-key-connected" in WEB.joinpath("site/site.js").read_text("utf-8")
    assert "tb-first-rules" in app and "tb-first-rules" in plan
    assert "your answers about your habits" in WEB.joinpath("site/privacy.html").read_text("utf-8")
