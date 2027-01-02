"""The demo of the website, stage H3 part B (D67): a recorded sandbox day replayed live.

The clock is a number the test moves; the demo day is the packaged copy of a test fixture.
"""

from __future__ import annotations

import base64
import hashlib
import io
import json
import re
import threading
import zipfile
from pathlib import Path

import pytest

from blackbox.alerts import parse, replay
from blackbox.alerts.plan import body_values, plan_path, read_plans
from blackbox.presses import press_path, read_presses
from blackbox.site import demo as demo_mod
from blackbox.site.demo import (
    AFTER_LOSS_MS,
    DEMO_RULES,
    LEASE_SEC,
    MARK,
    MAX_PER_ADDRESS,
    STARTS_PER_MINUTE,
    Demo,
    DemoError,
    Demos,
    day_from,
    load_day,
)

FIXTURES = Path(__file__).parent / "fixtures"
PACKAGE = Path(demo_mod.__file__).resolve().parents[1]


class Clock:
    def __init__(self) -> None:
        self.t = 1000.0

    def __call__(self) -> float:
        return self.t


@pytest.fixture(scope="module")
def day():
    return load_day()


@pytest.fixture
def demos(tmp_path, day):
    clock = Clock()
    found = Demos(tmp_path, day, max_demos=STARTS_PER_MINUTE, clock=clock)
    yield found, clock
    found.close()


def _from_the_start(found, clock, *who):
    """A new demo joins the day after its first loss (D180): this one replays it from the start."""
    _token, demo = found.start(*who or ("10.0.0.1",))
    demo.restart(clock())
    return demo


def test_the_packaged_day_is_the_anonymized_fixture():
    """No new data: the demo plays a fixture that is already anonymized and documented."""
    name = "scenario_2026-12-02.jsonl.gz"
    assert (PACKAGE / "demo" / name).read_bytes() == (FIXTURES / name).read_bytes()


def test_the_demo_plays_from_before_the_first_fill_to_the_recorder_stop(day):
    fills = [r["recv_ms"] for r in day.records if r.get("src") == "account"
             and r["frame"].get("type") == "fill"]  # fmt: skip
    assert day.start_ms == fills[0] - 60_000
    stop = next(r for r in day.records if r["recv_ms"] == day.end_ms and r.get("src") == "meta")
    assert stop["frame"]["type"] == "stop"
    assert all(f <= day.end_ms for f in fills)
    assert 10 <= (day.end_ms - day.start_ms) / 60_000 <= 20


def test_the_demo_fires_what_a_replay_of_the_day_fires(demos, day):
    """The live loop of `record` on the demo's clock gives the alerts of `alerts --replay`."""
    found, clock = demos
    demo = _from_the_start(found, clock)
    first = demo.view(clock())
    assert first["trades"] == [] and first["alerts"] == []
    assert first["demo"] == {
        "ended": False, "signed_in": False, "start_ms": day.start_ms, "joined_ms": None,
        "end_ms": day.end_ms,
    }  # fmt: skip
    for _ in range(40):  # polls every half minute, the timers in between fire on time
        clock.t += 30
        view = demo.view(clock())
    assert view["demo"]["ended"] and not view["can_close"]
    played = [r for r in day.records if r["recv_ms"] <= day.end_ms]
    planning = {"type": "day_plan", "on": True}  # the demo offers the day plan (D133)
    first = {"recv_ms": day.start_ms, "src": "meta", "frame": planning}
    plans = read_plans(plan_path(demo.data, day.day))
    expected = replay([first, *played], parse(DEMO_RULES, "demo"), plans)
    assert [(a["code"], a["time_ms"]) for a in view["alerts"]] == [
        (a.code, a.time) for a in expected
    ]
    assert len(view["trades"]) == 9
    assert {a["code"] for a in view["alerts"]} >= {"fast_reentry", "loss_streak", "no_stop_short"}


def _alert_file(demo) -> list[str]:
    """The lines of the alert file, without the folder of the demo in the first one."""
    text = (demo.data / f"alerts_{demo.day.day}.jsonl").read_text("utf-8")
    return text.replace(json.dumps(str(demo.rules_path)), '"alerts.toml"').splitlines()


def test_a_new_demo_joins_the_day_right_after_its_first_loss(demos, day):
    found, clock = demos
    _token, demo = found.start("10.0.0.1")
    assert demo.vnow == day.start_ms  # the start plays nothing: it holds the lock of all demos
    view = demo.view(clock())
    first, lost = sorted(view["trades"], key=lambda t: t["trade_no"])
    assert first["result_usd_net"] > 0 > lost["result_usd_net"] and view["positions"] == []
    assert view["now_ms"] - lost["exit_ms"] == pytest.approx(AFTER_LOSS_MS, abs=1000)
    assert view["demo"]["joined_ms"] == pytest.approx(view["now_ms"], abs=1000)
    assert day.join_ms < demo.day.end_ms and not view["demo"]["ended"] and view["can_close"]
    # what came before is there, and nothing of it holds the large signal
    assert [a["code"] for a in view["alerts"]] == ["no_stop_short"]
    assert view["session"]["signal"]["phrase"] == "In order"
    assert "rule" in view["session"]["today"]["facts"][-1]  # "no new entry for 1 min" (D160)
    came = {}
    for second in range(1, 91):
        clock.t += 1
        for alert in demo.view(clock())["alerts"][1:]:
            came.setdefault(alert["code"], (second, alert["severity"]))
    assert came["fast_reentry"][1] == "pause" and 10 <= came["fast_reentry"][0] <= 20
    assert came["size_increase"][1] == "violation" and came["size_increase"][0] <= 60
    assert demo.view(clock())["demo"]["joined_ms"] == view["demo"]["joined_ms"]  # it stays


