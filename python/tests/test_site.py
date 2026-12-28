"""The website of the hosted version, stage H3 part A (D65, D66): accounts and sign-in.

Everything runs in memory: the mail goes to a list, the clock is a number the test moves.
"""

from __future__ import annotations

import csv
import io
import re
import threading
import zipfile
from datetime import date, datetime
from html import escape
from pathlib import Path

import pytest

pytest.importorskip("starlette")
pytest.importorskip("argon2")
pytest.importorskip("nacl")

from starlette.testclient import TestClient  # noqa: E402

from blackbox import __released__, __version__  # noqa: E402
from blackbox.alerts import modes  # noqa: E402
from blackbox.site import limits as limits_module  # noqa: E402
from blackbox.site import (
    totp,  # noqa: E402
    web,  # noqa: E402
)
from blackbox.site.accounts import AccountError, Accounts, MailQueue  # noqa: E402
from blackbox.site.box import Box, load_key  # noqa: E402
from blackbox.site.config import load_site_config  # noqa: E402
from blackbox.site.limits import Limited, Limits, visitor  # noqa: E402
from blackbox.site.mail import SmtpMailer  # noqa: E402
from blackbox.site.passwords import Busy, Hasher, PasswordError, check_new  # noqa: E402
from blackbox.site.store import Store  # noqa: E402
from blackbox.site.web import COOKIE, asset_base, create_app  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
SITE = "https://blackbox.example"
UA_PC = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0 Safari/537.36"
UA_PHONE = (
    "Mozilla/5.0 (iPhone; CPU iPhone OS 18_1 like Mac OS X) AppleWebKit/605.1.15 Safari/604.1"
)
PW = "lantern copper meadow"
PW2 = "orchard velvet compass"


class Mailbox:
    def __init__(self) -> None:
        self.sent: list[tuple[str, str, str]] = []

    def send(self, to: str, subject: str, body: str) -> None:
        self.sent.append((to, subject, body))

    def to(self, address: str) -> list[tuple[str, str, str]]:
        return [m for m in self.sent if m[0] == address]

    def token(self, address: str, page: str) -> str:
        for to, _subject, body in reversed(self.sent):
            found = re.search(rf"{SITE}/{page}#t=([A-Za-z0-9_-]+)", body)
            if to == address and found:
                return found.group(1)
        raise AssertionError(f"no {page} link for {address}")


class Clock:
    def __init__(self) -> None:
        self.t = 1_800_000_000.0

    def __call__(self) -> float:
        return self.t


@pytest.fixture
def env(tmp_path):
    clock = Clock()
    box = Mailbox()
    accounts = Accounts(
        Store(":memory:"),
        MailQueue(box, background=False),
        Box(load_key(tmp_path / "secret.key")),
        SITE,
        hasher=Hasher(time_cost=1, memory_cost=8, parallelism=1),
        limits=Limits(clock),
        clock=clock,
    )
    app = create_app(accounts, SITE)
    return accounts, box, clock, app


def client(app, ua: str = UA_PC) -> TestClient:
    c = TestClient(app, base_url=SITE, headers={"User-Agent": ua})
    return c


def post(c: TestClient, action: str, body: dict | None = None, **headers):
    h = {"X-Blackbox": "1", "Origin": SITE, **headers}
    return c.post(f"/api/{action}", json=body or {}, headers=h)


def register_and_confirm(c, box, email: str, password: str = PW):
    assert post(c, "register", {"email": email, "password": password}).json() == {"ok": True}
    r = post(c, "confirm", {"token": box.token(email, "confirm"), "password": password})
    assert r.status_code == 200, r.text
    return r


# ---- registration


def test_register_confirm_and_signed_in(env):
    accounts, box, clock, app = env
    c = client(app)
    r = post(c, "register", {"email": " Trader@Example.com ", "password": PW})
    assert r.json() == {"ok": True}
    assert [m[1] for m in box.to("trader@example.com")] == [
        "Confirm your address for Trade Blackbox"
    ]
    assert post(c, "signin", {"email": "trader@example.com", "password": PW}).status_code == 403
    r = post(c, "confirm", {"token": box.token("trader@example.com", "confirm"), "password": PW})
    assert r.json()["next"] == "/app"
    assert COOKIE in c.cookies
    me = c.get("/api/me").json()
    assert me["email"] == "trader@example.com" and me["confirmed"] and not me["second_step"]
    assert [s["device"] for s in me["sessions"]] == ["Chrome on Windows"]


def test_a_confirmation_link_works_once_and_expires(env):
    accounts, box, clock, app = env
    c = client(app)
    post(c, "register", {"email": "a@example.com", "password": PW})
    token = box.token("a@example.com", "confirm")
    assert post(c, "confirm", {"token": token, "password": PW}).status_code == 200
    assert post(client(app), "confirm", {"token": token, "password": PW}).status_code == 410
    post(c, "register", {"email": "b@example.com", "password": PW})
    clock.t += 25 * 3600
    token = box.token("b@example.com", "confirm")
    assert post(c, "confirm", {"token": token, "password": PW}).status_code == 410


def test_a_new_account_link_asks_for_the_password(env):
    accounts, box, clock, app = env
    c = client(app)
    post(c, "register", {"email": "a@example.com", "password": PW})
    token = box.token("a@example.com", "confirm")
    assert post(c, "confirm", {"token": token}).status_code == 401
    assert post(c, "confirm", {"token": token, "password": PW2}).status_code == 401
    assert COOKIE not in c.cookies
    # the link stays usable until the right password comes with it
    assert post(c, "confirm", {"token": token, "password": PW}).json()["next"] == "/app"


def test_a_sign_up_by_someone_else_cannot_take_the_account(env):
    """Pre-registration takeover: an address registered first by someone who does not own it."""
    accounts, box, clock, app = env
    attacker, owner = client(app), client(app)
    post(attacker, "register", {"email": "victim@example.com", "password": PW2})
    post(owner, "register", {"email": "victim@example.com", "password": PW})
    token = box.token("victim@example.com", "confirm")
    assert post(owner, "confirm", {"token": token, "password": PW}).status_code == 200
    assert (
        post(client(app), "signin", {"email": "victim@example.com", "password": PW2}).status_code
        == 401
    )
    assert (
        post(client(app), "signin", {"email": "victim@example.com", "password": PW}).status_code
        == 200
    )


def test_a_later_sign_up_by_someone_else_does_not_open_the_owners_link(env):
    accounts, box, clock, app = env
    attacker, owner = client(app), client(app)
    post(owner, "register", {"email": "victim@example.com", "password": PW})
    post(attacker, "register", {"email": "victim@example.com", "password": PW2})
    token = box.token(
        "victim@example.com", "confirm"
    )  # the newest link, from the attacker's sign-up
    assert post(owner, "confirm", {"token": token, "password": PW}).status_code == 401
    assert COOKIE not in owner.cookies
    # the owner signs up again and confirms with their own password
    post(owner, "register", {"email": "victim@example.com", "password": PW})
    token = box.token("victim@example.com", "confirm")
    assert post(owner, "confirm", {"token": token, "password": PW}).status_code == 200
    assert (
        post(client(app), "signin", {"email": "victim@example.com", "password": PW2}).status_code
        == 401
    )


def test_register_answers_the_same_for_a_known_address(env):
    accounts, box, clock, app = env
    c = client(app)
    register_and_confirm(c, box, "known@example.com")
    other = client(app)
    r = post(other, "register", {"email": "known@example.com", "password": PW2})
    fresh = post(other, "register", {"email": "fresh@example.com", "password": PW2})
    assert r.status_code == fresh.status_code == 200 and r.json() == fresh.json()
    assert (
        box.to("known@example.com")[-1][1] == "Someone tried to create an account with your address"
    )
    # the password of the account did not change
    assert post(other, "signin", {"email": "known@example.com", "password": PW2}).status_code == 401


