"""Stage 9a: the app's settings store and the local app page (D43). No network beyond 127.0.0.1."""

from __future__ import annotations

import asyncio
import json
import re
import sys
import threading
import time

import httpx
import pytest
from fakes import earlier_trade

from blackbox import app as appmod
from blackbox.app import App, Console, Recorder, check_key, make_server
from blackbox.appstore import (
    AppSettings,
    AppStore,
    SecretError,
    app_home,
    protect,
    unprotect,
)

TEST_KEY = "fp_test_" + "abcdefgh" + "ijkl" + "9f3c"
TEST_TOKEN = "123456" + ":" + "A" * 35


# --------------------------------------------------------------------------- store


def test_app_home_override_and_windows_default(tmp_path):
    assert app_home({"BLACKBOX_HOME": str(tmp_path)}) == tmp_path
    if sys.platform == "win32":
        assert app_home({"APPDATA": str(tmp_path)}) == tmp_path / "TradeBlackbox"


def test_secret_round_trip_never_stores_the_plain_value(tmp_path):
    store = AppStore(tmp_path)
    store.set_secret("FP_API_KEY", TEST_KEY)
    raw = (tmp_path / "secrets.json").read_text(encoding="utf-8")
    assert TEST_KEY not in raw
    expected = "dpapi:" if sys.platform == "win32" else "plain:"
    assert json.loads(raw)["FP_API_KEY"].startswith(expected)
    assert store.secret("FP_API_KEY") == TEST_KEY
    store.set_secret("FP_API_KEY", "")
    assert not store.has_secret("FP_API_KEY")
    with pytest.raises(ValueError):
        store.set_secret("OTHER", "x")


def test_unprotect_rejects_damaged_values():
    assert unprotect(protect("hello")) == "hello"
    for bad in ("plain:%%%", "rot13:aGVsbG8=", "nothing"):
        with pytest.raises(SecretError):
            unprotect(bad)


@pytest.mark.skipif(sys.platform != "win32", reason="DPAPI is Windows only")
def test_dpapi_tampered_value_does_not_open():
    import base64

    from blackbox.appstore import _dpapi

    good = protect("secret")
    blob = base64.b64decode(good.split(":", 1)[1])
    assert _dpapi(blob, False) == b"secret"
    tampered = bytearray(blob)
    tampered[-1] ^= 0xFF
    with pytest.raises(SecretError):
        unprotect("dpapi:" + base64.b64encode(bytes(tampered)).decode())


def test_settings_round_trip_and_environ(tmp_path):
    store = AppStore(tmp_path)
    assert store.settings() == AppSettings()
    s = AppSettings(env="sandbox", markets=["binance:BTCUSDT"], data_dir=str(tmp_path / "d"))
    store.save_settings(s)
    store.set_secret("FP_API_KEY", TEST_KEY)
    assert store.settings() == s
    env = store.environ()
    assert env["FP_API_KEY"] == TEST_KEY and env["FP_DATA_DIR"] == str(tmp_path / "d")
    assert store.problems() == []
    (tmp_path / "settings.json").write_text("{broken", encoding="utf-8")
    assert store.settings() == AppSettings()


def test_problems_name_what_is_missing(tmp_path):
    store = AppStore(tmp_path)
    assert any("FP_API_KEY" in p for p in store.problems())
    store.save_settings(AppSettings(env="live", markets=["BTCUSDT"]))
    store.set_secret("FP_API_KEY", TEST_KEY)
    text = " ".join(store.problems())
    assert "expected a key starting with fp_live_" in text
    assert "provider:SYMBOL" in text
    assert TEST_KEY not in text


# --------------------------------------------------------------------------- server


class FakeRun:
    """Stands in for `record`: runs until stopped, returns 0."""

    def __init__(self) -> None:
        self.started = threading.Event()
        self.calls: list[tuple] = []

    def __call__(self, markets, environ, alerts_path, stop) -> int:
        self.calls.append((markets, environ, alerts_path))
        self.started.set()
        stop.wait(5)
        return 0