def test_the_alerts_are_the_same_joined_or_watched_from_the_start(demos):
    found, clock = demos
    _token, trader = found.start("10.0.0.2", 7)
    trader.rules_action(True, _tightened(trader))
    clock.t += LEASE_SEC + 1
    _token, trader = found.start("10.0.0.2", 7)  # joins with the rules kept with the account
    _token, joined = found.start("10.0.0.1")
    watched = _from_the_start(found, clock)
    own = _from_the_start(found, clock, "10.0.0.2", 7)
    plans = [read_plans(plan_path(d.data, d.day.day)) for d in (joined, watched)]
    assert plans[0] == plans[1] and plans[0][0]["recv_ms"] == joined.day.start_ms
    for n in range(1, 140):  # requests come at any moment, not at the steps of the replay
        clock.t += 7.13
        for demo in (joined, trader, watched, own):
            demo.view(clock()) if n % 5 == 0 else demo.advance(clock())
    assert watched.ended and own.ended
    assert _alert_file(joined) == _alert_file(watched) and len(_alert_file(joined)) > 10
    assert _alert_file(trader) == _alert_file(own) != _alert_file(watched)
    name = watched.report_name
    assert joined.report(name, clock()) == watched.report(name, clock())
    assert trader.report(name, clock()) == own.report(name, clock())


def test_a_replay_starts_at_the_start_of_the_day(demos, day):
    found, clock = demos
    _token, demo = found.start("10.0.0.1")
    assert demo.view(clock())["demo"]["joined_ms"] is not None
    demo.restart(clock())
    view = demo.view(clock())
    assert view["trades"] == view["alerts"] == [] and view["demo"]["joined_ms"] is None
    assert demo.vnow == day.start_ms
    clock.t += 10
    demo.view(clock())
    assert demo.vnow == day.start_ms + 10_000


def test_the_plan_of_a_joined_day_was_saved_at_its_start(demos, day):
    found, clock = demos
    _token, demo = found.start("10.0.0.1")
    plan = demo.plan_state(clock())
    assert plan["source"] == "today" and plan["saved_ms"] == day.start_ms
    assert plan["entered"] and body_values(plan["rows"])["size_vs_base"] == {"base_usd": 100}


def test_other_demos_go_on_while_a_new_one_plays_up_to_its_moment(demos, monkeypatch):
    """The stretch before a demo joins is played under its own lock, not under that of the site."""
    found, clock = demos
    token, other = found.start("10.0.0.1")
    other.view(clock())
    begun, go = threading.Event(), threading.Event()
    advance = Demo.advance

    def slow(self, mono):
        if self is not other:
            begun.set()
            assert go.wait(10)
        advance(self, mono)

    monkeypatch.setattr(Demo, "advance", slow)
    new = threading.Thread(target=lambda: found.start("10.0.0.2")[1].view(clock()))
    new.start()
    assert begun.wait(10)
    done = threading.Event()

    def ask() -> None:
        assert found.find(token) is other and other.view(clock())["trades"]
        found.start("10.0.0.3")
        done.set()

    asking = threading.Thread(target=ask)
    asking.start()
    assert done.wait(5) and not go.is_set()
    go.set()
    for t in (new, asking):
        t.join(10)


def test_a_day_without_a_loss_is_joined_at_its_start(day):
    won = [r for r in day.records if r.get("src") != "account" or r["frame"].get("type") != "fill"
           or float(r["frame"]["fill"]["realized_pnl"]) >= 0]  # fmt: skip
    found = day_from(day.day, won)
    assert found.join_ms == found.start_ms == day.start_ms and found.end_ms == day.end_ms


def test_an_alert_comes_while_the_page_watches(demos):
    """Timers fire at their time, not at the next frame: the no-stop note of the first trade."""
    found, clock = demos
    demo = _from_the_start(found, clock)
    seen_at = None
    for second in range(0, 400, 2):
        clock.t = 1000.0 + second
        view = demo.view(clock())
        if view["alerts"]:
            seen_at = second
            break
    assert seen_at is not None
    (alert,) = view["alerts"]
    assert alert["code"] == "no_stop_short"
    assert view["now_ms"] - alert["time_ms"] < 2_500  # within one poll of its time


