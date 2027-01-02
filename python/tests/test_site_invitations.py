"""The beta by invitation (D211): who may connect a key, and the operator's commands.

The supervisor here has real places: the limit is its own, and all requests run on one event loop,
as in the service.
"""

# ruff: noqa: F811 (the fixture `env` of test_site_keys, imported so that pytest finds it here)

from __future__ import annotations

import asyncio
import json
import sqlite3
import threading

import pytest

pytest.importorskip("starlette")
pytest.importorskip("argon2")
pytest.importorskip("nacl")

from test_site_keys import GOOD, connect, env, post, trader, uid  # noqa: E402, F401
from test_site_users import fresh, mails_to, users  # noqa: E402

from blackbox import __main__ as cli  # noqa: E402
from blackbox.site import mail  # noqa: E402
from blackbox.site.store import STEPS, Store, _script  # noqa: E402
from blackbox.site.supervisor import SupervisorDown  # noqa: E402
from blackbox.site.users import Users, UsersError  # noqa: E402

ONLY = "The beta is by invitation."


class Places:
    """The workers of the supervisor, as far as its places go."""

    def __init__(self, most: int) -> None:
        self.max_workers = most
        self.on: set[int] = set()

    async def restart(self, user_id: int) -> None:
        self.on.add(user_id)

    async def stop(self, user_id: int) -> None:
        self.on.discard(user_id)

    def running(self) -> int:
        return len(self.on)

    def describe(self, user_id: int) -> dict | None:
        return {"state": "running", "since_ms": 1} if user_id in self.on else None


@pytest.fixture
def site(env):
    """`env` with two places and one event loop for every request."""
    loop = asyncio.new_event_loop()
    thread = threading.Thread(target=loop.run_forever, daemon=True)
    thread.start()
    env["supervisor"].workers = env["places"] = Places(2)
    direct = env["direct"]

    def ask(request: dict) -> dict:
        direct.asked.append(request)
        handled = env["supervisor"].handle(json.loads(json.dumps(request)))
        return asyncio.run_coroutine_threadsafe(handled, loop).result(20)

    direct.ask = ask
    yield env
    loop.call_soon_threadsafe(loop.stop)
    thread.join(10)
    loop.close()


def traders(e, names: str) -> list:
    return [trader(e, f"{n}@example.com") for n in names]


def number(e, name: str) -> int:
    return uid(e, f"{name}@example.com")


def nothing_left(e, name: str) -> bool:
    """No key, no worker and no note of a key on its way."""
    n, store = number(e, name), e["accounts"].store
    rows = [
        store.one(f"SELECT 1 FROM {table} WHERE user_id = ?", n)
        for table in ("api_keys", "key_changes")
    ]
    return not e["supervisor"].has(n) and n not in e["places"].on and rows == [None, None]


def during_the_check(e, action) -> None:
    """`action` runs once, after the site asked for the place and before it stores the key."""
    real, done = e["direct"].ask, []

    def ask(request):
        answer = real(request)
        if request["op"] == "put" and not done:
            done.append(1)
            action()
        return answer

    e["direct"].ask = ask