@pytest.fixture
def served(tmp_path, monkeypatch):
    monkeypatch.setattr(appmod, "key_refused", lambda _environ: False)  # no network
    store = AppStore(tmp_path / "home")
    run = FakeRun()
    app = App(store, Console(), Recorder(store, run=run))
    server = make_server(app, 0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{app.port}"
    client = httpx.Client(base_url=base, timeout=5)
    try:
        yield app, client, run, tmp_path
    finally:
        app.recorder.stop(wait=5)
        client.close()
        server.shutdown()
        server.server_close()


def _cookie(app: App) -> dict[str, str]:
    return {"Cookie": f"{app.cookie_name}={app.token}"}


def _post(app: App, client: httpx.Client, path: str, body: dict | None = None, **headers):
    h = {"Content-Type": "application/json", "X-Blackbox": "1", **_cookie(app), **headers}
    return client.post(path, content=json.dumps(body or {}), headers=h)


def _setup(app, client, tmp_path, **extra):
    body = {
        "env": "sandbox",
        "api_key": TEST_KEY,
        "markets": ["binance:BTCUSDT"],
        "data_dir": str(tmp_path / "data"),
        **extra,
    }
    return _post(app, client, "/api/setup", body)


def _used(app):
    """A home from before the first question (D187): days are recorded, no rules file."""
    data = app.store.settings().data_path()
    data.mkdir(parents=True, exist_ok=True)
    (data / "events_2026-12-01.jsonl").write_text("", "utf-8")


def test_start_link_sets_a_strict_cookie_and_drops_the_token(served):
    app, client, _, _ = served
    assert client.get("/").status_code == 403
    assert client.get("/?t=wrong").status_code == 403
    r = client.get(f"/?t={app.token}")
    assert r.status_code == 303 and r.headers["Location"] == "/"
    cookie = r.headers["Set-Cookie"]
    assert cookie.startswith(f"{app.cookie_name}={app.token};")
    assert "HttpOnly" in cookie and "SameSite=Strict" in cookie
    page = client.get("/", headers=_cookie(app))
    assert page.status_code == 200 and "Trade Blackbox" in page.text
    assert "frame-ancestors 'none'" in page.headers["Content-Security-Policy"]
    assert page.headers["X-Frame-Options"] == "DENY"


def test_every_route_needs_the_cookie_and_the_local_host(served):
    app, client, _, _ = served
    for path in ("/api/state", "/dashboard/", "/dashboard/api/view", "/assets/theme.css"):
        assert client.get(path).status_code == 403
        assert client.get(path, headers=_cookie(app)).status_code == 200
    # DNS rebinding: a foreign host name pointing at 127.0.0.1
    bad_host = {**_cookie(app), "Host": f"evil.example:{app.port}"}
    assert client.get("/api/state", headers=bad_host).status_code == 403
    assert client.get(f"/?t={app.token}", headers={"Host": "evil.example"}).status_code == 403


def test_post_needs_json_header_and_own_origin(served):
    app, client, _, _ = served
    assert _post(app, client, "/api/record/stop").status_code == 200
    assert _post(app, client, "/api/record/stop", Origin="https://evil.example").status_code == 403
    no_header = {"Content-Type": "application/json", **_cookie(app)}
    assert client.post("/api/record/stop", content="{}", headers=no_header).status_code == 403
    form = {"Content-Type": "text/plain", "X-Blackbox": "1", **_cookie(app)}
    assert client.post("/api/record/stop", content="{}", headers=form).status_code == 403
    no_cookie = {"Content-Type": "application/json", "X-Blackbox": "1"}
    assert client.post("/api/record/stop", content="{}", headers=no_cookie).status_code == 403


def test_setup_saves_and_the_state_never_carries_secrets(served):
    app, client, _, tmp_path = served
    state = client.get("/api/state", headers=_cookie(app)).json()
    assert state["configured"] is False and state["key"]["saved"] is False

    r = _setup(app, client, tmp_path, tg_token=TEST_TOKEN, tg_chat_id="42")
    assert r.json() == {"ok": True, "message": "saved"}
    state_text = client.get("/api/state", headers=_cookie(app)).text
    state = json.loads(state_text)
    assert TEST_KEY not in state_text and TEST_TOKEN not in state_text
    assert state["configured"] is True
    assert state["key"]["masked"] == "fp_test_...9f3c"
    assert state["telegram"]["masked"] == "123456:***"
    assert (tmp_path / "data").is_dir()

    # an empty key keeps the saved one; other fields change
    r = _post(app, client, "/api/setup", {"markets": ["binance:ETHUSDT"]})
    assert r.json()["ok"] is True
    assert app.store.secret("FP_API_KEY") == TEST_KEY
    assert app.store.settings().markets == ["binance:ETHUSDT"]

    r = _post(app, client, "/api/setup", {"clear_telegram": True})
    assert r.json()["ok"] is True
    assert not app.store.has_secret("TG_BOT_TOKEN") and app.store.settings().tg_chat_id == ""


def test_setup_rejects_bad_values_and_writes_nothing(served):
    app, client, _, tmp_path = served
    for extra in (
        {"api_key": "fp_live_" + "x" * 16},  # wrong environment
        {"markets": ["BTCUSDT"]},
        {"env": "prod"},
        {"tg_token": "not-a-token"},
        {"tg_token": TEST_TOKEN, "tg_chat_id": "abc"},
    ):
        r = _setup(app, client, tmp_path, **extra)
        assert r.status_code == 400 and r.json()["ok"] is False, extra
        assert TEST_KEY not in r.text
    assert not (app.store.home / "secrets.json").exists()
    assert not (app.store.home / "settings.json").exists()


def test_record_start_and_stop(served):
    app, client, run, tmp_path = served
    r = _post(app, client, "/api/record/start")
    assert r.status_code == 409 and "FP_API_KEY" in r.json()["message"]

    _setup(app, client, tmp_path)
    _used(app)
    r = _post(app, client, "/api/record/start")  # the first start of a day asks for the plan
    assert r.status_code == 409 and r.json()["need_plan"] is True and not run.calls
    assert _post(app, client, "/api/plan/save", {"rules": {}, "record": True}).json()["ok"] is True
    assert run.started.wait(5)
    markets, environ, alerts_path = run.calls[0]
    assert markets == ["binance:BTCUSDT"] and environ["FP_API_KEY"] == TEST_KEY
    assert alerts_path == app.store.home / "alerts.toml"
    assert app.recorder.state == "recording"
    assert _post(app, client, "/api/record/start").status_code == 409
    # settings are frozen while recording
    assert _setup(app, client, tmp_path).json()["message"].startswith("stop recording")

    assert _post(app, client, "/api/record/stop").json()["ok"] is True
    app.recorder.thread.join(5)
    state = client.get("/api/state", headers=_cookie(app)).json()
    assert state["recording"]["state"] == "idle" and state["recording"]["last_exit"] == 0


def test_a_run_the_firm_refused_is_said_until_another_key_is_saved(served):
    app, client, _, tmp_path = served
    app.recorder._run = lambda *_: 3  # what `record` returns when the firm refuses the key
    _setup(app, client, tmp_path)
    assert _post(app, client, "/api/plan/save", {"rules": {}, "record": True}).json()["ok"] is True
    app.recorder.thread.join(5)

    def ended():
        return client.get("/api/state", headers=_cookie(app)).json()["recording"]["last_exit"]

    assert ended() == 3
    assert _post(app, client, "/api/setup", {"markets": ["binance:ETHUSDT"]}).json()["ok"] is True
    assert ended() == 3  # the key is the same
    assert _post(app, client, "/api/setup", {"api_key": TEST_KEY}).json()["ok"] is True
    assert ended() is None


def test_a_refused_key_stops_the_start_before_the_day_plan(served, monkeypatch):
    app, client, run, tmp_path = served
    asked = []
    monkeypatch.setattr(appmod, "key_refused", lambda env: asked.append(env["FP_API_KEY"]) or True)
    r = _post(app, client, "/api/record/start")
    assert "FP_API_KEY" in r.json()["message"] and not asked  # no key, nobody to ask

    _setup(app, client, tmp_path)
    r = _post(app, client, "/api/record/start")
    assert r.status_code == 409 and r.json()["key_refused"] is True and "need_plan" not in r.json()
    assert asked == [TEST_KEY] and TEST_KEY not in r.text
    state = client.get("/api/state", headers=_cookie(app)).json()
    assert state["recording"]["last_exit"] == 3 and state["recording"]["state"] == "idle"

    # the plan page can be opened by hand: the plan is kept, the start is refused the same way
    r = _post(app, client, "/api/plan/save", {"rules": {}, "record": True})
    assert r.status_code == 409 and r.json()["message"].startswith("Day plan saved. Recording did")
    assert not run.calls and not list((tmp_path / "data").glob("events_*"))

    monkeypatch.setattr(appmod, "key_refused", lambda _env: False)
    assert _post(app, client, "/api/record/start").json()["ok"] is True
    assert run.started.wait(5) and app.recorder.last_exit is None
    monkeypatch.setattr(appmod, "key_refused", lambda _env: pytest.fail("asked while recording"))
    assert _post(app, client, "/api/record/start").json()["message"] == "already recording"


def test_reports_route_serves_only_report_files(served):
    app, client, _, tmp_path = served
    _setup(app, client, tmp_path)
    data = tmp_path / "data"
    (data / "report_2026-12-09.html").write_text("<p>report</p>", encoding="utf-8")
    (data / "events_2026-12-09.jsonl").write_text("{}\n", encoding="utf-8")
    h = _cookie(app)
    assert client.get("/reports/report_2026-12-09.html", headers=h).text == "<p>report</p>"
    assert client.get("/reports/events_2026-12-09.jsonl", headers=h).status_code == 404
    assert client.get("/reports/..%2Fhome%2Fsecrets.json", headers=h).status_code == 404
    assert client.get("/api/state", headers=h).json()["reports"] == ["report_2026-12-09.html"]
    assert client.get("/api/reports", headers=h).json()["reports"] == ["report_2026-12-09.html"]
    assert client.get("/api/reports").status_code == 403


def test_quit_sets_the_quit_event(served):
    app, client, _, _ = served
    assert _post(app, client, "/api/quit").json()["ok"] is True
    assert app.quit_event.is_set()


# --------------------------------------------------------------------------- pieces


def test_console_keeps_complete_lines():
    c = Console(size=3)
    c.feed("a\nb")
    c.feed("c\r\nd\ne\nf")
    assert c.tail() == ["bc", "d", "e"]


def test_until_stopped_cancels_record_like_ctrl_c():
    from blackbox.__main__ import _until_stopped

    seen = []

    async def forever():
        try:
            await asyncio.sleep(60)
        except asyncio.CancelledError:
            seen.append("cancelled")
            raise

    stop = threading.Event()
    threading.Timer(0.3, stop.set).start()
    t0 = time.monotonic()
    assert asyncio.run(_until_stopped(forever(), stop)) == 0
    assert seen == ["cancelled"] and time.monotonic() - t0 < 5


def test_check_key_reports_status_only(monkeypatch, tmp_path):
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append((request.method, request.url.path, request.headers.get("Authorization")))
        if request.url.path.endswith("/v1/accounts"):
            return httpx.Response(404)
        return httpx.Response(200, json={"secret": "account details"})

    real = httpx.Client
    monkeypatch.setattr(
        appmod.httpx, "Client", lambda **kw: real(transport=httpx.MockTransport(handler), **kw)
    )
    environ = {"FP_ENV": "sandbox", "FP_API_KEY": TEST_KEY, "FP_DATA_DIR": str(tmp_path)}
    ok, msg = check_key(environ)
    assert ok and msg == "key accepted by sandbox (HTTP 200)"
    assert [(m, p) for m, p, _ in seen] == [("GET", "/v1/accounts"), ("GET", "/accounts")]
    assert seen[0][2] == f"Bearer {TEST_KEY}"
    assert "account" not in msg.replace("accepted", "")

    seen.clear()
    monkeypatch.setattr(
        appmod.httpx,
        "Client",
        lambda **kw: real(transport=httpx.MockTransport(lambda r: httpx.Response(401)), **kw),
    )
    assert check_key(environ) == (False, "key refused by sandbox (HTTP 401)")


@pytest.mark.parametrize(
    ("answer", "refused"),
    [(200, False), (401, True), (403, True), (404, False), (429, False), (503, False)],
)
def test_only_a_refusal_of_the_key_holds_a_start(monkeypatch, tmp_path, answer, refused):
    real, timeouts = httpx.Client, []

    def client(**kw):
        timeouts.append(kw["timeout"])
        return real(transport=httpx.MockTransport(lambda _r: httpx.Response(answer)), **kw)

    monkeypatch.setattr(appmod.httpx, "Client", client)
    environ = {"FP_ENV": "sandbox", "FP_API_KEY": TEST_KEY, "FP_DATA_DIR": str(tmp_path)}
    assert appmod.key_refused(environ) is refused
    assert timeouts == [5.0]


def test_a_firm_that_does_not_answer_holds_no_start(monkeypatch, tmp_path):
    def down(_request):
        raise httpx.ConnectTimeout("no answer")

    real = httpx.Client
    monkeypatch.setattr(
        appmod.httpx, "Client", lambda **kw: real(transport=httpx.MockTransport(down), **kw)
    )
    environ = {"FP_ENV": "sandbox", "FP_API_KEY": TEST_KEY, "FP_DATA_DIR": str(tmp_path)}
    assert appmod.key_refused(environ) is False


def test_import_from_dotenv_takes_settings_without_echoing_them(served, monkeypatch):
    app, client, _, tmp_path = served
    work = tmp_path / "work"
    work.mkdir()
    (work / ".env").write_text(
        f"FP_ENV=sandbox\nFP_API_KEY={TEST_KEY}\nFP_DATA_DIR={tmp_path / 'data'}\n"
        f"TG_BOT_TOKEN={TEST_TOKEN}\nTG_CHAT_ID=42\n",
        encoding="utf-8",
    )
    monkeypatch.chdir(work)
    state = client.get("/api/state", headers=_cookie(app)).json()
    assert state["dotenv"] == str(work / ".env")

    r = _post(app, client, "/api/import-env")
    assert r.status_code == 200 and r.json()["ok"] is True
    msg = r.json()["message"]
    assert "API key, data folder, bot token, your chat id" in msg
    assert TEST_KEY not in r.text and TEST_TOKEN not in r.text
    assert app.store.secret("FP_API_KEY") == TEST_KEY
    assert app.store.secret("TG_BOT_TOKEN") == TEST_TOKEN
    assert app.store.settings().tg_chat_id == "42"


def test_import_from_dotenv_refuses_bad_or_missing_files(served, monkeypatch):
    app, client, _, tmp_path = served
    work = tmp_path / "work"
    work.mkdir()
    (work / ".env").write_text("FP_ENV=live\nFP_API_KEY=" + TEST_KEY + "\n", encoding="utf-8")
    monkeypatch.chdir(work)
    r = _post(app, client, "/api/import-env")
    assert r.status_code == 400 and "fp_live_" in r.json()["message"]
    assert TEST_KEY not in r.text
    assert not (app.store.home / "secrets.json").exists()

    monkeypatch.setattr(appmod, "find_dotenv", lambda usecwd: "")
    r = _post(app, client, "/api/import-env")
    assert r.status_code == 400 and "no .env file found" in r.json()["message"]


_REAL_CLIENT = httpx.Client


def _mock_firm(monkeypatch, handler):
    real = _REAL_CLIENT
    monkeypatch.setattr(
        appmod.httpx, "Client", lambda **kw: real(transport=httpx.MockTransport(handler), **kw)
    )


def test_list_markets_passes_on_only_the_known_fields(monkeypatch, tmp_path):
    seen = []
    # shape as recorded in sandbox (api-notes, "Markets, Composite and NAS100")
    data = [
        {"market_id": "composite|XYZ100", "provider": "composite", "symbol": "XYZ100",
         "coin": "XYZ100", "default_venue": True, "max_leverage": 12},
        {"market_id": "hyperliquid|xyz:XYZ100", "provider": "hyperliquid", "symbol": "XYZ100",
         "coin": "xyz:XYZ100", "default_venue": False},
        {"market_id": "binance|BTCUSDT", "provider": "binance", "symbol": "BTCUSDT",
         "coin": "BTCUSDT", "default_venue": True},
        {"provider": 5, "coin": "bad"},
        "junk",
    ]  # fmt: skip

    def handler(request):
        seen.append((request.method, request.url.path, dict(request.url.params)))
        return httpx.Response(200, json={"data": data})

    _mock_firm(monkeypatch, handler)
    environ = {"FP_ENV": "sandbox", "FP_API_KEY": TEST_KEY, "FP_DATA_DIR": str(tmp_path)}
    ok, result = appmod.list_markets(environ)
    assert ok and seen == [("GET", "/v1/markets", {"venues": "all"})]
    assert result["markets"] == [
        {"market": "binance:BTCUSDT", "provider": "binance", "symbol": "BTCUSDT",
         "default_venue": True, "supported": True},
        {"market": "composite:XYZ100", "provider": "composite", "symbol": "XYZ100",
         "default_venue": True, "supported": True},
        {"market": "hyperliquid:xyz:XYZ100", "provider": "hyperliquid", "symbol": "XYZ100",
         "default_venue": False, "supported": False},
    ]  # fmt: skip


def test_list_markets_reports_refusals_and_odd_answers(monkeypatch, tmp_path):
    environ = {"FP_ENV": "sandbox", "FP_API_KEY": TEST_KEY, "FP_DATA_DIR": str(tmp_path)}
    _mock_firm(monkeypatch, lambda r: httpx.Response(401))
    assert appmod.list_markets(environ) == (False, "key refused by sandbox (HTTP 401)")
    _mock_firm(monkeypatch, lambda r: httpx.Response(200, json=[1, 2]))
    assert appmod.list_markets(environ) == (False, "unexpected market list from sandbox")
    with pytest.raises(ValueError):
        appmod._firm_get(environ, "/orders")


def test_markets_route_needs_a_saved_key(served):
    app, client, _, _ = served
    r = _post(app, client, "/api/markets")
    assert r.json()["ok"] is False and "FP_API_KEY" in r.json()["message"]


RULES = '[rules.max_trades]\ntemplate = "daily_limit"\ncount = "trades"\nmax = 2\n'


def _work_with_env(tmp_path, monkeypatch, rules: str):
    work = tmp_path / "work"
    work.mkdir()
    (work / ".env").write_text(f"FP_ENV=sandbox\nFP_API_KEY={TEST_KEY}\n", encoding="utf-8")
    (work / "alerts.toml").write_text(rules, encoding="utf-8")
    monkeypatch.chdir(work)
    return work


def test_import_copies_alert_rules_once_and_never_overwrites(served, monkeypatch):
    app, client, _, tmp_path = served
    work = _work_with_env(tmp_path, monkeypatch, RULES)

    msg = _post(app, client, "/api/import-env").json()["message"]
    assert "alert rules copied from" in msg
    assert app.store.alerts_path.read_text(encoding="utf-8") == RULES

    (work / "alerts.toml").write_text(RULES.replace("max = 2", "max = 5"), encoding="utf-8")
    msg = _post(app, client, "/api/import-env").json()["message"]
    assert "kept the app's own alerts.toml" in msg
    assert app.store.alerts_path.read_text(encoding="utf-8") == RULES


def test_import_skips_alert_rules_that_do_not_load(served, monkeypatch):
    app, client, _, tmp_path = served
    _work_with_env(tmp_path, monkeypatch, "[rules.x\nbroken")
    r = _post(app, client, "/api/import-env").json()
    assert r["ok"] is True and "alert rules not copied" in r["message"]
    assert not app.store.alerts_path.exists()


# --------------------------------------------------------------------------- alert rules (9b)


def test_rules_state_and_save_through_the_page(served):
    app, client, _, tmp_path = served
    _setup(app, client, tmp_path)
    _used(app)
    state = client.get("/api/rules", headers=_cookie(app)).json()
    assert state["exists"] is False and state["error"] is None
    assert state["current"] == state["defaults"]
    assert "fast_reentry" in state["current"]["rules"]

    form = state["current"]
    form["rules"]["max_trades"] = {"template": "daily_limit", "count": "trades", "max": 3}
    r = _post(app, client, "/api/rules/preview", {"settings": form}).json()
    edit = {"rule": "max_trades", "param": "enabled", "text": "Max trades per day: on"}
    assert r["ok"] is True
    free = {"first": True, "traded": False, "locked": True, "changes": []}
    said = {"notes": [], "saved": "Saved. It applies at the next start."}
    assert r["preview"] == {**free, **said, "edits": [{**edit, "waits": False, "when": "now"}]}
    assert not app.store.alerts_path.exists()  # a preview writes nothing

    r = _post(app, client, "/api/rules/save", {"settings": form}).json()
    assert r["ok"] is True and r["message"] == "Saved. It applies at the next start."
    from blackbox.alerts.settings import load

    saved = load(app.store.alerts_path)
    assert any(s.name == "max_trades" and s.settings["max"] == 3 for s in saved.rules)
    again = client.get("/api/rules", headers=_cookie(app)).json()
    assert again["current"]["rules"]["max_trades"]["max"] == 3


def test_rules_save_refuses_bad_settings_and_writes_nothing(served):
    app, client, _, tmp_path = served
    _setup(app, client, tmp_path)
    form = client.get("/api/rules", headers=_cookie(app)).json()["current"]
    form["rules"]["fast_reentry"]["window_sec"] = -5
    r = _post(app, client, "/api/rules/save", {"settings": form})
    assert r.status_code == 400 and "window_sec" in r.json()["message"]
    assert not app.store.alerts_path.exists()


def test_rules_preview_uses_the_lock_of_today_in_the_data_folder(served, monkeypatch):
    app, client, _, tmp_path = served
    _setup(app, client, tmp_path)
    from blackbox.alerts.lock import lock_for_day
    from blackbox.alerts.settings import parse

    _, record = lock_for_day(parse({}), tmp_path / "none.jsonl")
    day = client.get("/api/rules", headers=_cookie(app)).json()["day"]
    log = tmp_path / "data" / f"events_{day}.jsonl"
    frame = {"type": "alert_settings", **record}
    earlier_trade(log.parent)
    log.write_text(json.dumps({"recv_ms": 1, "src": "meta", "frame": frame}) + "\n", "utf-8")

    form = client.get("/api/rules", headers=_cookie(app)).json()["current"]
    form["rules"]["no_stop"]["enabled"] = False
    r = _post(app, client, "/api/rules/preview", {"settings": form}).json()
    assert r["preview"]["first"] is False
    [change] = r["preview"]["changes"]
    assert change["rule"] == "no_stop" and change["applied"] is False


def test_broken_rules_file_shows_defaults_and_is_kept_on_save(served):
    app, client, _, tmp_path = served
    _setup(app, client, tmp_path)
    app.store.alerts_path.parent.mkdir(parents=True, exist_ok=True)
    app.store.alerts_path.write_text("[rules.x\nbroken", encoding="utf-8")
    state = client.get("/api/rules", headers=_cookie(app)).json()
    assert state["error"] and state["current"] == state["defaults"]
    r = _post(app, client, "/api/rules/save", {"settings": state["current"]}).json()
    assert r["ok"] is True and "alerts.toml.bak" in r["message"]
    bak = app.store.alerts_path.with_name("alerts.toml.bak")
    assert bak.read_text(encoding="utf-8") == "[rules.x\nbroken"


def test_rules_state_gives_the_next_trading_day_start(served):
    from datetime import date

    from blackbox.days import trading_day_start_ms

    app, client, _, tmp_path = served
    _setup(app, client, tmp_path)
    state = client.get("/api/rules", headers=_cookie(app)).json()
    next_day = date.fromisoformat(state["next_day"])
    assert state["next_start_ms"] == trading_day_start_ms(next_day)


def test_rules_state_lists_changes_held_back_until_the_next_day(served):
    app, client, _, tmp_path = served
    _setup(app, client, tmp_path)
    from blackbox.alerts.lock import lock_for_day
    from blackbox.alerts.settings import parse

    locked = parse({"rules": {"max_trades": {"template": "daily_limit", "max": 2}}})
    _, record = lock_for_day(locked, tmp_path / "none.jsonl")
    day = client.get("/api/rules", headers=_cookie(app)).json()["day"]
    log = tmp_path / "data" / f"events_{day}.jsonl"
    frame = {"type": "alert_settings", **record}
    earlier_trade(log.parent)
    log.write_text(json.dumps({"recv_ms": 1, "src": "meta", "frame": frame}) + "\n", "utf-8")
    # no file yet: the limit in force today would be removed, which waits too
    [removed] = client.get("/api/rules", headers=_cookie(app)).json()["pending"]
    assert removed["rule"] == "max_trades" and removed["new"] == "removed"

    form = client.get("/api/rules", headers=_cookie(app)).json()["current"]
    form["rules"]["max_trades"] = {"template": "daily_limit", "count": "trades", "max": 2}
    assert _post(app, client, "/api/rules/save", {"settings": form}).json()["ok"] is True
    assert client.get("/api/rules", headers=_cookie(app)).json()["pending"] == []

    form["rules"]["max_trades"]["max"] = 15
    assert _post(app, client, "/api/rules/save", {"settings": form}).json()["ok"] is True
    [held] = client.get("/api/rules", headers=_cookie(app)).json()["pending"]
    assert held["rule"] == "max_trades" and held["old"] == 2 and held["new"] == 15


def test_assets_are_served_with_their_types_and_the_page_headers(served):
    app, client, _, _ = served
    js = client.get("/assets/webawesome/webawesome.js", headers=_cookie(app))
    assert js.status_code == 200 and js.headers["Content-Type"] == "text/javascript; charset=utf-8"
    assert js.headers["X-Content-Type-Options"] == "nosniff"
    assert "script-src 'self'" in js.headers["Content-Security-Policy"]
    icon = client.get("/assets/webawesome/icons/solid-plus.svg", headers=_cookie(app))
    assert icon.status_code == 200 and icon.headers["Content-Type"] == "image/svg+xml"
    for path in ("/assets/webawesome/manifest.json", "/assets/../app.py", "/assets/nothing.js"):
        assert client.get(path, headers=_cookie(app)).status_code == 404


def test_app_page_is_in_the_base_style_without_outside_requests(served):
    app, client, _, _ = served
    page = client.get("/", headers=_cookie(app)).text
    assert 'class="wa-dark tb-theme"' in page and "__BLACKBOX_ASSETS__" not in page
    loaded = re.findall(r'<(?:script|link)[^>]+(?:src|href)="(/[^"]+|https?:[^"]+)"', page)
    assert sorted(loaded) == [
        "/assets/rules.js",
        "/assets/theme.css",
        "/assets/theme.js",
        "/assets/webawesome/webawesome.css",
        "/assets/webawesome/webawesome.js",
        "/assets/wire.js",
    ]
    for path in loaded:
        assert client.get(path, headers=_cookie(app)).status_code == 200


def test_app_page_script_finds_every_element_and_reads_empty_fields(served):
    app, client, _, _ = served
    page = client.get("/", headers=_cookie(app)).text
    used = set(re.findall(r'(?:\$|typed)\("(\w+)"\)', page))
    ids = re.findall(r'\bid="(\w+)"', page)
    assert len(used) > 40 and used <= set(ids)
    assert len(ids) == len(set(ids))
    # an empty Web Awesome field is null, not "": typed() is the one place that reads text
    assert ".value.trim()" not in page and ".value.split(" not in page


def test_app_page_tabs_and_the_notification_parts(served):
    app, client, _, _ = served
    page = client.get("/", headers=_cookie(app)).text
    tabs = re.findall(r'<wa-tab panel="(\w+)"', page)
    assert tabs == ["session", "rules", "reports", "settings", "guide"]
    assert tabs == re.findall(r'<wa-tab-panel name="(\w+)"', page)
    # what exists only because the program runs on this PC sits in one card (D59)
    card = page[page.index('id="pcCard"') : page.index("</wa-tab-group>")]
    assert all(f'id="{i}"' in card for i in ("dataDir", "importEnv", "console", "quitBtn"))
    rules = client.get("/api/rules", headers=_cookie(app)).json()
    assert "telegram" in rules["current"]  # NOTIFY in the page's script


def test_the_sounds_are_saved_at_once_and_a_broken_file_stays(served):
    app, client, _, _ = served
    path = app.store.alerts_path
    played: list[bytes] = []
    app.recorder.sound.player = played.append

    def post(route: str, body: dict) -> tuple[int, dict]:
        r = _post(app, client, route, body)
        return r.status_code, r.json()

    assert (
        client.get("/api/sounds", headers=_cookie(app)).json()["values"]["no_stop_mode"] == "once"
    )
    code, answer = post("/api/sounds", {"no_stop_mode": "repeat", "volume": 30})
    assert (code, answer["values"]["no_stop_mode"], answer["values"]["volume"]) == (
        200,
        "repeat",
        30,
    )
    assert app.recorder.sound.settings["volume"] == 30  # a recording that runs has it already
    assert post("/api/sounds", {"limit": "C:/not/there.wav"})[0] == 400
    assert post("/api/sounds", {})[0] == 400
    # the rules form was opened before: it does not bring the old sounds back
    old = client.get("/api/rules", headers=_cookie(app)).json()["defaults"]
    assert post("/api/rules/save", {"settings": old})[0] == 200
    saved = client.get("/api/sounds", headers=_cookie(app)).json()
    assert (saved["values"]["volume"], saved["available"], saved["error"]) == (30, True, None)
    assert post("/api/sounds/listen", {"kind": "limit", "volume": 50}) == (
        200,
        {"ok": True, "message": ""},
    )
    assert len(played) == 1
    for bad in ({"kind": "nope", "volume": 50}, {"kind": "limit", "volume": 500}, {}):
        assert post("/api/sounds/listen", bad)[0] == 400
    assert post("/dashboard/api/mute", {"id": "no_stop:1:1:5", "on": True})[0] == 200
    assert post("/dashboard/api/mute", {"id": 5, "on": True})[0] == 400
    path.write_text("[sound\n", encoding="utf-8")
    assert post("/api/sounds", {"volume": 50})[0] == 409
    assert path.read_text(encoding="utf-8") == "[sound\n"


def test_each_settings_card_saves_only_its_own_fields(served, tmp_path):
    app, client, _, _ = served
    assert _setup(app, client, tmp_path).json()["ok"] is True
    before = app.store.settings()
    assert _post(app, client, "/api/setup", {"markets": ["binance:ETHUSDT"]}).json()["ok"] is True
    after = app.store.settings()
    assert after.markets == ["binance:ETHUSDT"]
    assert after.data_dir == before.data_dir and after.env == before.env
    assert app.store.secret("FP_API_KEY") == TEST_KEY


def test_every_screen_has_the_theme_switch(served):
    app, client, _, _ = served
    for path in ("/", "/plan/", "/checkout/", "/dashboard/"):
        page = client.get(path, headers=_cookie(app)).text
        head = page[: page.index("</head>")]
        assert '<script src="/assets/theme.js"></script>' in head, path  # before anything is drawn
        assert page.count('class="tb-theme-btn"') == 1, path
    js = client.get("/assets/theme.js", headers=_cookie(app))
    assert js.status_code == 200 and "bb-theme" in js.text


def test_a_running_program_is_found_whatever_the_proxy(served, monkeypatch):
    app, client, _run, tmp_path = served
    url_file = tmp_path / "url.txt"
    url_file.write_text(f"{client.base_url}/?t=x", encoding="utf-8")
    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:9")  # nothing answers there
    monkeypatch.delenv("NO_PROXY", raising=False)
    monkeypatch.delenv("no_proxy", raising=False)
    assert appmod._running_instance(url_file) == url_file.read_text(encoding="utf-8")
