"""Accounts of the site (stage H3 part A, D65, D66): registration, the address confirmed by mail,
sign-in with an optional second step, sessions, password reset and change.

No HTTP here: `web.py` turns requests into these calls. Everything a caller could use to learn
whether an address is registered answers the same either way; what differs goes by mail to it.
"""

from __future__ import annotations

import json
import queue
import re
import secrets
import shlex
import threading
import time
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from typing import Any

from . import totp
from .box import Box, Unreadable
from .isolation import LAST_ID
from .limits import Limited, Limits
from .mail import Mailer
from .passwords import Hasher, PasswordError, check_new
from .store import Store, digest

MINUTE = 60_000
HOUR = 60 * MINUTE
DAY = 24 * HOUR
KEEP_MS = 30 * DAY  # "Keep me signed in"
SHORT_MS = DAY  # without it: the cookie ends with the browser, the session within a day anyway
SEEN_EVERY_MS = 5 * MINUTE
CONFIRM_MS = DAY
RESET_MS = 30 * MINUTE
EMAIL_MS = DAY
TICKET_MS = 5 * MINUTE
TICKET_TRIES = 5
WRONG_CODES_TOLD = 10  # wrong codes within a day after which the trader is told by mail
RECOVERY_CODES = 10
DEVICE_NEW_AFTER_MS = 90 * DAY
FEEDBACK_MAX = 3000  # characters; with 4 bytes each it still fits the largest request body
# the pages with a link "Send feedback" (D136), as the address and the message name them
FEEDBACK_PAGES = {"session": "Session screen", "report": "Day report", "checkout": "Check-out"}
DELETION_DAYS = 7  # the promise of the privacy page
# the dot-atom of RFC 5322: no quotes, commas, semicolons or angle brackets, which a mail header
# would read as more than one address; the domain in letters, digits and hyphens
_ATOM = r"[a-z0-9!#$%&'*+/=?^_`{|}~-]+"
_LABEL = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
EMAIL_RE = re.compile(rf"{_ATOM}(?:\.{_ATOM})*@(?:{_LABEL}\.)+[a-z0-9-]{{2,63}}")
# the earlier rule, for looking up an account that exists: it may have been made under it
KNOWN_EMAIL_RE = re.compile(r"[^@\s]{1,64}@[^@\s]+\.[^@\s]{2,}")

WRONG = "Email or password is wrong."
EXPIRED = "Sign in again: this step has expired."
BLOCKED = "This account is blocked."
CONFIRM_PASSWORD = "Enter the password you chose for this account."
CONFIRM_WRONG = (
    "This is not the password of the latest sign-up with this address. If you chose it, create "
    "the account again: the new link will work with your password."
)


