"""D114: a sandbox and a live key on one trading day are two days, and an account has a name."""

from __future__ import annotations

import json
import tomllib

import pytest
from test_app import _post, _setup, served  # noqa: F401 (pytest fixture)
from test_rebuild import T0, fill, rec, tick

from blackbox.accounts import AccountNo, Accounts, accounts_hidden, read_accounts, set_display
from blackbox.alerts import parse, replay, write_alerts
from blackbox.alerts.live import LiveAlerts, console_line, read_alert_file
from blackbox.checkout import day_facts
from blackbox.chronology import day_ends
from blackbox.dashboard import LiveView, write_report
from blackbox.days import trading_day
from blackbox.inbox import apply
from blackbox.marked import mark
from blackbox.presses import read_presses, record_press
from blackbox.rawlog import RawLog
from blackbox.rebuild import rebuild, rebuild_file, trade_row
from blackbox.session import accounts_text
from blackbox.summary import summary_lines
from blackbox.telegram import alert_text
from blackbox.view import day_view, day_views

M = 60_000
BASE = T0  # the helpers of `test_rebuild` count from it
DAY = trading_day(BASE).isoformat()
NUMBERS = {"sb_1": "SB-90010377", "lv_1": "LV-90024821", "lv_2": "LV-90031234"}
LIMIT = '[rules.lim]\ntemplate = "daily_limit"\nenabled = true\ncount = "losses"\nmax = 2\n'
BREAKS = '[rules.brk]\ntemplate = "daily_limit"\nenabled = true\ncount = "breaks"\nmax = 3\n'


def rules(text=LIMIT):
    return parse(tomllib.loads(text))


def on(account, record):
    """A record of `test_rebuild` moved to `account` and to the day of `BASE`."""
    text = json.dumps(record).replace('"acc_1"', json.dumps(account))
    out = json.loads(text)
    frame = out["frame"]
    if isinstance(frame.get("time"), int):
        out["recv_ms"] = frame["time"]
    return out


def start(at, env):
    return rec("meta", {"type": "start", "version": "x", "env": env, "markets": []}, at)


def stream(at, *accounts):
    hello = {"type": "hello", "server_time": BASE + at, "seq": 0}
    out = [rec("account", hello, at)]
    for account in accounts:
        info = {"id": account, "account_number": NUMBERS[account], "name": "Eval 1"}
        frame = {"type": "snapshot", "account_id": account, "account": info}
        frame |= {"positions": [], "orders": [], "seq": 1}
        out.append(rec("account", frame, at))
    return out


def entry(account, seq, at, name):
    args = (seq, at, f"{account}-{name}", "buy", 1.0, 100.0, "long", 1.0)
    return on(account, fill(*args, fee=0.0))


def leave(account, seq, at, name, pnl):
    price = 100.0 + pnl
    args = (seq, at, f"{account}-{name}", "sell", 1.0, price, "flat", 0.0)
    return on(account, fill(*args, pnl=pnl, fee=0.0))


def trade(account, at, name, pnl, length=M):
    seq = at // 1000
    return [
        entry(account, seq, at, name + "e"),
        leave(account, seq + 1, at + length, name + "x", pnl),
    ]


def sandbox(at=0, losses=2):
    out = [start(at, "sandbox"), *stream(at, "sb_1")]
    for i in range(losses):
        out += trade("sb_1", at + (1 + 20 * i) * M, f"s{i}", -10.0)
    return out


def live(at, *trades, accounts=("lv_1",)):
    return [start(at, "live"), *stream(at, *accounts), *trades]


def write_day(folder, records, settings=None):
    text = "".join(json.dumps(r) + "\n" for r in records)
    (folder / f"events_{DAY}.jsonl").write_text(text, encoding="utf-8")
    settings, rows = settings or rules(), []
    replay(records, settings, rows=rows)
    write_alerts(folder / f"alerts_{DAY}.jsonl", settings, rows)


SWITCH = [*sandbox(), *live(60 * M, *trade("lv_1", 70 * M, "a", 5.0))]


# --------------------------------------------------------------------------- the rules


@pytest.mark.parametrize("first, second", [("sandbox", "live"), ("live", "sandbox")])
def test_a_limit_of_one_environment_does_not_hold_in_the_other(first, second):
    records = json.loads(json.dumps(SWITCH))
    for r in records:
        if r["frame"].get("env"):
            r["frame"]["env"] = first if r["frame"]["env"] == "sandbox" else second
    # three trades without a stop: two rule breaks in one environment and one in the other
    found = replay(records, rules(LIMIT + BREAKS))
    assert [(a.code, a.env) for a in found if a.code == "daily_limit"] == [("daily_limit", first)]
    assert {a.code for a in found if a.env == second} == {"no_stop"}


