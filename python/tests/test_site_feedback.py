"""The privacy page, feedback and the request to delete everything (H5a, D113)."""

# ruff: noqa: F811 (the fixture `env` of test_site_keys, imported so that pytest finds it here)

from __future__ import annotations

import json
import re
import shutil
import subprocess
from importlib import resources

import pytest

pytest.importorskip("starlette")
pytest.importorskip("argon2")
pytest.importorskip("nacl")

from test_site_keys import PW, connect, env, post, trader, uid  # noqa: E402, F401
from test_site_users import OWNER, fresh, mails_to, users  # noqa: E402

from blackbox.site.accounts import (  # noqa: E402
    FEEDBACK_MAX,
    FEEDBACK_PAGES,
    about_line,
    plain_text,
)
from blackbox.site.users import UsersError  # noqa: E402


def test_everyone_can_read_the_privacy_page_and_finds_it(env):
    visitor, a = fresh(env), trader(env, "a@example.com")
    for c in (visitor, a):
        r = c.get("/privacy")
        assert r.status_code == 200 and "Privacy and beta terms" in r.text
        assert "within 7 days" in r.text and "within 72 hours" in r.text
        assert "deleted after 90 days" in r.text and "no trade for 30 days" in r.text  # D129
        assert "an invitation from the waiting list" in r.text and "from the mailbox" in r.text
        assert "__" not in r.text.split("<main")[1]
    for page in ("/", "/create", "/signin", "/reset", "/confirm"):
        assert 'href="/privacy"' in visitor.get(page).text, page
    account = a.get("/app").text
    # beside the notice, never inside it: its text stays as traders accepted it (D110)
    notice = account.split('id="notice"')[1].split("</div>")[0]
    assert "/privacy" not in notice and account.count('href="/privacy"') == 2


def test_feedback_is_kept_and_mailed_to_the_owner(env):
    env["accounts"].owner_email = OWNER
    a, b = trader(env, "a@example.com"), trader(env, "b@example.com")
    assert users(env).feedback(5) == "no feedback yet"
    assert post(a, "feedback", {"text": "  The plan page\nis unclear  "}).status_code == 200
    assert post(b, "feedback", {"text": "All good"}).status_code == 200
    subject, body = mails_to(env, OWNER)[-2][1:]
    assert subject == f"Trade Blackbox: feedback from account {uid(env, 'a@example.com')}"
    assert "a@example.com" in body and body.endswith("The plan page\nis unclear")
    shown = users(env).feedback(5)
    assert shown.index("The plan page") < shown.index("All good")
    assert "The plan page" not in users(env).feedback(1)
    with pytest.raises(UsersError):
        users(env).feedback(0)


def test_feedback_without_an_owner_address_is_still_kept(env):
    a = trader(env, "a@example.com")
    before = len(env["box"].sent)
    assert post(a, "feedback", {"text": "Hello"}).status_code == 200
    assert len(env["box"].sent) == before
    assert "Hello" in users(env).feedback(1)


def test_feedback_refuses_what_it_cannot_take(env):
    a = trader(env, "a@example.com")
    assert post(fresh(env), "feedback", {"text": "x"}).status_code == 401
    for text in ("", "  \n ", None, 7, "x" * (FEEDBACK_MAX + 1)):
        assert post(a, "feedback", {"text": text}).status_code == 400
    # the longest message in the widest characters fits the request
    assert post(a, "feedback", {"text": "\U0001f600" * FEEDBACK_MAX}).status_code == 200
    for _ in range(4):
        assert post(a, "feedback", {"text": "again"}).status_code == 200
    assert post(a, "feedback", {"text": "again"}).status_code == 429