def test_weak_passwords_and_bad_addresses_are_refused(env):
    accounts, box, clock, app = env
    c = client(app)
    for body, text in (
        ({"email": "x@example.com", "password": "short"}, "at least 10"),
        ({"email": "x@example.com", "password": "password123"}, "too common"),
        ({"email": "trader77@example.com", "password": "trader77-is-me"}, "email address"),
        ({"email": "not-an-address", "password": PW}, "valid email"),
    ):
        r = post(c, "register", body)
        assert r.status_code == 400 and text in r.json()["error"]
    assert box.sent == []


@pytest.mark.parametrize(
    "email",
    ["a,b@x.com", "a;b@x.com", "a<b@x.com", "a>b@x.com", '"a"@x.com', "a b@x.com", "a@b@x.com",
     ".a@x.com", "a.@x.com", "a..b@x.com", "a@x", "a@-x.com", "a@x.c", "a@x_y.com",
     "a" * 65 + "@x.com"],
)  # fmt: skip
def test_an_address_a_mail_header_could_split_is_refused(email):
    from blackbox.site.accounts import normal_email

    with pytest.raises(AccountError):
        normal_email(email)


def test_common_addresses_are_accepted():
    from blackbox.site.accounts import normal_email

    good = ("a@x.com", "First.Last+tag@mail.example.co.uk", "o'neil@x.io", "a_b-c@sub-x.xn--p1ai")
    for email in good:
        assert normal_email(f"  {email} ") == email.lower()


def test_resend_is_limited(env):
    accounts, box, clock, app = env
    c = client(app)
    post(c, "register", {"email": "r@example.com", "password": PW})
    assert post(c, "resend", {"email": "r@example.com"}).status_code == 200
    assert post(c, "resend", {"email": "r@example.com"}).status_code == 429
    clock.t += 46
    assert post(c, "resend", {"email": "r@example.com"}).status_code == 200
    assert len(box.to("r@example.com")) == 3


def test_an_address_with_an_account_gets_one_note_an_hour(env):
    accounts, box, clock, app = env
    register_and_confirm(client(app), box, "t@example.com")
    before = len(box.to("t@example.com"))
    for n in range(20):
        accounts.register("t@example.com", "orchard velvet compass", f"192.0.2.{n}")
    assert len(box.to("t@example.com")) == before + 1
    clock.t += 3601
    accounts.register("t@example.com", "orchard velvet compass", "192.0.2.1")
    assert len(box.to("t@example.com")) == before + 2


def test_confirmation_mails_are_limited_however_they_are_asked_for(env):
    accounts, box, clock, app = env
    for n in range(4):
        accounts.register("n@example.com", PW, f"192.0.2.{n}")
    accounts.resend("n@example.com", "192.0.2.50")
    assert len(box.to("n@example.com")) == 5
    clock.t += 46
    accounts.resend("n@example.com", "192.0.2.51")  # the same answer, no mail
    accounts.register("n@example.com", PW2, "192.0.2.52")
    with pytest.raises(AccountError) as err:
        accounts.sign_in("n@example.com", PW2, False, UA_PC, "192.0.2.53")
    assert err.value.status == 403 and "our last message" in err.value.message
    assert len(box.to("n@example.com")) == 5
    # the link sent last still works, with the password of the latest sign-up (D84)
    token = box.token("n@example.com", "confirm")
    assert accounts.confirm(token, UA_PC, password=PW2) is not None


# ---- sign-in and sessions


def test_sign_in_wrong_password_and_unknown_address_answer_alike(env):
    accounts, box, clock, app = env
    register_and_confirm(client(app), box, "t@example.com")
    c = client(app)
    a = post(c, "signin", {"email": "t@example.com", "password": "wrong password!"})
    b = post(c, "signin", {"email": "nobody@example.com", "password": "wrong password!"})
    assert a.status_code == b.status_code == 401 and a.json() == b.json()


def test_sign_in_is_limited_per_address(env):
    accounts, box, clock, app = env
    register_and_confirm(client(app), box, "t@example.com")
    c = client(app)
    for _ in range(10):
        assert (
            post(c, "signin", {"email": "t@example.com", "password": "nope nope nope"}).status_code
            == 401
        )
    r = post(c, "signin", {"email": "t@example.com", "password": PW})
    assert r.status_code == 429 and int(r.headers["Retry-After"]) > 0
    clock.t += 901
    assert post(c, "signin", {"email": "t@example.com", "password": PW}).status_code == 200


def test_wrong_passwords_of_one_visitor_do_not_lock_the_owner_out(env):
    accounts, box, clock, app = env
    register_and_confirm(client(app), box, "t@example.com")
    for _ in range(10):
        with pytest.raises(AccountError):
            accounts.sign_in("t@example.com", "nope nope nope", False, UA_PC, "203.0.113.7")
    with pytest.raises(AccountError) as err:  # that visitor is over the limit, whatever is typed
        accounts.sign_in("t@example.com", PW, False, UA_PC, "203.0.113.7")
    assert err.value.status == 429
    kind, _ = accounts.sign_in("t@example.com", PW, False, UA_PC, "198.51.100.20")
    assert kind == "session"


def test_sign_in_is_limited_per_account_over_all_visitors(env):
    accounts, box, clock, app = env
    register_and_confirm(client(app), box, "t@example.com")
    for n in range(100):
        with pytest.raises(AccountError) as err:
            accounts.sign_in("t@example.com", "nope nope nope", False, UA_PC, f"192.0.2.{n}")
        assert err.value.status == 401
    with pytest.raises(AccountError) as err:
        accounts.sign_in("t@example.com", "nope nope nope", False, UA_PC, "198.51.100.20")
    assert err.value.status == 429
    clock.t += 901
    assert accounts.sign_in("t@example.com", PW, False, UA_PC, "198.51.100.20")[0] == "session"


def test_keep_me_signed_in_sets_a_lasting_cookie(env):
    accounts, box, clock, app = env
    register_and_confirm(client(app), box, "t@example.com")
    c = client(app)
    short = post(c, "signin", {"email": "t@example.com", "password": PW})
    assert "max-age" not in short.headers["set-cookie"].lower()
    cookie = post(c, "signin", {"email": "t@example.com", "password": PW, "keep": True}).headers[
        "set-cookie"
    ]
    low = cookie.lower()
    assert (
        "max-age=2592000" in low and "httponly" in low and "secure" in low and "samesite=lax" in low
    )
    assert cookie.startswith(f"{COOKIE}=")


def test_short_session_ends_within_a_day(env):
    accounts, box, clock, app = env
    c = client(app)
    register_and_confirm(c, box, "t@example.com")
    assert c.get("/api/me").status_code == 200
    clock.t += 24 * 3600 + 1
    assert c.get("/api/me").status_code == 401


def test_two_users_see_only_their_own_account(env):
    accounts, box, clock, app = env
    alice, bob = client(app), client(app, UA_PHONE)
    register_and_confirm(alice, box, "alice@example.com")
    register_and_confirm(bob, box, "bob@example.com", PW2)
    assert alice.get("/api/me").json()["email"] == "alice@example.com"
    bob_me = bob.get("/api/me").json()
    assert bob_me["email"] == "bob@example.com"
    assert [s["device"] for s in bob_me["sessions"]] == ["Safari on iPhone"]
    # bob cannot sign alice out by her session id
    alice_id = alice.get("/api/me").json()["sessions"][0]["id"]
    assert post(bob, "sessions/revoke", {"id": alice_id}).status_code == 200
    assert alice.get("/api/me").status_code == 200