def test_accounts_of_one_environment_stay_connected():
    trades = [*trade("lv_1", 1 * M, "a", -10.0), *trade("lv_1", 21 * M, "b", -10.0)]
    records = live(0, *trades, *trade("lv_2", 41 * M, "c", 5.0), accounts=("lv_1", "lv_2"))
    assert "cross_account" in [a.code for a in replay(records, rules())]


def test_back_in_the_first_environment_its_limit_still_holds():
    again = [start(100 * M, "sandbox"), *stream(100 * M, "sb_1"), *trade("sb_1", 110 * M, "z", 5.0)]
    found = replay([*SWITCH, *again], rules())
    late = [a for a in found if a.code == "entry_over_limit"]
    assert [a.env for a in late] == ["sandbox"]


def test_the_day_closed_in_one_environment_goes_on_in_the_other():
    records = SWITCH + [
        start(100 * M, "sandbox"), *stream(100 * M, "sb_1"), *trade("sb_1", 110 * M, "z", 5.0)
    ]  # fmt: skip
    found = replay(records, rules(), closes={DAY: {"sandbox": BASE + 50 * M}})
    assert [a.env for a in found if a.code == "entry_after_close"] == ["sandbox"]


def test_a_sandbox_day_of_violations_does_not_mark_the_live_day(tmp_path):
    rows = [
        {"type": "alert", "env": env, "code": "no_stop", "severity": "violation", "account": 1,
         "rule": "no_stop", "trade_no": n, "time_utc": f"2026-12-01T15:0{n}:00.000Z"}
        for env, n in [("sandbox", 1), ("sandbox", 2), ("sandbox", 3), ("live", 4)]
    ]  # fmt: skip
    path = tmp_path / "alerts_2026-12-01.jsonl"
    path.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    assert mark(tmp_path, DAY, 3, "sandbox")["violations"] == 3
    assert mark(tmp_path, DAY, 3, "live") is None
    for r in rows:  # a file written before the alerts had an environment
        del r["env"]
    path.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    assert mark(tmp_path, DAY, 3, "live")["violations"] == 4


# --------------------------------------------------------------------------- the screen


def test_the_screen_shows_the_environment_of_the_key_in_use():
    before = day_view(sandbox(), DAY)
    assert (before["env"], [a["name"] for a in before["accounts"]]) == (
        "Sandbox",
        ["Sandbox ··0377"],
    )
    view = day_view(SWITCH, DAY)
    assert (view["env"], [a["name"] for a in view["accounts"]]) == ("Live", ["Live ··4821"])
    assert [t["name"] for t in view["session"]["accounts"]] == ["Live ··4821"]
    assert len(view["trades"]) == 1 and view["accounts"][0]["summary"]["net_usd"] == 5.0
    idle = day_view([*sandbox(), *live(60 * M)], DAY)  # the key is new, no trade yet
    assert idle["env"] == "Live" and idle["trades"] == [] and idle["accounts"] == []


def test_a_position_open_when_the_key_changes_is_not_left_open():
    records = [*sandbox(), entry("sb_1", 5000, 50 * M, "open"), tick(51 * M, 99.0)]
    records += live(60 * M, *trade("lv_1", 70 * M, "a", 5.0))
    now, then = day_views(records, DAY)
    assert (now["env"], then["env"]) == ("Live", "Sandbox")
    assert now["positions"] == then["positions"] == []
    assert "gap" in then["trades"][-1]["incomplete"] and then["trades"][-1]["unseen"]
    assert then["session"]["trades"][0]["unseen"]
    late = [
        a.code for a in replay(records, rules()) if a.env == "sandbox" and a.time > BASE + 60 * M
    ]
    assert "no_stop" not in late  # nobody watches it, so nothing is said about it


def test_a_press_belongs_to_the_environment_of_its_moment(tmp_path):
    write_day(tmp_path, SWITCH)
    record_press(tmp_path, "close", BASE + 50 * M, BASE + 50 * M)  # an old line, without `env`
    screen = LiveView(tmp_path, clock=lambda: BASE + 80 * M)
    assert screen.current()["session"]["closed_ms"] is None
    screen.press(
        "close"
    )  # live is closed too: the first close of the sandbox does not stand for it
    assert screen.current()["session"]["closed_ms"] == BASE + 80 * M
    path = tmp_path / f"presses_{DAY}.jsonl"
    assert [p.get("env") for p in read_presses(path)] == [None, "live"]
    item = {"kind": "press", "press": "close", "recv_ms": BASE + 81 * M, "server_ms": None}
    apply(tmp_path, item, today=DAY)
    assert len(read_presses(path)) == 2