def test_the_page_a_message_is_about_is_its_first_line(env):
    """D136: in the operator's mail and in `blackbox users feedback`."""
    env["accounts"].owner_email = OWNER
    a = trader(env, "a@example.com")
    words = "x" * FEEDBACK_MAX  # the line does not count towards the limit
    sent = {"text": words, "about": "report/2026-12-02"}
    assert post(a, "feedback", sent).status_code == 200
    whole = f"About: Day report, 2026-12-02\n\n{words}"
    assert mails_to(env, OWNER)[-1][2].endswith(f"(a@example.com) wrote:\n\n{whole}")
    assert users(env).feedback(1).endswith(whole)
    # the label alone is no message, and a wrong one does not lose the message
    assert post(a, "feedback", {"text": " ", "about": "report/2026-12-02"}).status_code == 400
    for about in ("admin/2026-12-02", "report/2026-02-31", 7):
        text = f"about {about}"
        assert post(a, "feedback", {"text": text, "about": about}).status_code == 200
        assert mails_to(env, OWNER)[-1][2].endswith(f"wrote:\n\n{text}")


WRONG_PAGES = (
    "",
    "report",
    "report/",
    "report/20261202",
    "report/2026-W49-3",
    "report/2026-02-31",
    "report/2026-12-02/x",
    "report/2026-12-02\nBcc: x",
    "Report/2026-12-02",
    "constructor/2026-12-02",
    "/2026-12-02",
)


def test_only_a_known_page_and_a_real_day_are_named():
    assert about_line("session/2026-12-23") == "About: Session screen, 2026-12-23"
    assert about_line("checkout/2028-02-29") == "About: Check-out, 2028-02-29"
    for about in WRONG_PAGES:
        assert about_line(about) == "", about


def test_the_script_reads_the_address_as_the_server_does():
    """The script and the server know the same pages and days; the sign-in and the form go by the
    script's `address()`, so what it keeps is what the trader's label says."""
    script = resources.files("blackbox").joinpath("web/site/site.js").read_text("utf-8")
    pages = re.search(r"const PAGES = \{(.*?)\};", script)[1]
    assert dict(re.findall(r'(\w+): "([^"]+)"', pages)) == FEEDBACK_PAGES
    assert "`/app#${address()}`" in script.split("    signin() {")[1].split("    reset() {")[0]
    node = shutil.which("node")
    if node is None:
        pytest.skip("no node to run the script with")
    part = script[script.index("  const SECTIONS =") : script.index("  function hashToken()")]
    hashes = {f"#feedback/{p}/2026-12-02": f"feedback/{p}/2026-12-02" for p in FEEDBACK_PAGES}
    hashes |= {f"#feedback/{about}": "feedback" for about in WRONG_PAGES}
    hashes |= {"#sounds": "sounds", "#sounds/report/2026-12-02": "sounds", "#x": "", "": ""}
    run = (
        f"const location = {{}};\n{part}\nconst out = {json.dumps(list(hashes))}"
        ".map((h) => { location.hash = h; return address(); });\n"
        'location.hash = "#feedback/session"; out.push(address());\n'
        "console.log(JSON.stringify(out));"
    )
    done = subprocess.run([node, "-e", run], capture_output=True, text=True, timeout=30)
    assert done.returncode == 0, done.stderr
    *kept, session = json.loads(done.stdout)
    assert dict(zip(hashes, kept, strict=True)) == hashes
    # the session screen names no day: the form takes today's
    assert about_line(session.removeprefix("feedback/")).startswith("About: Session screen, 20")


def test_feedback_cannot_command_the_operators_terminal():
    assert plain_text("a\x1b[2Jb\x07\r\nc\u202ed\te") == "a[2Jb\ncd\te"