def test_new_device_is_reported_by_mail_and_can_be_signed_out(env):
    accounts, box, clock, app = env
    pc = client(app)
    register_and_confirm(pc, box, "t@example.com")
    phone = client(app, UA_PHONE)
    post(phone, "signin", {"email": "t@example.com", "password": PW})
    assert box.to("t@example.com")[-1][1] == "A new sign-in to Trade Blackbox"
    sessions = pc.get("/api/me").json()["sessions"]
    assert len(sessions) == 2
    other = next(s for s in sessions if not s["this"])
    assert post(pc, "sessions/revoke", {"id": other["id"]}).json() == {"ok": True}
    assert phone.get("/api/me").status_code == 401
    assert pc.get("/api/me").status_code == 200


def test_sign_out(env):
    accounts, box, clock, app = env
    c = client(app)
    register_and_confirm(c, box, "t@example.com")
    assert post(c, "signout").json()["next"] == "/"
    assert c.get("/api/me").status_code == 401


# ---- password


def test_reset_signs_out_everywhere_and_works_once(env):
    accounts, box, clock, app = env
    pc = client(app)
    register_and_confirm(pc, box, "t@example.com")
    other = client(app)
    assert post(other, "reset", {"email": "t@example.com"}).json() == {"ok": True}
    assert post(other, "reset", {"email": "nobody@example.com"}).json() == {"ok": True}
    token = box.token("t@example.com", "reset")
    assert (
        post(other, "reset/finish", {"token": token, "password": PW2}).json()["next"] == "/signin"
    )
    assert post(other, "reset/finish", {"token": token, "password": PW}).status_code == 410
    assert pc.get("/api/me").status_code == 401
    assert post(other, "signin", {"email": "t@example.com", "password": PW2}).status_code == 200
    assert box.to("t@example.com")[-1][1] == "Your Trade Blackbox password was changed"


def test_a_reset_link_is_checked_before_the_password(env):
    accounts, box, clock, app = env
    c = client(app)
    register_and_confirm(c, box, "t@example.com")
    post(c, "reset", {"email": "t@example.com"})
    token = box.token("t@example.com", "reset")
    # a password that is refused leaves the link for the next try
    assert post(c, "reset/finish", {"token": token, "password": "short"}).status_code == 400
    assert post(c, "reset/finish", {"token": token, "password": PW2}).status_code == 200
    # a link that is used up says so, whatever the password
    assert post(c, "reset/finish", {"token": token, "password": "short"}).status_code == 410
    # and a link of another kind resets nothing
    post(c, "register", {"email": "n@example.com", "password": PW})
    other = box.token("n@example.com", "confirm")
    assert post(c, "reset/finish", {"token": other, "password": "short"}).status_code == 410


def test_a_busy_server_does_not_use_up_a_reset_link(env, monkeypatch):
    accounts, box, clock, app = env
    c = client(app)
    register_and_confirm(c, box, "t@example.com")
    post(c, "reset", {"email": "t@example.com"})
    token = box.token("t@example.com", "reset")

    def busy(_password):
        raise Busy

    with monkeypatch.context() as m:
        m.setattr(accounts.hasher, "hash", busy)
        assert post(c, "reset/finish", {"token": token, "password": PW2}).status_code == 503
    assert post(c, "reset/finish", {"token": token, "password": PW2}).status_code == 200
    assert post(c, "reset/finish", {"token": token, "password": PW2}).status_code == 410
    assert post(c, "signin", {"email": "t@example.com", "password": PW2}).status_code == 200


def test_reset_link_expires_after_30_minutes(env):
    accounts, box, clock, app = env
    register_and_confirm(client(app), box, "t@example.com")
    c = client(app)
    post(c, "reset", {"email": "t@example.com"})
    clock.t += 31 * 60
    r = post(c, "reset/finish", {"token": box.token("t@example.com", "reset"), "password": PW2})
    assert r.status_code == 410


def test_change_password_keeps_this_device_only(env):
    accounts, box, clock, app = env
    pc = client(app)
    register_and_confirm(pc, box, "t@example.com")
    phone = client(app, UA_PHONE)
    post(phone, "signin", {"email": "t@example.com", "password": PW})
    assert post(pc, "password", {"current": "wrong one!!", "new": PW2}).status_code == 401
    assert post(pc, "password", {"current": PW, "new": PW2}).json() == {"ok": True}
    assert pc.get("/api/me").status_code == 200
    assert phone.get("/api/me").status_code == 401


class Meanwhile(Hasher):
    """Calls `then` while a password is hashed. Other settings than those of `env`, so a sign-in
    makes the hash anew."""

    def __init__(self, then) -> None:
        super().__init__(time_cost=2, memory_cost=8, parallelism=1)
        self.then = then

    def hash(self, password: str) -> str:
        if then := self.__dict__.get("then"):
            then()
        return super().hash(password)


def test_the_accounts_can_be_read_while_a_password_is_hashed(env):
    """A hash takes a fraction of a second: nobody else waits for it."""
    accounts, box, clock, app = env
    c = client(app)
    register_and_confirm(c, box, "t@example.com")
    read = []

    def another_visitor():
        one = threading.Thread(target=lambda: accounts.store.one("SELECT 1"), daemon=True)
        one.start()
        one.join(2)
        read.append(not one.is_alive())

    accounts.hasher = Meanwhile(another_visitor)
    signin = {"email": "t@example.com", "password": PW}
    assert post(c, "signin", signin).status_code == 200 and read == [True]
    assert post(c, "signin", signin).status_code == 200 and read == [True]  # made anew once
    assert post(c, "password", {"current": PW, "new": PW2}).status_code == 200
    post(c, "reset", {"email": "t@example.com"})
    done = {"token": box.token("t@example.com", "reset"), "password": PW}
    assert post(c, "reset/finish", done).status_code == 200
    post(c, "register", {"email": "new@example.com", "password": PW})
    assert read == [True] * 4


@pytest.mark.parametrize("asked", ["signin", "password"])
def test_a_password_set_meanwhile_stays(env, asked):
    """By a reset, while the old password signs in or is being changed on another device."""
    accounts, box, clock, app = env
    c = client(app)
    register_and_confirm(c, box, "t@example.com")
    post(c, "reset", {"email": "t@example.com"})
    link, theirs = box.token("t@example.com", "reset"), "granite willow lantern"

    def reset():
        accounts.hasher.then = None
        accounts.reset_finish(link, theirs)

    accounts.hasher = Meanwhile(reset)
    if asked == "signin":
        post(c, "signin", {"email": "t@example.com", "password": PW})
    else:
        r = post(c, "password", {"current": PW, "new": PW2})
        assert r.status_code == 409 and "a moment ago" in r.json()["error"]
        assert c.get("/api/me").status_code == 401  # the reset signed every device out
    stored = accounts.store.one("SELECT pw_hash FROM users")["pw_hash"]
    assert [accounts.hasher.verify(stored, x) for x in (theirs, PW, PW2)] == [True, False, False]


class After(Hasher):
    """Calls `then` once a password was found right, before the caller goes on."""

    def __init__(self, then) -> None:
        super().__init__(time_cost=1, memory_cost=8, parallelism=1)
        self.then = then

    def verify(self, pw_hash: str | None, password: str) -> bool:
        ok, then = super().verify(pw_hash, password), self.then
        if ok and then:
            self.then = None
            then()
        return ok


def _new_password(accounts, box, pc, how: str):
    """What the trader does on the PC: a change of the password, or a reset by a link."""
    if how == "reset":
        post(pc, "reset", {"email": "t@example.com"})
        done = {"token": box.token("t@example.com", "reset"), "password": PW2}
        return lambda: post(pc, "reset/finish", done)
    return lambda: post(pc, "password", {"current": PW, "new": PW2})


