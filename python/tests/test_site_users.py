"""The small beta (H5a, D112): the waiting list, the operator's mail and `blackbox users`.

Every action of the command is tried on a second account too: it changes only the one it names.
"""

# ruff: noqa: F811 (the fixture `env` of test_site_keys, imported so that pytest finds it here)

from __future__ import annotations

import asyncio

import pytest

pytest.importorskip("starlette")
pytest.importorskip("argon2")
pytest.importorskip("nacl")

from test_site_keys import GOOD, PW, connect, env, post, trader, uid  # noqa: E402, F401
from test_workers import make, put, settle  # noqa: E402

from blackbox import __main__ as cli  # noqa: E402
from blackbox.site.users import Users, UsersError  # noqa: E402

OWNER = "owner@example.com"


def full_when(e, state: dict) -> None:
    """The supervisor answers `full` to a new key while state["full"] is true."""
    real = e["supervisor"].handle

    async def handle(request):
        if request.get("op") == "put" and state["full"]:
            return {"ok": False, "reason": "full"}
        return await real(request)

    e["supervisor"].handle = handle


def users(e) -> Users:
    return Users(e["accounts"], e["direct"])


def mails_to(e, address: str) -> list[tuple[str, str, str]]:
    return [m for m in e["box"].sent if m[0] == address]


# ---- the operator's mail


def test_the_owner_is_told_of_a_new_account_once(env):
    env["accounts"].owner_email = OWNER
    c = trader(env, "a@example.com")
    told = mails_to(env, OWNER)
    assert len(told) == 1 and "a new account" in told[0][1]
    assert "a@example.com" in told[0][2] and "Confirmed accounts: 1" in told[0][2]
    # a sign-in later is no new account
    post(c, "signout")
    post(c, "signin", {"email": "a@example.com", "password": PW})
    assert len(mails_to(env, OWNER)) == 1


def test_without_an_owner_address_nothing_is_sent_to_an_owner(env):
    trader(env, "a@example.com")
    assert all("Trade Blackbox: " not in subject for _to, subject, _b in env["box"].sent)


# ---- the waiting list


def test_a_full_server_puts_the_trader_on_the_waiting_list(env):
    env["accounts"].owner_email = OWNER
    state = {"full": True}
    full_when(env, state)
    a, b = trader(env, "a@example.com"), trader(env, "b@example.com")
    r = connect(a)
    assert r.status_code == 409 and "number 1 on the waiting list" in r.json()["error"]
    assert connect(a).status_code == 409  # again: the same place, the owner told once
    r = connect(b)
    assert r.status_code == 409 and "number 2" in r.json()["error"]
    assert a.get("/api/key").json()["waiting"]["position"] == 1
    assert b.get("/api/key").json()["waiting"]["position"] == 2
    joined = [m for m in mails_to(env, OWNER) if "waiting list" in m[1]]
    assert len(joined) == 2
    # a place frees up: still nobody jumps the queue, the second waits for the first
    state["full"] = False
    assert connect(b).status_code == 409
    assert b.get("/api/key").json()["key"] is None
    # the first one of the list is first: it may take the place
    assert connect(a).status_code == 200
    assert a.get("/api/key").json()["waiting"] is None
    assert b.get("/api/key").json()["waiting"]["position"] == 1


def test_an_invited_trader_takes_the_place(env):
    state = {"full": True}
    full_when(env, state)
    a, b, c = (trader(env, f"{n}@example.com") for n in "abc")
    for t in (a, b, c):
        assert connect(t).status_code == 409
    assert users(env).admit(1) == f"invited 1: {uid(env, 'a@example.com')}"
    invitation = mails_to(env, "a@example.com")[-1]
    assert "place is ready" in invitation[1] and "/app#connection" in invitation[2]
    assert a.get("/api/key").json()["waiting"] == {
        "joined_ms": a.get("/api/key").json()["waiting"]["joined_ms"],
        "invited": True,
        "position": None,
    }
    assert b.get("/api/key").json()["waiting"]["position"] == 1  # moved up, not invited
    # invited, but the server is still full: the place is kept, no number
    r = connect(a)
    assert r.status_code == 409 and "no more keys" in r.json()["error"]
    state["full"] = False
    assert connect(c).status_code == 409  # c is behind b
    assert connect(a).status_code == 200
    assert env["accounts"].store.one("SELECT COUNT(*) AS n FROM waitlist")["n"] == 2


def test_admit_with_nobody_waiting(env):
    assert users(env).admit(3) == "nobody is waiting"
    with pytest.raises(UsersError):
        users(env).admit(0)


# ---- block, unblock, delete


def test_block_ends_the_sessions_and_drops_the_key(env):
    a, b = trader(env, "a@example.com"), trader(env, "b@example.com")
    assert connect(a).status_code == 200 and connect(b).status_code == 200
    ida = uid(env, "a@example.com")
    assert users(env).block(ida) == f"account {ida} blocked; its key was dropped"
    assert a.get("/api/key").status_code == 401
    r = post(a, "signin", {"email": "a@example.com", "password": PW})
    assert r.status_code == 403 and "blocked" in r.json()["error"]
    assert not env["supervisor"].has(ida)
    # the other account is untouched
    assert b.get("/api/key").json()["key"]["env"] == "sandbox"
    assert env["supervisor"].has(uid(env, "b@example.com"))
    assert users(env).block(ida) == f"account {ida} is blocked already"
    assert "unblocked" in users(env).unblock(ida)
    assert post(a, "signin", {"email": "a@example.com", "password": PW}).status_code == 200