def test_a_deletion_request_reaches_the_owner_and_can_be_cancelled(env):
    env["accounts"].owner_email = OWNER
    a, b = trader(env, "a@example.com"), trader(env, "b@example.com")
    assert connect(a).status_code == 200
    ida = uid(env, "a@example.com")
    assert a.get("/api/me").json()["deletion_ms"] is None
    asked = post(a, "deletion/request", {"password": PW}).json()["deletion_ms"]
    assert a.get("/api/me").json()["deletion_ms"] == asked
    assert "asks to be deleted" in mails_to(env, OWNER)[-1][1]
    assert f"delete {ida} a@example.com" in mails_to(env, OWNER)[-1][2]
    told = mails_to(env, "a@example.com")[-1][2]
    assert "within 7 days" in told and told.endswith("/app#account")
    # asked again: the first request stands, nobody is told twice
    sent = len(env["box"].sent)
    assert post(a, "deletion/request", {"password": PW}).json()["deletion_ms"] == asked
    assert len(env["box"].sent) == sent
    # nothing is deleted by the website, and the other account is untouched
    assert env["supervisor"].has(ida)
    assert b.get("/api/me").json()["deletion_ms"] is None
    row = next(r for r in users(env).rows() if r["id"] == ida)
    assert row["state"].startswith("key sandbox, asks for deletion since ")
    assert users(env).summary().startswith("2 accounts, 1 keys")
    assert post(b, "deletion/cancel").status_code == 200
    assert a.get("/api/me").json()["deletion_ms"] == asked
    assert post(a, "deletion/cancel").status_code == 200
    assert a.get("/api/me").json()["deletion_ms"] is None
    assert "stays" in mails_to(env, OWNER)[-1][1]
    assert post(fresh(env), "deletion/request", {"password": PW}).status_code == 401


@pytest.mark.parametrize("body", [{}, {"password": ""}, {"password": "not the password"}])
def test_a_deletion_request_needs_the_password(env, body):
    env["accounts"].owner_email = OWNER
    a = trader(env, "a@example.com")
    sent = len(env["box"].sent)
    r = post(a, "deletion/request", body)
    assert (r.status_code, r.json()["error"]) == (401, "The password is wrong.")
    me = a.get("/api/me")  # still signed in, nothing asked for, nobody told
    assert me.status_code == 200 and me.json()["deletion_ms"] is None
    assert len(env["box"].sent) == sent
    # cancelling stays open without it
    post(a, "deletion/request", {"password": PW})
    assert post(a, "deletion/cancel").status_code == 200
    assert a.get("/api/me").json()["deletion_ms"] is None


def test_wrong_passwords_of_a_deletion_request_are_limited(env):
    a, b = trader(env, "a@example.com"), trader(env, "b@example.com")
    for _ in range(10):
        assert post(a, "deletion/request", {"password": "wrong"}).status_code == 401
    r = post(a, "deletion/request", {"password": PW})
    assert r.status_code == 429 and "Try again in 15 min" in r.json()["error"]
    assert a.get("/api/me").json()["deletion_ms"] is None
    assert post(b, "deletion/request", {"password": PW}).status_code == 200


def test_a_deletion_request_checked_against_an_old_password_does_nothing(env, monkeypatch):
    a = trader(env, "a@example.com")
    accounts = env["accounts"]
    real, other = accounts.hasher.verify, accounts.hasher.hash("another long password")

    def verify(pw_hash, password):  # the password changes right after it was looked at
        ok = real(pw_hash, password)
        with accounts.store.tx() as db:
            db.execute("UPDATE users SET pw_hash = ?", (other,))
        return ok

    monkeypatch.setattr(accounts.hasher, "verify", verify)
    assert post(a, "deletion/request", {"password": PW}).status_code == 401
    assert a.get("/api/me").json()["deletion_ms"] is None


def test_the_address_in_the_owners_command_is_quoted(env):
    """An address may hold characters a shell acts on: the command in the mail is safe to paste."""
    env["accounts"].owner_email = OWNER
    a = trader(env, "a&b`c`@example.com")
    post(a, "deletion/request", {"password": PW})
    assert "'a&b`c`@example.com'" in mails_to(env, OWNER)[-1][2].split("On the server:")[1]


def test_a_deleted_account_takes_its_feedback_with_it(env):
    a = trader(env, "a@example.com")
    post(a, "feedback", {"text": "Hello"})
    users(env).remove(uid(env, "a@example.com"), "a@example.com")
    assert users(env).feedback(5) == "no feedback yet"
