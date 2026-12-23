"""The privacy page, feedback and the request to delete everything (H5a, D113)."""

# ruff: noqa: F811 (the fixture `env` of test_site_keys, imported so that pytest finds it here)

from __future__ import annotations

import pytest

pytest.importorskip("starlette")
pytest.importorskip("argon2")
pytest.importorskip("nacl")

from test_site_keys import connect, env, post, trader, uid  # noqa: E402, F401
from test_site_users import OWNER, fresh, mails_to, users  # noqa: E402

from blackbox.site.accounts import FEEDBACK_MAX, plain_text  # noqa: E402
from blackbox.site.users import UsersError  # noqa: E402


def test_everyone_can_read_the_privacy_page_and_finds_it(env):
    visitor, a = fresh(env), trader(env, "a@example.com")
    for c in (visitor, a):
        r = c.get("/privacy")
        assert r.status_code == 200 and "Privacy and beta terms" in r.text
        assert "within 7 days" in r.text and "within 72 hours" in r.text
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


def test_feedback_cannot_command_the_operators_terminal():
    assert plain_text("a\x1b[2Jb\x07\r\nc\u202ed\te") == "a[2Jb\ncd\te"


def test_a_deletion_request_reaches_the_owner_and_can_be_cancelled(env):
    env["accounts"].owner_email = OWNER
    a, b = trader(env, "a@example.com"), trader(env, "b@example.com")
    assert connect(a).status_code == 200
    ida = uid(env, "a@example.com")
    assert a.get("/api/me").json()["deletion_ms"] is None
    asked = post(a, "deletion/request").json()["deletion_ms"]
    assert a.get("/api/me").json()["deletion_ms"] == asked
    assert "asks to be deleted" in mails_to(env, OWNER)[-1][1]
    assert f"delete {ida} a@example.com" in mails_to(env, OWNER)[-1][2]
    told = mails_to(env, "a@example.com")[-1][2]
    assert "within 7 days" in told and told.endswith("/app#account")
    # asked again: the first request stands, nobody is told twice
    sent = len(env["box"].sent)
    assert post(a, "deletion/request").json()["deletion_ms"] == asked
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
    assert post(fresh(env), "deletion/request").status_code == 401


def test_the_address_in_the_owners_command_is_quoted(env):
    """An address may hold characters a shell acts on: the command in the mail is safe to paste."""
    env["accounts"].owner_email = OWNER
    a = trader(env, "a&b`c`@example.com")
    post(a, "deletion/request")
    assert "'a&b`c`@example.com'" in mails_to(env, OWNER)[-1][2].split("On the server:")[1]


def test_a_deleted_account_takes_its_feedback_with_it(env):
    a = trader(env, "a@example.com")
    post(a, "feedback", {"text": "Hello"})
    users(env).remove(uid(env, "a@example.com"), "a@example.com")
    assert users(env).feedback(5) == "no feedback yet"