def test_delete_needs_the_accounts_own_address(env):
    a, b = trader(env, "a@example.com"), trader(env, "b@example.com")
    assert connect(a).status_code == 200
    ida = uid(env, "a@example.com")
    with pytest.raises(UsersError, match="another address"):
        users(env).remove(ida, "b@example.com")
    assert env["supervisor"].has(ida)
    with pytest.raises(UsersError, match="no account"):
        users(env).remove(9999, "a@example.com")
    assert users(env).remove(ida, " A@example.com ") == f"account {ida} deleted"
    assert env["accounts"].store.one("SELECT 1 FROM users WHERE id = ?", ida) is None
    assert not env["supervisor"].has(ida)
    assert "deleted" in mails_to(env, "a@example.com")[-1][1]
    assert a.get("/api/key").status_code == 401
    assert b.get("/api/key").status_code == 200


def test_nothing_changes_when_the_supervisor_is_down(env):
    a = trader(env, "a@example.com")
    assert connect(a).status_code == 200
    ida = uid(env, "a@example.com")
    env["direct"].down = True
    with pytest.raises(UsersError, match="does not answer"):
        users(env).remove(ida, "a@example.com")
    with pytest.raises(UsersError, match="does not answer"):
        users(env).block(ida)
    env["direct"].down = False
    assert env["accounts"].store.one("SELECT blocked_ms FROM users WHERE id = ?", ida)[0] is None
    assert a.get("/api/key").json()["key"] is not None


def test_the_list_shows_each_state_and_no_key(env):
    state = {"full": False}
    full_when(env, state)
    a, b, c = (trader(env, f"{n}@example.com") for n in "abc")
    assert connect(a).status_code == 200
    state["full"] = True
    assert connect(b).status_code == 409
    users(env).block(uid(env, "c@example.com"))
    post(fresh(env), "register", {"email": "d@example.com", "password": PW})
    table = users(env).table()
    assert "key sandbox" in table and "asked for a place, #1" in table
    assert "blocked" in table and "unconfirmed" in table
    assert GOOD not in table and GOOD[-6:] not in table
    assert "4 accounts, 1 keys, 0 promised, 1 asked for a place\ninvite-only is off" in table


def fresh(e):
    from starlette.testclient import TestClient
    from test_site_keys import SITE

    return TestClient(e["app"], base_url=SITE)


# ---- the supervisor erases a deleted trader, by its control socket only


def test_erase_stops_the_worker_and_removes_the_key_and_folders(tmp_path):
    async def go():
        sup, workers, launcher, log, _ = make(tmp_path, inputs_dir=tmp_path / "inputs")
        assert await sup.handle(put(sup, 7)) == {"ok": True}
        assert await sup.handle(put(sup, 8)) == {"ok": True}
        await settle()
        for n in (7, 8):
            (workers.folder(n) / "events_2026-12-21.jsonl").write_text("{}\n")
            (tmp_path / "inputs" / str(n)).mkdir(parents=True, exist_ok=True)
        assert (await sup.handle({"op": "ping"}))["max"] == workers.max_workers
        # the website's socket has no erase
        assert (await sup.handle({"op": "erase", "uid": 7}))["ok"] is False
        assert (await sup.control({"op": "erase", "uid": "7"}))["ok"] is False
        answer = await sup.control({"op": "erase", "uid": 7})
        assert answer == {"ok": True, "removed": ["key", "traders", "inputs"]}
        assert not workers.folder(7).exists() and not (tmp_path / "inputs" / "7").exists()
        assert not sup.has(7) and 7 not in workers.workers
        assert launcher.handles[0].terminated
        # the other trader goes on
        assert sup.has(8) and workers.folder(8).exists() and 8 in workers.workers
        assert (await sup.control({"op": "erase", "uid": 7}))["removed"] == []
        await workers.stop_all()

    asyncio.run(go())


# ---- the command


def test_the_command_lists_and_refuses_with_a_reason(env, tmp_path, monkeypatch, capsys):
    trader(env, "a@example.com")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("BLACKBOX_SITE_HOME", str(tmp_path))
    monkeypatch.delenv("BLACKBOX_KEYS", raising=False)
    assert cli.main(["users", "list"]) == 0
    out = capsys.readouterr().out
    assert "a@example.com" in out and "no key" in out
    assert cli.main(["users", "delete", "1", "b@example.com"]) == 1
    assert "another address" in capsys.readouterr().err
    monkeypatch.setenv("BLACKBOX_SITE_HOME", str(tmp_path / "none"))
    assert cli.main(["users", "list"]) == 2


def test_an_app_db_of_the_last_release_gains_the_new_step(tmp_path):
    import sqlite3

    from blackbox.site.store import STEPS, Store, _script

    db = sqlite3.connect(tmp_path / "app.db", isolation_level=None)
    for step in STEPS[:2]:
        _script(db, step)
    db.execute("PRAGMA user_version = 2")
    db.execute(
        "INSERT INTO users (email, pw_hash, created_ms, confirmed_ms) VALUES ('a@x.com', 'h', 1, 2)"
    )
    db.close()
    store = Store(tmp_path / "app.db")
    assert store.one("PRAGMA user_version")[0] == len(STEPS)
    assert store.one("SELECT blocked_ms FROM users WHERE email = 'a@x.com'")[0] is None
    assert store.all("SELECT * FROM waitlist") == []
    assert store.one("SELECT deletion_ms FROM users WHERE email = 'a@x.com'")[0] is None
    assert store.all("SELECT * FROM feedback") == []
    store.close()
