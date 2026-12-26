"""Stage H4 part A (D70): the notice before a key, the key sealed for the supervisor, and it.

No call to the firm: the supervisor's check is a fake that answers by the key. Every route that
touches a key is also tried by a second trader.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import json
import os
import socket
import threading
import time

import pytest

pytest.importorskip("starlette")
pytest.importorskip("argon2")
pytest.importorskip("nacl")

from nacl.public import PrivateKey  # noqa: E402
from starlette.testclient import TestClient  # noqa: E402

from blackbox.config import ConfigError  # noqa: E402
from blackbox.site import totp  # noqa: E402
from blackbox.site.accounts import Accounts, MailQueue  # noqa: E402
from blackbox.site.box import Box, load_key  # noqa: E402
from blackbox.site.config import load_site_config  # noqa: E402
from blackbox.site.connect import KeyService  # noqa: E402
from blackbox.site.keys import (  # noqa: E402
    NOTICE_VERSION,
    KeyFormError,
    SealError,
    check_key,
    keygen,
    load_private,
    load_public,
    parse_envs,
    seal,
    unseal,
)
from blackbox.site.limits import Limits  # noqa: E402
from blackbox.site.passwords import Hasher  # noqa: E402
from blackbox.site.store import Store  # noqa: E402
from blackbox.site.supervisor import (  # noqa: E402
    BUSY,
    OK,
    REFUSED,
    Supervisor,
    SupervisorClient,
    SupervisorDown,
    parse_address,
)
from blackbox.site.web import create_app  # noqa: E402

SITE = "https://blackbox.example"
PW = "lantern copper meadow"
# fake keys, built in parts so that no scanner takes them for real ones
GOOD = "fp_test_" + "fakefake" + "goodgood" + "a1b2"
BAD = "fp_test_" + "fakefake" + "refused0" + "c3d4"
LIVE = "fp_live_" + "fakefake" + "livelive" + "e5f6"


class Mailbox:
    def __init__(self) -> None:
        self.sent: list[tuple[str, str, str]] = []

    def send(self, to: str, subject: str, body: str) -> None:
        self.sent.append((to, subject, body))

    def token(self, address: str) -> str:
        import re

        for to, _s, body in reversed(self.sent):
            found = re.search(rf"{SITE}/confirm#t=([A-Za-z0-9_-]+)", body)
            if to == address and found:
                return found.group(1)
        raise AssertionError("no link")


class Clock:
    def __init__(self) -> None:
        self.t = 1_800_000_000.0

    def __call__(self) -> float:
        return self.t


async def fake_check(env: str, key: str) -> str:
    if "refused" in key:
        return REFUSED
    if "busy" in key:
        return BUSY
    return OK


class DirectClient:
    """The supervisor without a socket: the request still goes through JSON, as on the wire."""

    def __init__(self, supervisor: Supervisor) -> None:
        self.supervisor = supervisor
        self.down = False
        self.asked: list[dict] = []

    def ask(self, request: dict) -> dict:
        if self.down:
            raise SupervisorDown
        request = json.loads(json.dumps(request))
        self.asked.append(request)
        return json.loads(json.dumps(asyncio.run(self.supervisor.handle(request))))


@pytest.fixture
def env(tmp_path):
    clock = Clock()
    box = Mailbox()
    accounts = Accounts(
        Store(tmp_path / "app.db"),
        MailQueue(box, background=False),
        Box(load_key(tmp_path / "secret.key")),
        SITE,
        hasher=Hasher(time_cost=1, memory_cost=8, parallelism=1),
        limits=Limits(clock),
        clock=clock,
    )
    private_path, public_path = keygen(tmp_path / "etc")
    log: list[str] = []
    supervisor = Supervisor(
        load_private(private_path),
        tmp_path / "keys",
        ("sandbox", "live"),
        check=fake_check,
        status=log.append,
    )
    direct = DirectClient(supervisor)
    keys = KeyService(accounts, ("sandbox", "live"), load_public(public_path), direct)
    app = create_app(accounts, SITE, None, keys)
    return {
        "accounts": accounts,
        "box": box,
        "clock": clock,
        "app": app,
        "keys": keys,
        "supervisor": supervisor,
        "direct": direct,
        "log": log,
        "tmp": tmp_path,
    }


def post(c: TestClient, action: str, body: dict | None = None):
    return c.post(f"/api/{action}", json=body or {}, headers={"X-Blackbox": "1", "Origin": SITE})


def trader(e, email: str) -> TestClient:
    c = TestClient(e["app"], base_url=SITE)
    assert post(c, "register", {"email": email, "password": PW}).json() == {"ok": True}
    assert post(c, "confirm", {"token": e["box"].token(email), "password": PW}).status_code == 200
    return c


def connect(c: TestClient, key: str = GOOD, env: str = "sandbox", **extra):
    body = {"env": env, "key": key, "notice": NOTICE_VERSION, "read_only": True, **extra}
    return post(c, "key/connect", body)


def second_step_on(e, c: TestClient) -> None:
    secret = post(c, "second/start").json()["secret"].replace(" ", "")
    r = post(
        c, "second/enable", {"password": PW, "code": totp.code_at(secret, int(e["clock"].t // 30))}
    )
    assert r.status_code == 200, r.text
    e["clock"].t += 30


def uid(e, email: str) -> int:
    return e["accounts"].store.one("SELECT id FROM users WHERE email = ?", email)["id"]


# ---- the form of a key, the sealing, the key pair


def test_check_key_takes_the_key_of_the_chosen_environment_only():
    assert check_key("  " + GOOD + "\n", "sandbox") == GOOD
    for text, env in (
        (GOOD, "live"),
        (LIVE, "sandbox"),
        ("", "sandbox"),
        ("fp_test_short", "sandbox"),
    ):
        with pytest.raises(KeyFormError) as exc:
            check_key(text, env)
        assert GOOD not in str(exc.value) and LIVE not in str(exc.value)
    with pytest.raises(KeyFormError):
        check_key("fp_test_" + "with space" + "x" * 20, "sandbox")
    with pytest.raises(KeyFormError):
        check_key("sk-" + "x" * 30, "sandbox")


def test_parse_envs():
    assert parse_envs("") == ()
    assert parse_envs(" Sandbox , live,sandbox") == ("sandbox", "live")
    with pytest.raises(ValueError):
        parse_envs("sandbox,prod")


def test_a_sealed_key_opens_only_for_its_trader_and_environment(tmp_path):
    private = PrivateKey.generate()
    sealed = seal(private.public_key, 7, "sandbox", GOOD)
    assert GOOD.encode() not in sealed
    assert unseal(private, sealed, 7, "sandbox") == ("sandbox", GOOD)
    with pytest.raises(SealError):
        unseal(private, sealed, 8)
    with pytest.raises(SealError):
        unseal(private, sealed, 7, "live")
    with pytest.raises(SealError):
        unseal(PrivateKey.generate(), sealed, 7)


def test_keygen_never_overwrites_a_pair(tmp_path):
    private_path, public_path = keygen(tmp_path)
    assert bytes(load_private(private_path).public_key) == bytes(load_public(public_path))
    if os.name == "posix":
        assert private_path.stat().st_mode & 0o777 == 0o600
    with pytest.raises(FileExistsError):
        keygen(tmp_path)
    (tmp_path / "broken.pub").write_text("not a key", encoding="ascii")
    with pytest.raises(ValueError):
        load_public(tmp_path / "broken.pub")


# ---- settings


def test_keys_are_off_by_default_and_need_the_public_key_when_on(tmp_path):
    base = {"BLACKBOX_SITE_HOME": str(tmp_path)}
    cfg = load_site_config(base)
    assert cfg.keys == () and cfg.keys_public is None
    with pytest.raises(ConfigError):
        load_site_config({**base, "BLACKBOX_KEYS": "sandbox"})
    with pytest.raises(ConfigError):
        load_site_config({**base, "BLACKBOX_KEYS": "paper", "BLACKBOX_KEYS_PUBLIC": "x.pub"})
    with pytest.raises(ConfigError):
        load_site_config({**base, "BLACKBOX_SUPERVISOR": "10.0.0.5:8779"})  # this computer only
    cfg = load_site_config({**base, "BLACKBOX_KEYS": "sandbox", "BLACKBOX_KEYS_PUBLIC": "x.pub"})
    assert cfg.keys == ("sandbox",)


def test_parse_address():
    assert parse_address("/run/blackbox-keys/supervisor.sock") == (
        "unix",
        "/run/blackbox-keys/supervisor.sock",
    )
    assert parse_address("127.0.0.1:8779") == ("tcp", ("127.0.0.1", 8779))
    for wrong in ("0.0.0.0:8779", "example.com:80", "supervisor.sock", ""):
        with pytest.raises(ValueError):
            parse_address(wrong)


# ---- the website


def test_keys_off_on_the_site(tmp_path):
    accounts = Accounts(
        Store(":memory:"),
        MailQueue(Mailbox(), background=False),
        Box(load_key(tmp_path / "s.key")),
        SITE,
        hasher=Hasher(time_cost=1, memory_cost=8, parallelism=1),
    )
    e = {"app": create_app(accounts, SITE), "box": accounts.mail.mailer}
    c = trader(e, "a@example.com")
    assert c.get("/api/key").json()["allowed"] == []
    r = connect(c)
    assert r.status_code == 403 and "not open" in r.json()["error"]


def test_the_key_needs_a_session(env):
    c = TestClient(env["app"], base_url=SITE)
    assert c.get("/api/key").status_code == 401
    assert connect(c).status_code == 401
    assert post(c, "key/disconnect").status_code == 401


def test_connect_a_sandbox_key(env):
    c = trader(env, "a@example.com")
    state = c.get("/api/key").json()
    assert state["key"] is None and state["notice_confirmed_ms"] is None
    assert state["notice_version"] == NOTICE_VERSION and state["allowed"] == ["sandbox", "live"]

    r = connect(c)
    assert r.status_code == 200, r.text
    assert r.json()["key"]["env"] == "sandbox"
    assert r.json()["key"]["masked"] == "fp_test_...a1b2"
    assert r.json()["notice_confirmed_ms"] == int(env["clock"].t * 1000)
    assert GOOD not in r.text and GOOD not in c.get("/api/key").text

    # the supervisor keeps it sealed; the site and its database never hold it
    stored = env["tmp"] / "keys" / f"{uid(env, 'a@example.com')}.sealed"
    assert stored.exists() and GOOD.encode() not in stored.read_bytes()
    assert env["supervisor"].open_key(uid(env, "a@example.com")) == ("sandbox", GOOD)
    for path in env["tmp"].glob("app.db*"):
        assert GOOD.encode() not in path.read_bytes()
    assert all(GOOD not in line for line in env["log"])
    subject = env["box"].sent[-1][1]
    assert subject == "An API key was connected to Trade Blackbox"
    assert GOOD not in env["box"].sent[-1][2]

    r = connect(c, GOOD)
    assert r.status_code == 409  # one key per trader


def test_the_notice_and_read_only_must_be_confirmed(env):
    c = trader(env, "a@example.com")
    assert connect(c, read_only=False).status_code == 400
    assert connect(c, notice=NOTICE_VERSION - 1).status_code == 409
    assert connect(c, notice=None).status_code == 409
    assert env["direct"].asked == []  # nothing reached the supervisor
    assert c.get("/api/key").json()["notice_confirmed_ms"] is None


def test_a_refused_key_is_not_kept(env):
    c = trader(env, "a@example.com")
    r = connect(c, BAD)
    assert r.status_code == 400 and "refused" in r.json()["error"]
    assert c.get("/api/key").json()["key"] is None
    assert not list((env["tmp"] / "keys").glob("*.sealed"))
    assert connect(c, "fp_test_" + "fakefake" + "busybusy" + "0000").status_code == 400


def test_a_wrong_key_never_reaches_the_supervisor(env):
    c = trader(env, "a@example.com")
    r = connect(c, LIVE, "sandbox")
    assert r.status_code == 400 and LIVE not in r.text
    assert env["direct"].asked == []


def test_a_live_key_needs_the_second_step(env):
    c = trader(env, "a@example.com")
    r = connect(c, LIVE, "live")
    assert r.status_code == 400 and "second step" in r.json()["error"]
    second_step_on(env, c)
    assert connect(c, LIVE, "live").status_code == 200
    # the second step cannot be turned off while the live key is connected
    row = env["accounts"].store.one("SELECT totp_secret FROM users")
    code = totp.code_at(env["accounts"].box.open(row["totp_secret"]), int(env["clock"].t // 30))
    r = post(c, "second/disable", {"password": PW, "code": code})
    assert r.status_code == 409


def second_step_off(e, c: TestClient):
    row = e["accounts"].store.one("SELECT totp_secret FROM users")
    code = totp.code_at(e["accounts"].box.open(row["totp_secret"]), int(e["clock"].t // 30))
    return post(c, "second/disable", {"password": PW, "code": code})


def off_during_the_check(e, c: TestClient, then=lambda: None) -> None:
    """The second step is turned off when the supervisor has just taken the key."""
    ask = e["direct"].ask

    def slow(request: dict) -> dict:
        answer = ask(request)
        if request["op"] == "put":
            assert second_step_off(e, c).status_code == 200
            then()
        return answer

    e["direct"].ask = slow


def test_a_live_key_does_not_stay_when_the_second_step_goes_during_its_check(env):
    c = trader(env, "a@example.com")
    second_step_on(env, c)
    off_during_the_check(env, c)
    r = connect(c, LIVE, "live")
    assert r.status_code == 409 and "turned off while the key was checked" in r.json()["error"]
    assert c.get("/api/key").json()["key"] is None
    assert not env["supervisor"].has(uid(env, "a@example.com"))  # nothing is recorded with it
    assert not any("was connected" in subject for _to, subject, _body in env["box"].sent)


def test_a_sandbox_key_needs_no_second_step_at_any_time(env):
    c = trader(env, "a@example.com")
    second_step_on(env, c)
    off_during_the_check(env, c)
    assert connect(c).status_code == 200
    assert c.get("/api/key").json()["key"]["env"] == "sandbox"


def test_a_live_key_the_supervisor_cannot_remove_now_is_shown(env):
    c = trader(env, "a@example.com")
    second_step_on(env, c)
    direct = env["direct"]
    off_during_the_check(env, c, then=lambda: setattr(direct, "down", True))
    r = connect(c, LIVE, "live")
    assert r.status_code == 409 and "Disconnect the key" in r.json()["error"]
    direct.down = False
    assert c.get("/api/key").json()["key"]["env"] == "live"
    assert post(c, "key/disconnect").status_code == 200
    assert not env["supervisor"].has(uid(env, "a@example.com"))


def test_the_second_step_stays_when_a_live_key_comes_while_it_is_turned_off(env, monkeypatch):
    c = trader(env, "a@example.com")
    second_step_on(env, c)
    checked = env["accounts"]._second_factor_ok

    def slow(user, code):
        ok = checked(user, code)
        assert connect(c, LIVE, "live").status_code == 200
        return ok

    monkeypatch.setattr(env["accounts"], "_second_factor_ok", slow)
    r = second_step_off(env, c)
    assert r.status_code == 409 and "disconnect the key first" in r.json()["error"]
    assert c.get("/api/me").json()["second_step"] is True
    assert c.get("/api/key").json()["key"]["env"] == "live"


def test_a_recovery_code_is_not_spent_while_a_live_key_is_connected(env):
    c = trader(env, "a@example.com")
    secret = post(c, "second/start").json()["secret"].replace(" ", "")
    code = totp.code_at(secret, int(env["clock"].t // 30))
    recovery = post(c, "second/enable", {"password": PW, "code": code}).json()["recovery"]
    assert connect(c, LIVE, "live").status_code == 200
    left = c.get("/api/me").json()["recovery_left"]
    r = post(c, "second/disable", {"password": PW, "code": recovery[0]})
    assert r.status_code == 409
    assert c.get("/api/me").json()["recovery_left"] == left
    # who does not know the password learns nothing about the key
    assert post(c, "second/disable", {"password": "x", "code": recovery[0]}).status_code == 401


def test_an_environment_the_server_does_not_allow(env):
    keys = env["app"].state.site.keys
    keys.allowed = ("sandbox",)
    c = trader(env, "a@example.com")
    second_step_on(env, c)
    assert connect(c, LIVE, "live").status_code == 403
    # and the supervisor refuses it too, whatever the site says
    env["supervisor"].allowed = ("sandbox",)
    keys.allowed = ("sandbox", "live")
    r = connect(c, LIVE, "live")
    assert r.status_code == 400 and "environment" in r.json()["error"]


def test_supervisor_down(env):
    c = trader(env, "a@example.com")
    env["direct"].down = True
    r = connect(c)
    assert r.status_code == 503
    assert c.get("/api/key").json()["key"] is None
    env["direct"].down = False
    assert connect(c).status_code == 200
    env["direct"].down = True
    assert post(c, "key/disconnect").status_code == 503
    assert c.get("/api/key").json()["key"] is not None  # still there: nothing half-removed


def test_disconnect(env):
    c = trader(env, "a@example.com")
    assert connect(c).status_code == 200
    r = post(c, "key/disconnect")
    assert r.status_code == 200 and r.json()["key"] is None
    assert not list((env["tmp"] / "keys").glob("*.sealed"))
    assert env["box"].sent[-1][1] == "The API key was disconnected from Trade Blackbox"
    assert post(c, "key/disconnect").status_code == 200  # nothing to do


def test_a_second_trader_never_sees_or_touches_the_first_ones_key(env):
    a = trader(env, "a@example.com")
    b = trader(env, "b@example.com")
    assert connect(a).status_code == 200
    assert b.get("/api/key").json()["key"] is None
    # an id in the body is ignored: the trader comes from the session only
    assert post(b, "key/disconnect", {"uid": uid(env, "a@example.com")}).json()["key"] is None
    assert a.get("/api/key").json()["key"]["masked"] == "fp_test_...a1b2"
    assert connect(b, GOOD, uid=uid(env, "a@example.com")).status_code == 200
    assert env["supervisor"].open_key(uid(env, "b@example.com")) == ("sandbox", GOOD)
    # a sealed key copied to another trader does not open
    folder = env["tmp"] / "keys"
    (folder / "999.sealed").write_bytes(
        (folder / f"{uid(env, 'a@example.com')}.sealed").read_bytes()
    )
    with pytest.raises(SealError):
        env["supervisor"].open_key(999)


def test_connecting_is_limited(env):
    c = trader(env, "a@example.com")
    for _ in range(5):
        assert connect(c, BAD).status_code == 400
    r = connect(c, BAD)
    assert r.status_code == 429


def test_the_notice_on_the_page_has_the_version_the_server_checks(env):
    c = trader(env, "a@example.com")
    page = c.get("/app").text
    assert f'data-notice="{NOTICE_VERSION}"' in page
    for point in (
        "independent tool",
        "not the firm's software",
        "Read Only",
        "terms of the firm",
        "revoke",
        "No promise",
    ):
        assert point in page


def test_a_new_notice_asks_again_and_leaves_a_connected_key(env, monkeypatch):
    c = trader(env, "a@example.com")
    assert connect(c).status_code == 200
    monkeypatch.setattr("blackbox.site.connect.NOTICE_VERSION", NOTICE_VERSION + 1)
    state = c.get("/api/key").json()
    assert state["key"]["env"] == "sandbox"  # recording with the key goes on
    assert state["notice_confirmed_ms"] is None  # the old notice does not count for the new one
    assert post(c, "key/disconnect").status_code == 200
    assert connect(c, notice=NOTICE_VERSION).status_code == 409
    assert connect(c, notice=NOTICE_VERSION + 1).status_code == 200


# ---- the supervisor itself


def test_supervisor_refuses_what_is_not_a_request(env):
    sup = env["supervisor"]

    def ask(request):
        return asyncio.run(sup.handle(request))

    assert ask([]) == {"ok": False, "reason": "bad"}
    assert ask({"op": "put", "uid": "1"}) == {"ok": False, "reason": "bad"}
    assert ask({"op": "put", "uid": True, "env": "sandbox"}) == {"ok": False, "reason": "bad"}
    assert ask({"op": "drop", "uid": -1}) == {"ok": False, "reason": "bad"}
    no_key_request = {"op": "get", "uid": 1}  # no request returns a key
    assert ask(no_key_request) == {"ok": False, "reason": "bad"}
    sealed = base64.b64encode(b"x" * 80).decode()
    assert ask({"op": "put", "uid": 1, "env": "sandbox", "sealed": sealed})["reason"] == "bad"
    assert ask({"op": "ping"}) == {"ok": True, "keys": 0}


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def test_supervisor_over_a_socket(env, tmp_path):
    sup = env["supervisor"]
    if hasattr(socket, "AF_UNIX") and os.name == "posix":
        address = str(tmp_path / "s.sock")
    else:
        address = f"127.0.0.1:{_free_port()}"
    loop = asyncio.new_event_loop()
    task = loop.create_task(sup.serve(address))

    def run() -> None:
        with contextlib.suppress(asyncio.CancelledError):
            loop.run_until_complete(task)
        loop.close()

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    try:
        client = SupervisorClient(address, timeout=5)
        deadline = time.monotonic() + 5
        while True:
            try:
                assert client.ask({"op": "ping"}) == {"ok": True, "keys": 0}
                break
            except SupervisorDown:
                if time.monotonic() > deadline:
                    raise
                time.sleep(0.05)
        public = sup._private.public_key
        sealed = base64.b64encode(seal(public, 5, "sandbox", GOOD)).decode()
        assert client.ask({"op": "put", "uid": 5, "env": "sandbox", "sealed": sealed}) == {
            "ok": True
        }
        assert client.ask({"op": "ping"})["keys"] == 1
        assert client.ask({"op": "drop", "uid": 5}) == {"ok": True, "had": True}
        if address.startswith("/"):
            assert os.stat(address).st_mode & 0o777 == 0o660
    finally:
        loop.call_soon_threadsafe(task.cancel)
        thread.join(5)
    with pytest.raises(SupervisorDown):
        SupervisorClient(f"127.0.0.1:{_free_port()}", timeout=1).ask({"op": "ping"})


# ---- the recording with the key (stage H4 part B, D73)


def test_the_key_page_shows_what_the_recording_does(env):
    c = trader(env, "a@example.com")
    assert connect(c).status_code == 200
    # no workers in this supervisor: the key is kept, nothing records yet
    assert c.get("/api/key").json()["key"]["recording"] == {"state": "none", "since_ms": None}
    env["direct"].down = True
    assert c.get("/api/key").json()["key"]["recording"] is None
    env["direct"].down = False
    asked = [r for r in env["direct"].asked if r["op"] == "status"]
    assert asked and all(r == {"op": "status", "uid": uid(env, "a@example.com")} for r in asked)


def test_a_full_server_says_so(env):
    c = trader(env, "a@example.com")
    env["supervisor"].handle = _answer({"ok": False, "reason": "full"})
    r = connect(c)
    # the small beta (D112): a place on the waiting list in place of a plain refusal
    assert r.status_code == 409 and "waiting list" in r.json()["error"]


def _answer(answer: dict):
    async def handle(_request):
        return answer

    return handle
