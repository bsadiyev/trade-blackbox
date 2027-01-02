"""The website and the supervisor when two things happen at once, or one does not answer: no account
gets another's number, no key stays without its trader knowing, no worker is left unread."""

# ruff: noqa: F811 (the fixture `env` of test_site_keys, imported so that pytest finds it here)

from __future__ import annotations

import asyncio
import os
import subprocess
import sys
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

pytest.importorskip("starlette")
pytest.importorskip("argon2")
pytest.importorskip("nacl")

from starlette.testclient import TestClient  # noqa: E402
from test_site_keys import (  # noqa: E402, F401
    BAD,
    GOOD,
    NOTICE_VERSION,
    PW,
    SITE,
    connect,
    env,
    post,
    second_step_on,
    trader,
    uid,
)
from test_site_users import users  # noqa: E402
from test_workers import make, put, settle  # noqa: E402

from blackbox.config import ConfigError  # noqa: E402
from blackbox.site import supervisor as supervisor_module  # noqa: E402
from blackbox.site import totp  # noqa: E402
from blackbox.site import workers as workers_module  # noqa: E402
from blackbox.site.accounts import AccountError  # noqa: E402
from blackbox.site.config import accounts_of, load_site_config  # noqa: E402
from blackbox.site.isolation import PROBES  # noqa: E402
from blackbox.site.passwords import Busy, Hasher  # noqa: E402
from blackbox.site.store import digest  # noqa: E402
from blackbox.site.supervisor import SupervisorDown  # noqa: E402
from blackbox.site.users import Users, UsersError  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]


# ---- accounts


def test_the_number_of_a_deleted_account_is_never_given_again(env):
    trader(env, "a@example.com")
    trader(env, "b@example.com")
    last = uid(env, "b@example.com")
    home = env["tmp"]
    (home / "users" / str(last)).mkdir(parents=True)
    (home / "users" / str(last) / "alerts.toml").write_text("x")
    Users(env["accounts"], env["direct"], home=home).remove(last, "b@example.com")
    assert not (home / "users" / str(last)).exists()
    trader(env, "c@example.com")
    assert uid(env, "c@example.com") == last + 1
    env["accounts"].skip_ids(40)
    env["accounts"].skip_ids(3)
    trader(env, "d@example.com")
    assert uid(env, "d@example.com") == 41


def test_the_site_starts_above_the_folders_that_are_there(tmp_path):
    (tmp_path / "data" / "traders" / "17").mkdir(parents=True)
    (tmp_path / "data" / "traders" / "lost+found").mkdir()
    cfg = load_site_config(
        {"BLACKBOX_SITE_HOME": str(tmp_path / "site"), "FP_DATA_DIR": str(tmp_path / "data")}
    )
    accounts = accounts_of(cfg, background=False, status=lambda _m: None)
    assert accounts.store.one("SELECT last FROM ids")[0] == 17
    accounts.store.close()


def test_a_missing_secret_key_is_not_replaced_when_accounts_need_it(tmp_path):
    cfg = load_site_config(
        {"BLACKBOX_SITE_HOME": str(tmp_path / "site"), "FP_DATA_DIR": str(tmp_path / "data")}
    )
    accounts = accounts_of(cfg, background=False, status=lambda _m: None)
    with accounts.store.tx() as db:
        db.execute("INSERT INTO users (email, pw_hash, created_ms) VALUES ('a@x.com', 'h', 1)")
    accounts.store.close()
    cfg.key_path.unlink()
    accounts = accounts_of(cfg, background=False, status=lambda _m: None)  # nothing is lost
    with accounts.store.tx() as db:
        db.execute("UPDATE users SET totp_secret = ?", (accounts.box.seal("S"),))
    accounts.store.close()
    cfg.key_path.unlink()
    with pytest.raises(ConfigError, match="missing"):
        accounts_of(cfg, background=False, status=lambda _m: None)
    assert not cfg.key_path.exists()


