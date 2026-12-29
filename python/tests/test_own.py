"""Stage H4 part C1 (D75): a trader's own screens on the website, on the worker's recording.

The website checks what the trader does and queues it in `inputs/<id>/`; the worker applies it to
`traders/<id>/` and writes the day view while a page is open. Every route is also tried by a
second trader, who must never see or change the first one's folder.
"""

from __future__ import annotations

import asyncio
import gzip
import json
import os
import re
import threading
import time
from datetime import date, timedelta
from importlib import resources
from pathlib import Path

import pytest
from test_alerts import long_trade, loss
from test_live_alerts import Clock, arrived, file_alerts
from test_rebuild import T0

from blackbox import inbox
from blackbox.alerts import parse
from blackbox.alerts.editor import dumps
from blackbox.alerts.live import LiveAlerts
from blackbox.alerts.plan import plan_path, read_plans
from blackbox.checkout import checkout_path, read_checkout
from blackbox.checkout import facts as checkout_facts
from blackbox.companion import Companion, process_mode
from blackbox.dashboard import page
from blackbox.days import trading_day, trading_day_start_ms
from blackbox.inbox import (
    INBOX,
    VIEW_FILE,
    WATCHING,
    InputError,
    apply,
    drain,
    pending,
    put,
    wait_applied,
    watch,
    watched,
)
from blackbox.presses import press_path, read_presses
from blackbox.reports import META
from blackbox.site.own import Own

S = 1000


def today() -> str:
    return trading_day(int(time.time() * 1000)).isoformat()


# ---- the queue between the website and the worker


def test_an_input_is_applied_once_then_removed(tmp_path):
    inputs, data = tmp_path / "inputs" / "7", tmp_path / "traders" / "7"
    now = int(time.time() * 1000)
    path = put(inputs, {"kind": "press", "press": "urge", "server_ms": 5.0, "recv_ms": now})
    assert path.parent == inputs / INBOX and pending(inputs) == [path]
    said: list[str] = []
    assert drain(inputs, data, today=today(), status=said.append) == {"press"}
    assert not path.exists() and said == []
    assert read_presses(press_path(data, today())) == [
        {"kind": "urge", "recv_ms": now, "server_ms": 5.0}
    ]
    assert drain(inputs, data, today=today(), status=said.append) == set()  # nothing twice


def test_inputs_are_applied_in_the_order_of_the_actions(tmp_path):
    inputs, data = tmp_path / "in", tmp_path / "data"
    now = int(time.time() * 1000)
    put(inputs, {"kind": "press", "press": "back", "server_ms": None, "recv_ms": now + 2})
    put(inputs, {"kind": "press", "press": "urge", "server_ms": None, "recv_ms": now + 1})
    drain(inputs, data, today=today(), status=print)
    kinds = [p["kind"] for p in read_presses(press_path(data, today()))]
    assert kinds == ["urge", "back"]


def test_every_kind_of_input(tmp_path):
    data = tmp_path / "data"
    now = int(time.time() * 1000)
    plan = {"rules": {"daily_loss": {"usd": 50}}, "start": None, "state": {"sleep": 4}}
    assert apply(data, {"kind": "plan", "plan": plan, "recv_ms": now}, today=today()) == "plan"
    assert apply(data, {"kind": "no_session", "recv_ms": now + 1}, today=today()) == "no_session"
    [saved] = read_plans(plan_path(data, today()))
    assert saved["rules"] == {"daily_loss": {"usd": 50}}
    answers = {"irritation": 3, "note": "calm"}
    item = {"kind": "checkout", "day": today(), "answers": answers, "recv_ms": now}
    assert apply(data, item, today=today()) == "checkout"
    assert read_checkout(checkout_path(data, today()))["note"] == "calm"
    item = {"kind": "display", "process_mode": False, "recv_ms": now}
    assert apply(data, item, today=today()) == "display"
    assert process_mode(data) is False
    # the day plan setting (D79) is kept beside the process mode, each changed on its own
    assert apply(data, {"kind": "display", "day_plan": False, "recv_ms": now}, today=today())
    assert json.loads((data / "display.json").read_text("utf-8")) == {
        "process_mode": False,
        "day_plan": False,
    }
    with pytest.raises(InputError):
        apply(data, {"kind": "display", "recv_ms": now}, today=today())
    text = dumps(parse({"rules": {"fast_reentry": {"enabled": False}}}), today())
    assert apply(data, {"kind": "rules", "toml": text, "recv_ms": now}, today=today()) == "rules"
    assert "fast_reentry" in (data / "alerts.toml").read_text("utf-8")


def test_the_first_close_of_the_day_stays(tmp_path):
    now = int(time.time() * 1000)
    for n in range(2):
        item = {"kind": "press", "press": "close", "server_ms": None, "recv_ms": now + n}
        apply(tmp_path, item, today=today())
    assert [p["recv_ms"] for p in read_presses(press_path(tmp_path, today()))] == [now]


@pytest.mark.parametrize(
    "item",
    [
        {"kind": "press", "press": "buy", "recv_ms": 1},
        {"kind": "press", "press": "urge", "server_ms": True, "recv_ms": 1},
        {"kind": "plan", "plan": "x", "recv_ms": 1},
        {"kind": "checkout", "day": "../../etc", "answers": {}, "recv_ms": 1},
        {"kind": "checkout", "day": "2999-01-01", "answers": {}, "recv_ms": 1},
        {"kind": "checkout", "day": "2026-12-01", "answers": {"irritation": 99}, "recv_ms": 1},
        {"kind": "display", "process_mode": "no", "recv_ms": 1},
        {"kind": "rules", "toml": "[rules.fast_reentry]\nenabled = 'maybe'\n", "recv_ms": 1},
        {"kind": "rules", "toml": "not toml = =", "recv_ms": 1},
        {"kind": "order", "recv_ms": 1},
        {"kind": "press", "press": "urge"},
    ],
)
def test_an_input_that_cannot_be_applied_is_refused(tmp_path, item):
    with pytest.raises(InputError):
        apply(tmp_path, item, today=today())
    assert not (tmp_path / "alerts.toml").exists()


def test_a_bad_input_is_reported_and_removed_and_the_rest_applied(tmp_path):
    inputs, data = tmp_path / "in", tmp_path / "data"
    box = inputs / INBOX
    box.mkdir(parents=True)
    (box / "0000000000001-aaaaaaaa.json").write_text("{not json", encoding="utf-8")
    (box / "0000000000002-bbbbbbbb.json").write_text(
        json.dumps({"kind": "display", "process_mode": "x", "recv_ms": 2}), encoding="utf-8"
    )
    (box / "notes.txt").write_text("not an input", encoding="utf-8")  # not of the queue
    put(inputs, {"kind": "display", "process_mode": False, "recv_ms": 3})
    said: list[str] = []
    assert drain(inputs, data, today=today(), status=said.append) == {"display"}
    assert len(said) == 2 and all("skipped" in s for s in said)
    assert sorted(p.name for p in box.iterdir()) == ["notes.txt"]
    assert process_mode(data) is False