@pytest.mark.parametrize("second", [False, True])
@pytest.mark.parametrize("how", ["change", "reset"])
def test_a_sign_in_begun_before_a_new_password_ends_with_it(env, how, second):
    accounts, box, clock, app = env
    pc, phone = client(app), client(app, UA_PHONE)
    register_and_confirm(pc, box, "t@example.com")
    if second:
        _turn_on(pc, accounts, clock)
    accounts.hasher = After(_new_password(accounts, box, pc, how))
    r = post(phone, "signin", {"email": "t@example.com", "password": PW})
    assert r.status_code == 401 and accounts.hasher.then is None
    assert phone.get("/api/me").status_code == 401
    assert accounts.store.one("SELECT COUNT(*) FROM tickets")[0] == 0
    assert accounts.store.one("SELECT COUNT(*) FROM sessions")[0] == (how == "change")  # the PC
    assert post(phone, "signin", {"email": "t@example.com", "password": PW2}).status_code == 200


@pytest.mark.parametrize("during", [False, True])
@pytest.mark.parametrize("how", ["change", "reset"])
def test_a_code_step_from_before_a_new_password_has_expired(env, monkeypatch, how, during):
    accounts, box, clock, app = env
    pc, phone = client(app), client(app, UA_PHONE)
    register_and_confirm(pc, box, "t@example.com")
    _, recovery = _turn_on(pc, accounts, clock)
    ticket = post(phone, "signin", {"email": "t@example.com", "password": PW}).json()["ticket"]
    new_password, checked = _new_password(accounts, box, pc, how), accounts._second_factor_ok
    if during:  # while the code is looked at
        monkeypatch.setattr(
            accounts, "_second_factor_ok", lambda *a: checked(*a) and bool(new_password())
        )
    else:
        new_password()
    r = post(phone, "signin/code", {"ticket": ticket, "code": recovery[0]})
    assert r.status_code == 410 and phone.get("/api/me").status_code == 401


def test_a_new_account_confirmed_while_its_password_is_reset(env):
    accounts, box, clock, app = env
    c = client(app)
    post(c, "register", {"email": "t@example.com", "password": PW})
    link = box.token("t@example.com", "confirm")
    accounts.hasher = After(_new_password(accounts, box, client(app), "reset"))
    assert post(c, "confirm", {"token": link, "password": PW}).status_code == 401
    assert c.get("/api/me").status_code == 401


def test_two_sign_ins_that_renew_the_hash_both_come_in(env):
    accounts, box, clock, app = env
    pc, phone = client(app), client(app, UA_PHONE)
    register_and_confirm(pc, box, "t@example.com")
    signin, codes = {"email": "t@example.com", "password": PW}, []

    def another():
        accounts.hasher.then = None
        codes.append(post(phone, "signin", signin).status_code)

    accounts.hasher = Meanwhile(another)
    codes.append(post(pc, "signin", signin).status_code)
    assert codes == [200, 200]
    assert pc.get("/api/me").status_code == phone.get("/api/me").status_code == 200


def test_change_email_by_a_link_to_the_new_address(env):
    accounts, box, clock, app = env
    c = client(app)
    register_and_confirm(c, box, "old@example.com")
    assert post(c, "email", {"email": "new@example.com", "password": PW}).json() == {"ok": True}
    assert c.get("/api/me").json()["email"] == "old@example.com"
    post(c, "confirm", {"token": box.token("new@example.com", "confirm")})
    assert c.get("/api/me").json()["email"] == "new@example.com"
    assert box.to("old@example.com")[-1][1] == "Your Trade Blackbox address was changed"
    assert (
        post(client(app), "signin", {"email": "new@example.com", "password": PW}).status_code == 200
    )


@pytest.mark.parametrize("how", ["change", "reset", "second step"])
def test_a_change_of_address_not_confirmed_ends_with_a_new_password(env, how):
    """The same when the second step is turned on: the other devices are signed out then."""
    accounts, box, clock, app = env
    pc, phone = client(app), client(app, UA_PHONE)
    register_and_confirm(pc, box, "t@example.com")
    post(phone, "signin", {"email": "t@example.com", "password": PW})
    asked = {"email": "other@example.com", "password": PW}
    assert post(phone, "email", asked).status_code == 200
    if how == "second step":
        _turn_on(pc, accounts, clock)
    else:
        assert _new_password(accounts, box, pc, how)().status_code == 200
    r = post(phone, "confirm", {"token": box.token("other@example.com", "confirm")})
    assert r.status_code == 410 and phone.get("/api/me").status_code == 401
    assert accounts.store.one("SELECT email FROM users")["email"] == "t@example.com"
    assert pc.get("/api/me").status_code == (401 if how == "reset" else 200)


def test_an_address_asked_for_or_opened_as_the_password_changes(env, monkeypatch):
    accounts, box, clock, app = env
    pc, phone = client(app), client(app, UA_PHONE)
    register_and_confirm(pc, box, "t@example.com")
    post(phone, "signin", {"email": "t@example.com", "password": PW})
    asked = {"email": "other@example.com", "password": PW}
    accounts.hasher = After(_new_password(accounts, box, pc, "change"))
    assert post(phone, "email", asked).status_code == 401
    assert accounts.store.one("SELECT COUNT(*) FROM links WHERE kind = 'email'")[0] == 0
    assert not box.to("other@example.com")

    # opened first: the address is the new one, and the sign-in with it ends with the password
    assert post(pc, "email", asked | {"password": PW2}).status_code == 200
    session, back = accounts._new_session, {"current": PW2, "new": PW}
    s = accounts.session(pc.cookies[COOKIE])

    def later(*args, **kw):
        accounts.change_password(s, back["current"], back["new"])
        return session(*args, **kw)

    monkeypatch.setattr(accounts, "_new_session", later)
    link = box.token("other@example.com", "confirm")
    assert post(phone, "confirm", {"token": link}).status_code == 401
    assert phone.get("/api/me").status_code == 401


# ---- second step


def test_a_sign_in_without_a_code_begun_before_the_second_step(env):
    accounts, box, clock, app = env
    pc, phone = client(app), client(app, UA_PHONE)
    register_and_confirm(pc, box, "t@example.com")
    signin = {"email": "t@example.com", "password": PW}
    accounts.hasher = After(lambda: _turn_on(pc, accounts, clock))
    r = post(phone, "signin", signin)
    assert r.status_code == 409 and "Sign in again" in r.json()["error"]
    assert phone.get("/api/me").status_code == 401 and pc.get("/api/me").status_code == 200
    assert post(phone, "signin", signin).json()["step"] == "code"


def test_the_second_step_stays_on_when_the_password_changes_meanwhile(env):
    accounts, box, clock, app = env
    pc, phone = client(app), client(app, UA_PHONE)
    register_and_confirm(pc, box, "t@example.com")
    _, recovery = _turn_on(pc, accounts, clock)
    r = post(phone, "signin", {"email": "t@example.com", "password": PW})
    post(phone, "signin/code", {"ticket": r.json()["ticket"], "code": recovery[0]})
    accounts.hasher = After(_new_password(accounts, box, pc, "change"))
    off = post(phone, "second/disable", {"password": PW, "code": recovery[1]})
    assert off.status_code == 401 and pc.get("/api/me").json()["second_step"]