class AccountError(Exception):
    def __init__(self, message: str, status: int = 400, retry_after: float | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.status = status
        self.retry_after = retry_after


@dataclass(frozen=True)
class Session:
    user_id: int
    email: str
    token_hash: str
    totp_on: bool


def normal_email(text: str, new: bool = True) -> str:
    """The address, trimmed and lowercased. A new one (sign-up, a change) must fit `EMAIL_RE`;
    one only looked up (sign-in, a reset) the earlier, looser rule."""
    email = (text or "").strip().lower()
    local = email.split("@")[0]
    rule = EMAIL_RE if new else KNOWN_EMAIL_RE
    if len(email) > 254 or len(local) > 64 or not rule.fullmatch(email):
        raise AccountError("Enter a valid email address.")
    return email


def plain_text(text: str) -> str:
    """What a trader wrote, without control characters: the operator reads it in a mail and in a
    terminal, where an escape sequence would be a command."""
    lines = (text or "").replace("\r\n", "\n").replace("\r", "\n")
    return "".join(
        c for c in lines if c in "\n\t" or unicodedata.category(c) not in ("Cc", "Cf", "Cs")
    ).strip()


def is_day(text: str) -> bool:
    """Whether `text` is a day of the calendar, written 2026-12-02 and no other way."""
    try:
        return date.fromisoformat(text).isoformat() == text
    except ValueError:
        return False


def about_line(about: str) -> str:
    """The first line of a message about a page: "report/2026-12-02" is "About: Day report,
    2026-12-02". Empty for anything but a known page and a day."""
    page, _, day = about.partition("/")
    if page not in FEEDBACK_PAGES or not is_day(day):
        return ""
    return f"About: {FEEDBACK_PAGES[page]}, {day}"


def device_label(user_agent: str) -> str:
    ua = user_agent or ""
    browser = next(
        (
            name
            for key, name in (
                ("Edg/", "Edge"),
                ("OPR/", "Opera"),
                ("Firefox/", "Firefox"),
                ("Chrome/", "Chrome"),
                ("Safari/", "Safari"),
            )
            if key in ua
        ),
        "A browser",
    )
    system = next(
        (
            name
            for key, name in (
                ("iPhone", "iPhone"),
                ("iPad", "iPad"),
                ("Android", "Android"),
                ("Windows", "Windows"),
                ("Mac OS X", "macOS"),
                ("Linux", "Linux"),
            )
            if key in ua
        ),
        "",
    )
    return f"{browser} on {system}" if system else browser


class MailQueue:
    """Mail goes out on a thread of its own: a request never waits for the mail service, and the
    time a request takes does not tell whether a message was sent."""

    def __init__(self, mailer: Mailer, *, background: bool = True, status=None) -> None:
        self.mailer = mailer
        self.status = status or (lambda _msg: None)
        self._queue: queue.Queue | None = None
        if background:
            self._queue = queue.Queue(maxsize=1000)
            threading.Thread(target=self._run, name="mail", daemon=True).start()

    def send(self, to: str, subject: str, body: str) -> bool:
        """False when the message is known not to go out; without the thread that is certain."""
        if self._queue is None:
            return self._deliver(to, subject, body)
        try:
            self._queue.put_nowait((to, subject, body))
        except queue.Full:
            self.status("mail: queue full, a message was dropped")
            return False
        return True

    def _run(self) -> None:
        assert self._queue is not None
        while True:
            self._deliver(*self._queue.get())

    def _deliver(self, to: str, subject: str, body: str) -> bool:
        try:
            self.mailer.send(to, subject, body)
        except Exception as exc:  # never the message: it holds a link
            self.status(f"mail: not sent ({type(exc).__name__})")
            return False
        return True


class Accounts:
    def __init__(
        self,
        store: Store,
        mail: MailQueue,
        box: Box,
        site_url: str,
        *,
        hasher: Hasher | None = None,
        limits: Limits | None = None,
        clock: Callable[[], float] = time.time,
        owner_email: str = "",
    ) -> None:
        """`owner_email`: the operator, told by mail of new accounts and of what traders send
        (D112)."""
        self.store = store
        self.owner_email = owner_email
        self.mail = mail
        self.box = box
        self.site_url = site_url.rstrip("/")
        self.hasher = hasher or Hasher()
        self.limits = limits or Limits()
        self.clock = clock

    def now(self) -> int:
        return int(self.clock() * 1000)

    def tell_owner(self, subject: str, body: str) -> None:
        """A note to the operator, when an address is set: never a key, a password or a link."""
        if self.owner_email:
            self.mail.send(self.owner_email, f"Trade Blackbox: {subject}", body)

    def _limit(self, key: str, most: int, window_s: float) -> None:
        try:
            self.limits.hit(key, most, window_s)
        except Limited as exc:
            minutes = max(1, round(exc.retry_after / 60))
            raise AccountError(
                f"Too many attempts. Try again in {minutes} min.", 429, exc.retry_after
            ) from None

    # ---- links sent by mail

    def _link(self, user_id: int, kind: str, ttl_ms: int, data: dict | None = None) -> str:
        token = secrets.token_urlsafe(32)
        with self.store.tx() as db:
            db.execute("DELETE FROM links WHERE user_id = ? AND kind = ?", (user_id, kind))
            db.execute(
                "INSERT INTO links (token_hash, user_id, kind, data, expires_ms) VALUES "
                "(?,?,?,?,?)",
                (
                    digest(token),
                    user_id,
                    kind,
                    json.dumps(data) if data else None,
                    self.now() + ttl_ms,
                ),
            )
        return token

    def _usable_link(self, db: Any, token: str, kinds: tuple[str, ...]) -> Any:
        """The link's row; AccountError when it is unknown, used or old."""
        row = db.execute(
            "SELECT * FROM links WHERE token_hash = ?", (digest(token or ""),)
        ).fetchone()
        if row is None or row["kind"] not in kinds or row["used_ms"] is not None:
            raise AccountError("This link does not work any more. Ask for a new one.", 410)
        if row["expires_ms"] < self.now():
            raise AccountError("This link has expired. Ask for a new one.", 410)
        self._not_blocked(db, row["user_id"])
        return row

    def _not_blocked(self, db: Any, user_id: int) -> None:
        row = db.execute("SELECT blocked_ms FROM users WHERE id = ?", (user_id,)).fetchone()
        if row is not None and row["blocked_ms"] is not None:
            raise AccountError(BLOCKED, 403)

    def _peek_link(self, token: str, kinds: tuple[str, ...]) -> Any:
        """The link's row, left unused."""
        with self.store.tx() as db:
            return self._usable_link(db, token, kinds)

    def _take_link(self, token: str, kinds: tuple[str, ...]) -> Any:
        """The link's row, marked used; AccountError when it is unknown, used or old."""
        with self.store.tx() as db:
            row = self._usable_link(db, token, kinds)
            db.execute(
                "UPDATE links SET used_ms = ? WHERE token_hash = ?", (self.now(), row["token_hash"])
            )
            return row

    def _url(self, page: str, token: str) -> str:
        # after "#": never in a request line, a server log or a referrer
        return f"{self.site_url}/{page}#t={token}"

    # ---- registration

    def register(self, email_text: str, password: str, ip: str) -> None:
        """Always the same answer. A new address gets a confirmation link, a known one a note."""
        email = normal_email(email_text)
        self._limit(f"register:{ip}", 10, 3600)
        user = self.store.one("SELECT * FROM users WHERE email = ?", email)
        if user is None:
            try:
                check_new(password, email)
            except PasswordError as exc:
                raise AccountError(str(exc)) from None
            pw_hash = self.hasher.hash(password)
            with self.store.tx() as db:
                again = db.execute("SELECT id FROM users WHERE email = ?", (email,)).fetchone()
                if again is not None:
                    return
                user_id = self._next_id(db)
                db.execute(
                    "INSERT INTO users (id, email, pw_hash, created_ms) VALUES (?,?,?,?)",
                    (user_id, email, pw_hash, self.now()),
                )
            self._send_confirm(user_id, email)
            return
        try:  # the same check as for a new one, so the answer does not differ
            check_new(password, email)
        except PasswordError as exc:
            raise AccountError(str(exc)) from None
        pw_hash = self.hasher.hash(password)  # the same time as a new one
        if user["confirmed_ms"] is None:
            # Nobody has shown they own this address yet: the latest registration sets the
            # password, and the link asks for it (D84). Whoever registered first cannot keep a
            # password of their own on an address they do not own.
            with self.store.tx() as db:
                db.execute(
                    "UPDATE users SET pw_hash = ? WHERE id = ? AND confirmed_ms IS NULL",
                    (pw_hash, user["id"]),
                )
            self._send_confirm(user["id"], email)
        elif self.limits.allow(f"mail-known:{email}", 1, 3600):  # the answer stays the same
            self.mail.send(
                email,
                "Someone tried to create an account with your address",
                "Someone, perhaps you, tried to create a Trade Blackbox account with this address. "
                "You already have one.\n\n"
                f"Sign in: {self.site_url}/signin\n"
                f"Forgot the password? {self.site_url}/reset\n\n"
                "If it was not you, nothing has changed and you need not do anything.",
            )

    def _next_id(self, db: Any) -> int:
        """An account number that no account ever had: the trader's folders are named by it."""
        last = db.execute(
            "SELECT MAX((SELECT last FROM ids), "
            "COALESCE((SELECT MAX(id) FROM users WHERE id <= ?), 0))",
            (LAST_ID,),
        ).fetchone()[0]
        if last >= LAST_ID:
            raise AccountError("No new accounts can be made right now.", 503)
        db.execute("UPDATE ids SET last = ?", (last + 1,))
        return last + 1

    def skip_ids(self, highest: int) -> None:
        """New accounts get numbers above `highest`: the highest a folder on the disk has. A count
        past the numbers of accounts was taken from folders that are no account's: it goes back to
        the highest number in use."""
        with self.store.tx() as db:
            db.execute(
                "UPDATE ids SET last = (SELECT COALESCE(MAX(id), 0) FROM users WHERE id <= ?) "
                "WHERE last > ?",
                (LAST_ID, LAST_ID),
            )
            db.execute("UPDATE ids SET last = MAX(last, ?)", (highest,))

    def resend(self, email_text: str, ip: str) -> None:
        email = normal_email(email_text)
        self._limit(f"resend-ip:{ip}", 10, 3600)  # first: only counted visitors add addresses
        self._limit(f"resend:{email}", 1, 45)
        user = self.store.one("SELECT * FROM users WHERE email = ?", email)
        if user is not None and user["confirmed_ms"] is None:
            self._send_confirm(user["id"], email)

    def _send_confirm(self, user_id: int, email: str) -> bool:
        """False when the address got enough of these mails in the last hour, however they were
        asked for; the link sent last still works."""
        if not self.limits.allow(f"mail-confirm:{email}", 5, 3600):
            return False
        token = self._link(user_id, "confirm", CONFIRM_MS)
        self.mail.send(
            email,
            "Confirm your address for Trade Blackbox",
            "Open this link to confirm your address and sign in. It works for 24 hours, once:\n\n"
            f"{self._url('confirm', token)}\n\n"
            "If you did not create an account, ignore this message: nothing happens without the "
            "link.",
        )
        return True

    def confirm(
        self, token: str, user_agent: str, keep: bool = False, password: str = ""
    ) -> tuple[str, Session] | None:
        """A confirmation link (new account or new address): a new session, or None when the second
        step is on (then the trader signs in with the code).

        A new account's link also needs the account's password (D84): the link proves the address,
        the password proves this is the person who chose it. Without it, or with a wrong one, the
        link stays unused (401)."""
        checked = None
        if self._peek_link(token, ("confirm", "email"))["kind"] == "confirm":
            checked = self._check_confirm_password(token, password)
        with self.store.tx() as db:
            row = self._take_link(token, ("confirm", "email"))
            user_id = row["user_id"]
            before = db.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
            if row["kind"] == "email":
                new = json.loads(row["data"])["email"]
                if db.execute("SELECT 1 FROM users WHERE email = ?", (new,)).fetchone():
                    raise AccountError("That address belongs to another account now.", 409)
                db.execute("UPDATE users SET email = ? WHERE id = ?", (new, user_id))
                db.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))
            else:
                if before["pw_hash"] != checked:  # a reset came between
                    raise AccountError(WRONG, 401)
                db.execute(
                    "UPDATE users SET confirmed_ms = COALESCE(confirmed_ms, ?) WHERE id = ?",
                    (self.now(), user_id),
                )
                count = db.execute(
                    "SELECT COUNT(*) FROM users WHERE confirmed_ms IS NOT NULL"
                ).fetchone()[0]
            # read here: `_new_session` refuses when the password was changed after the link
            user = db.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
        if row["kind"] == "email":
            self.mail.send(
                before["email"],
                "Your Trade Blackbox address was changed",
                f"Your account now signs in with {new}. If you did not do this, write to us at "
                "once "
                "by replying to this message.",
            )
        elif before["confirmed_ms"] is None:
            self.tell_owner(
                "a new account",
                f"Account {user_id} ({user['email']}) confirmed its address. Confirmed accounts: "
                f"{count}.",
            )
        if user["totp_secret"] is not None:
            return None
        return self._new_session(user, keep, device_label(user_agent), notify=False)

    def _check_confirm_password(self, token: str, password: str) -> str:
        """The hash the password was right for."""
        row = self._peek_link(token, ("confirm",))
        if not password:
            raise AccountError(CONFIRM_PASSWORD, 401)
        self._limit(f"confirm:{row['user_id']}", 10, 900)
        user = self.store.one("SELECT pw_hash FROM users WHERE id = ?", row["user_id"])
        if not self.hasher.verify(user["pw_hash"] if user else None, password):
            raise AccountError(CONFIRM_WRONG, 401)
        return user["pw_hash"]

    # ---- sign-in

    def sign_in(
        self, email_text: str, password: str, keep: bool, user_agent: str, ip: str
    ) -> tuple[str, Any]:
        """("session", (token, Session)) or ("code", ticket) when the second step is on."""
        email = normal_email(email_text, new=False)
        self._limit(f"signin-ip:{ip}", 50, 900)
        # per visitor and account; the limit over all visitors is wider, so that one visitor's wrong
        # passwords do not close the account to its owner (D101)
        self._limit(f"signin:{email}:{ip}", 10, 900)
        self._limit(f"signin-all:{email}", 100, 900)
        user = self.store.one("SELECT * FROM users WHERE email = ?", email)
        if not self.hasher.verify(user["pw_hash"] if user else None, password):
            raise AccountError(WRONG, 401)
        if user["blocked_ms"] is not None:
            raise AccountError(BLOCKED, 403)
        if user["confirmed_ms"] is None:
            sent = self._send_confirm(user["id"], email)
            link = "we sent the link again" if sent else "use the link in our last message"
            raise AccountError(
                f"Confirm your address first: {link}. Until then, the demo is open.", 403
            )
        if self.hasher.needs_rehash(user["pw_hash"]):
            self._replace_password(user, self.hasher.hash(password))
            # as it is now: renewed here or by a sign-in beside this one, or another password
            user = self.store.one("SELECT * FROM users WHERE id = ?", user["id"])
            if not self.hasher.verify(user["pw_hash"] if user else None, password):
                raise AccountError(WRONG, 401)
        device = device_label(user_agent)
        if user["totp_secret"] is not None:
            ticket = secrets.token_urlsafe(24)
            with self.store.tx() as db:
                self._unchanged(db, user)
                db.execute(
                    "DELETE FROM tickets WHERE user_id = ? OR expires_ms < ?",
                    (user["id"], self.now()),
                )
                db.execute(
                    "INSERT INTO tickets (token_hash, user_id, keep, device, expires_ms) VALUES "
                    "(?,?,?,?,?)",
                    (digest(ticket), user["id"], int(keep), device, self.now() + TICKET_MS),
                )
            return "code", ticket
        self.limits.clear(f"signin:{email}:{ip}")
        return "session", self._new_session(user, keep, device)

    def second_step(self, ticket: str, code: str, ip: str) -> tuple[str, Session, bool]:
        """The session's token, the session, and whether it is kept after the browser closes."""
        self._limit(f"code-ip:{ip}", 30, 900)
        with self.store.tx() as db:
            row = db.execute(
                "SELECT * FROM tickets WHERE token_hash = ?", (digest(ticket or ""),)
            ).fetchone()
            if row is None or row["expires_ms"] < self.now() or row["tries"] >= TICKET_TRIES:
                raise AccountError(EXPIRED, 410)
            db.execute(
                "UPDATE tickets SET tries = tries + 1 WHERE token_hash = ?", (row["token_hash"],)
            )
        # over all visitors: who knows the password gets no new tries with each new sign-in
        self._limit(f"code:{row['user_id']}", 20, 900)
        user = self.store.one("SELECT * FROM users WHERE id = ?", row["user_id"])
        if user is None:
            raise AccountError(EXPIRED, 410)
        if not self._second_factor_ok(user, code):
            self._wrong_code(user)
            raise AccountError("That code does not work. Try the next one from the app.", 401)
        with self.store.tx() as db:
            # gone when the password was changed while the code was looked at
            cur = db.execute("DELETE FROM tickets WHERE token_hash = ?", (row["token_hash"],))
            if cur.rowcount == 0:
                raise AccountError(EXPIRED, 410)
        self.limits.clear(f"signin:{user['email']}:{ip}")
        self.limits.clear(f"code:{user['id']}")
        keep = bool(row["keep"])
        return (*self._new_session(user, keep, row["device"]), keep)

    def _wrong_code(self, user: Any) -> None:
        """A code is asked only after the right password: many wrong ones mean that somebody else
        may know it. The trader gets one mail a day about it (D189)."""
        if self.limits.allow(f"code-wrong:{user['id']}", WRONG_CODES_TOLD - 1, 86400):
            return
        if self.limits.allow(f"mail-codes:{user['id']}", 1, 86400):
            self.mail.send(
                user["email"],
                "Wrong codes at the sign-in to Trade Blackbox",
                f"Within a day your password was entered and then {WRONG_CODES_TOLD} wrong codes "
                "for the second step. None of these codes let anyone in.\n\n"
                "If it was you, nothing to do. If not, someone knows your password: choose a new "
                f"one now: {self.site_url}/reset\n"
                "A new password signs out every device.",
            )

    def _second_factor_ok(self, user: Any, code: str) -> bool:
        code = (code or "").strip()
        if user["totp_secret"] is None:
            return False
        if "-" in code or len(code.replace(" ", "")) > totp.DIGITS:
            return self._use_recovery(user["id"], code)
        try:
            secret = self.box.open(user["totp_secret"])
        except Unreadable:
            raise AccountError(
                "The code from the app cannot be checked right now. Use a recovery code.", 503
            ) from None
        step = totp.check(secret, code, self.clock(), user["totp_last"])
        if step is None:
            return False
        with self.store.tx() as db:
            # of two requests with one code, the first to write it is let in
            cur = db.execute(
                "UPDATE users SET totp_last = ? WHERE id = ? AND totp_last < ?",
                (step, user["id"], step),
            )
            return cur.rowcount == 1

    def _use_recovery(self, user_id: int, code: str) -> bool:
        normal = code.replace(" ", "").replace("-", "").lower()
        with self.store.tx() as db:
            cur = db.execute(
                "UPDATE recovery SET used_ms = ? WHERE user_id = ? AND code_hash = ? AND used_ms "
                "IS NULL",
                (self.now(), user_id, digest(normal)),
            )
            return cur.rowcount == 1

    def _unchanged(self, db: Any, user: Any, wrong: str = WRONG) -> None:
        """AccountError when the account got another password, or its second step, since `user` was
        read and the password checked. In one transaction with what the caller writes: both sign
        out every other device, so nothing begun before may come in after them."""
        row = db.execute(
            "SELECT pw_hash, totp_secret FROM users WHERE id = ?", (user["id"],)
        ).fetchone()
        if row is None or row["pw_hash"] != user["pw_hash"]:
            raise AccountError(wrong, 401)
        if row["totp_secret"] is not None and user["totp_secret"] is None:
            raise AccountError("The second step was turned on a moment ago. Sign in again.", 409)
        self._not_blocked(db, user["id"])

    def _drop_begun(self, db: Any, user_id: int) -> None:
        """A new password or a second step ends what was begun before it: a sign-in that waits for
        its code, and a change of the address whose link was not opened yet."""
        db.execute("DELETE FROM tickets WHERE user_id = ?", (user_id,))
        db.execute("DELETE FROM links WHERE user_id = ? AND kind = 'email'", (user_id,))

    def _new_session(
        self, user: Any, keep: bool, device: str, notify: bool = True
    ) -> tuple[str, Session]:
        token = secrets.token_urlsafe(32)
        now = self.now()
        with self.store.tx() as db:
            self._unchanged(db, user)
            db.execute("DELETE FROM sessions WHERE expires_ms < ?", (now,))
            db.execute(
                "INSERT INTO sessions (token_hash, user_id, created_ms, seen_ms, expires_ms, "
                "keep, device)"
                " VALUES (?,?,?,?,?,?,?)",
                (
                    digest(token),
                    user["id"],
                    now,
                    now,
                    now + (KEEP_MS if keep else SHORT_MS),
                    int(keep),
                    device,
                ),
            )
            known = db.execute(
                "SELECT seen_ms FROM devices WHERE user_id = ? AND device = ?", (user["id"], device)
            ).fetchone()
            db.execute(
                "INSERT INTO devices (user_id, device, seen_ms) VALUES (?,?,?) "
                "ON CONFLICT (user_id, device) DO UPDATE SET seen_ms = excluded.seen_ms",
                (user["id"], device, now),
            )
            first = (
                db.execute(
                    "SELECT COUNT(*) FROM devices WHERE user_id = ?", (user["id"],)
                ).fetchone()[0]
                == 1
            )
        if notify and not first and (known is None or known["seen_ms"] < now - DEVICE_NEW_AFTER_MS):
            self.mail.send(
                user["email"],
                "A new sign-in to Trade Blackbox",
                f"Your account was signed in from {device}. If it was you, nothing to do.\n\n"
                f"If not, reset your password now: {self.site_url}/reset\n"
                "A reset signs out every device.",
            )
        return token, Session(
            user["id"], user["email"], digest(token), user["totp_secret"] is not None
        )

    def session(self, token: str | None) -> Session | None:
        if not token:
            return None
        token_hash = digest(token)
        row = self.store.one(
            "SELECT s.*, u.email, u.totp_secret IS NOT NULL AS totp_on FROM sessions s "
            "JOIN users u ON u.id = s.user_id WHERE s.token_hash = ? AND u.blocked_ms IS NULL",
            token_hash,
        )
        now = self.now()
        if row is None or row["expires_ms"] < now:
            return None
        if now - row["seen_ms"] > SEEN_EVERY_MS:
            with self.store.tx() as db:
                db.execute(
                    "UPDATE sessions SET seen_ms = ? WHERE token_hash = ?", (now, token_hash)
                )
        return Session(row["user_id"], row["email"], token_hash, bool(row["totp_on"]))

    def sign_out(self, s: Session) -> None:
        with self.store.tx() as db:
            db.execute("DELETE FROM sessions WHERE token_hash = ?", (s.token_hash,))

    def sessions(self, s: Session) -> list[dict[str, Any]]:
        rows = self.store.all(
            "SELECT token_hash, device, seen_ms FROM sessions WHERE user_id = ? AND expires_ms "
            ">= ? "
            "ORDER BY seen_ms DESC",
            s.user_id,
            self.now(),
        )
        return [
            {
                "id": r["token_hash"][:16],
                "device": r["device"],
                "seen_ms": r["seen_ms"],
                "this": r["token_hash"] == s.token_hash,
            }
            for r in rows
        ]

    def revoke(self, s: Session, session_id: str) -> None:
        """Sign out one other device; the id is the first 16 characters of its hash, and only the
        user's own sessions are looked at."""
        if len(session_id) != 16:
            raise AccountError("Unknown device.", 404)
        with self.store.tx() as db:
            db.execute(
                "DELETE FROM sessions WHERE user_id = ? AND substr(token_hash, 1, 16) = ? AND "
                "token_hash != ?",
                (s.user_id, session_id, s.token_hash),
            )

    def revoke_others(self, s: Session) -> None:
        with self.store.tx() as db:
            db.execute(
                "DELETE FROM sessions WHERE user_id = ? AND token_hash != ?",
                (s.user_id, s.token_hash),
            )

    # ---- password

    def reset_request(self, email_text: str, ip: str) -> None:
        email = normal_email(email_text, new=False)
        self._limit(f"reset-ip:{ip}", 10, 3600)
        self._limit(f"reset:{email}", 3, 3600)
        user = self.store.one("SELECT * FROM users WHERE email = ?", email)
        if user is None or user["blocked_ms"] is not None:
            return
        token = self._link(user["id"], "reset", RESET_MS)
        self.mail.send(
            email,
            "Reset your Trade Blackbox password",
            "Open this link to choose a new password. It works for 30 minutes, once:\n\n"
            f"{self._url('reset', token)}\n\n"
            "A new password signs out every device. If you did not ask for this, ignore this "
            "message.",
        )

    def reset_finish(self, token: str, password: str) -> None:
        row = self._peek_link(token, ("reset",))  # a password that is refused leaves it unused
        user = self.store.one("SELECT * FROM users WHERE id = ?", row["user_id"])
        try:
            check_new(password, user["email"])
        except PasswordError as exc:
            raise AccountError(str(exc)) from None
        pw_hash = self.hasher.hash(password)  # before the link is used: a busy server says no here
        with self.store.tx() as db:
            row = self._take_link(token, ("reset",))
            db.execute(
                "UPDATE users SET pw_hash = ?, confirmed_ms = COALESCE(confirmed_ms, ?) WHERE id "
                "= ?",
                (pw_hash, self.now(), row["user_id"]),
            )
            db.execute("DELETE FROM sessions WHERE user_id = ?", (row["user_id"],))
            self._drop_begun(db, row["user_id"])
        self._notice_password(user["email"])

    def change_password(self, s: Session, current: str, new: str) -> None:
        self._limit(f"password:{s.user_id}", 10, 900)
        user = self.store.one("SELECT * FROM users WHERE id = ?", s.user_id)
        if not self.hasher.verify(user["pw_hash"], current):
            raise AccountError("The current password is wrong.", 401)
        try:
            check_new(new, user["email"])
        except PasswordError as exc:
            raise AccountError(str(exc)) from None
        pw_hash = self.hasher.hash(new)
        with self.store.tx() as db:
            if not self._replace_password(user, pw_hash):
                raise AccountError("The password was changed a moment ago. Try again.", 409)
            db.execute(
                "DELETE FROM sessions WHERE user_id = ? AND token_hash != ?",
                (s.user_id, s.token_hash),
            )
            self._drop_begun(db, s.user_id)
        self._notice_password(user["email"])

    def _replace_password(self, user: Any, pw_hash: str) -> bool:
        """Only over the password that was checked: False when another one was set meanwhile. The
        hash is made by the caller before any transaction: it is slow, and the others would wait."""
        with self.store.tx() as db:
            done = db.execute(
                "UPDATE users SET pw_hash = ? WHERE id = ? AND pw_hash = ?",
                (pw_hash, user["id"], user["pw_hash"]),
            )
        return done.rowcount == 1

    def _notice_password(self, email: str) -> None:
        self.mail.send(
            email,
            "Your Trade Blackbox password was changed",
            "The password of your account was changed and other devices were signed out.\n\n"
            f"If you did not do this, reset it now: {self.site_url}/reset",
        )

    # ---- address

    def change_email(self, s: Session, new_text: str, password: str) -> None:
        new = normal_email(new_text)
        self._limit(f"email:{s.user_id}", 5, 3600)
        user = self.store.one("SELECT * FROM users WHERE id = ?", s.user_id)
        if not self.hasher.verify(user["pw_hash"], password):
            raise AccountError("The password is wrong.", 401)
        if new == user["email"]:
            raise AccountError("That is your address already.")
        if self.store.one("SELECT 1 FROM users WHERE email = ?", new):
            return  # the same answer: the new address gets nothing, the owner of it is not told
        with self.store.tx() as db:
            self._unchanged(db, user, "The password is wrong.")
            token = self._link(s.user_id, "email", EMAIL_MS, {"email": new})
        self.mail.send(
            new,
            "Confirm your new address for Trade Blackbox",
            "Open this link to sign in with this address from now on. It works for 24 hours, "
            "once:\n\n"
            f"{self._url('confirm', token)}\n\nIf you did not ask for this, ignore this message.",
        )

    # ---- second step

    def totp_start(self, s: Session) -> dict[str, str]:
        secret = totp.new_secret()
        with self.store.tx() as db:
            done = db.execute(
                "UPDATE users SET totp_pending = ? WHERE id = ? AND totp_secret IS NULL",
                (self.box.seal(secret), s.user_id),
            )
        if done.rowcount == 0:
            raise AccountError("The second step is on already.", 409)
        return {"secret": totp.grouped(secret)}

    def totp_uri(self, s: Session) -> str | None:
        user = self.store.one("SELECT * FROM users WHERE id = ?", s.user_id)
        secret = self._pending(user)
        return None if secret is None else totp.uri(secret, user["email"])

    def _pending(self, user: Any) -> str | None:
        """The key that waits for its first code; None without one, or with one that does not open:
        the trader starts again and gets a new one."""
        if user["totp_pending"] is None:
            return None
        try:
            return self.box.open(user["totp_pending"])
        except Unreadable:
            return None

    def totp_enable(self, s: Session, password: str, code: str) -> list[str]:
        self._limit(f"totp:{s.user_id}", 10, 900)
        user = self.store.one("SELECT * FROM users WHERE id = ?", s.user_id)
        if not self.hasher.verify(user["pw_hash"], password):
            raise AccountError("The password is wrong.", 401)
        secret = self._pending(user)
        if secret is None:
            raise AccountError("Start again: no key is waiting for a code.", 409)
        step = totp.check(secret, code, self.clock())
        if step is None:
            raise AccountError(
                "That code does not work. Check the time on the phone and try the next one."
            )
        codes = [secrets.token_hex(5) for _ in range(RECOVERY_CODES)]
        with self.store.tx() as db:
            # only the key this code was for, and only once: another tab may have begun again; and
            # only while the password is the one that was checked
            done = db.execute(
                "UPDATE users SET totp_secret = totp_pending, totp_pending = NULL, totp_last = ? "
                "WHERE id = ? AND totp_secret IS NULL AND totp_pending = ? AND pw_hash = ?",
                (step, s.user_id, user["totp_pending"], user["pw_hash"]),
            )
            if done.rowcount == 0:
                raise AccountError("The second step changed a moment ago. Reload the page.", 409)
            db.execute("DELETE FROM recovery WHERE user_id = ?", (s.user_id,))
            db.executemany(
                "INSERT INTO recovery (user_id, code_hash) VALUES (?,?)",
                [(s.user_id, digest(c)) for c in codes],
            )
            db.execute(
                "DELETE FROM sessions WHERE user_id = ? AND token_hash != ?",
                (s.user_id, s.token_hash),
            )
            self._drop_begun(db, s.user_id)
        self.mail.send(
            user["email"],
            "The second step is on",
            "Signing in to Trade Blackbox now asks for a code from your authenticator app. Other "
            "devices "
            "were signed out.\n\nIf you did not do this, reset your password: "
            f"{self.site_url}/reset",
        )
        return [f"{c[:5]}-{c[5:]}" for c in codes]

    def totp_disable(self, s: Session, password: str, code: str) -> None:
        self._limit(f"totp:{s.user_id}", 10, 900)
        user = self.store.one("SELECT * FROM users WHERE id = ?", s.user_id)
        wrong = AccountError("The password or the code is wrong.", 401)
        if not self.hasher.verify(user["pw_hash"], password):
            raise wrong
        # before the code: a recovery code works once and is not spent on an answer that says no
        self._no_live_key(s.user_id)
        if not self._second_factor_ok(user, code):
            raise wrong
        with self.store.tx() as db:
            self._unchanged(db, user, str(wrong))
            self._no_live_key(s.user_id)  # one may have been connected meanwhile
            db.execute(
                "UPDATE users SET totp_secret = NULL, totp_pending = NULL, totp_last = 0 WHERE "
                "id = ?",
                (s.user_id,),
            )
            db.execute("DELETE FROM recovery WHERE user_id = ?", (s.user_id,))
        self.mail.send(
            user["email"],
            "The second step is off",
            "Signing in to Trade Blackbox no longer asks for a code.\n\n"
            f"If you did not do this, reset your password now: {self.site_url}/reset",
        )

    def _no_live_key(self, user_id: int) -> None:
        if self.store.one("SELECT 1 FROM api_keys WHERE user_id = ? AND env = 'live'", user_id):
            raise AccountError("A live key needs the second step: disconnect the key first.", 409)

    def me(self, s: Session) -> dict[str, Any]:
        user = self.store.one("SELECT * FROM users WHERE id = ?", s.user_id)
        left = self.store.one(
            "SELECT COUNT(*) AS n FROM recovery WHERE user_id = ? AND used_ms IS NULL", s.user_id
        )["n"]
        return {
            "email": user["email"],
            "confirmed": user["confirmed_ms"] is not None,
            "second_step": user["totp_secret"] is not None,
            "recovery_left": left,
            "deletion_ms": user["deletion_ms"],
            "sessions": self.sessions(s),
        }

    # ---- to the operator: feedback and a request to delete everything (D113)

    def feedback(self, s: Session, text: str, about: str = "") -> None:
        """Kept in `app.db` and sent to the operator: a mail that fails loses nothing. `about`: the
        page the trader came from (`about_line`). The limit counts the trader's words only, and a
        page that is not known is left out: the message matters more than its label."""
        words = plain_text(text)
        if not words:
            raise AccountError("Write something first.")
        if len(words) > FEEDBACK_MAX:
            raise AccountError(f"Keep it under {FEEDBACK_MAX} characters.")
        self._limit(f"feedback:{s.user_id}", 5, 3600)
        if line := about_line(about):
            words = f"{line}\n\n{words}"
        with self.store.tx() as db:
            db.execute(
                "INSERT INTO feedback (user_id, sent_ms, text) VALUES (?,?,?)",
                (s.user_id, self.now(), words),
            )
        self.tell_owner(
            f"feedback from account {s.user_id}",
            f"Account {s.user_id} ({s.email}) wrote:\n\n{words}",
        )

    def request_deletion(self, s: Session, password: str) -> int:
        """Ask the operator to delete the account and all its data; the time of the request.
        Nothing is deleted here. Asked again, the first request stands."""
        self._limit(f"deletion-password:{s.user_id}", 10, 900)
        user = self.store.one("SELECT * FROM users WHERE id = ?", s.user_id)
        if not self.hasher.verify(user["pw_hash"], password):
            raise AccountError("The password is wrong.", 401)
        self._limit(f"deletion:{s.user_id}", 5, 3600)  # each one sends two mails
        with self.store.tx() as db:
            self._unchanged(db, user, "The password is wrong.")
            asked = db.execute(
                "SELECT deletion_ms FROM users WHERE id = ?", (s.user_id,)
            ).fetchone()[0]
            if asked is not None:
                return asked
            now = self.now()
            db.execute("UPDATE users SET deletion_ms = ? WHERE id = ?", (now, s.user_id))
        self.mail.send(
            s.email,
            "You asked to delete your Trade Blackbox account",
            "Your account, your key and all your recorded data will be deleted within "
            f"{DELETION_DAYS} days. You will get a message when it is done.\n\n"
            "Changed your mind, or it was not you? Cancel the request: "
            f"{self.site_url}/app#account",
        )
        self.tell_owner(
            f"account {s.user_id} asks to be deleted",
            f"Account {s.user_id} ({s.email}) asks for the deletion of everything, within "
            f"{DELETION_DAYS} days. On the server: docker/users.sh delete {s.user_id} "
            f"{shlex.quote(s.email)}",
        )
        return now

    def cancel_deletion(self, s: Session) -> None:
        with self.store.tx() as db:
            had = db.execute(
                "UPDATE users SET deletion_ms = NULL WHERE id = ? AND deletion_ms IS NOT NULL",
                (s.user_id,),
            ).rowcount
        if had:
            self.tell_owner(
                f"account {s.user_id} stays",
                f"Account {s.user_id} ({s.email}) cancelled the request to be deleted.",
            )