def test_the_website_queue_refuses_what_is_not_an_input(tmp_path):
    with pytest.raises(InputError):
        put(tmp_path, {"kind": "order", "recv_ms": 1})
    with pytest.raises(InputError):
        put(tmp_path, {"kind": "press"})
    with pytest.raises(InputError):
        put(tmp_path, {"kind": "rules", "toml": "x" * 70_000, "recv_ms": 1})


@pytest.mark.skipif(os.name != "posix", reason="permissions of Linux")
def test_the_inputs_folders_are_shared_with_the_worker_by_group(tmp_path):
    old = os.umask(0o027)  # as the website runs
    try:
        put(tmp_path / "7", {"kind": "no_session", "recv_ms": 1})
    finally:
        os.umask(old)
    assert (tmp_path / "7" / INBOX).stat().st_mode & 0o7777 == 0o2770
    assert (tmp_path / "7").stat().st_mode & 0o7777 == 0o2750


def test_the_website_writes_only_files_it_makes_itself(tmp_path, monkeypatch):
    item = {"kind": "no_session", "recv_ms": 1}
    monkeypatch.setattr(inbox.secrets, "token_hex", lambda _n: "aaaaaaaa")
    there = tmp_path / INBOX / ".0000000000001-aaaaaaaa.json.tmp"
    there.parent.mkdir()
    there.write_text("not the website's")
    with pytest.raises(FileExistsError):
        put(tmp_path, item)
    assert there.read_text() == "not the website's"
    there.unlink()

    def full(*_a):
        raise OSError("no space")

    with monkeypatch.context() as m:
        m.setattr(inbox.os, "replace", full)
        with pytest.raises(OSError, match="no space"):
            put(tmp_path, item)
    assert list(there.parent.iterdir()) == []  # nothing half written stays
    assert json.loads(put(tmp_path, item).read_bytes()) == item


@pytest.mark.skipif(os.name != "posix", reason="symbolic links without privileges")
def test_the_website_does_not_follow_a_link_named_watching(tmp_path):
    (tmp_path / "in").mkdir()
    (tmp_path / "in" / WATCHING).symlink_to(tmp_path / "elsewhere")
    with pytest.raises(OSError):
        watch(tmp_path / "in")
    assert not (tmp_path / "elsewhere").exists()


@pytest.mark.skipif(os.name != "posix", reason="symbolic links without privileges")
def test_the_queue_takes_plain_files_only(tmp_path):
    secret = tmp_path / "secret.json"
    secret.write_text(json.dumps({"kind": "display", "process_mode": False, "recv_ms": 1}))
    box = tmp_path / "in" / INBOX
    box.mkdir(parents=True)
    (box / "0000000000001-aaaaaaaa.json").symlink_to(secret)
    assert pending(tmp_path / "in") == []
    (tmp_path / "in2").mkdir()
    (tmp_path / "in2" / INBOX).symlink_to(box)
    assert pending(tmp_path / "in2") == []


def test_watching_lasts_while_a_page_asks(tmp_path):
    assert not watched(tmp_path)
    watch(tmp_path)
    assert watched(tmp_path)
    seen = (tmp_path / WATCHING).stat().st_mtime
    assert not watched(tmp_path, now=seen + 60)


def test_wait_applied_ends_when_the_file_is_gone(tmp_path):
    path = put(tmp_path, {"kind": "no_session", "recv_ms": 1})
    assert not wait_applied(path, 0.1)
    path.unlink()
    assert wait_applied(path, 0.1)


# ---- the worker's side


def test_companion_applies_inputs_and_writes_the_view_only_while_watched(tmp_path):
    inputs, data = tmp_path / "in", tmp_path / "data"
    data.mkdir()
    reloads: list[int] = []
    comp = Companion(data, inputs, status=print, reload_rules=lambda: reloads.append(1))
    put(inputs, {"kind": "display", "process_mode": False, "recv_ms": 1})
    asyncio.run(comp.step())
    assert process_mode(data) is False and reloads == []
    assert not (data / VIEW_FILE).exists()  # no page open: no view
    watch(inputs)
    asyncio.run(comp.step())
    view = json.loads((data / VIEW_FILE).read_text("utf-8"))
    assert view["day"] == today() and isinstance(view["written_ms"], int)
    text = dumps(parse({}), today())
    put(inputs, {"kind": "rules", "toml": text, "recv_ms": 2})
    asyncio.run(comp.step())
    assert reloads == [1]
    os.utime(inputs / WATCHING, (1, 1))  # the page was closed long ago
    written = json.loads((data / VIEW_FILE).read_text("utf-8"))["written_ms"]
    asyncio.run(comp.step())
    # the view is kept for the day, so the page opens again at once; nothing is written meanwhile
    assert comp.live is not None
    assert json.loads((data / VIEW_FILE).read_text("utf-8"))["written_ms"] == written
    comp.live_day = "2000-01-01"  # the trading day is over
    asyncio.run(comp.step())
    assert comp.live is None


def test_the_check_out_facts_need_no_prices(tmp_path):
    from blackbox.rebuild import builder_for, read_log
    from blackbox.view import day_view

    raw = resources.files("blackbox").joinpath("demo/scenario_2026-12-02.jsonl.gz").read_bytes()
    log = tmp_path / "events_2026-12-02.jsonl"
    log.write_bytes(gzip.decompress(raw))
    both = [
        checkout_facts(
            day_view(read_log(log, market=m), "2026-12-02", builder=builder_for(log)), None
        )
        for m in (True, False)
    ]
    assert both[0] == both[1] and both[0]["trades"] > 0


def test_saved_rules_replay_the_day_without_telling_again(tmp_path):
    day = trading_day(arrived(long_trade(0, "a", S)[0])["recv_ms"]).isoformat()
    records = [arrived(r) for r in [*loss(0, "a"), *long_trade(25 * S, "b", S)]]
    log = tmp_path / f"events_{day}.jsonl"
    log.write_text("".join(json.dumps(r) + "\n" for r in records), encoding="utf-8")
    clock = Clock(records[-1]["recv_ms"] + 60 * S)
    said: list[str] = []
    off = parse({"rules": {"fast_reentry": {"enabled": False}}})
    live = LiveAlerts(off, tmp_path, status=said.append, clock=clock)
    live.catch_up(log, day)
    assert "fast_reentry" not in [r["code"] for r in file_alerts(tmp_path)]
    found = live.reload(parse({}), {"changes": []}, log)
    assert found >= 1
    assert "fast_reentry" in [r["code"] for r in file_alerts(tmp_path)]
    assert not any(s.startswith("ALERT") for s in said)  # found in the past: not told again
    live.close()


# ---- the website


pytest.importorskip("starlette")
pytest.importorskip("argon2")
pytest.importorskip("nacl")

from starlette.testclient import TestClient  # noqa: E402
from test_site_keys import GOOD, SITE, connect, trader, uid  # noqa: E402
from test_site_keys import env as site_env  # noqa: E402, F401