# --------------------------------------------------------------------------- the report


def test_the_report_and_the_check_out_keep_the_environments_apart(tmp_path):
    write_day(tmp_path, SWITCH)
    log = tmp_path / f"events_{DAY}.jsonl"
    html = write_report(log, tmp_path, DAY).read_text("utf-8")
    data = json.loads(html.split('type="application/json">', 1)[1].split("</script>", 1)[0])
    assert data["env"] == "Live" and [v["env"] for v in data["others"]] == ["Sandbox"]
    (lv,), (sb,) = data["accounts"], data["others"][0]["accounts"]
    assert lv["chronology"]["result"] == 5.0 and lv["chronology"]["limit"] is None
    assert sb["chronology"]["limit"] is not None and lv["no"] != sb["no"]
    assert data["others"][0]["accounts"][0]["summary"]["net_usd"] == -20.0

    alerts = read_alert_file(tmp_path / f"alerts_{DAY}.jsonl")
    out = day_facts(day_views(SWITCH, DAY, alerts))
    assert (out["facts"]["env"], out["facts"]["trades"], out["facts"]["limit_ms"]) == (
        "Live",
        1,
        None,
    )
    assert [(f["env"], f["trades"]) for f in out["others"]] == [("Sandbox", 2)]
    assert day_facts(day_views(sandbox(), DAY))["others"] == []


def test_past_days_count_only_their_environment(tmp_path):
    write_day(tmp_path, SWITCH)
    rebuild_file(tmp_path / f"events_{DAY}.jsonl", tmp_path, DAY)
    for env, result in (("live", 5.0), ("sandbox", -20.0)):
        no = AccountNo(1, 1, account_id={"live": "lv_1", "sandbox": "sb_1"}[env])
        ends = day_ends(tmp_path, "2026-12-03", [no], [], None, env)
        assert [d["result"] for d in ends["days"][1]] == [result] and ends["others"] == {1: 0}


# --------------------------------------------------------------------------- the names


def known(numbers, env="live"):
    out = Accounts()
    frame = {"type": "accounts", "env": env, "numbers": numbers}
    out.feed({"recv_ms": 1, "src": "meta", "frame": frame})
    return out


def test_numbers_that_end_alike_show_more_digits():
    names = known({"a": "LV-10014821", "b": "LV-10024821", "c": "LV-10030377"}).names("abc")
    assert [n.text() for n in names.values()] == ["Live ··14821", "Live ··24821", "Live ··0377"]
    assert accounts_text(list(names.values())) == "Live ··14821, ··24821, ··0377"


def test_a_number_that_would_show_whole_is_not_shown():
    names = known({"a": "4821", "b": "12345"}).names("abx")
    assert [n.text() for n in names.values()] == ["Account 1", "Account 2", "Account 3"]
    alike = known({"a": "LV-10004821", "b": "XX-10004821"}).names("ab")  # digits alike to the last
    assert [n.text() for n in alike.values()] == ["Account 1", "Account 2"]


def test_hidden_numbers(tmp_path):
    assert accounts_hidden(tmp_path) is False
    (tmp_path / "display.json").write_text('{"process_mode": false}', encoding="utf-8")
    set_display(tmp_path, "hide_accounts", True)
    saved = json.loads((tmp_path / "display.json").read_text("utf-8"))
    assert saved == {"process_mode": False, "hide_accounts": True}
    write_day(tmp_path, SWITCH)
    view = LiveView(tmp_path, clock=lambda: BASE + 80 * M).current()
    assert [a["name"] for a in view["accounts"]] == ["Account 1"]  # counted within live
    assert "4821" not in json.dumps(view)


def test_the_whole_number_and_the_id_stay_in_the_log(tmp_path):
    trades = [*trade("lv_1", 1 * M, "a", -10.0), *trade("lv_1", 21 * M, "b", -10.0)]
    records = live(0, *trades, *trade("lv_2", 41 * M, "c", 5.0), accounts=("lv_1", "lv_2"))
    write_day(tmp_path, records)
    said, sent = [], []
    alerts = LiveAlerts(rules(), tmp_path / "live", status=said.append, clock=lambda: BASE)
    alerts.catch_up(tmp_path / f"events_{DAY}.jsonl", DAY)
    names = alerts.session.engine.names()
    for a in alerts.session.engine.alerts:
        said.append(console_line(a, names))
        sent.append(alert_text(a, second=True, names=names))
        said.append(alert_text(a, names=names))
    alerts.close()
    result = rebuild(records)
    said += summary_lines(DAY, [trade_row(t) for t in result.trades], result.accounts)
    html = write_report(tmp_path / f"events_{DAY}.jsonl", tmp_path, DAY).read_text("utf-8")
    view = json.dumps(LiveView(tmp_path, clock=lambda: BASE + 80 * M).current(), ensure_ascii=False)
    text = "\n".join([*said, html, view])
    assert "Entry on Live ··1234 after a limit on Live ··4821" in text
    for secret in [*NUMBERS.values(), "90024821", "90031234", "lv_1", "lv_2"]:
        assert secret not in text
    assert sent and "4821" not in "".join(sent)  # the second recipient gets no digits