def test_presses_go_to_the_demo_folder_and_a_replay_starts_over(demos, day):
    found, clock = demos
    _token, demo = found.start("10.0.0.1")
    clock.t += 120
    demo.press("urge", clock())
    demo.press("close", clock())
    demo.press("close", clock())  # the first close stays
    presses = read_presses(press_path(demo.data, day.day))
    assert [p["kind"] for p in presses] == ["urge", "close"]
    view = demo.view(clock())
    assert view["session"]["urges"]["count"] == 1
    assert view["session"]["closed_ms"] is not None
    with pytest.raises(DemoError):
        demo.press("nonsense", clock())
    clock.t += 2000
    with pytest.raises(DemoError):
        demo.press("urge", clock())  # the day is over
    demo.restart(clock())
    view = demo.view(clock())
    assert view["trades"] == [] and not view["demo"]["ended"]
    assert read_presses(press_path(demo.data, day.day)) is None


def test_a_demo_not_asked_for_stops_and_its_folder_goes(demos):
    found, clock = demos
    token, demo = found.start("10.0.0.1")
    assert found.find(token) is demo and demo.folder.is_dir()
    clock.t += LEASE_SEC - 1
    demo.view(clock())  # the page asks: the lease starts again
    clock.t += LEASE_SEC - 1
    assert found.find(token) is demo
    clock.t += 2
    assert found.find(token) is None
    assert not demo.folder.exists() and found.count() == 0


def test_demos_at_once_and_per_address_are_limited(demos):
    found, clock = demos
    for _ in range(MAX_PER_ADDRESS):
        found.start("10.0.0.1")
    with pytest.raises(DemoError) as exc:
        found.start("10.0.0.1")  # one address cannot hold more
    assert exc.value.status == 429 and exc.value.retry_after == LEASE_SEC
    for n in range(2, 2 + found.max_demos - MAX_PER_ADDRESS):
        found.start(f"10.0.0.{n}")
    with pytest.raises(DemoError) as exc:
        found.start("10.0.1.1")  # the site is full
    assert exc.value.status == 503
    clock.t += LEASE_SEC + 1
    found.start("10.0.0.1", 7)  # the old ones were not asked for: stopped, the address is free
    assert found.count() == 1


def test_starts_per_minute_are_limited_per_address(demos, monkeypatch):
    found, _clock = demos
    monkeypatch.setattr(demo_mod, "MAX_PER_ADDRESS", STARTS_PER_MINUTE + 1)
    for _ in range(STARTS_PER_MINUTE):
        found.start("10.0.0.1")
    with pytest.raises(DemoError) as exc:
        found.start("10.0.0.1")
    assert exc.value.status == 429


def test_a_new_site_clears_folders_left_by_the_last_one(tmp_path, day):
    left = tmp_path / "demo" / "abc"
    left.mkdir(parents=True)
    (left / "alerts_2026-12-02.jsonl").write_text("{}\n")
    Demos(tmp_path, day).close()
    assert not left.exists()


# ---- over HTTP

SITE = "https://blackbox.example"


@pytest.fixture
def web(tmp_path, day):
    pytest.importorskip("starlette")
    pytest.importorskip("argon2")
    pytest.importorskip("nacl")
    from starlette.testclient import TestClient

    from blackbox.site.accounts import Accounts, MailQueue
    from blackbox.site.box import Box, load_key
    from blackbox.site.passwords import Hasher
    from blackbox.site.store import Store
    from blackbox.site.web import create_app

    class Quiet:
        def send(self, *_args) -> None:
            pass

    accounts = Accounts(
        Store(":memory:"), MailQueue(Quiet(), background=False),
        Box(load_key(tmp_path / "secret.key")), SITE,
        hasher=Hasher(time_cost=1, memory_cost=8, parallelism=1),
    )  # fmt: skip
    clock = Clock()
    found = Demos(tmp_path, day, max_demos=5, clock=clock)
    app = create_app(accounts, SITE, found)

    def client():
        return TestClient(app, base_url=SITE)

    yield client, found, clock
    found.close()


def test_the_demo_page_runs_only_its_own_script(web):
    client, _found, _clock = web
    c = client()
    r = c.get("/demo", follow_redirects=False)
    assert r.status_code == 308 and r.headers["location"] == "/demo/"
    r = c.get("/demo/")
    assert r.status_code == 200
    policy = r.headers["content-security-policy"]
    inline = re.findall(r"<script>(.*?)</script>", r.text, flags=re.S)
    assert len(inline) == 1
    sha = base64.b64encode(hashlib.sha256(inline[0].encode("utf-8")).digest()).decode()
    assert f"script-src 'self' 'sha256-{sha}';" in policy
    assert "unsafe-inline" not in policy.split("style-src")[0]
    assert "frame-ancestors 'none'" in policy
    assert "__Host-tbdemo" not in r.headers.get("set-cookie", "")  # the page itself starts nothing


def test_a_link_to_the_demo_has_a_sentence_and_a_picture(web):
    """D181: "Try it online" is the link that is passed on. Its other pages have no tags."""
    c = web[0]()
    for path in ("/demo/", "/demo/dashboard/"):
        html = c.get(path).text
        assert f'<meta property="og:url" content="{SITE}{path}">' in html
        assert f'<meta property="og:image" content="{SITE}/assets/' in html
        assert '<meta name="description" content="You decide while calm.' in html
    assert "og:" not in c.get("/demo/plan/").text.split("</head>")[0]