from blackbox import __version__  # noqa: E402
from blackbox.inbox import write_view  # noqa: E402
from blackbox.site.connect import KeyService  # noqa: E402
from blackbox.site.web import (  # noqa: E402
    DEMO,
    THEME_BUTTON,
    asset_base,
    create_app,
    one_script,
    own_casing,
    screen,
)


class Workers:
    """Every trader's worker, as far as the screens go: applies the inputs, writes the view."""

    def __init__(self, traders: Path, inputs: Path) -> None:
        self.traders, self.inputs = traders, inputs
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self.run, daemon=True)
        self.thread.start()

    def run(self) -> None:
        while not self.stop.is_set():
            for folder in list(self.inputs.glob("*")):
                data = self.traders / folder.name
                if data.is_dir():
                    drain(folder, data, today=today(), status=print)
            time.sleep(0.02)

    def close(self) -> None:
        self.stop.set()
        self.thread.join()


@pytest.fixture
def own(site_env):  # noqa: F811
    e = site_env
    traders, inputs = e["tmp"] / "traders", e["tmp"] / "inputs"
    keys = KeyService(
        e["accounts"],
        ("sandbox",),
        e["app"].state.site.keys.public,
        e["direct"],
        traders=traders,
        inputs=inputs,
    )
    e["app"] = create_app(e["accounts"], SITE, None, keys)
    e["traders"], e["inputs"] = traders, inputs
    workers = Workers(traders, inputs)
    yield e
    workers.close()


def mypost(c: TestClient, action: str, body: dict | None = None):
    return c.post(f"/my/api/{action}", json=body or {}, headers={"X-Blackbox": "1", "Origin": SITE})


def recording(e, email: str) -> tuple[TestClient, Path]:
    """A trader with a key whose worker has made the folder."""
    c = trader(e, email)
    assert connect(c, GOOD).status_code == 200
    folder = e["traders"] / str(uid(e, email))
    folder.mkdir(parents=True, exist_ok=True)
    return c, folder