def at_once(e, *clients) -> list[int]:
    """Connect them so that each one is being checked before the first one is stored."""
    real, seen, all_in = e["supervisor"].check, [], asyncio.Event()

    async def together(env_, key):
        seen.append(1)
        if len(seen) == len(clients):
            all_in.set()
        await asyncio.wait_for(all_in.wait(), 10)
        return await real(env_, key)

    e["supervisor"].check = together
    answers: dict[int, int] = {}

    def go(i, client):
        answers[i] = connect(client).status_code

    threads = [threading.Thread(target=go, args=x) for x in enumerate(clients)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(20)
    e["supervisor"].check = real
    return [answers[i] for i in range(len(clients))]


# ---- connecting a key while the beta is by invitation


def test_without_an_invitation_the_key_goes_nowhere(site):
    (a,) = traders(site, "a")
    users(site).set_invite_only("on")
    site["direct"].asked.clear()
    r = connect(a)
    assert r.status_code == 403 and r.json()["error"] == ONLY
    assert site["direct"].asked == [] and nothing_left(site, "a")
    assert a.get("/api/key").json()["waiting"] is None


def test_an_invitation_outlives_the_key(site):
    a, b = traders(site, "ab")
    tools = users(site)
    tools.set_invite_only("on")
    assert "is invited; the mail went to a@example.com" in tools.invite(number(site, "a"))
    assert "place is ready" in mails_to(site, "a@example.com")[-1][1]
    assert a.get("/api/key").json()["waiting"]["invited"] is True
    for _ in range(2):
        assert connect(a).status_code == 200
        assert post(a, "key/disconnect").status_code == 200
        assert a.get("/api/key").json()["waiting"]["invited"] is True
    assert connect(b).json()["error"] == ONLY


def test_who_is_connected_stays_and_may_change_the_key(site):
    a, b = traders(site, "ab")
    assert connect(a).status_code == 200
    assert "on: only an invited" in users(site).set_invite_only("on")
    assert a.get("/api/key").json()["key"] is not None and site["places"].on == {number(site, "a")}
    assert post(a, "key/disconnect").status_code == 200
    assert connect(b).status_code == 403
    assert connect(a).status_code == 200


def test_an_invitation_withdrawn_during_the_check(site):
    (a,) = traders(site, "a")
    tools, ida = users(site), number(site, "a")
    tools.set_invite_only("on")
    tools.invite(ida)
    during_the_check(site, lambda: tools.uninvite(ida))
    r = connect(a)
    assert r.status_code == 403 and r.json()["error"] == ONLY
    assert nothing_left(site, "a")


def test_the_setting_turned_on_during_the_check(site):
    (a,) = traders(site, "a")
    during_the_check(site, lambda: users(site).set_invite_only("on"))
    assert connect(a).status_code == 403
    assert nothing_left(site, "a")


def test_a_key_that_cannot_be_given_back_now_goes_later(site):
    (a,) = traders(site, "a")
    real = site["direct"].ask
    during_the_check(site, lambda: users(site).set_invite_only("on"))
    inner = site["direct"].ask

    def ask(request):
        return {"ok": False} if request["op"] == "drop" else inner(request)

    site["direct"].ask = ask
    assert connect(a).status_code == 403
    assert site["supervisor"].has(number(site, "a"))
    site["direct"].ask = real
    site["keys"].take_back()
    assert nothing_left(site, "a")


# ---- two at the same moment


def test_two_at_once_leave_the_promised_place(site):
    a, b, c = traders(site, "abc")
    users(site).invite(number(site, "c"))
    answers = at_once(site, a, b)
    assert sorted(answers) == [200, 409]
    late, name = (a, "a") if answers[0] == 409 else (b, "b")
    assert nothing_left(site, name)
    assert late.get("/api/key").json()["waiting"]["position"] == 1
    assert connect(c).status_code == 200
    assert len(site["places"].on) == 2


def test_two_at_once_for_the_last_place(site):
    site["places"].max_workers = 1
    a, b = traders(site, "ab")
    answers = at_once(site, a, b)
    assert sorted(answers) == [200, 409]
    late, name = (a, "a") if answers[0] == 409 else (b, "b")
    assert nothing_left(site, name)
    assert late.get("/api/key").json()["waiting"]["position"] == 1


def test_two_invited_at_once_for_the_last_place(site):
    a, b = traders(site, "ab")
    tools = users(site)
    tools.set_invite_only("on")
    tools.invite(number(site, "a"))
    tools.invite(number(site, "b"))
    site["places"].max_workers = 1  # the operator took a place away
    assert "more places are promised" in tools.set_invite_only(None)
    answers = at_once(site, a, b)
    assert sorted(answers) == [200, 409]
    late, name = (a, "a") if answers[0] == 409 else (b, "b")
    assert nothing_left(site, name)
    assert late.get("/api/key").json()["waiting"]["invited"] is True  # the invitation is kept
    store = site["accounts"].store
    assert store.one("SELECT COUNT(*) AS n FROM waitlist WHERE invited_ms IS NULL")["n"] == 0


def test_a_place_promised_during_the_check(site):
    a, b, c = traders(site, "abc")
    assert connect(a).status_code == 200
    real, done = site["supervisor"].check, []

    async def check(env_, key):  # the supervisor counts no key of b yet
        if not done:
            done.append(1)
            places = {"ok": True, "keys": 1, "max": 2}
            tools = Users(site["accounts"], type("S", (), {"ask": lambda _s, _r: places})())
            tools.invite(number(site, "c"))
        return await real(env_, key)

    site["supervisor"].check = check
    r = connect(b)
    assert r.status_code == 409 and "number 1 on the waiting list" in r.json()["error"]
    assert nothing_left(site, "b")
    assert connect(c).status_code == 200


# ---- the commands


def test_invite_twice_sends_one_mail(site):
    traders(site, "a")
    ida = number(site, "a")
    users(site).invite(ida)
    sent = len(mails_to(site, "a@example.com"))
    assert users(site).invite(ida) == f"account {ida} is invited already; no second mail was sent"
    assert len(mails_to(site, "a@example.com")) == sent


def test_invite_refuses_with_a_reason(site):
    a, _b, _c, _d = traders(site, "abcd")
    post(fresh(site), "register", {"email": "e@example.com", "password": "lantern copper meadow"})
    tools = users(site)
    with pytest.raises(UsersError, match="no account 99"):
        tools.invite(99)
    tools.block(number(site, "b"))
    with pytest.raises(UsersError, match="is blocked"):
        tools.invite(number(site, "b"))
    with pytest.raises(UsersError, match="not confirmed"):
        tools.invite(number(site, "e"))

    class Down:
        def ask(self, _request):
            raise SupervisorDown

    with pytest.raises(UsersError, match="does not answer"):
        Users(site["accounts"], Down()).invite(number(site, "c"))
    assert connect(a).status_code == 200
    tools.invite(number(site, "c"))
    with pytest.raises(UsersError, match=r"2 places, 1 keys, 1 promised\): nothing was changed"):
        tools.invite(number(site, "d"))
    assert mails_to(site, "d@example.com")[-1][1] != mails_to(site, "c@example.com")[-1][1]
    with pytest.raises(UsersError, match="takes no keys"):
        Users(site["accounts"], site["direct"], keys_on=False).invite(number(site, "d"))
    # a connected account has its place: nothing to refuse and nothing to tell
    assert "has a key connected" in tools.invite(number(site, "a"))


def test_uninvite(site):
    a, b = traders(site, "ab")
    tools = users(site)
    for wrong, why in ((99, "no account"), (number(site, "a"), "is not invited")):
        with pytest.raises(UsersError, match=why):
            tools.uninvite(wrong)
    tools.invite(number(site, "a"))
    tools.invite(number(site, "b"))
    assert connect(a).status_code == 200
    with pytest.raises(UsersError, match=f"`block {number(site, 'a')}`"):
        tools.uninvite(number(site, "a"))
    assert site["supervisor"].has(number(site, "a"))
    assert "withdrawn" in tools.uninvite(number(site, "b"))
    assert b.get("/api/key").json()["waiting"] is None
    # invited anew: that is a new invitation, with a mail
    sent = len(mails_to(site, "b@example.com"))
    tools.invite(number(site, "b"))
    assert len(mails_to(site, "b@example.com")) == sent + 1


def test_a_mail_that_fails_keeps_the_invitation_and_goes_out_the_next_time(site, monkeypatch):
    a, b = traders(site, "ab")
    site["places"].max_workers = 0
    assert connect(b).status_code == 409
    site["places"].max_workers = 2
    tools, box = users(site), site["box"]

    def broken(*_a):
        raise OSError

    with monkeypatch.context() as m:
        m.setattr(box, "send", broken)
        assert "could not be sent" in tools.invite(number(site, "a"))
        assert f"run `invite {number(site, 'b')}`" in tools.admit(1)
    for client, name in ((a, "a"), (b, "b")):
        assert client.get("/api/key").json()["waiting"]["invited"] is True
        before = len(mails_to(site, f"{name}@example.com"))
        assert "the mail went to" in tools.invite(number(site, name))
        assert len(mails_to(site, f"{name}@example.com")) == before + 1


def test_the_list_tells_the_invited_the_asking_and_the_setting(site):
    _a, b, c = traders(site, "abc")
    tools = users(site)
    tools.invite(number(site, "a"))
    assert connect(b).status_code == 200 and connect(c).status_code == 409
    table = tools.table()
    assert "  invited  " in table and "asked for a place, #1" in table
    assert "1 keys of 2 places, 1 recording, 1 promised, 1 asked for a place" in table
    assert "invite-only is off" in table and GOOD not in table
    tools.set_invite_only("on")
    assert "invite-only is on" in tools.table()


def test_a_block_ends_the_invitation(site):
    traders(site, "a")
    tools, ida = users(site), number(site, "a")
    tools.set_invite_only("on")
    tools.invite(ida)
    tools.block(ida)
    assert "0 promised" in tools.summary()
    assert f"invite {ida}" in tools.unblock(ida)
    assert "0 promised" in tools.summary()


def test_the_commands(env, tmp_path, monkeypatch, capsys):
    trader(env, "a@example.com")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("BLACKBOX_SITE_HOME", str(tmp_path))
    monkeypatch.delenv("BLACKBOX_KEYS", raising=False)
    sent = []
    monkeypatch.setattr(mail.FolderMailer, "send", lambda _s, *m: sent.append(m))

    def run(*args: str) -> tuple[int, str, str]:
        code = cli.main(["users", *args])
        out = capsys.readouterr()
        return code, out.out, out.err

    assert "invite-only is off" in run("invite-only")[1]
    assert "invite-only is on" in run("invite-only", "on")[1]
    assert "invite-only is on" in run("invite-only")[1]  # kept in the database
    assert connect(trader(env, "b@example.com")).status_code == 403  # the site sees it at once
    assert "invite-only is off" in run("invite-only", "off")[1]
    code, _out, err = run("invite", "1")
    assert code == 1 and "takes no keys" in err
    for args in (("invite", "99"), ("uninvite", "99"), ("uninvite", "1")):
        code, out, err = run(*args)
        assert code == 1 and out == "" and err
    for args in (("invite-only", "yes"), ("invite",), ("invite", "a@example.com"), ("uninvite",)):
        with pytest.raises(SystemExit) as exc:
            run(*args)
        assert exc.value.code == 2
    assert sent == []


# ---- the database


def old_db(path, steps: int = 7) -> sqlite3.Connection:
    """An `app.db` as 0.4.27 left it: 1 has a key, 2 was invited, 3 and 4 wait, 5 did nothing."""
    db = sqlite3.connect(path, isolation_level=None)
    for step in STEPS[:steps]:
        _script(db, step)
    db.execute(f"PRAGMA user_version = {steps}")
    for n in range(1, 6):
        db.execute(
            "INSERT INTO users (id, email, pw_hash, created_ms, confirmed_ms) VALUES (?,?,'h',1,2)",
            (n, f"{n}@example.com"),
        )
    db.execute("INSERT INTO api_keys VALUES (1, 'sandbox', 'fp_test_...a1b2', 10)")
    db.execute("INSERT INTO waitlist VALUES (2, 20, 25), (3, 30, NULL), (4, 40, NULL)")
    return db


def states(store: Store) -> list[str]:
    from types import SimpleNamespace

    tools = Users(SimpleNamespace(store=store), None, keys_on=False)
    return [r["state"] for r in tools.rows()]


def test_a_database_of_0_4_27(tmp_path):
    old_db(tmp_path / "app.db").close()
    store = Store(tmp_path / "app.db")
    assert states(store) == [
        "key sandbox",
        "invited",
        "asked for a place, #1",
        "asked for a place, #2",
        "no key",
    ]
    rows = [tuple(r) for r in store.all("SELECT * FROM invitations ORDER BY user_id")]
    assert rows == [(1, 10, None, 0), (2, 25, 25, 1)]
    assert store.all("SELECT * FROM settings") == []
    store.close()


def test_what_an_older_release_wrote_meanwhile_counts(tmp_path):
    old_db(tmp_path / "app.db").close()
    store = Store(tmp_path / "app.db")
    with store.tx() as db:
        db.execute("INSERT INTO settings VALUES ('invite_only', 'on')")
    store.close()
    db = sqlite3.connect(tmp_path / "app.db", isolation_level=None)  # the older release
    db.execute("UPDATE waitlist SET invited_ms = 50 WHERE user_id = 3")
    db.execute("INSERT INTO api_keys VALUES (5, 'sandbox', 'fp_test_...c3d4', 60)")
    db.close()
    store = Store(tmp_path / "app.db")
    with store.tx() as db:
        db.execute("DELETE FROM api_keys")
    assert states(store) == ["invited"] * 3 + ["asked for a place, #1", "invited"]
    store.close()