def test_the_demo_says_what_the_record_is_for(web):
    """D197: the sample days, the prompt and the reason on the Overview, a line on the session
    screen. A trader's own pages and the PC have none of it."""
    from html import unescape

    from blackbox.site.web import OWN, SCREENS, screen, site_file

    c = web[0]()
    page = c.get("/demo/").text
    assert "<!--part" not in page and "<!--ask" not in page and "__ASK" not in page
    assert page.count('id="ask"') == page.count('id="askWhy"') == page.count("/ask.js") == 1
    found = c.get(re.search(r'href="(/assets/[^"]+/trading-days\.zip)"', page)[1])
    assert found.status_code == 200 and found.headers["content-type"] == "application/zip"
    with zipfile.ZipFile(io.BytesIO(found.content)) as archive:
        assert "prompt.txt" not in archive.namelist()  # data only (D205)
        trades = archive.read("trades.csv").decode().splitlines()[1:]
    shown = re.search(r'<pre class="ask-prompt"[^>]*>(.*?)</pre>', page, flags=re.S)[1]
    assert unescape(shown) == site_file("ask-prompt.txt").read_text("utf-8")
    assert f"{len(trades)} trades" in page
    assert f"{round(len(found.content) / 1024)} KB" in page

    strip = c.get("/demo/dashboard/").text
    assert strip.count('id="askStrip"') == 1 and 'href="/demo/#session/ask"' in strip
    assert 'session: {ask: "ask"}' in page  # the address the line leads to
    for name in ("", *SCREENS, "dashboard"):
        assert "ask-strip" not in screen(name, OWN)[0], name
    for name in ("plan", "checkout"):
        assert "ask-strip" not in screen(name)[0], name


def test_the_overview_asks_once_before_it_asks_for_more():
    """D199: a visitor from a link has no cookie yet: two requests at once would start two demos."""
    page = (PACKAGE / "web" / "app.html").read_text("utf-8")
    start = page.split("\ntoRules();\n")[1].split("// the New York clock")[0]
    asks = re.findall(r"^(\s*)(?:setInterval\()?(refresh|loadRules)\b", start, flags=re.M)
    assert asks == [("", "refresh"), ("  ", "loadRules"), ("  ", "refresh")]
    assert "\nrefresh().finally(() => {\n" in start


def test_each_browser_gets_its_own_demo(web):
    client, found, clock = web
    a, b = client(), client()
    r = a.get("/demo/api/view")
    assert r.status_code == 200 and r.json()["demo"]["signed_in"] is False
    cookie = r.headers["set-cookie"]
    assert cookie.startswith("__Host-tbdemo=")
    assert all(x in cookie.lower() for x in ("httponly", "secure", "samesite=lax", "path=/"))
    assert "max-age" not in cookie.lower()  # ends with the browser
    assert "set-cookie" not in a.get("/demo/api/view").headers  # the same demo again
    b.get("/demo/api/view")
    assert found.count() == 2
    clock.t += 60
    h = {"X-Blackbox": "1", "Origin": SITE}
    assert a.post("/demo/api/press", json={"kind": "urge"}, headers=h).json() == {"ok": True}
    assert a.get("/demo/api/view").json()["session"]["urges"]["count"] == 1
    assert b.get("/demo/api/view").json()["session"]["urges"]["count"] == 0


def test_demo_posts_pass_the_site_checks(web):
    client, _found, _clock = web
    c = client()
    c.get("/demo/api/view")
    body = {"kind": "urge"}
    assert c.post("/demo/api/press", json=body).status_code == 403  # no X-Blackbox
    bad = {"X-Blackbox": "1", "Origin": "https://evil.example"}
    assert c.post("/demo/api/press", json=body, headers=bad).status_code == 403
    ok = {"X-Blackbox": "1", "Origin": SITE}
    assert c.post("/demo/api/press", json={"kind": "x"}, headers=ok).status_code == 400
    assert c.post("/demo/api/restart", json={}, headers=ok).json() == {"ok": True}
    assert c.post("/demo/api/other", json={}, headers=ok).status_code == 404
    stranger = client()  # no demo cookie
    assert stranger.post("/demo/api/press", json=body, headers=ok).status_code == 404


def test_a_full_site_says_so(web):
    client, found, _clock = web
    found.max_demos = 1
    client().get("/demo/api/view")
    r = client().get("/demo/api/view")
    assert r.status_code == 503 and r.headers["retry-after"] == "60"
    assert "full" in r.json()["error"]


# ---- the screens of the app on the demo (part C, D68)