def test_the_folders_of_the_isolation_check_are_no_accounts(tmp_path):
    for name in ("17", *map(str, PROBES), "123456"):
        (tmp_path / "data" / "traders" / name).mkdir(parents=True)
    cfg = load_site_config(
        {"BLACKBOX_SITE_HOME": str(tmp_path / "site"), "FP_DATA_DIR": str(tmp_path / "data")}
    )
    accounts = accounts_of(cfg, background=False, status=lambda _m: None)
    assert accounts.store.one("SELECT last FROM ids")[0] == 17
    # a count that was taken from them goes back, whoever signed up in between
    with accounts.store.tx() as db:
        db.execute("UPDATE ids SET last = 100000")
        for number in (21, 100000):
            db.execute(
                "INSERT INTO users (id, email, pw_hash, created_ms) VALUES (?, ?, 'h', 1)",
                (number, f"{number}@x.com"),
            )
    accounts.store.close()
    accounts = accounts_of(cfg, background=False, status=lambda _m: None)
    with accounts.store.tx() as db:
        assert [accounts._next_id(db) for _ in range(2)] == [22, 23]
        db.execute("UPDATE ids SET last = ?", (PROBES[0] - 1,))
        with pytest.raises(AccountError):  # never a number of the check
            accounts._next_id(db)
    accounts.store.close()


def test_a_wrong_secret_key_is_told_at_the_start(tmp_path):
    cfg = load_site_config(
        {"BLACKBOX_SITE_HOME": str(tmp_path / "site"), "FP_DATA_DIR": str(tmp_path / "data")}
    )
    accounts = accounts_of(cfg, background=False, status=lambda _m: None)
    with accounts.store.tx() as db:
        for name in "ab":
            db.execute(
                "INSERT INTO users (email, pw_hash, created_ms, totp_secret) VALUES (?,'h',1,?)",
                (f"{name}@x.com", accounts.box.seal("S")),
            )
    accounts.store.close()
    right = cfg.key_path.read_bytes()
    for wrong in (b"k" * 32, b"short"):
        cfg.key_path.write_bytes(wrong)
        with pytest.raises(ConfigError, match="key"):
            accounts_of(cfg, background=False, status=lambda _m: None)
    cfg.key_path.write_bytes(right)
    accounts = accounts_of(cfg, background=False, status=lambda _m: None)
    with accounts.store.tx() as db:  # one damaged account does not close the website to all
        db.execute("UPDATE users SET totp_secret = x'00' WHERE id = 2")
    accounts.store.close()
    said: list[str] = []
    accounts_of(cfg, background=False, status=said.append).store.close()
    assert any(line.endswith("secret.key: 2") for line in said)


def test_a_second_step_that_does_not_open_is_no_crash(env):
    trader(env, "t@example.com")
    accounts = env["accounts"]
    with accounts.store.tx() as db:
        db.execute("UPDATE users SET totp_secret = x'00', totp_pending = x'00'")
        db.execute(
            "INSERT INTO recovery (user_id, code_hash) SELECT id, ? FROM users",
            (digest("0123456789"),),
        )
    assert accounts.totp_uri(SimpleNamespace(user_id=uid(env, "t@example.com"))) is None
    other = TestClient(env["app"], base_url=SITE)
    ticket = post(other, "signin", {"email": "t@example.com", "password": PW}).json()["ticket"]
    r = post(other, "signin/code", {"ticket": ticket, "code": "123456"})
    assert r.status_code == 503 and "recovery code" in r.text
    assert post(other, "signin/code", {"ticket": ticket, "code": "01234-56789"}).status_code == 200


def test_a_failed_commit_leaves_no_transaction_open(env):
    store = env["accounts"].store
    with pytest.raises(Exception, match="FOREIGN KEY"), store.tx() as db:
        db.execute("PRAGMA defer_foreign_keys = ON")
        db.execute("INSERT INTO waitlist (user_id, joined_ms) VALUES (999, 1)")
    assert not store.db.in_transaction
    trader(env, "a@example.com")


def test_only_so_many_passwords_are_checked_at_once(env, monkeypatch):
    hasher = Hasher(time_cost=1, memory_cost=8, parallelism=1)
    monkeypatch.setattr(hasher, "WAIT_S", 0.01)
    for _ in range(hasher.AT_ONCE):
        assert hasher._turns.acquire(blocking=False)
    with pytest.raises(Busy):
        hasher.verify(None, PW)
    c = trader(env, "a@example.com")
    env["accounts"].hasher = hasher
    r = post(c, "signin", {"email": "a@example.com", "password": PW})
    assert r.status_code == 503 and r.headers["Retry-After"] == "5"
    hasher._turns.release()
    assert hasher.verify(hasher.hash(PW), PW)