def test_own_pages_need_a_sign_in(own):
    c = TestClient(own["app"], base_url=SITE)
    r = c.get("/my/", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/signin"
    assert c.get("/my/api/state").status_code == 401
    assert c.get("/my/api/view").status_code == 401
    assert mypost(c, "press", {"kind": "urge"}).status_code == 401
    assert c.get("/my/reports/report_2026-12-01.html").status_code == 404
    assert not own["inputs"].exists()


def test_own_pages_are_the_app_pages(own):
    c, _ = recording(own, "a@example.com")
    for path in ("/my/", "/my/dashboard/", "/my/plan/", "/my/checkout/"):
        r = c.get(path)
        assert (
            r.status_code == 200
            and "script-src 'self' 'sha256-" in r.headers["content-security-policy"]
        )
        head = r.text.split("</head>")[0]  # nothing about a trader for a chat or a search (D181)
        assert "og:" not in head and "twitter:" not in head and 'name="description"' not in head
    assert c.get("/my/plan", follow_redirects=False).status_code == 308
    assert c.get("/my/other/").status_code == 404


def test_without_a_key_the_screens_say_so_and_take_nothing(own):
    c = trader(own, "nokey@example.com")
    state = c.get("/my/api/state").json()
    assert state["site"]["own"] and state["site"]["worker"] == "none" and not state["key"]["saved"]
    r = c.get("/my/api/view")
    assert r.status_code == 503 and "API key" in r.json()["error"]
    assert r.json()["recording"] is False
    assert mypost(c, "press", {"kind": "urge"}).status_code == 409
    assert not list(own["inputs"].glob("*/inbox/*.json"))


def test_the_view_is_the_one_the_worker_wrote_and_asking_keeps_it_written(own):
    c, folder = recording(own, "a@example.com")
    assert c.get("/my/api/view").status_code == 503  # not written yet
    me = own["inputs"] / str(uid(own, "a@example.com"))
    assert watched(me)  # the worker starts writing it
    now = int(time.time() * 1000)
    write_view(folder, {"day": today(), "now_ms": now, "written_ms": now})
    view = c.get("/my/api/view").json()
    assert view["day"] == today() and view["plan_page"] and "written_ms" not in view
    write_view(folder, {"day": today(), "now_ms": now, "written_ms": now - 60_000})
    late = c.get("/my/api/view")  # a worker that stopped writing
    assert late.status_code == 503
    state = c.get("/my/api/state").json()["site"]["worker"]
    assert late.json()["recording"] is (state == "running")  # one answer with Overview (D170)


def test_the_accounts_are_asked_off_the_event_loop(own, monkeypatch):
    """A page that waits for the database holds up its own visitor only (D159)."""
    c, _folder = recording(own, "a@example.com")
    accounts, on_the_loop, asked = own["accounts"], [], []
    session = accounts.session

    def watched_session(token):
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            asked.append(token)
        else:
            on_the_loop.append(token)
        return session(token)

    monkeypatch.setattr(accounts, "session", watched_session)
    for path in ("/", "/app", "/my/", "/my/dashboard/", "/my/api/state", "/api/me"):
        n = len(asked)
        assert c.get(path, follow_redirects=False).status_code in (200, 303), path
        assert len(asked) > n, path
    assert c.get("/my/reports/report_2026-12-01.html").status_code == 404
    assert mypost(c, "press", {"kind": "urge"}).status_code == 200
    assert on_the_loop == []


def test_a_press_reaches_the_trader_folder_only(own):
    a, folder_a = recording(own, "a@example.com")
    b, folder_b = recording(own, "b@example.com")
    now = int(time.time() * 1000)
    write_view(folder_a, {"day": today(), "now_ms": now - 500, "written_ms": now})
    assert mypost(a, "press", {"kind": "urge"}).json() == {"ok": True}
    [p] = read_presses(press_path(folder_a, today()))
    assert p["kind"] == "urge" and p["server_ms"] is not None
    assert read_presses(press_path(folder_b, today())) is None
    assert mypost(a, "press", {"kind": "sell"}).status_code == 400
    assert mypost(b, "press", {"kind": "back"}).json() == {"ok": True}
    assert [p["kind"] for p in read_presses(press_path(folder_b, today()))] == ["back"]
    assert len(read_presses(press_path(folder_a, today()))) == 1


def test_a_post_needs_the_guards(own):
    a, folder = recording(own, "a@example.com")
    r = a.post("/my/api/press", json={"kind": "urge"}, headers={"Origin": SITE})
    assert r.status_code == 403
    evil = {"X-Blackbox": "1", "Origin": "https://evil.example"}
    r = a.post("/my/api/press", json={"kind": "urge"}, headers=evil)
    assert r.status_code == 403
    assert mypost(a, "restart").status_code == 404  # only the demo replays a day
    assert read_presses(press_path(folder, today())) is None


def test_plan_rules_display_and_checkout_of_each_trader_stay_apart(own):
    a, folder_a = recording(own, "a@example.com")
    b, folder_b = recording(own, "b@example.com")
    plan = a.get("/my/api/plan").json()
    # no session yet today: the page offers "Start session" with the markets (D76)
    assert not plan["recording"] and plan["day"] == today()
    assert plan["markets"]["max"] == 3 and plan["markets"]["chosen"] == []
    assert mypost(a, "plan/no-session").json()["ok"]
    assert plan_path(folder_a, today()).is_file() and not plan_path(folder_b, today()).exists()

    rules = a.get("/my/api/rules").json()
    assert rules["file"] == "alerts.toml" and str(folder_a) not in json.dumps(rules)
    form = rules["current"]
    r = mypost(a, "rules/save", {"settings": form})
    assert r.status_code == 200 and r.json()["message"] == "Saved to your account."
    assert (folder_a / "alerts.toml").is_file() and not (folder_b / "alerts.toml").exists()

    assert mypost(a, "display", {"process_mode": False}).json()["ok"]
    assert a.get("/my/api/state").json()["settings"]["process_mode"] is False
    assert b.get("/my/api/state").json()["settings"]["process_mode"] is True

    # check-out: only a day with a recording, and only the trader's own
    assert a.get("/my/api/checkout").status_code == 404
    (folder_a / f"events_{today()}.jsonl").write_text("", encoding="utf-8")
    got = a.get("/my/api/checkout").json()
    assert got["ok"] and got["day"] == today() and got["stored"].startswith("Kept in your account")
    assert got["today_open"]
    assert got["report"] is None  # the link to the day's report comes with the report
    (folder_a / f"report_{today()}.html").write_text("", encoding="utf-8")
    assert a.get("/my/api/checkout").json()["report"] == f"report_{today()}.html"
    assert b.get("/my/api/checkout").status_code == 404
    r = mypost(a, "checkout/save", {"day": today(), "irritation": 2, "note": "fine"})
    assert r.json()["ok"]
    assert read_checkout(checkout_path(folder_a, today()))["note"] == "fine"
    assert mypost(b, "checkout/save", {"day": today(), "irritation": 2}).status_code == 404
    assert a.get("/my/api/checkout", params={"day": "../../x"}).status_code == 404


def test_trading_hours_go_by_the_clock_of_the_browser(own):
    a, folder = recording(own, "a@example.com")
    form = a.get("/my/api/rules").json()["current"]
    form["rules"]["trading_hours"] = {"template": "trading_hours", "timezone": "local"}
    r = mypost(a, "rules/save", {"settings": form})  # a page opened before the update
    assert r.status_code == 400 and "Reload the page" in r.json()["message"]
    assert not (folder / "alerts.toml").exists()
    body = {"settings": form, "timezone": "Europe/Berlin"}
    added = mypost(a, "rules/preview", body).json()["preview"]
    assert mypost(a, "rules/save", body).status_code == 200 and added["first"]
    saved = a.get("/my/api/rules").json()["current"]["rules"]
    assert saved["trading_hours"]["timezone"] == "Europe/Berlin"
    assert saved["session_deadline"]["timezone"] == "local"  # counted from the first fill


def three_losses(folder: Path, state: str) -> tuple[Own, float, dict]:
    """A day with three losses at `at`, its page and a view the worker wrote a minute before."""
    from test_modes import DAY, MIN
    from test_modes import day as day_of
    from test_modes import settings as rules_of

    from blackbox.alerts import write_alerts
    from blackbox.alerts.lock import lock_for_day
    from blackbox.view import day_view

    log, at = folder / f"events_{DAY}.jsonl", T0 + 15 * MIN
    lines = day_of(loss(0, "a"), loss(4 * MIN, "b"), loss(8 * MIN, "c"))
    _, record = lock_for_day(rules_of(), log)
    lines.append({"recv_ms": T0, "src": "meta", "frame": {"type": "alert_settings", **record}})
    log.write_text("".join(json.dumps(line) + "\n" for line in lines), "utf-8")
    write_alerts(folder / f"alerts_{DAY}.jsonl", rules_of(), [])
    (folder / "alerts.toml").write_text(dumps(rules_of(), DAY), "utf-8")
    page = Own(
        1, folder, folder / "inputs", lambda: {"state": state}, lambda: "sandbox",
        clock=lambda: at / 1000, wait=2.0,
    )  # fmt: skip
    seen = [r for r in lines if r["recv_ms"] <= at]
    view = day_view(seen, DAY, pc_now_ms=int(at)) | {"written_ms": int(at)}
    stale = [r for r in lines if r["recv_ms"] <= at - 8 * MIN]
    old = day_view(stale, DAY, pc_now_ms=int(at)) | {"written_ms": int(at) - MIN}
    write_view(folder, old)
    return page, at, view


def one_trade_a_day(page: Own) -> dict:
    form = page.rules_state()["current"]
    form["rules"]["max_trades"] = {"template": "daily_limit", "count": "trades", "max": 1}
    status, answer = page.rules_action(False, {"settings": form})
    assert status == 200, answer
    return answer["preview"]


def test_the_rules_page_asks_the_worker_for_the_day(tmp_path):
    """Nobody has the session screen open: the last view is old. The answer before a save waits
    for a new one, and does not count the trades of the old one (D179)."""
    page, _, view = three_losses(tmp_path, "running")
    page.rules_state()
    assert watched(tmp_path / "inputs")  # the worker is asked as soon as the page opens
    threading.Timer(0.3, write_view, (tmp_path, view)).start()
    preview = one_trade_a_day(page)
    assert [e["when"] for e in preview["edits"]] == ["ends"]
    assert preview["notes"][0]["head"] == "You already have 3 trades today."


def test_a_day_that_cannot_be_read_is_said(tmp_path):
    page, _, _ = three_losses(tmp_path, "running")
    page.wait = 0.1  # the worker does not answer
    preview = one_trade_a_day(page)
    assert [e["when"] for e in preview["edits"]] == ["now"]
    (note,) = preview["notes"]
    assert note["head"] == "What your day has so far could not be read." and not note["limit"]


def test_a_stopped_recorder_has_the_whole_day_in_its_last_view(tmp_path):
    page, _, view = three_losses(tmp_path, "stopped")
    write_view(tmp_path, view | {"written_ms": view["written_ms"] - 60 * 60 * S})
    began = time.monotonic()
    preview = one_trade_a_day(page)
    assert time.monotonic() - began < 1.5  # nobody to wait for
    assert [e["when"] for e in preview["edits"]] == ["ends"]


def test_the_sounds_of_each_trader_stay_apart(own):
    a, folder = recording(own, "a@example.org")
    b, _ = recording(own, "b@example.org")
    answer = mypost(a, "sounds", {"no_stop_mode": "repeat", "volume": 40})
    assert answer.status_code == 200 and answer.json()["values"]["volume"] == 40
    assert 'no_stop_mode = "repeat"' in (folder / "alerts.toml").read_text("utf-8")
    seen = a.get("/my/api/sounds").json()
    assert seen["values"]["no_stop_mode"] == "repeat" and "pause" not in seen["values"]  # no paths
    assert b.get("/my/api/sounds").json()["values"]["no_stop_mode"] == "once"
    for bad in ({"pause": "C:/a.wav"}, {"volume": 1}, {"no_stop_mode": "loud"}, {}):
        assert mypost(a, "sounds", bad).status_code == 400
    assert mypost(a, "mute", {"id": "no_stop:1:1:5", "on": "yes"}).status_code == 400
    rules = a.get("/my/api/rules").json()["defaults"]
    assert mypost(a, "rules/save", {"settings": rules}).status_code == 200
    assert a.get("/my/api/sounds").json()["values"]["volume"] == 40
    # the demo has no sounds: nothing to set, nothing to hear
    assert a.get("/demo/api/sounds").status_code == 404


def test_the_check_out_is_limited_per_trader(own):
    a, folder_a = recording(own, "a@example.com")
    b, folder_b = recording(own, "b@example.com")
    for folder in (folder_a, folder_b):
        (folder / f"events_{today()}.jsonl").write_text("", encoding="utf-8")
    assert [a.get("/my/api/checkout").status_code for _ in range(30)] == [200] * 30
    r = a.get("/my/api/checkout")
    assert r.status_code == 429 and int(r.headers["Retry-After"]) > 0
    assert r.json()["message"] == "Too many requests. Try again in a minute."
    assert b.get("/my/api/checkout").status_code == 200  # the other trader has a limit of their own
    assert a.get("/my/api/state").status_code == 200


def test_the_list_of_reports_says_how_many_days_there_are(own):
    """The last ones are listed; the page says so when there are more."""
    a, folder = recording(own, "a@example.com")
    for day in range(1, 21):
        (folder / f"report_2026-11-{day:02}.html").write_text("<p></p>", encoding="utf-8")
    state = a.get("/my/api/state").json()
    assert state["reports_all"] == 20 and len(state["reports"]) == 14
    assert state["reports"][0] == "report_2026-11-20.html"
    every = a.get("/my/api/reports").json()["reports"]
    assert len(every) == 20 and every[:14] == state["reports"]


def test_the_list_says_what_each_day_had(own):
    """The marks come with both lists; only a day with trades is asked for its check-out (D173)."""
    from blackbox.checkout import save

    a, folder = recording(own, "a@example.com")
    today = trading_day(int(time.time() * 1000))
    days = [(today - timedelta(days=back)).isoformat() for back in (1, 2, 3)]
    for day, trades in zip(days, ("", "1,sandbox\n", "1,sandbox\n"), strict=True):
        (folder / f"trades_{day}.csv").write_text("trade_no,env\n" + trades, encoding="utf-8")
        (folder / f"events_{day}.jsonl").write_text("", encoding="utf-8")
        (folder / f"report_{day}.html").write_text("<p></p>", encoding="utf-8")
    state = a.get("/my/api/state").json()
    assert state["site"]["today"]["open_checkout"]["day"] == days[1]
    marks = [state["report_days"][name] for name in state["reports"]]
    assert [m["envs"][0]["trades"] for m in marks] == [0, 1, 1]
    assert a.get("/my/api/reports").json()["report_days"] == state["report_days"]
    save(folder, days[1], {"irritation": None, "note": None}, 1)
    assert a.get("/my/api/state").json()["site"]["today"]["open_checkout"] is None


def test_reports_of_each_trader_stay_apart(own):
    a, folder_a = recording(own, "a@example.com")
    b, _ = recording(own, "b@example.com")
    page = "<!doctype html><html><body><script>let x = 1;</script></body></html>"
    (folder_a / "report_2026-12-01.html").write_text(page, encoding="utf-8")
    assert a.get("/my/api/state").json()["reports"] == ["report_2026-12-01.html"]
    r = a.get("/my/reports/report_2026-12-01.html")
    assert r.status_code == 200 and "sha256-" in r.headers["content-security-policy"]
    assert b.get("/my/api/state").json()["reports"] == []
    assert b.get("/my/reports/report_2026-12-01.html").status_code == 404
    assert a.get("/my/reports/alerts.toml").status_code == 404
    assert a.get("/my/reports/..%2Falerts.toml").status_code == 404


def test_the_report_of_the_day_that_ended_is_announced(tmp_path):
    midnight = trading_day_start_ms(date(2026, 12, 23))
    said = {"state": "running", "since_ms": midnight - 9 * 3600 * S}
    now = Clock(midnight - 1)
    screens = Own(1, tmp_path, tmp_path / "in", lambda: said, lambda: "live", lambda: now() / S)

    def due():
        return screens.state()["site"]["report_due"]

    log = tmp_path / "events_2026-12-22.jsonl"
    log.write_text("", "utf-8")
    assert due() is None  # the day still goes on
    now.t = midnight
    assert due() == {"day": "2026-12-22", "weekday": "Tue", "late": False}
    now.t = midnight + 3600 * S + 1
    assert due()["late"]
    said["since_ms"] = now.t - 60 * S  # started again: it closes the day now
    assert not due()["late"]
    for state in ("refused", "failed"):  # nobody writes it
        said["state"] = state
        assert due() is None
    said["state"] = "running"
    (tmp_path / "report_2026-12-22.html").write_text("", "utf-8")
    assert due() is None
    # a day closed without trouble has a compressed log only
    (tmp_path / "report_2026-12-22.html").unlink()
    log.rename(log.with_name(log.name + ".gz"))
    assert due() is None


def test_an_input_waits_for_a_worker_that_is_down(own):
    a, folder = recording(own, "a@example.com")
    folder.rename(folder.with_name("away"))  # the test's worker skips a trader without a folder
    r = mypost(a, "plan/no-session")  # waits for the worker a few seconds, then answers
    assert r.json()["ok"] and "not running" in r.json()["message"]
    assert len(list((own["inputs"] / str(uid(own, "a@example.com")) / INBOX).iterdir())) == 1


def test_no_own_route_takes_a_trader_from_the_request(own):
    """The trader is the one of the web session. A route under /my/ never names one: its only
    parameters say which page or action, and a trader named in the query or the body is ignored."""
    from starlette.routing import Route

    allowed = {"screen", "name", "action"}
    mine = [r for r in own["app"].routes if isinstance(r, Route) and r.path.startswith("/my")]
    assert len(mine) >= 8
    for route in mine:
        assert set(route.param_convertors) <= allowed, route.path
        assert "{id" not in route.path and "uid" not in route.path, route.path

    a, folder_a = recording(own, "a@example.com")
    b, folder_b = recording(own, "b@example.com")
    other = uid(own, "a@example.com")
    (folder_a / "report_2026-12-01.html").write_text("<script>1</script>", encoding="utf-8")
    for params in ({"uid": other}, {"user_id": other}, {"id": other}):
        assert b.get("/my/api/state", params=params).json()["reports"] == []
    body = {"kind": "urge", "uid": other, "user_id": other, "id": other}
    assert mypost(b, "press", body).json() == {"ok": True}
    assert read_presses(press_path(folder_a, today())) is None
    assert len(read_presses(press_path(folder_b, today()))) == 1


# ---- navigation of the website over the pages of the app


def test_every_own_page_ends_with_the_same_line(own):
    a, _ = recording(own, "a@example.com")
    forms = {
        "/app": "#feedback",
        "/my/": "/app#feedback",
        "/my/plan/": "/app#feedback",
        "/my/checkout/": "/app#feedback/checkout",
        "/my/dashboard/": "/app#feedback/session",
    }
    for path, form in forms.items():
        html = a.get(path).text
        foot = html.split('<footer class="tb-foot">')[1].split("</footer>")[0]
        assert "never places, changes or cancels orders" in foot, path
        assert f"Sandbox · v{__version__}" in foot and foot.count('href="/privacy"') == 1, path
        assert foot.count(f'href="{form}') == 1 == html.count("Send feedback</a>"), path
        assert " · Trade Blackbox</title>" in html, path
        # the clock and the account stand together at the end of the header
        end = html.split('class="tb-casing-end"')[1].split("</header>")[0]
        assert 'id="clock"' in end and 'id="acctBtn"' in end, path


def test_every_own_page_carries_the_navigation(own):
    a, folder = recording(own, "a@example.com")
    current = {
        "/my/": "Overview",
        "/my/dashboard/": "Session screen",
        "/my/plan/": "Plan",
        "/my/checkout/": "Reports",  # opened from the reports: that tab is marked (D86)
    }
    for path in ("/my/", "/my/dashboard/", "/my/plan/", "/my/checkout/"):
        r = a.get(path)
        assert r.status_code == 200
        html = r.text
        assert html.count('class="tb-sitenav"') == 1
        # the stripes stay right under the casing, the tabs come below them (D86)
        order = [html.index(x) for x in ("</header>", 'class="tb-stripes', 'class="tb-sitenav"')]
        assert order == sorted(order)
        # one casing on every page: home, the clock and the account menu (D88), where the address,
        # the key's environment and the version, Settings and "Sign out" are
        assert html.count('<a class="wordmark tb-name" href="') == 1
        casing = html.split("</header>")[0]
        assert 'id="acctBtn"' in casing and '<span id="who">a@example.com</span>' in casing
        assert f"Sandbox key · v{__version__}</span>" in casing and 'id="signout"' in casing
        assert f"{asset_base()}casing.js" in html and 'id="envText"' not in casing
        nav = html.split('class="tb-sitenav"')[1].split("</nav>")[0]
        for href in (
            "/my/dashboard/",
            "/my/plan/",
            "/my/#rules",
            "/my/#reports",
            "/app",
            "/my/#guide",
        ):
            assert f'href="{href}"' in nav
        assert ">Account</a>" not in nav  # the account is the Settings tab (D88)
        assert "/demo/" not in html.split('class="tb-sitenav"')[1].split("</nav>")[0]
        if path in current:
            assert f'aria-current="page">{current[path]}</a>' in html
        # the one inline script is still the one the CSP allows
        assert one_script(html) in r.headers["content-security-policy"]
    (folder / "report_2026-12-01.html").write_text(
        "<!doctype html><html><body><script>let x = 1;</script></body></html>", encoding="utf-8"
    )
    report = a.get("/my/reports/report_2026-12-01.html").text
    assert "<body><style>" in report and 'aria-current="page">Reports</a>' in report
    # a report, also one written before D122: the stripes, then the tabs, then the day; the state of
    # the recorder comes from the trader's own `/my/api/state`
    old = f'<body><header></header><div class="stripes"></div>{META}<script>1;</script></body>'
    for day, html in (("2026-12-02", old), ("2026-12-03", page({"day": "2026-12-03"}))):
        (folder / f"report_{day}.html").write_text(html, encoding="utf-8")
    for day, first in (("2026-12-02", META), ("2026-12-03", '<nav class="days"')):
        html = a.get(f"/my/reports/report_{day}.html").text
        order = [html.index(x) for x in ("</header>", 'class="stripes"', 'tb-sitenav"', first)]
        assert order == sorted(order) and "All reports" not in html
        assert 'href="report_2026-12-0' in html
    assert "data-served" in html
    assert a.get("/my/api/state").json()["recording"]["state"] in ("recording", "idle")


def links_to_feedback(html: str) -> list[str]:
    return re.findall(r'<a href="(/app#feedback[^"]*)" target="_blank" rel="noopener">', html)


def test_three_pages_of_the_trader_link_to_the_feedback(own):
    """D136: the session screen, the check-out and the day report, each with the day it shows."""
    a, folder = recording(own, "a@example.com")
    checkout = "/app#feedback/checkout"
    for path, link in (
        ("/my/dashboard/", "/app#feedback/session"),  # open past midnight: the form takes the day
        ("/my/checkout/?day=2026-12-02", f"{checkout}/2026-12-02"),
        ("/my/checkout/", f"{checkout}/{today()}"),
        ("/my/checkout/?day=", f"{checkout}/{today()}"),
        ("/my/checkout/?day=2026-02-31", checkout),
        ("/my/checkout/?day=%22%3E%3Cscript%3E", checkout),
    ):
        r = a.get(path)
        assert links_to_feedback(r.text) == [link], path
        assert one_script(r.text) in r.headers["content-security-policy"]  # no script came with it
    # the report as it is written now, and one of v0.3.1, the first version of the website's
    now = page({"day": "2026-12-03"})
    old = "<body><main><footer><span></span></footer></main><script>1;</script></body>"
    for day, html in (("2026-12-02", old), ("2026-12-03", now)):
        assert not links_to_feedback(html)
        (folder / f"report_{day}.html").write_text(html, encoding="utf-8")
        r = a.get(f"/my/reports/report_{day}.html")
        assert links_to_feedback(r.text) == [f"/app#feedback/report/{day}"]
        # the one line of every page, and a line of its own for a report written before it (D208)
        assert ("Something unclear" in r.text) == (html is old)
        assert ('</span> · <a href="/privacy"' in r.text) == (html is now)
        assert one_script(r.text) in r.headers["content-security-policy"]


def test_no_other_page_links_to_the_feedback(own):
    from blackbox.dashboard import session_page

    a, _ = recording(own, "a@example.com")
    for path in ("/my/", "/my/plan/", "/app", "/privacy"):
        assert "Something unclear" not in a.get(path).text, path
    # the demo has no account and the program no website
    for name in ("", "dashboard", "plan", "checkout"):
        assert "#feedback" not in screen(name, DEMO)[0], name
    for name in ("app.html", "plan.html", "checkout.html", "dashboard.html"):
        text = resources.files("blackbox").joinpath(f"web/{name}").read_text("utf-8")
        assert "#feedback" not in text, name
    assert "#feedback" not in session_page(None)


def test_the_casing_address_is_escaped(own):
    html = own_casing("<header>" + THEME_BUTTON, "live", '<a>&"')
    assert "Live key · v" in html and "&lt;a&gt;&amp;&quot;" in html and "<a>" not in html
    assert ">&lt;</button>" in html  # the initial on the account button


def test_the_plan_tells_rec_apart_from_the_session(own, monkeypatch):
    a, _ = recording(own, "a@example.com")
    assert a.get("/my/api/plan").json()["rec"] is False  # no supervisor answers here
    monkeypatch.setattr(KeyService, "recording", lambda self, uid: {"state": "running"})
    plan = a.get("/my/api/plan").json()
    assert plan["rec"] is True and plan["recording"] is False  # recording, no session started yet


def test_the_account_page_shows_the_navigation_only_with_a_key(own):
    c = trader(own, "a@example.com")
    html = c.get("/app").text
    nav = '<nav class="tb-sitenav" aria-label="Pages" id="siteNav" hidden>'
    assert nav in html
    # with a key the account page is the Settings tab (D88); site.js shows the bar then
    assert 'aria-current="page">Settings</a>' in html.split(nav)[1].split("</nav>")[0]
    assert 'id="acctBtn"' in html and '<span id="who">a@example.com</span>' in html
    assert 'id="recCard"' not in html and 'id="demoCard"' in html
    assert 'id="rec" hidden>' in html
    # with a key the bar and REC are in the page itself: from the script they pushed it down (D151)
    a, _ = recording(own, "b@example.com")
    html = a.get("/app").text
    assert '<nav class="tb-sitenav" aria-label="Pages">' in html and 'id="siteNav"' not in html
    assert 'id="rec">' in html and 'id="rec" hidden>' not in html


def test_a_page_opens_in_one_step(own):
    """The theme holds `main` back until the first answer (D151): on every page of the menu `main`
    has to stand after the stripes and beside them."""
    a, _ = recording(own, "a@example.com")
    for path in ("/my/", "/my/dashboard/", "/my/plan/", "/my/checkout/", "/app"):
        html = a.get(path).text
        assert html.count('class="tb-stripes is-loading" id="stripes"') == 1, path
        between = html.split('id="stripes"></div>')[1].split("<main")[0]
        between = re.sub(r"<style>.*?</style>", "", between, flags=re.S)
        assert between.count("<div") == between.count("</div>"), path
        assert between.count("<nav") == between.count("</nav>") == 1, path
        # at once and not deferred: the open section is marked and in sight in the first frame
        assert f'</nav><script src="{asset_base()}nav.js"></script>' in between, path
        # no file by an address that a browser may still hold from another version (D154)
        assert html.count("/assets/") == html.count(asset_base()) > 3, path
    assert "aria-current" in a.get("/assets/nav.js").text
    css = a.get("/assets/theme.css").text
    assert ".tb-stripes.is-loading ~ main { animation: tb-hold 0.5s; }" in css
    # a report that is being written keeps the stripes running and hides nothing
    assert 'classList.toggle("is-waiting", reportComing' in a.get("/my/").text


def test_a_trader_with_a_key_starts_on_the_overview(own):
    """Signed in with a key, / and the sign-in page lead to /my/; without one, to /app (D88)."""
    c = trader(own, "a@example.com")
    assert c.get("/signin", follow_redirects=False).headers["location"] == "/app"
    a, _ = recording(own, "b@example.com")
    assert a.get("/signin", follow_redirects=False).headers["location"] == "/my/"
    assert a.get("/app").status_code == 200  # Settings stays open with a key


def test_the_overview_has_the_trading_day(own):
    a, folder = recording(own, "a@example.com")
    site = a.get("/my/api/state").json()["site"]
    today = site["today"]
    assert today["plan_ms"] is None and today["checkout_ms"] is None and today["alerts"] == 0
    assert today["session"]["on"] is False and today["open_checkout"] is None
    assert today["alerts_ran"] is False  # no alert file: "None" would be praise
    (folder / f"alerts_{today['day']}.jsonl").write_text('{"type": "config"}\n', encoding="utf-8")
    assert a.get("/my/api/state").json()["site"]["today"]["alerts_ran"] is True
    before = int(time.time() * 1000)
    assert before <= a.get("/my/api/plan").json()["now_ms"] <= int(time.time() * 1000)
    assert set(site["key_info"]) == {"env", "masked", "added_ms"}  # never the key itself


def test_the_demo_navigation_stays_in_the_demo():
    html, _ = screen("", DEMO)
    nav = html.split('class="tb-sitenav"')[1].split("</nav>")[0]
    assert 'href="/demo/#rules"' in nav and 'href="/demo/dashboard/"' in nav
    assert "/my/" not in nav


def test_the_pc_pages_have_no_website_navigation():
    from importlib import resources

    from blackbox.dashboard import session_page

    for name in ("app.html", "plan.html", "checkout.html", "dashboard.html"):
        page = resources.files("blackbox").joinpath(f"web/{name}").read_text("utf-8")
        assert 'class="tb-sitenav"' not in page
    assert 'class="tb-sitenav"' not in session_page(None)


def test_the_session_screen_knows_that_yesterdays_plan_has_ended(own):
    """D166: a plan and a session belong to one trading day, which ends at midnight in New York."""
    from blackbox.alerts.plan import save
    from blackbox.inbox import VIEW_FILE

    a, folder = recording(own, "a@example.com")
    now = int(time.time() * 1000)
    view = {"written_ms": now, "day": today(), "trades": [], "positions": [], "status": {}}
    (folder / VIEW_FILE).write_text(json.dumps(view), encoding="utf-8")
    prices = lambda: a.get("/my/api/view").json()["prices"]  # noqa: E731
    got = prices()
    assert (got["planned"], got["entered"]) == (False, False)
    assert got["before"] == {"plan": False, "session": False}
    midnight = trading_day_start_ms(date.fromisoformat(today()))
    assert got["day_start_ms"] == midnight
    save(folder, {"rules": {}, "state": {}}, midnight - 1000)  # the evening before, for that day
    got = prices()
    assert got["planned"] is False and got["before"] == {"plan": True, "session": False}
    assert mypost(a, "plan/save", {"rules": {}, "record": False}).json()["ok"]
    assert prices()["planned"] is True


def test_start_session_with_markets_is_the_traders_own(own):
    """Stage H4 part C3 (D76): "Start session" queues the day plan and the session's markets."""
    from blackbox.session_markets import session_now, write_markets

    a, folder_a = recording(own, "a@example.com")
    b, folder_b = recording(own, "b@example.com")
    data = [
        {"provider": "composite", "symbol": "XYZ100", "coin": "XYZ100", "default_venue": True},
        {"provider": "binance", "symbol": "BTC", "coin": "BTCUSDT", "default_venue": True},
    ]
    write_markets(folder_a, data, int(time.time() * 1000))
    plan = a.get("/my/api/plan").json()
    assert [m["market"] for m in plan["markets"]["choices"]] == [
        "binance:BTCUSDT",
        "composite:XYZ100",
    ]
    assert b.get("/my/api/plan").json()["markets"]["choices"] == []  # b's worker read no list

    r = mypost(a, "plan/save", {"rules": {}, "record": True, "markets": ["binance:ETH"]})
    assert r.status_code == 400 and "not in the firm's list" in r.json()["message"]
    four = ["composite:XYZ100", "binance:BTCUSDT", "a:A", "b:B"]
    assert mypost(a, "plan/save", {"rules": {}, "record": True, "markets": four}).status_code == 400
    r = mypost(a, "plan/save", {"rules": {}, "record": True, "markets": ["composite:XYZ100"]})
    assert r.status_code == 200 and r.json()["message"].startswith(
        "Session started. Prices: XYZ100"
    )
    assert session_now(folder_a, today(), None)[:2] == (True, ["composite:XYZ100"])
    assert session_now(folder_b, today(), None) == (False, [], None)
    after = a.get("/my/api/plan").json()
    assert after["recording"] and after["markets"]["chosen"] == ["composite:XYZ100"]
    assert not b.get("/my/api/plan").json()["recording"]
    # a second start the same day changes nothing
    mypost(a, "plan/save", {"rules": {}, "record": True, "markets": ["binance:BTCUSDT"]})
    assert session_now(folder_a, today(), None)[1] == ["composite:XYZ100"]


def test_the_markets_of_a_session_that_is_on_can_be_changed(own):
    """The plan page changes the session's markets while it is on: prices switch at once."""
    from blackbox.session_markets import session_now, write_markets

    a, folder_a = recording(own, "a@example.com")
    b, _ = recording(own, "b@example.com")
    data = [
        {"provider": "composite", "symbol": "XYZ100", "coin": "XYZ100", "default_venue": True},
        {"provider": "binance", "symbol": "BTC", "coin": "BTCUSDT", "default_venue": True},
    ]
    write_markets(folder_a, data, int(time.time() * 1000))
    r = mypost(a, "plan/markets", {"markets": ["composite:XYZ100"]})
    assert r.status_code == 409 and r.json()["message"] == "Start the session first."
    assert a.get("/my/api/plan").json()["recording"] is False

    r = mypost(a, "plan/save", {"rules": {}, "record": True, "markets": []})
    assert r.json()["message"].startswith("Session started. Prices: the markets you trade.")
    assert a.get("/my/api/plan").json()["recording"] is True
    r = mypost(a, "plan/markets", {"markets": ["binance:ETH"]})
    assert r.status_code == 400 and "not in the firm's list" in r.json()["message"]
    r = mypost(a, "plan/markets", {"markets": ["binance:BTCUSDT", "composite:XYZ100"]})
    assert r.status_code == 200 and r.json()["message"].startswith(
        "Markets saved. Prices: BTCUSDT, XYZ100"
    )
    on, markets, _ = session_now(folder_a, today(), None)
    assert on and markets == ["binance:BTCUSDT", "composite:XYZ100"]
    assert a.get("/my/api/plan").json()["markets"]["chosen"] == markets
    # the page saves a number and the markets in one press: both change, the session goes on (D145)
    r = mypost(a, "plan/save", {"rules": {}, "markets": ["binance:ETH"]})
    assert r.status_code == 400 and session_now(folder_a, today(), None)[1] == markets
    r = mypost(a, "plan/save", {"rules": {}, "state": {"sleep": 3}, "markets": markets[:1]})
    assert r.json()["ok"] and r.json()["message"].startswith("Day plan saved.")
    after = a.get("/my/api/plan").json()
    assert after["recording"] and after["markets"]["chosen"] == markets[:1]
    assert after["state"]["sleep"] == 3
    # a second start, from another tab, changes neither the session nor its markets
    assert mypost(a, "plan/save", {"rules": {}, "record": True, "markets": []}).json()["ok"]
    assert session_now(folder_a, today(), None)[1] == markets[:1]
    # another trader's session is not touched: b has none
    assert mypost(b, "plan/markets", {"markets": []}).status_code == 409

    assert mypost(a, "press", {"kind": "close"}).status_code == 200
    r = mypost(a, "plan/markets", {"markets": []})
    assert r.status_code == 409 and r.json()["message"] == "The day is ended."
    r = mypost(a, "plan/save", {"rules": {}, "record": True, "markets": []})
    assert r.status_code == 409 and r.json()["message"] == "The day is ended."
    after = a.get("/my/api/plan").json()
    assert after["closed_ms"] and after["recording"] is False  # read only from here on (D145)


def test_the_day_plan_comes_first_until_the_day_has_one(own):
    """D79: no Start on the website, so the pages of a day with no plan, no session and no entry
    open the plan first; the setting turns it off; each trader's day is their own."""
    from blackbox.inbox import VIEW_FILE

    a, folder_a = recording(own, "a@example.com")
    b, folder_b = recording(own, "b@example.com")
    for folder in (folder_a, folder_b):
        (folder / "alerts.toml").write_text("", "utf-8")  # rules with numbers for the plan (D187)
    first = lambda c: c.get("/my/api/plan").json()["plan_first"]  # noqa: E731
    assert first(a) and first(b)
    assert a.get("/my/api/state").json()["site"]["plan_first"] is True

    # an entry today: the session screen is never kept waiting
    now = int(time.time() * 1000)
    view = {"written_ms": now, "day": today(), "positions": [], "status": {}}
    view["trades"] = [{"carried": True}, {"carried": False}]
    (folder_a / VIEW_FILE).write_text(json.dumps(view), encoding="utf-8")
    got = a.get("/my/api/view").json()
    assert got["plan_first"] is False and not first(a)
    assert got["prices"]["entered"] is True
    view["trades"] = [{"carried": True}]  # yesterday's trade closed after midnight is no entry
    (folder_a / VIEW_FILE).write_text(json.dumps(view), encoding="utf-8")
    assert a.get("/my/api/view").json()["plan_first"] is True

    # the setting, off and on again
    assert mypost(a, "display", {"day_plan": False}).json()["message"] == "day plan first off"
    assert not first(a) and a.get("/my/api/state").json()["settings"]["day_plan"] is False
    assert first(b)  # b's setting is b's
    assert mypost(a, "display", {"day_plan": True}).json()["ok"]
    assert mypost(a, "display", {"day_plan": 1}).status_code == 400
    assert mypost(a, "display", {"day_plan": True, "process_mode": True}).status_code == 400
    assert first(a)

    # a plan saved, or "No session today": the question is answered for the day
    assert mypost(a, "plan/save", {"rules": {}, "record": False}).json()["ok"]
    assert not first(a) and first(b)
    assert mypost(b, "plan/no-session").json()["ok"]
    assert not first(b)


def test_the_start_page_shows_one_day_on_the_real_screens(own):
    """A visitor sees four moments of a day and what the website does today (D110, D192)."""
    c = trader(own, "a@example.com")
    c.cookies.clear()
    html = c.get("/").text
    assert "small beta" in html and "read-only key" in html
    assert "Telegram" not in html  # the website has none
    for name in ("film", "day-plan", "day-pause", "day-signal", "day-report"):
        assert f"{asset_base()}{name}.webp" in html
        r = c.get(f"{asset_base()}{name}.webp")
        assert r.status_code == 200 and r.headers["content-type"] == "image/webp"
        assert r.content[:4] == b"RIFF" and r.content[8:12] == b"WEBP" and len(r.content) < 60_000