def _play(demo, clock, seconds: int = 1200) -> dict:
    """Poll every half minute for `seconds`; the last view."""
    view = demo.view(clock())
    for _ in range(seconds // 30):
        clock.t += 30
        view = demo.view(clock())
    return view


def _rules_without(demo, name: str) -> dict:
    settings = demo.rules_state()["current"]
    settings["rules"][name]["enabled"] = False
    return {"settings": settings}


def test_saved_rules_apply_when_the_day_is_replayed(demos):
    found, clock = demos
    _token, demo = found.start("10.0.0.1")
    status, answer = demo.rules_action(True, _rules_without(demo, "fast_reentry"))
    assert status == 200 and "Replay the day" in answer["message"]
    assert not demo.rules_state()["current"]["rules"]["fast_reentry"]["enabled"]
    view = _play(demo, clock)
    assert "fast_reentry" in {a["code"] for a in view["alerts"]}  # this replay kept its rules
    demo.restart(clock())
    view = _play(demo, clock)
    assert view["demo"]["ended"]
    assert "fast_reentry" not in {a["code"] for a in view["alerts"]}
    assert demo.rules_path.parent == demo.folder  # a guest's rules go with the demo
    status, answer = demo.rules_action(False, {"settings": "nonsense"})
    assert status == 400 and not answer["ok"]


def test_trading_hours_of_the_demo_go_by_the_clock_of_the_browser(demos):
    found, _clock = demos
    _token, demo = found.start("10.0.0.1")
    settings = demo.rules_state()["current"]
    settings["rules"]["trading_hours"] = {"template": "trading_hours"}
    status, answer = demo.rules_action(True, {"settings": settings})
    assert status == 400 and "no time zone" in answer["message"]
    status, _ = demo.rules_action(True, {"settings": settings, "timezone": "Europe/Berlin"})
    saved = demo.rules_state()["current"]["rules"]["trading_hours"]
    assert status == 200 and saved["timezone"] == "Europe/Berlin"


def test_a_signed_in_trader_keeps_the_rules_for_the_next_demo(demos, tmp_path):
    found, clock = demos
    token, demo = found.start("10.0.0.1", 7)
    assert demo.rules_path == tmp_path / "users" / "7" / "alerts.toml"
    demo.rules_action(True, _rules_without(demo, "loss_streak"))
    assert found.find(token, 7) is demo
    assert found.find(token, 8) is None and found.find(token) is None
    clock.t += LEASE_SEC + 1
    assert found.find(token, 7) is None and not demo.folder.exists()
    assert demo.rules_path.is_file()  # kept with the account
    _token, again = found.start("10.0.0.1", 7)
    assert not again.rules_state()["current"]["rules"]["loss_streak"]["enabled"]
    view = _play(again, clock)
    assert "loss_streak" not in {a["code"] for a in view["alerts"]}
    _token, guest = found.start("10.0.0.1")
    assert guest.rules_state()["current"]["rules"]["loss_streak"]["enabled"]


def _tightened(demo) -> dict:
    """The demo's rules with a lower base risk, a limit on trades and a longer pause."""
    settings = demo.rules_state()["current"]
    settings["rules"]["size_vs_base"]["base_usd"] = 50
    settings["rules"]["loss_streak"]["countdown_sec"] = 300
    settings["rules"]["max_trades"] |= {"enabled": True, "max": 4}
    return {"settings": settings}


def _plan_holds_the_rules(demo, clock) -> dict:
    """A plan is saved from the first second on, and each of its numbers is the rule's."""
    plan = demo.plan_state(clock())
    assert plan["source"] == "today" and plan["saved_ms"] == demo.day.start_ms
    assert not plan["entered"] and plan["recording"]
    values = body_values(plan["rows"])
    rules = {s.name: s.settings for s in demo.alerts.settings.rules}
    assert values and all(rules[name][k] == v for name, of in values.items() for k, v in of.items())
    assert not any(plan["state"].values())  # nobody answered for the guest
    return values


def test_a_replay_begins_with_a_day_plan_that_has_the_numbers_of_its_rules(demos):
    found, clock = demos
    demo = _from_the_start(found, clock)
    assert _plan_holds_the_rules(demo, clock)["size_vs_base"] == {"base_usd": 100}
    assert demo.rules_action(True, _tightened(demo))[0] == 200
    assert _plan_holds_the_rules(demo, clock)["size_vs_base"] == {"base_usd": 100}  # this replay's
    demo.restart(clock())  # the plan is made again, from the rules this replay runs with
    values = _plan_holds_the_rules(demo, clock)
    assert values["size_vs_base"] == {"base_usd": 50} and values["max_trades"] == {"max": 4}
    plan = demo.plan_state(clock())
    body = {"rules": {**values, "max_trades": {"max": 3}}, "state": {}, "start": "10:00"}
    assert demo.plan_save(body, clock())[0] == 200
    assert demo.plan_state(clock())["saved_ms"] == plan["saved_ms"]  # the guest's own is in force
    demo.restart(clock())
    assert _plan_holds_the_rules(demo, clock)["max_trades"] == {"max": 4}


def test_the_plan_of_a_signed_in_trader_is_never_looser_than_the_kept_rules(demos):
    found, clock = demos
    _token, demo = found.start("10.0.0.1", 7)
    assert demo.rules_action(True, _tightened(demo))[0] == 200
    clock.t += LEASE_SEC + 1
    again = _from_the_start(found, clock, "10.0.0.1", 7)
    values = _plan_holds_the_rules(again, clock)
    assert values["size_vs_base"] == {"base_usd": 50} and values["max_trades"] == {"max": 4}
    assert values["loss_streak"]["countdown_sec"] == 300
    view = _play(again, clock)
    assert "no_plan" not in {a["code"] for a in view["alerts"]}


def test_an_untouched_replay_has_no_entry_without_a_day_plan(demos):
    found, clock = demos
    _token, demo = found.start("10.0.0.1")
    for _ in range(2):
        view = _play(demo, clock)
        assert view["demo"]["ended"] and view["trades"]
        assert "no_plan" not in {a["code"] for a in view["alerts"]}
        demo.restart(clock())


def test_the_day_plan_of_the_demo_applies_and_tightens_after_the_first_entry(demos):
    found, clock = demos
    demo = _from_the_start(found, clock)
    plan = demo.plan_state(clock())
    assert not plan["entered"] and plan["recording"]
    assert plan["now_ms"] == demo.day.start_ms and plan["site"] is True
    body = {"rules": body_values(plan["rows"]), "state": {"sleep": 4}, "start": None}
    status, answer = demo.plan_save(body, clock())
    assert status == 200, answer
    clock.t += 2
    demo.view(clock())
    plan = demo.plan_state(clock())
    assert plan["source"] == "today" and plan["state"]["sleep"] == 4
    alerts = (demo.data / f"alerts_{demo.day.day}.jsonl").read_text("utf-8")
    assert '"type": "plan"' in alerts or '"type":"plan"' in alerts  # the rules got it
    clock.t += 120  # past the first fill
    assert demo.plan_state(clock())["entered"]
    status, answer = demo.plan_no_session({}, clock())
    assert status == 200 and answer["at_ms"] == demo.vnow
    clock.t += 2000
    with pytest.raises(DemoError):
        demo.plan_save(body, clock())  # the day is over


def test_the_check_out_and_the_report_of_the_demo(demos, day):
    found, clock = demos
    demo = _from_the_start(found, clock)
    status, out = demo.checkout_state(None, clock())
    assert status == 200 and out["day"] == day.day and out["facts"]["trades"] == 0
    with pytest.raises(DemoError):
        demo.checkout_state("2026-12-01", clock())
    _play(demo, clock)
    status, out = demo.checkout_state(day.day, clock())
    assert out["facts"]["trades"] == 9 and out["saved"] is None
    status, saved = demo.checkout_save({"day": day.day, "irritation": 3, "note": "Wait"}, clock())
    assert status == 200 and saved["at_ms"] == day.end_ms
    assert demo.checkout_state(None, clock())[1]["saved"]["note"] == "Wait"
    assert demo.checkout_save({"day": day.day, "irritation": 99}, clock())[0] == 400
    state = demo.state(clock())
    assert state["reports"] == [f"report_{day.day}.html"] and state["site"]["ended"]
    (marks,) = state["report_days"].values()  # the count of the check-out (D173)
    assert marks["envs"][0]["breaks"] == out["facts"]["broken"]["count"] and marks["checkout"]
    html = demo.report(f"report_{day.day}.html", clock())
    assert html is not None and "Wait" not in html and day.day in html
    assert demo.report("report_2026-12-01.html", clock()) is None


def test_the_report_of_the_whole_day_is_open_from_the_first_second(demos, day, tmp_path):
    found, clock = demos
    _token, demo = found.start("10.0.0.1")
    name = f"report_{day.day}.html"
    state = demo.state(clock())
    assert state["reports"] == [name] and not state["site"]["ended"]
    assert state["report_days"] == {}  # the report is not the one of this replay yet
    early = demo.report(name, clock())
    assert early.count(MARK) == 1 and "The same recorded day, complete." in MARK
    assert len(_report_view(early)["trades"]) == 9
    assert str(tmp_path) not in early and "whole-day/" not in early  # no path of the server
    assert demo.report("report_2026-12-01.html", clock()) is None
    assert len(demo.view(clock())["trades"]) == 2  # the replay itself goes on at its pace
    _play(demo, clock)
    late = demo.report(name, clock())
    assert late == early.replace(MARK, "")  # untouched, the replay ends as the report said
    demo.restart(clock())
    assert demo.report(name, clock()) == early


def test_the_report_is_made_once_for_each_set_of_rules(demos, day, monkeypatch):
    found, clock = demos
    made = []
    make = demo_mod.DayReports._make
    monkeypatch.setattr(
        demo_mod.DayReports, "_make", lambda *a: made.append(a[2]) or make(*a)
    )  # fmt: skip
    name = f"report_{day.day}.html"
    _token, one = found.start("10.0.0.1")
    _token, two = found.start("10.0.0.2")
    _token, trader = found.start("10.0.0.3", 7)
    pages = [d.report(name, clock()) for d in (one, two, one, trader)]
    assert len(made) == 1 and len(set(pages)) == 1
    one.rules_action(True, _tightened(one))
    changed = one.report(name, clock())
    assert changed != pages[0] and one.report(name, clock()) == changed and len(made) == 2
    assert _report_view(changed)["rules"]["base_risk_usd"] == 50
    assert _report_view(pages[0])["rules"]["base_risk_usd"] == 100
    two.rules_action(True, _tightened(two))
    assert two.report(name, clock()) == changed and len(made) == 2  # the same rules
    assert trader.report(name, clock()) == pages[0] and len(made) == 2
    one.restart(clock())  # the replay with these rules ends as the report says
    _play(one, clock)
    assert one.report(name, clock()) == changed.replace(MARK, "")


def test_only_the_last_sets_of_rules_are_kept(demos, day, monkeypatch):
    found, clock = demos
    monkeypatch.setattr(demo_mod, "REPORTS_KEPT", 2)
    _token, demo = found.start("10.0.0.1")
    for base in (100, 60, 70, 80):
        settings = demo.rules_state()["current"]
        settings["rules"]["size_vs_base"]["base_usd"] = base
        demo.rules_action(True, {"settings": settings})
        demo.report(f"report_{day.day}.html", clock())
    assert len(found.reports._made) == 2 and not found.reports.folder.exists()


def test_an_address_has_only_so_many_reports_made_a_minute(web, day, monkeypatch):
    client, found, clock = web
    monkeypatch.setattr(demo_mod, "REPORTS_PER_MINUTE", 2)
    c = client()
    c.get("/demo/api/view")

    def report(base: int):
        settings = c.get("/demo/api/rules").json()["current"]
        settings["rules"]["size_vs_base"]["base_usd"] = base
        h = {"X-Blackbox": "1", "Origin": SITE}
        saved = c.post("/demo/api/rules/save", json={"settings": settings}, headers=h)
        assert saved.status_code == 200
        return c.get(f"/demo/reports/report_{day.day}.html")

    assert [report(base).status_code for base in (60, 70)] == [200, 200]
    r = report(80)
    assert r.status_code == 429 and 'href="/demo/#reports"' in r.text
    icon = re.search(r'<link rel="icon"[^>]*>', c.get("/demo/").text)[0]  # the same as elsewhere (D212)
    assert r.text.count(icon) == 1
    assert "Too many reports with new rules from here. Try again in a minute." in r.text
    assert "default-src 'none'" in r.headers["content-security-policy"]
    assert 0 < int(r.headers["retry-after"]) <= 60
    assert [report(base).status_code for base in (60, 70, 60)] == [200] * 3  # made already
    found.count_report("10.0.0.9")  # another address has its own count
    clock.t += 60
    assert report(80).status_code == 200


def test_a_report_that_is_there_waits_for_none_being_made(demos, day, monkeypatch):
    found, _clock = demos
    begun, go = threading.Event(), threading.Event()

    def make(_self, _day, rules):
        if _usual_risk(rules) == 60:
            begun.set()
            assert go.wait(10)
        return f"made with {_usual_risk(rules):g}"

    monkeypatch.setattr(demo_mod.DayReports, "_make", make)
    there, slow = (parse({"rules": {"size_vs_base": {"base_usd": n}}}) for n in (50, 60))
    assert found.reports.get(day, there) == "made with 50"
    got = []
    first, second = (
        threading.Thread(target=lambda: got.append(found.reports.get(day, slow))) for _ in range(2)
    )
    first.start()
    assert begun.wait(10)
    second.start()  # the same rules: made once, for both
    done = threading.Event()
    third = threading.Thread(target=lambda: found.reports.get(day, there) and done.set())
    third.start()
    assert done.wait(5)  # while the other one is still being made

    def refuse() -> None:
        raise demo_mod.DemoError("no", 429)

    with pytest.raises(demo_mod.DemoError):  # refused at once, not after the wait
        found.reports.get(day, parse({"rules": {"size_vs_base": {"base_usd": 70}}}), refuse)
    assert not go.is_set() and got == []
    go.set()
    for t in (first, second, third):
        t.join(10)
    assert got == ["made with 60"] * 2


def _usual_risk(rules) -> float:
    return next(r.settings["base_usd"] for r in rules.rules if r.name == "size_vs_base")


def test_the_early_report_has_nothing_of_a_guest(demos, day):
    """Presses, a day plan and a check-out stay in the replay they were made in."""
    found, clock = demos
    name = f"report_{day.day}.html"
    _token, other = found.start("10.0.0.2")
    before = other.report(name, clock())
    _token, guest = found.start("10.0.0.1")
    values = body_values(guest.plan_state(clock())["rows"])
    values["size_vs_base"]["base_usd"] = 20
    body = {"rules": values, "state": {"sleep": 1}, "start": None}
    assert guest.plan_save(body, clock())[0] == 200
    clock.t += 80
    guest.press("urge", clock())
    guest.press("close", clock())
    guest.checkout_save({"day": day.day, "irritation": 5, "note": "Mine alone"}, clock())
    assert guest.report(name, clock()) == before  # not even in the guest's own early report
    fresh = demo_mod.DayReports(found.root / "again")
    assert fresh.get(day, other.alerts.settings) == before
    _play(guest, clock)
    late = _report_view(guest.report(name, clock()))
    assert late["rules"]["base_risk_usd"] == 20 and late["presses"]  # the guest's own replay does
    assert other.report(name, other.seen) == before


def _report_view(html: str) -> dict:
    data = re.search(r'<script[^>]*type="application/json"[^>]*>(.*?)</script>', html, flags=re.S)
    return json.loads(data[1])


def test_the_process_mode_of_the_demo(demos):
    found, clock = demos
    _token, demo = found.start("10.0.0.1")
    assert demo.state(clock())["settings"]["process_mode"] is True
    assert demo.set_display({"process_mode": False})[0] == 200
    assert demo.state(clock())["settings"]["process_mode"] is False
    assert demo.set_display({"process_mode": "no"})[0] == 400
    assert demo.set_display({"day_plan": False})[0] == 400


def test_the_state_carries_no_path_of_the_server(demos, tmp_path):
    found, clock = demos
    _token, demo = found.start("10.0.0.1", 7)
    text = str(demo.state(clock())) + str(demo.rules_state())
    assert str(tmp_path) not in text and "users" not in text
    demo.rules_path.write_text("not = [valid", encoding="utf-8")
    error = demo.rules_state()["error"]
    assert error and str(tmp_path) not in error


def test_the_pages_of_the_app_link_by_relative_paths():
    """The same pages serve the PC under / and the demo under /demo/: no absolute link inside."""
    for name in ("app.html", "plan.html", "checkout.html", "session.html"):
        text = (PACKAGE / "web" / name).read_text("utf-8")
        assert not re.search(r"""["'`]/(api|dashboard|plan|checkout|reports)/""", text), name
        assert 'href="/"' not in text, name


def test_the_reports_tab_and_the_report_have_the_same_mark():
    said = re.sub(r"<[^>]+>", "", MARK)
    assert said in (PACKAGE / "web" / "app.html").read_text("utf-8")
    assert demo_mod.MARK_AT in (PACKAGE / "web" / "dashboard.html").read_text("utf-8")


def test_every_page_of_the_demo_runs_only_its_own_script(web):
    client, _found, _clock = web
    c = client()
    for path in ("/demo/", "/demo/dashboard/", "/demo/plan/", "/demo/checkout/"):
        r = c.get(path)
        assert r.status_code == 200, path
        inline = re.findall(r"<script>(.*?)</script>", r.text, flags=re.S)
        assert len(inline) == 1, path
        sha = base64.b64encode(hashlib.sha256(inline[0].encode("utf-8")).digest()).decode()
        assert f"script-src 'self' 'sha256-{sha}';" in r.headers["content-security-policy"]
    r = c.get("/demo/plan", follow_redirects=False)
    assert r.status_code == 308 and r.headers["location"] == "/demo/plan/"
    assert c.get("/demo/other/").status_code == 404
    assert c.get("/demo/api/other").status_code == 404


def test_the_screens_over_http(web, day):
    client, found, clock = web
    c = client()
    ok = {"X-Blackbox": "1", "Origin": SITE}
    state = c.get("/demo/api/state").json()
    assert state["site"]["demo"] and not state["site"]["signed_in"]
    assert c.get("/demo/dashboard/api/view").json()["plan_page"] is True  # the same demo
    assert found.count() == 1
    rules = c.get("/demo/api/rules").json()
    assert rules["site"] is True and rules["file"] == "alerts.toml"
    settings = rules["current"]
    settings["rules"]["fast_reentry"]["enabled"] = False
    assert c.post("/demo/api/rules/preview", json={"settings": settings}, headers=ok).json()["ok"]
    assert c.post("/demo/api/rules/save", json={"settings": settings}, headers=ok).json()["ok"]
    plan = c.get("/demo/api/plan").json()
    assert plan["site"] is True
    assert c.post("/demo/api/display", json={"process_mode": False}, headers=ok).json()["ok"]
    assert c.get("/demo/api/checkout").json()["day"] == day.day
    assert c.get("/demo/api/checkout?day=2026-12-01").status_code == 404
    name = f"report_{day.day}.html"
    r = c.get(f"/demo/reports/{name}")
    assert r.status_code == 200 and MARK in r.text  # open from the start, with its mark (D157)
    assert client().get(f"/demo/reports/{name}").status_code == 404  # no demo of this browser
    for _ in range(40):
        clock.t += 30
        c.get("/demo/api/state")
    r = c.get(f"/demo/reports/{name}")
    assert r.status_code == 200 and MARK not in r.text
    assert "data-served" in r.text and "All reports" not in r.text  # DEMO beside the name (D122)
    inline = re.findall(r"<script>(.*?)</script>", r.text, flags=re.S)
    sha = base64.b64encode(hashlib.sha256(inline[0].encode("utf-8")).digest()).decode()
    assert f"'sha256-{sha}'" in r.headers["content-security-policy"]
    body = {"day": day.day, "irritation": 2, "note": None}
    assert c.post("/demo/api/checkout/save", json=body, headers=ok).json()["ok"]
    assert c.post("/demo/dashboard/api/restart", json={}, headers=ok).json() == {"ok": True}
    assert client().post("/demo/api/rules/save", json={}, headers=ok).status_code == 404