# --------------------------------------------------------------------------- across midnight


def test_a_file_opened_at_midnight_knows_its_accounts(tmp_path):
    night = trading_day(BASE)
    clock = [BASE]
    log = RawLog(tmp_path, clock=lambda: clock[0])
    log.meta("start", env="live", version="x", markets=[])
    log.keep("accounts", env="live", numbers={"lv_1": NUMBERS["lv_1"]})
    clock[0] += 24 * 60 * M
    log.meta("resume")
    log.close()
    after = read_accounts(log.path)
    assert log.path.name != f"events_{night}.jsonl"
    assert (after.env, after.numbers) == ("live", {"lv_1": NUMBERS["lv_1"]})
    # a file from before D114 has no such line: the day before knows
    lines = [ln for ln in log.path.read_text("utf-8").splitlines() if '"accounts"' not in ln]
    log.path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    assert read_accounts(log.path).env == "live"


# --------------------------------------------------------------------------- the setting


def test_the_app_hides_the_numbers(served):  # noqa: F811 (pytest fixture)
    app, client, _, tmp_path = served
    _setup(app, client, tmp_path)
    data = app.store.settings().data_path()
    assert app.state()["settings"]["hide_accounts"] is False
    assert _post(app, client, "/api/display", {"hide_accounts": True}).json()["ok"] is True
    assert app.state()["settings"]["hide_accounts"] is True and accounts_hidden(data)
    assert _post(app, client, "/api/display", {"hide_accounts": "x"}).status_code == 400


def test_the_website_hides_the_numbers(tmp_path):
    item = {"kind": "display", "hide_accounts": True, "recv_ms": BASE}
    assert apply(tmp_path, item, today=DAY) == "display" and accounts_hidden(tmp_path)


# --------------------------------------------------------------------------- the website's overview


def overview(folder, env, at):
    from blackbox.site.own import Own

    own = Own(1, folder, folder / "in", lambda: {"state": "running"}, lambda: env)
    own.clock = lambda: (BASE + at) / 1000
    return own.today_state()


def test_the_overview_counts_the_key_in_use(tmp_path):
    """D117: the live day was closed by its limit, then a sandbox key came."""
    trades = [*trade("lv_1", 1 * M, "a", -10.0), *trade("lv_1", 21 * M, "b", -10.0)]
    write_day(tmp_path, live(0, *trades))
    closed = BASE + 30 * M
    record_press(tmp_path, "close", closed, float(closed), by="limit", env="live")

    alone = overview(tmp_path, "live", 40 * M)
    screen = LiveView(tmp_path, clock=lambda: BASE + 40 * M).current()["session"]
    assert alone["env"] == "Live" and alone["others"] == []  # one key: no line for another
    assert alone["session"]["closed"] and alone["alerts"] == len(screen["alerts"]) > 1

    write_day(tmp_path, [*live(0, *trades), start(60 * M, "sandbox"), *stream(60 * M, "sb_1")])
    after = overview(tmp_path, "sandbox", 61 * M)
    screen = LiveView(tmp_path, clock=lambda: BASE + 61 * M).current()
    assert (screen["env"], screen["session"]["alerts"]) == ("Sandbox", [])
    assert (after["env"], after["alerts"], after["session"]["closed"]) == ("Sandbox", 0, False)
    (other,) = after["others"]
    assert other == {k: alone[k] for k in ("alerts", "levels")} | {
        "env": "Live",
        "closed_ms": closed,
    }
    assert sum(other["levels"].values()) == other["alerts"] - 1  # the close is a line, not an alert
    assert after["levels"] == {}


def test_the_overview_without_an_environment_counts_everything(tmp_path):
    """A day recorded before D114 has no environment in its files."""
    write_day(tmp_path, live(0, *trade("lv_1", 1 * M, "a", -10.0)))
    path = tmp_path / f"alerts_{DAY}.jsonl"
    rows = [json.loads(line) for line in path.read_text("utf-8").splitlines()]
    for row in rows:
        row.pop("env", None)
    path.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    today = overview(tmp_path, "live", 40 * M)
    assert today["alerts"] == 1 and today["others"] == []