def test_a_blocked_account_gets_no_link_and_uses_none(env):
    c = trader(env, "a@example.com")
    ida, accounts, box = uid(env, "a@example.com"), env["accounts"], env["box"]
    token = accounts._link(ida, "reset", 60_000)
    users(env).block(ida)
    assert accounts.store.one("SELECT COUNT(*) FROM links WHERE user_id = ?", ida)[0] == 0
    sent = len(box.sent)
    assert post(c, "reset", {"email": "a@example.com"}).json() == {"ok": True}  # as for anyone
    assert len(box.sent) == sent
    assert post(c, "reset/finish", {"token": token, "password": PW + "2"}).status_code == 410
    late = accounts._link(ida, "reset", 60_000)
    assert post(c, "reset/finish", {"token": late, "password": PW + "2"}).status_code == 403


# ---- the second step


def test_two_tabs_turn_the_second_step_on_once(env, monkeypatch):
    c = trader(env, "a@example.com")
    secret = post(c, "second/start").json()["secret"].replace(" ", "")
    code = totp.code_at(secret, int(env["clock"].t // 30))
    real, box, second = totp.check, env["box"], []

    def check(*args):  # the other tab is faster, right after this one looked at its code
        found = real(*args)
        if not second:
            second.append(None)
            second.append(post(c, "second/enable", {"password": PW, "code": code}))
        return found

    monkeypatch.setattr(totp, "check", check)
    first = post(c, "second/enable", {"password": PW, "code": code})
    assert (first.status_code, second[1].status_code) == (409, 200)
    # the codes of the one that worked are the ones that count, and one mail tells of it
    ida = uid(env, "a@example.com")
    assert env["accounts"]._use_recovery(ida, second[1].json()["recovery"][0])
    assert len([m for m in box.sent if m[1] == "The second step is on"]) == 1
    assert post(c, "second/start").status_code == 409


def test_wrong_codes_are_counted_by_account_over_all_sign_ins(env):
    c = trader(env, "a@example.com")
    second_step_on(env, c)
    answers = []
    for _ in range(6):
        ticket = post(c, "signin", {"email": "a@example.com", "password": PW}).json()["ticket"]
        env["accounts"].limits.clear("code-ip:testclient")
        for _ in range(4):
            r = post(c, "signin/code", {"ticket": ticket, "code": "000000"})
            answers.append(r.status_code)
    assert answers == [401] * 20 + [429] * 4


def test_only_plain_digits_make_a_code():
    secret = totp.new_secret()
    code = totp.code_at(secret, 100)
    arabic = "".join(chr(0x0660 + int(d)) for d in code)
    assert totp.check(secret, code, 3000) == 100
    assert totp.check(secret, arabic, 3000) is None


# ---- a key


def test_one_key_at_a_time(env):
    c = trader(env, "a@example.com")
    inside, go_on = threading.Event(), threading.Event()
    real = env["supervisor"].check

    async def slow(env_, key):
        inside.set()
        await asyncio.to_thread(go_on.wait, 10)
        return await real(env_, key)

    env["supervisor"].check = slow
    answers = []
    first = threading.Thread(target=lambda: answers.append(connect(c)))
    first.start()
    assert inside.wait(10)
    other = TestClient(env["app"], base_url=SITE, cookies=c.cookies)
    assert connect(other).status_code == 409
    assert post(other, "key/disconnect").status_code == 409
    go_on.set()
    first.join(20)
    assert answers[0].status_code == 200
    assert post(other, "key/disconnect").status_code == 200
    assert not env["supervisor"].has(uid(env, "a@example.com"))


def test_a_key_whose_answer_was_lost_does_not_stay_behind(env):
    c = trader(env, "a@example.com")
    real = env["direct"].ask

    def lost(request):
        answer = real(request)
        if request["op"] == "put":
            raise SupervisorDown
        return answer

    env["direct"].ask = lost
    assert connect(c).status_code == 503
    assert c.get("/api/key").json()["key"] is None
    assert not env["supervisor"].has(uid(env, "a@example.com"))


def test_a_key_connected_as_the_account_is_blocked_does_not_stay(env):
    c = trader(env, "a@example.com")
    ida, real = uid(env, "a@example.com"), env["direct"].ask

    def ask(request):
        answer = real(request)
        if request["op"] == "put":
            with env["accounts"].store.tx() as db:
                db.execute("UPDATE users SET blocked_ms = 1 WHERE id = ?", (ida,))
        return answer

    env["direct"].ask = ask
    assert connect(c).status_code == 403
    assert not env["supervisor"].has(ida)
    assert env["accounts"].store.one("SELECT 1 FROM api_keys WHERE user_id = ?", ida) is None


def left(env) -> list[int]:
    return [r[0] for r in env["accounts"].store.all("SELECT user_id FROM key_changes")]


def test_a_key_nobody_knows_of_is_taken_back(env):
    c = trader(env, "a@example.com")
    ida, real = uid(env, "a@example.com"), env["direct"].ask

    def ask(request):  # the supervisor takes the key and is gone before its answer
        if request["op"] in ("put", "ping"):
            answer = real(request)
            if request["op"] == "ping":
                return answer
        raise SupervisorDown

    env["direct"].ask = ask
    assert connect(c).status_code == 503
    assert env["supervisor"].has(ida) and left(env) == [ida]
    env["keys"].take_back()  # still gone
    assert env["supervisor"].has(ida) and left(env) == [ida]
    assert post(c, "key/disconnect").status_code == 503
    env["direct"].ask = real
    env["keys"].take_back()
    assert not env["supervisor"].has(ida) and left(env) == []
    # the trader connects again, and nothing takes that key away
    assert connect(c).status_code == 200 and left(env) == []
    env["keys"].take_back()
    assert env["supervisor"].has(ida)


def test_a_website_that_ended_while_connecting_takes_the_key_back(env, monkeypatch):
    c = trader(env, "a@example.com")
    ida = uid(env, "a@example.com")

    def killed(*_a, **_kw):
        raise KeyboardInterrupt

    with monkeypatch.context() as m:
        m.setattr(env["keys"], "_keep", killed)
        session = env["accounts"].session(next(iter(c.cookies.values())))
        with pytest.raises(KeyboardInterrupt):
            env["keys"].connect(session, "sandbox", GOOD, NOTICE_VERSION, True)
    assert env["supervisor"].has(ida) and left(env) == [ida]
    env["keys"].take_back()
    assert not env["supervisor"].has(ida) and left(env) == []


def test_a_key_being_connected_is_not_taken_back(env):
    c = trader(env, "a@example.com")
    ida, real, seen = uid(env, "a@example.com"), env["direct"].ask, []

    def ask(request):
        answer = real(request)
        if request["op"] == "put":
            env["keys"].take_back()
            seen.append(env["supervisor"].has(ida))
        return answer

    env["direct"].ask = ask
    assert connect(c).status_code == 200
    assert seen == [True] and env["supervisor"].has(ida)


def test_a_refused_key_leaves_nothing_to_take_back(env):
    c = trader(env, "a@example.com")
    assert connect(c, BAD).status_code == 400
    assert left(env) == []


@pytest.mark.parametrize("how", ["block", "delete"])
def test_a_key_connected_during_a_block_or_a_deletion_goes_too(env, how):
    """The website connects a key right after the operator's command dropped the one before."""
    c = trader(env, "a@example.com")
    assert connect(c).status_code == 200
    ida, real, answers = uid(env, "a@example.com"), env["direct"].ask, []
    session = env["accounts"].session(next(iter(c.cookies.values())))

    def ask(request):
        answer = real(request)
        if request["op"] == "drop" and not answers:
            answers.append(None)
            with env["accounts"].store.tx() as db:
                db.execute("DELETE FROM api_keys WHERE user_id = ?", (ida,))
            try:
                env["keys"].connect(session, "sandbox", GOOD, NOTICE_VERSION, True)
            except AccountError as exc:
                answers.append(exc.status)
        return answer

    env["direct"].ask = ask
    if how == "block":
        assert users(env).block(ida) == f"account {ida} blocked; its key was dropped"
    else:
        assert users(env).remove(ida, "a@example.com") == f"account {ida} deleted"
    assert answers == [None, 403]
    assert not env["supervisor"].has(ida) and left(env) == []


def test_a_block_whose_drop_was_not_confirmed_is_finished_by_the_next_one(env):
    c = trader(env, "a@example.com")
    assert connect(c).status_code == 200
    ida = uid(env, "a@example.com")
    real, state = env["direct"].ask, {"down": True}

    def ask(request):
        if state["down"] and request["op"] == "drop":
            raise SupervisorDown
        return real(request)

    env["direct"].ask = ask
    with pytest.raises(UsersError, match="run the command again"):
        users(env).block(ida)
    assert c.get("/api/key").status_code == 401 and env["supervisor"].has(ida)
    with pytest.raises(UsersError, match="run the command again"):
        users(env).remove(ida, "a@example.com")
    assert uid(env, "a@example.com") == ida  # the account stays until its key is gone
    state["down"] = False
    assert users(env).block(ida) == f"account {ida} is blocked already; its key was dropped"
    assert not env["supervisor"].has(ida)


def test_the_last_places_are_kept_for_the_invited(env):
    a, b = trader(env, "a@example.com"), trader(env, "b@example.com")
    real = env["supervisor"].handle

    async def handle(request):
        answer = await real(request)
        return {**answer, "max": 1} if request.get("op") == "ping" else answer

    env["supervisor"].handle = handle
    users(env).invite(uid(env, "a@example.com"))
    r = connect(b)
    assert r.status_code == 409 and "waiting list" in r.json()["error"]
    assert connect(a).status_code == 200


def test_a_check_with_the_firm_ends_before_the_website_gives_up(env, monkeypatch):
    assert supervisor_module.CHECK_WHOLE_S < supervisor_module.CLIENT_TIMEOUT_S
    monkeypatch.setattr(supervisor_module, "CHECK_WHOLE_S", 0.05)

    async def never(_env, _key):
        await asyncio.sleep(60)

    env["supervisor"].check = never
    r = connect(trader(env, "a@example.com"))
    assert r.status_code == 400 and "did not answer" in r.json()["error"]


def test_the_operator_with_keys_off(env):
    a, b = trader(env, "a@example.com"), trader(env, "b@example.com")
    assert connect(a).status_code == 200
    env["direct"].down = True
    tools = Users(env["accounts"], env["direct"], keys_on=False)
    with pytest.raises(UsersError, match="does not answer"):  # it may still record
        tools.remove(uid(env, "a@example.com"), "a@example.com")
    idb = uid(env, "b@example.com")
    assert tools.remove(idb, "b@example.com") == f"account {idb} deleted"
    env["direct"].down = False
    ida = uid(env, "a@example.com")
    assert tools.remove(ida, "a@example.com") == f"account {ida} deleted"
    assert not env["supervisor"].has(ida)
    assert b.get("/api/key").status_code == 401


# ---- the web layer


def test_a_head_request_starts_nothing_and_the_picture_has_a_policy(env):
    c = trader(env, "a@example.com")
    headers = {"X-Blackbox": "1", "Origin": SITE, "Content-Type": "application/json"}
    assert c.head("/api/signout", headers=headers).status_code in (404, 405)
    assert c.get("/api/me").status_code == 200
    post(c, "second/start")
    r = c.get("/api/second/qr")
    assert r.status_code == 200 and "default-src 'none'" in r.headers["Content-Security-Policy"]


@pytest.mark.parametrize(
    "url",
    [
        "http://localhost.example.com",
        "http://127.0.0.1.example.com",
        "http://127.0.0.1@example.com",
        "https://",
        "https://a@example.com",
        "http://example.com",
        "https://example.com:x",
    ],
)
def test_the_address_of_the_site_is_checked_by_its_host(tmp_path, url):
    with pytest.raises(ConfigError, match="BLACKBOX_SITE_URL"):
        load_site_config({"BLACKBOX_SITE_HOME": str(tmp_path), "BLACKBOX_SITE_URL": url})


# ---- workers


def test_a_very_long_line_of_a_worker_does_not_end_the_reading():
    async def go():
        stream, lines = asyncio.StreamReader(), []
        task = asyncio.create_task(workers_module._reader(stream, lines.append))
        stream.feed_data(b"one\nt")
        await asyncio.sleep(0)
        stream.feed_data(b"wo\n" + b"x" * 300_000 + b" end\nopen positions: 1\nlast")
        stream.feed_eof()
        await task
        return lines

    lines = asyncio.run(go())
    assert [x for x in lines if not x.startswith("x")] == [
        "one",
        "two",
        "open positions: 1",
        "last",
    ]
    (cut,) = [x for x in lines if x.startswith("x")]
    assert len(cut) == workers_module.LINE_MAX


def test_a_folder_that_cannot_be_made_is_tried_again(tmp_path, monkeypatch):
    async def go():
        sup, workers, launcher, log, sleeps = make(tmp_path)
        (tmp_path / "traders").write_text("in the way")
        await sup.handle(put(sup, 7))
        await settle()
        assert not launcher.started and sleeps
        assert any("the worker did not start" in line for line in log)
        (tmp_path / "traders").unlink()
        for _ in range(100):
            await asyncio.sleep(0)
        assert launcher.started
        await workers.stop_all()

    asyncio.run(go())


def test_a_move_to_a_new_release_waits_for_a_key_being_removed(tmp_path):
    async def go():
        sup, workers, launcher, _, _ = make(tmp_path)
        workers.lock_of = sup._lock
        await sup.handle(put(sup, 7))
        await settle()
        workers.workers[7].positions = 0
        workers.move_to("9.9.9-0123456789ab", 0)
        async with sup._lock(7):
            move = asyncio.create_task(workers.move_one())
            await settle()
            assert not move.done()
            await sup._drop(7)
        assert await move is None
        await settle()
        assert 7 not in workers.workers and len(launcher.started) == 1

    asyncio.run(go())


def test_a_worker_that_does_not_stop_is_killed(tmp_path):
    async def go():
        sup, workers, launcher, log, _ = make(tmp_path, memory_mb=500, memory_of=lambda _p: 800.0)
        await sup.handle(put(sup, 7))
        await settle()
        stuck = launcher.handles[0]
        stuck.terminate = lambda: None
        workers.check_memory()
        await settle()
        assert not stuck.done.done()
        workers.check_memory()
        await settle()
        assert stuck.done.result() == -9 and any("killed" in line for line in log)
        await workers.stop_all()

    asyncio.run(go())


# ---- the release tool


def test_a_release_cut_short_is_installed_again_and_two_at_once_agree(tmp_path):
    code, root = tmp_path / "code", tmp_path / "releases"
    (code / "blackbox").mkdir(parents=True)
    (code / "blackbox" / "__init__.py").write_text('__version__ = "9.8.7"\n')
    root.mkdir()
    tool = str(ROOT / "docker" / "release.py")
    subprocess.run([sys.executable, tool, "name", str(code)], check=True, capture_output=True)
    name = (code / "RELEASE").read_text().strip()
    (root / name / "blackbox").mkdir(parents=True)  # nothing in it
    install = [sys.executable, tool, "install", str(code), str(root)]
    subprocess.run(install, check=True, capture_output=True)
    assert (root / name / "blackbox" / "__init__.py").is_file()
    assert sorted(os.listdir(root)) == sorted([name, "current"])
    if os.name != "posix":  # the lock is one of Linux, where the containers run
        return
    for n in range(8):  # nothing there, then one cut short
        (root / name).rename(tmp_path / f"old-{n}")
        if n % 2:
            (root / name).mkdir()
        many = [subprocess.Popen(install, stderr=subprocess.PIPE) for _ in range(4)]
        errors = [p.communicate()[1].decode("utf-8", "replace") for p in many]
        assert [p.returncode for p in many] == [0] * 4, errors
        assert (root / name / "blackbox" / "__init__.py").is_file()
        assert (root / "current").read_text().strip() == name
        assert sorted(os.listdir(root)) == sorted([name, "current"])


def test_the_updates_fetch_the_code_and_the_tags_and_tell_a_new_supervisor():
    docker = (ROOT / "docker" / "update.sh").read_text(encoding="utf-8")
    server = (ROOT / "server" / "update.sh").read_text(encoding="utf-8")
    for text in (docker, server):
        assert "fetch --quiet origin" in text and "fetch --quiet --tags origin" in text
    assert "if [[ $replaced -eq 1 ]]; then tries=30; fi" in docker
    ask = server.index("/var/lib/blackbox/traders/*/")
    assert ask < server.index("fetch --quiet origin") < server.index("server/install.sh")
