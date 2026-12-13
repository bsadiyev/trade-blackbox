"""The demo of the website, stage H3 part B (D67): a recorded sandbox day replayed live.

The clock is a number the test moves; the demo day is the packaged copy of a test fixture.
"""

from __future__ import annotations

import base64
import hashlib
import re
from pathlib import Path

import pytest

from blackbox.alerts import parse, replay
from blackbox.presses import press_path, read_presses
from blackbox.site import demo as demo_mod
from blackbox.site.demo import (
    DEMO_RULES,
    LEASE_SEC,
    STARTS_PER_MINUTE,
    DemoError,
    Demos,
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


def test_the_packaged_day_is_the_anonymized_fixture():
    """No new data: the demo plays a fixture that is already anonymized and documented."""
    for name, fixture in (
        ("scenario_2026-12-02.jsonl.gz", "scenario_2026-12-02.jsonl.gz"),
        ("markets_2026-12-11.json", "markets_2026-12-11.json"),
    ):
        assert (PACKAGE / "demo" / name).read_bytes() == (FIXTURES / fixture).read_bytes()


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
    _token, demo = found.start("10.0.0.1", False)
    first = demo.view(clock())
    assert first["trades"] == [] and first["alerts"] == []
    assert first["demo"] == {
        "ended": False, "signed_in": False, "start_ms": day.start_ms, "end_ms": day.end_ms,
    }  # fmt: skip
    for _ in range(40):  # polls every half minute, the timers in between fire on time
        clock.t += 30
        view = demo.view(clock())
    assert view["demo"]["ended"] and not view["can_close"]
    played = [r for r in day.records if r["recv_ms"] <= day.end_ms]
    expected = replay(played, parse(DEMO_RULES, "demo"))
    assert [(a["code"], a["time_ms"]) for a in view["alerts"]] == [
        (a.code, a.time) for a in expected
    ]
    assert len(view["trades"]) == 9
    assert {a["code"] for a in view["alerts"]} >= {"fast_reentry", "loss_streak", "no_stop_short"}


def test_an_alert_comes_while_the_page_watches(demos):
    """Timers fire at their time, not at the next frame: the no-stop note of the first trade."""
    found, clock = demos
    _token, demo = found.start("10.0.0.1", False)
    seen_at = None
    for second in range(0, 400, 2):
        clock.t = 1000.0 + second
        view = demo.view(clock())
        if view["alerts"]:
            seen_at = second
            break
    assert seen_at is not None
    alert = view["alerts"][0]
    assert alert["code"] == "no_stop_short"
    assert view["now_ms"] - alert["time_ms"] < 2_500  # within one poll of its time


def test_presses_go_to_the_demo_folder_and_a_replay_starts_over(demos, day):
    found, clock = demos
    _token, demo = found.start("10.0.0.1", False)
    clock.t += 120
    demo.press("urge", clock())
    demo.press("close", clock())
    demo.press("close", clock())  # the first close stays
    presses = read_presses(press_path(demo.folder, day.day))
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
    assert read_presses(press_path(demo.folder, day.day)) is None


def test_a_demo_not_asked_for_stops_and_its_folder_goes(demos):
    found, clock = demos
    token, demo = found.start("10.0.0.1", False)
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
    for _ in range(STARTS_PER_MINUTE):
        found.start("10.0.0.1", False)
    with pytest.raises(DemoError) as exc:
        found.start("10.0.0.1", False)
    assert exc.value.status == 429
    with pytest.raises(DemoError) as exc:
        found.start("10.0.0.2", False)  # the site is full
    assert exc.value.status == 503
    clock.t += LEASE_SEC + 1
    found.start("10.0.0.2", True)  # the old ones were not asked for: stopped
    assert found.count() == 1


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