def _turn_on(c, accounts, clock) -> tuple[str, list[str]]:
    secret = post(c, "second/start").json()["secret"].replace(" ", "")
    qr = c.get("/api/second/qr")
    assert qr.headers["content-type"].startswith("image/svg+xml")
    assert 'xmlns="http://www.w3.org/2000/svg"' in qr.text  # shown as an <img>: needs the namespace
    r = post(c, "second/enable", {"password": PW, "code": totp.code_at(secret, int(clock.t // 30))})
    assert r.status_code == 200, r.text
    return secret, r.json()["recovery"]


def test_second_step_at_sign_in_and_codes_work_once(env):
    accounts, box, clock, app = env
    c = client(app)
    register_and_confirm(c, box, "t@example.com")
    secret, recovery = _turn_on(c, accounts, clock)
    assert len(recovery) == 10 and all(
        re.fullmatch(r"[0-9a-f]{5}-[0-9a-f]{5}", x) for x in recovery
    )
    assert c.get("/api/me").json()["second_step"]

    other = client(app)
    r = post(other, "signin", {"email": "t@example.com", "password": PW, "keep": True})
    assert r.json()["step"] == "code" and COOKIE not in other.cookies
    ticket = r.json()["ticket"]
    used = totp.code_at(secret, int(clock.t // 30))  # the same code as at enabling: refused
    assert post(other, "signin/code", {"ticket": ticket, "code": used}).status_code == 401
    clock.t += 30
    code = totp.code_at(secret, int(clock.t // 30))
    ok = post(other, "signin/code", {"ticket": ticket, "code": code})
    assert ok.status_code == 200 and "max-age=2592000" in ok.headers["set-cookie"].lower()
    assert other.get("/api/me").status_code == 200

    # a recovery code works once
    third = client(app)
    t2 = post(third, "signin", {"email": "t@example.com", "password": PW}).json()["ticket"]
    assert post(third, "signin/code", {"ticket": t2, "code": recovery[0]}).status_code == 200
    fourth = client(app)
    t3 = post(fourth, "signin", {"email": "t@example.com", "password": PW}).json()["ticket"]
    assert post(fourth, "signin/code", {"ticket": t3, "code": recovery[0]}).status_code == 401
    assert third.get("/api/me").json()["recovery_left"] == 9


def test_many_wrong_codes_are_told_by_mail_once_a_day(env):
    accounts, box, clock, app = env
    c = client(app)
    register_and_confirm(c, box, "t@example.com")
    _, recovery = _turn_on(c, accounts, clock)

    def told() -> list:
        return [m for m in box.to("t@example.com") if m[1].startswith("Wrong codes")]

    def wrong(times: int) -> None:
        for n in range(times):
            if n % 5 == 0:  # a ticket takes five tries
                body = {"email": "t@example.com", "password": PW}
                ticket = post(c, "signin", body).json()["ticket"]
            r = post(c, "signin/code", {"ticket": ticket, "code": "no-such-code"})
            assert r.status_code == 401

    wrong(9)
    assert told() == []
    wrong(1)
    assert len(told()) == 1 and "/reset" in told()[0][2]
    clock.t += 901  # the limit of 20 codes in 15 minutes is another one
    wrong(10)
    assert len(told()) == 1
    clock.t += 86401
    wrong(10)
    assert len(told()) == 2
    # a sign-in with the right code sends none
    ticket = post(c, "signin", {"email": "t@example.com", "password": PW}).json()["ticket"]
    assert post(c, "signin/code", {"ticket": ticket, "code": recovery[0]}).status_code == 200
    assert len(told()) == 2


def test_two_requests_with_one_code_let_one_in(env):
    accounts, box, clock, app = env
    c = client(app)
    register_and_confirm(c, box, "t@example.com")
    secret, _ = _turn_on(c, accounts, clock)
    clock.t += 30
    user = accounts.store.one("SELECT * FROM users")  # as both requests read it
    code = totp.code_at(secret, int(clock.t // 30))
    assert accounts._second_factor_ok(user, code)
    assert not accounts._second_factor_ok(user, code)


def test_second_step_ticket_allows_five_tries(env):
    accounts, box, clock, app = env
    c = client(app)
    register_and_confirm(c, box, "t@example.com")
    _turn_on(c, accounts, clock)
    other = client(app)
    ticket = post(other, "signin", {"email": "t@example.com", "password": PW}).json()["ticket"]
    for _ in range(5):
        assert post(other, "signin/code", {"ticket": ticket, "code": "000000"}).status_code == 401
    assert post(other, "signin/code", {"ticket": ticket, "code": "000000"}).status_code == 410


def _pending(c, clock) -> str:
    """The code of a second step that was begun and not turned on yet."""
    secret = post(c, "second/start").json()["secret"].replace(" ", "")
    return totp.code_at(secret, int(clock.t // 30))


@pytest.mark.parametrize("password", [None, "", "not the password"])
def test_second_step_on_needs_the_password(env, capsys, password):
    accounts, box, clock, app = env
    pc, phone = client(app), client(app, UA_PHONE)
    register_and_confirm(pc, box, "t@example.com")
    post(phone, "signin", {"email": "t@example.com", "password": PW})
    code, sent = _pending(pc, clock), len(box.sent)
    body = {"code": code} if password is None else {"code": code, "password": password}
    r = post(pc, "second/enable", body)
    assert (r.status_code, r.json()) == (401, {"error": "The password is wrong."})
    # nothing changed: it is off, no codes, no mail, and both devices are signed in
    assert not pc.get("/api/me").json()["second_step"]
    assert phone.get("/api/me").status_code == 200
    assert accounts.store.one("SELECT COUNT(*) FROM recovery")[0] == 0
    assert len(box.sent) == sent
    # the key on the page still waits: the right password and the same code turn it on
    ok = post(pc, "second/enable", {"password": PW, "code": code})
    assert ok.status_code == 200 and len(ok.json()["recovery"]) == 10
    assert phone.get("/api/me").status_code == 401
    # the password is nowhere but in the request
    out = capsys.readouterr()
    assert PW not in ok.text + out.out + out.err + "".join(m[2] for m in box.sent)
    assert PW not in "\n".join(accounts.store.db.iterdump())


def test_second_step_on_takes_ten_tries(env):
    accounts, box, clock, app = env
    c = client(app)
    register_and_confirm(c, box, "t@example.com")
    code = _pending(c, clock)
    for _ in range(10):
        r = post(c, "second/enable", {"password": "wrong", "code": code})
        assert r.status_code == 401
    r = post(c, "second/enable", {"password": PW, "code": code})
    assert r.status_code == 429 and "Too many attempts" in r.json()["error"]
    assert not c.get("/api/me").json()["second_step"]
    clock.t += 901
    code = _pending(c, clock)
    assert post(c, "second/enable", {"password": PW, "code": code}).status_code == 200


def test_second_step_stays_off_when_the_password_changes_meanwhile(env):
    accounts, box, clock, app = env
    pc, phone = client(app), client(app, UA_PHONE)
    register_and_confirm(pc, box, "t@example.com")
    post(phone, "signin", {"email": "t@example.com", "password": PW})
    code = _pending(phone, clock)
    accounts.hasher = After(_new_password(accounts, box, pc, "change"))
    assert post(phone, "second/enable", {"password": PW, "code": code}).status_code == 409
    assert not pc.get("/api/me").json()["second_step"]


def test_second_step_off_needs_password_and_code(env):
    accounts, box, clock, app = env
    c = client(app)
    register_and_confirm(c, box, "t@example.com")
    secret, recovery = _turn_on(c, accounts, clock)
    clock.t += 30
    assert post(c, "second/disable", {"password": PW, "code": "123456"}).status_code == 401
    code = totp.code_at(secret, int(clock.t // 30))
    assert post(c, "second/disable", {"password": PW, "code": code}).json() == {"ok": True}
    assert not c.get("/api/me").json()["second_step"]
    assert box.to("t@example.com")[-1][1] == "The second step is off"


def test_second_step_secret_is_stored_encrypted(env):
    accounts, box, clock, app = env
    c = client(app)
    register_and_confirm(c, box, "t@example.com")
    secret, _ = _turn_on(c, accounts, clock)
    row = accounts.store.one("SELECT totp_secret FROM users")
    assert secret.encode() not in bytes(row["totp_secret"])
    dump = "\n".join(accounts.store.db.iterdump())
    assert secret not in dump and PW not in dump


def test_totp_matches_rfc_6238():
    # RFC 6238 appendix B, SHA-1 key "12345678901234567890", last 6 digits
    import base64

    secret = base64.b32encode(b"12345678901234567890").decode()
    assert totp.code_at(secret, 59 // 30) == "287082"
    assert totp.code_at(secret, 1111111109 // 30) == "081804"
    assert totp.check(secret, "287 082", 59) == 1
    assert totp.check(secret, "287082", 59, last_step=1) is None


# ---- guards


def test_posts_need_the_header_the_origin_and_json(env):
    accounts, box, clock, app = env
    c = client(app)
    body = {"email": "x@example.com", "password": PW}
    assert c.post("/api/register", json=body).status_code == 403
    assert post(c, "register", body, Origin="https://evil.example").status_code == 403
    r = c.post("/api/register", data=body, headers={"X-Blackbox": "1"})
    assert r.status_code == 415
    assert post(c, "register", body, **{"Sec-Fetch-Site": "cross-site"}).status_code == 403
    assert box.sent == []


def test_a_large_body_is_refused_before_it_is_read(env):
    from blackbox.site.web import MAX_BODY

    accounts, box, clock, app = env
    c = client(app)
    h = {"X-Blackbox": "1", "Origin": SITE, "Content-Type": "application/json"}
    big = b'{"email": "' + b"x" * MAX_BODY + b'"}'
    assert c.post("/api/register", content=big, headers=h).status_code == 413
    bad = {**h, "Content-Length": "lots"}
    assert c.post("/api/register", content=b"{}", headers=bad).status_code == 413

    def chunks():  # no Content-Length: the size is counted while the body streams
        for _ in range(MAX_BODY // 1024 + 2):
            yield b" " * 1024

    assert c.post("/api/register", content=chunks(), headers=h).status_code == 413
    assert box.sent == []


def test_account_api_needs_a_session(env):
    accounts, box, clock, app = env
    c = client(app)
    assert c.get("/api/me").status_code == 401
    assert post(c, "password", {"current": PW, "new": PW2}).status_code == 401
    assert post(c, "nothing").status_code == 404


def test_pages_headers_and_redirects(env):
    accounts, box, clock, app = env
    c = client(app)
    page = c.get("/")
    csp = page.headers["content-security-policy"]
    assert "script-src 'self';" in csp and "frame-ancestors 'none'" in csp
    assert (
        page.headers["x-frame-options"] == "DENY"
        and page.headers["referrer-policy"] == "no-referrer"
    )
    assert "__BLACKBOX_ASSETS__" not in page.text and f"{asset_base()}site.js" in page.text
    assert "<script>" not in page.text  # no inline script: the CSP allows none
    assert c.get("/app", follow_redirects=False).headers["location"] == "/signin"
    register_and_confirm(c, box, "t@example.com")
    assert c.get("/signin", follow_redirects=False).headers["location"] == "/app"
    assert c.get("/app").status_code == 200
    assert c.get("/nowhere").status_code == 404
    assert c.get("/assets/site.js").status_code == 200
    assert c.get("/assets/../store.py").status_code == 404


def link_tags(html: str) -> dict[str, str]:
    """What a page says about itself to a chat, X or a search."""
    found = re.findall(r'<meta (?:name|property)="([^"]+)" content="([^"]*)">', html)
    return {k: v for k, v in found if k.startswith(("description", "og:", "twitter:"))}


def test_a_link_to_a_public_page_has_a_sentence_and_a_picture(env):
    """D181. The addresses are full ones, made of the site's own: who reads them is elsewhere."""
    accounts, box, clock, app = env
    c = client(app)
    for path in ("/", "/signin", "/create", "/privacy"):
        html = c.get(path).text
        tags = link_tags(html)
        assert tags["og:url"] == SITE + path and tags["twitter:card"] == "summary_large_image"
        assert tags["description"] == tags["og:description"] and tags["og:title"], path
        assert tags["og:image"] == f"{SITE}{asset_base()}social-preview.png", path
        assert html.index("og:image") < html.index("</head>")
        # the page itself still loads nothing from anywhere else
        loads = re.findall(r'<(?:link|script|img|source)\b[^>]*?(?:src|srcset|href)="([^"]*)', html)
        assert len(loads) > 5 and all(x.startswith((asset_base(), "data:")) for x in loads), path
    picture = c.get(tags["og:image"])
    assert picture.status_code == 200 and picture.headers["content-type"] == "image/png"
    size = [int.from_bytes(picture.content[n : n + 4], "big") for n in (16, 20)]
    assert size == [int(tags["og:image:width"]), int(tags["og:image:height"])]
    assert picture.content == (ROOT / "docs/images/social-preview.png").read_bytes()

    # a page that opens from a mail, and the account, are no pages to share
    assert not link_tags(c.get("/reset").text) and not link_tags(c.get("/confirm").text)
    before = link_tags(c.get("/privacy").text)
    register_and_confirm(c, box, "t@example.com")
    assert "t@example.com" in c.get("/app").text and not link_tags(c.get("/app").text)
    assert link_tags(c.get("/privacy").text) == before  # the same signed in


def test_the_first_sentence_is_the_same_everywhere(env):
    page = client(env[3]).get("/").text
    readme = " ".join((ROOT / "README.md").read_text(encoding="utf-8").split())
    assert f'<p class="lead">{web.SAYS}</p>' in page and web.SAYS in readme
    assert web.SAYS in link_tags(page)["description"]


def test_the_start_page_says_what_the_program_says(env):
    """The two doors are the first step of a new trader (D187), the day is that of the release."""
    page = client(env[3]).get("/").text
    assert not re.findall(r"__[A-Z_]+__|<!--", page)
    new = modes.Moment(site=True, demo=False, traded=False, recorded=False)
    for card in modes.cards(new):  # a third mode needs a door here too
        for words in (card["door"], card["name"], card["says"], card["example"], card["then"]):
            assert escape(words) in page, words
        assert f"<b>{card['name']}</b> · {card['term'][0].lower()}{card['term'][1:]}<" in page
    assert escape(modes.SAME) in page
    rules = (ROOT / "python/src/blackbox/web/rules.js").read_text("utf-8")
    for words in ("from tomorrow", ", today: ", "Just record for now", "Two ways to start"):
        assert words in rules and words in page.replace("\u00a0", " "), words
    log = (ROOT / "CHANGELOG.md").read_text("utf-8")
    assert f"\n## [{__version__}] — {__released__}\n" in log
    assert f'/releases/tag/v{__version__}" target="_blank"' in page
    assert f">Version {__version__}, {__released__}</a>" in page


def test_the_two_days_on_the_start_page_are_those_of_the_sample(env):
    """D199: a visitor who opens the sample finds the same lines, and the question on its page."""
    page = client(env[3]).get("/").text
    block = page.split('<section class="lp-rec"')[1].split("</section>")[0]
    prompt = web.site_file("ask-prompt.txt").read_text("utf-8")
    with zipfile.ZipFile(web.site_file("trading-days.zip")) as z:
        alerts, trades = (
            list(csv.DictReader(io.StringIO(z.read(f"{name}.csv").decode())))
            for name in ("alerts", "trades")
        )
    signals, entries = 0, 0
    for title, rows in re.findall(r"<h3>(.*?)</h3>\s*<ul>(.*?)</ul>", block, flags=re.S):
        day = f"{datetime.strptime(title, '%a %d %b %Y'):%Y-%m-%d}"
        assert f"{date.fromisoformat(day):%a %d %b %Y}" == title  # the right day of the week
        for kind, at, words in re.findall(
            r"<li( class=\"is-\w+\")?><time>([\d:]+)</time><svg.*?</svg><span>(.*?)</span></li>",
            rows.replace('<span class="sr">Rule break: </span>', ""),
        ):
            if kind:
                level = {"break": "violation"}.get(kind[11:-1], kind[11:-1])
                found = [(a["time_new_york"][:16], a["level"], a["message"]) for a in alerts]
                assert (f"{day} {at}", level, words) in found
                signals += 1
                continue
            trade = [t for t in trades if t["entry_time_new_york"].startswith(f"{day} {at}")]
            minutes, seconds = divmod(int(trade[0]["sec_since_last_exit"]), 60)
            assert words == f"The next entry, {minutes} min {seconds} s after that loss"
            entries += 1
    assert (signals, entries) == (4, 1) and block.count("<li") == 5
    question = re.search(r"</span>“(.*?)”</p>", block)[1]
    assert question[0].lower() + question[1:] in prompt
    assert 'href="/demo/#session/ask"' in block


def test_the_links_into_the_roadmap_lead_to_a_heading(env):
    """A heading names its state, "planned" or "next", so its address changes when that does."""
    page = client(env[3]).get("/").text
    text = (ROOT / "docs/roadmap.md").read_text("utf-8")
    heads = [h.lower() for h in re.findall(r"^#+ (.+)$", text, flags=re.M)]
    marks = {re.sub(r"[^\w\- ]", "", h).replace(" ", "-") for h in heads}  # as GitHub makes them
    links = re.findall(r"docs/roadmap\.md#([^\"]+)", page)
    assert len(links) == 2 and set(links) <= marks


def test_the_film_stands_on_the_page_only_when_it_is_there(env, monkeypatch, tmp_path):
    c, base = client(env[3]), asset_base()
    monkeypatch.delitem(web.SITE_ASSETS, web.FILM, raising=False)
    bare = c.get("/")
    assert "<video" not in bare.text and "filmPlay" not in bare.text
    assert f'<img src="{base}film.webp"' in bare.text  # its still, with its words
    assert c.get(f"{base}{web.FILM}").status_code == 404

    film, real = tmp_path / "film.mp4", web.site_file
    film.write_bytes(bytes(range(256)) * 8)
    monkeypatch.setitem(web.SITE_ASSETS, web.FILM, "video/mp4")
    monkeypatch.setattr(web, "site_file", lambda n: film if n == web.FILM else real(n))
    page = c.get("/")
    tag = re.search(r"<video [^>]*>", page.text)[0]
    assert f'src="{base}film.mp4"' in tag and f'poster="{base}film.webp"' in tag
    # nothing is loaded before the script decides, a phone does not open its own player
    assert all(f" {x}" in tag for x in ('preload="none"', "muted", "loop", "playsinline"))
    assert "autoplay" not in tag and " controls" in tag  # for a browser without the script
    assert "media-src 'self';" in page.headers["content-security-policy"]
    assert "media-src" not in c.get("/privacy").headers["content-security-policy"]

    whole = c.get(f"{base}film.mp4")
    assert whole.status_code == 200 and whole.content == film.read_bytes()
    assert (
        whole.headers["content-type"] == "video/mp4"
        and "immutable" in whole.headers["cache-control"]
    )
    assert whole.headers["accept-ranges"] == "bytes"
    part = c.get(f"{base}film.mp4", headers={"Range": "bytes=0-1"})  # what Safari asks first
    assert part.status_code == 206 and part.content == b"\x00\x01"
    assert part.headers["content-range"] == "bytes 0-1/2048"
    assert part.headers["x-content-type-options"] == "nosniff"
    assert c.get(f"{base}film.mp4", headers={"Range": "bytes=5000-"}).status_code == 416


@pytest.mark.skipif(not web.site_file(web.FILM).is_file(), reason="there is no film yet")
def test_the_film_is_small_and_begins_at_once():
    data = web.site_file(web.FILM).read_bytes()
    assert len(data) <= 3 * 1024 * 1024  # phones load it
    assert 0 < data.index(b"moov") < data.index(b"mdat")  # the index is at the front


def test_the_address_of_a_file_changes_with_its_content(env, monkeypatch):
    """After an update a page must not run with a script the browser kept from the version before
    (D154): seen with 0.4.18, where a notice came from the old script with the new text."""
    c = client(env[3])
    mark = web.asset_mark()
    pages = {path: c.get(path).text for path in ("/", "/signin", "/create", "/privacy")}
    pages |= {f"demo {name}": web.screen(name)[0] for name in ("", "dashboard", "plan", "checkout")}
    for path, html in pages.items():
        assert html.count("/assets/") == html.count(asset_base()) > 3, path
    for name in ("sounds.js", "site.js", "webawesome/webawesome.js", "sounds/pause.wav"):
        now = c.get(f"/assets/{mark}/{name}")
        assert now.status_code == 200 and "immutable" in now.headers["cache-control"], name
        # a page of another version, still open: it gets a file, and the browser does not keep it
        other = c.get(f"/assets/{'0' * 12}/{name}")
        assert other.content == now.content and other.headers["cache-control"] == "no-store", name
        # a page of 0.4.18 or before
        assert c.get(f"/assets/{name}").headers["cache-control"] == "public, max-age=3600"
    for path in (f"{mark}/", f"{mark}/../store.py", f"{mark}/{mark}/site.js", f"{mark}x/site.js"):
        assert c.get(f"/assets/{path}").status_code == 404, path
    real = web.assets.asset
    changed = lambda r: (real(r)[0], b"new") if r == "/assets/sounds.js" else real(r)  # noqa: E731
    monkeypatch.setattr(web.assets, "asset", changed)
    assert web.asset_mark.__wrapped__() != mark


def test_tokens_never_reach_a_url_the_server_sees(env):
    accounts, box, clock, app = env
    post(client(app), "register", {"email": "t@example.com", "password": PW})
    body = box.to("t@example.com")[0][2]
    assert f"{SITE}/confirm#t=" in body and "?t=" not in body


# ---- parts


def test_password_rules():
    check_new("a phrase of words", "x@example.com")
    with pytest.raises(PasswordError):
        check_new("aaaaaaaaaaaa", "x@example.com")
    with pytest.raises(PasswordError):
        check_new("x" * 201, "x@example.com")


def test_hasher_refuses_unknown_and_wrong():
    h = Hasher(time_cost=1, memory_cost=8, parallelism=1)
    stored = h.hash(PW)
    assert h.verify(stored, PW) and not h.verify(stored, PW2) and not h.verify(None, PW)
    assert stored.startswith("$argon2id$")


def test_limits_window():
    clock = Clock()
    limits = Limits(clock)
    limits.hit("k", 2, 60)
    limits.hit("k", 2, 60)
    with pytest.raises(Limited) as err:
        limits.hit("k", 2, 60)
    assert 59 <= err.value.retry_after <= 60
    clock.t += 61
    limits.hit("k", 2, 60)


def test_many_addresses_do_not_open_a_key_that_is_at_its_limit(monkeypatch):
    monkeypatch.setattr(limits_module, "MOST_KEYS", 100)
    monkeypatch.setattr(limits_module, "KEEP_KEYS", 50)
    clock = Clock()
    limits = Limits(clock)
    for _ in range(3):
        limits.hit("closed", 3, 60)
    for n in range(1000):
        limits.hit(f"visitor-{n}", 3, 60)
    assert len(limits._seen) <= 101
    with pytest.raises(Limited):
        limits.hit("closed", 3, 60)
    with pytest.raises(Limited):  # the newest of them are kept too
        for _ in range(3):
            limits.hit("visitor-999", 3, 60)


def test_many_single_attempts_do_not_open_a_key_near_or_at_its_limit(monkeypatch):
    """Keys that are full after one attempt do not push out one that took many."""
    monkeypatch.setattr(limits_module, "MOST_KEYS", 100)
    monkeypatch.setattr(limits_module, "KEEP_KEYS", 50)
    limits = Limits(Clock())
    for _ in range(20):
        limits.hit("full", 20, 900)
    for _ in range(19):
        limits.hit("nearly", 20, 900)
    for n in range(1000):
        limits.hit(f"single-{n}", 1, 900)
    with pytest.raises(Limited):
        limits.hit("full", 20, 900)
    limits.hit("nearly", 20, 900)
    with pytest.raises(Limited):
        limits.hit("nearly", 20, 900)


def test_a_visitor_over_the_limit_adds_no_addresses(env):
    accounts, box, clock, app = env
    c = client(app)
    codes = [post(c, "resend", {"email": f"a{n}@example.com"}).status_code for n in range(30)]
    assert codes == [200] * 10 + [429] * 20
    assert sum(key.startswith("resend:") for key in accounts.limits._seen) == 10


def test_keys_whose_window_is_over_go_first(monkeypatch):
    monkeypatch.setattr(limits_module, "MOST_KEYS", 100)
    monkeypatch.setattr(limits_module, "KEEP_KEYS", 50)
    clock = Clock()
    limits = Limits(clock)
    for n in range(90):
        limits.hit(f"short-{n}", 1, 60)
    clock.t += 30
    for n in range(10):
        limits.hit(f"long-{n}", 5, 3600)
    clock.t += 31  # the short windows are over
    limits.hit("one more", 1, 60)
    assert set(limits._seen) == {f"long-{n}" for n in range(10)} | {"one more"}


@pytest.mark.parametrize(
    ("host", "counted"),
    [
        ("203.0.113.7", "203.0.113.7"),
        ("::ffff:203.0.113.7", "203.0.113.7"),
        ("2001:db8:1:2:aaaa::1", "2001:db8:1:2::/64"),
        ("2001:db8:1:2:bbbb::9", "2001:db8:1:2::/64"),
        ("2001:db8:1:3::1", "2001:db8:1:3::/64"),
        ("fe80::1%eth0", "fe80::/64"),
        ("unknown", "unknown"),
    ],
)
def test_a_visitor_is_counted_by_address_or_ipv6_network(host, counted):
    assert visitor(host) == counted


def test_the_website_counts_an_ipv6_network_as_one_visitor(env):
    accounts, box, clock, app = env
    codes = []
    for n in range(11):
        c = TestClient(app, base_url=SITE, client=(f"2001:db8::{n + 1:x}", 50000))
        body = {"email": f"a{n}@example.com", "password": PW}
        codes.append(post(c, "register", body).status_code)
    assert codes == [200] * 10 + [429]


def test_key_file_is_made_once(tmp_path):
    key = load_key(tmp_path / "k" / "secret.key")
    assert len(key) == 32 and load_key(tmp_path / "k" / "secret.key") == key
    box = Box(key)
    assert box.open(box.seal("x")) == "x" and repr(box) == "Box(***)"


def test_site_config_and_secrets_not_in_repr(tmp_path):
    env = {
        "BLACKBOX_SITE_URL": "https://site.example/",
        "BLACKBOX_SITE_HOME": str(tmp_path),
        "BLACKBOX_SMTP_HOST": "smtp.example",
        "BLACKBOX_SMTP_PASSWORD": "hunter2-secret",
        "BLACKBOX_SMTP_FROM": "Trade Blackbox <no-reply@site.example>",
    }
    cfg = load_site_config(env)
    assert cfg.url == "https://site.example" and cfg.db_path == tmp_path / "app.db"
    assert "hunter2-secret" not in repr(cfg)
    mailer = SmtpMailer("smtp.example", 587, "u", "hunter2-secret", "a@site.example")
    assert "hunter2-secret" not in repr(mailer)
    from blackbox.config import ConfigError

    with pytest.raises(ConfigError):
        load_site_config({"BLACKBOX_SITE_URL": "http://site.example"})
    with pytest.raises(ConfigError):
        load_site_config({"BLACKBOX_SMTP_HOST": "smtp.example"})


@pytest.mark.parametrize(
    ("host", "allowed"),
    [
        ("host.docker.internal", True),
        ("localhost", True),
        ("127.0.0.1", True),
        ("172.30.77.1", True),
        ("10.1.2.3", True),
        ("192.168.0.5", True),
        ("::1", True),
        ("smtp.example", False),  # a name could point anywhere: not looked up
        ("203.0.113.7", False),
        ("8.8.8.8", False),
        ("169.254.1.1", False),
    ],
)
def test_mail_without_encryption_only_to_this_server_or_a_private_network(host, allowed):
    from blackbox.config import ConfigError

    env = {
        "BLACKBOX_SMTP_HOST": host,
        "BLACKBOX_SMTP_PORT": "25",
        "BLACKBOX_SMTP_SECURITY": "none",
        "BLACKBOX_SMTP_FROM": "a@site.example",
    }
    if allowed:
        assert load_site_config(env).smtp_security == "none"
    else:
        with pytest.raises(ConfigError, match="private network"):
            load_site_config(env)


def test_mail_security_defaults_by_port_and_rejects_other_words():
    from blackbox.config import ConfigError

    base = {"BLACKBOX_SMTP_HOST": "smtp.example", "BLACKBOX_SMTP_FROM": "a@site.example"}
    assert load_site_config(base).smtp_security == "starttls"
    assert load_site_config({**base, "BLACKBOX_SMTP_PORT": "465"}).smtp_security == "tls"
    env = {**base, "BLACKBOX_SMTP_PORT": "2525", "BLACKBOX_SMTP_SECURITY": "TLS"}
    assert load_site_config(env).smtp_security == "tls"
    with pytest.raises(ConfigError, match="tls, starttls or none"):
        load_site_config({**base, "BLACKBOX_SMTP_SECURITY": "ssl"})


@pytest.mark.parametrize(
    ("security", "port", "calls"),
    [
        ("none", 25, ["SMTP", "login", "send"]),
        ("starttls", 587, ["SMTP", "starttls", "login", "send"]),
        ("tls", 465, ["SMTP_SSL", "login", "send"]),
        (None, 465, ["SMTP_SSL", "login", "send"]),
        (None, 587, ["SMTP", "starttls", "login", "send"]),
    ],
)
def test_smtp_mailer_encrypts_as_set(monkeypatch, security, port, calls):
    import smtplib

    seen: list[str] = []

    class Fake:
        def __init__(self, kind):
            seen.append(kind)

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def starttls(self, context=None):
            seen.append("starttls")

        def login(self, user, password):
            seen.append("login")

        def send_message(self, msg):
            seen.append("send")

    monkeypatch.setattr(smtplib, "SMTP", lambda *a, **k: Fake("SMTP"))
    monkeypatch.setattr(smtplib, "SMTP_SSL", lambda *a, **k: Fake("SMTP_SSL"))
    mailer = SmtpMailer("127.0.0.1", port, "u", "pw", "a@site.example", security=security)
    mailer.send("b@site.example", "Subject", "Body")
    assert seen == calls


def test_schema_is_versioned(tmp_path):
    from blackbox.site.store import STEPS

    store = Store(tmp_path / "app.db")
    assert store.one("PRAGMA user_version")[0] == len(STEPS) == 7
    store.close()
    again = Store(tmp_path / "app.db")  # opening again changes nothing
    assert again.one("PRAGMA user_version")[0] == len(STEPS)
    again.close()


def test_sign_in_and_reset_still_look_up_an_address_made_under_the_earlier_rule():
    from blackbox.site.accounts import normal_email

    with pytest.raises(AccountError):
        normal_email("a,b@x.com")
    assert normal_email("a,b@x.com", new=False) == "a,b@x.com"
    with pytest.raises(AccountError):
        normal_email("not-an-address", new=False)
