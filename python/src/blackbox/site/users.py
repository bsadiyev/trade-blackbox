"""`blackbox users`: the operator's tools for the accounts of the small beta (H5a, D112).

A command on the server, not a page: a page with power over every account would be worth more to an
attacker than the rest of the website. It works on `app.db` and asks the supervisor to drop a key;
the trader's recorded folders are erased through the supervisor's control socket only
(`docker/users.sh delete` does both).

It never shows a key, a password, a code or a trader's trades.
"""

from __future__ import annotations

import shutil
import time
from pathlib import Path
from typing import Any

from .accounts import Accounts
from .invitations import invite_only, is_invited, promised, queue
from .supervisor import SupervisorClient, SupervisorDown


class UsersError(Exception):
    """A request the command refuses: the message says why."""


def _day(ms: int | None) -> str:
    return time.strftime("%Y-%m-%d", time.gmtime(ms / 1000)) if ms else "-"


class Users:
    def __init__(
        self,
        accounts: Accounts,
        supervisor: SupervisorClient | None,
        *,
        keys_on: bool = True,
        home: Path | None = None,
    ) -> None:
        """`keys_on`: the site takes keys, so a supervisor should answer. `home`: the site's folder,
        with what an account's demo keeps."""
        self.accounts = accounts
        self.store = accounts.store
        self.supervisor = supervisor
        self.keys_on = keys_on
        self.home = home

    def _user(self, user_id: int) -> Any:
        row = self.store.one("SELECT * FROM users WHERE id = ?", user_id)
        if row is None:
            raise UsersError(f"there is no account {user_id}")
        return row

    def _close(self, user_id: int) -> bool:
        """Block the account, then stop the recording and forget the key; True when there was one.
        In this order: from the block on the website keeps no key for the account, so none that
        is being connected now can come after the drop (D190)."""
        had = self.store.one("SELECT 1 FROM api_keys WHERE user_id = ?", user_id) is not None
        asks = self.supervisor is not None
        if self.supervisor is not None:
            try:
                self.supervisor.ask({"op": "ping"})
            except SupervisorDown:
                if self.keys_on or had:
                    raise UsersError(
                        "the supervisor does not answer: nothing was changed"
                    ) from None
                asks = False  # keys are off and this account has none: there is no supervisor
        with self.store.tx() as db:
            db.execute(
                "UPDATE users SET blocked_ms = COALESCE(blocked_ms, ?) WHERE id = ?",
                (self.accounts.now(), user_id),
            )
            for table in ("sessions", "tickets", "waitlist", "invitations", "links"):
                db.execute(f"DELETE FROM {table} WHERE user_id = ?", (user_id,))
        if self.supervisor is not None and asks:
            try:
                answer = self.supervisor.ask({"op": "drop", "uid": user_id})
            except SupervisorDown:
                answer = {}
            if not answer.get("ok"):
                raise UsersError(
                    f"account {user_id} is blocked, but the supervisor did not confirm that its "
                    "key is dropped: run the command again"
                )
            had = had or bool(answer.get("had"))
        with self.store.tx() as db:
            db.execute("DELETE FROM api_keys WHERE user_id = ?", (user_id,))
        return had

    # ---- what the operator sees

    def rows(self) -> list[dict[str, Any]]:
        users = self.store.all(
            "SELECT u.id, u.email, u.created_ms, u.confirmed_ms, u.blocked_ms, u.deletion_ms, "
            "u.totp_secret IS NOT NULL AS second, k.env, "
            "(SELECT MAX(seen_ms) FROM sessions s WHERE s.user_id = u.id) AS seen_ms "
            "FROM users u LEFT JOIN api_keys k ON k.user_id = u.id ORDER BY u.id"
        )
        invited, asked = set(promised(self.store)), queue(self.store)
        out = []
        for u in users:
            if u["blocked_ms"]:
                state = "blocked"
            elif u["env"]:
                state = f"key {u['env']}"
            elif u["id"] in invited:
                state = "invited"
            elif u["id"] in asked:
                state = f"asked for a place, #{asked.index(u['id']) + 1}"
            elif u["confirmed_ms"]:
                state = "no key"
            else:
                state = "unconfirmed"
            if u["deletion_ms"]:
                state += f", asks for deletion since {_day(u['deletion_ms'])}"
            out.append(
                {
                    "id": u["id"],
                    "email": u["email"],
                    "state": state,
                    "second": bool(u["second"]),
                    "created": _day(u["created_ms"]),
                    "seen": _day(u["seen_ms"]),
                }
            )
        return out

    def summary(self) -> str:
        rows = self.rows()
        keys = sum(1 for r in rows if r["state"].startswith("key"))
        places = ""
        if self.supervisor is not None and self.keys_on:
            try:
                ping = self.supervisor.ask({"op": "ping"})
                if "max" in ping:
                    places = f" of {ping['max']} places, {ping.get('recording', 0)} recording"
            except SupervisorDown:
                places = " (the supervisor does not answer)"
        return (
            f"{len(rows)} accounts, {keys} keys{places}, {len(promised(self.store))} promised, "
            f"{len(queue(self.store))} asked for a place"
        )

    def mode(self) -> str:
        if invite_only(self.store):
            return "invite-only is on: only an invited account can connect a key"
        return "invite-only is off: a free place goes to the waiting list, then to whoever connects"

    def table(self) -> str:
        rows = self.rows()
        head = ("id", "email", "state", "2nd step", "created", "last seen")
        body = [
            (
                str(r["id"]),
                r["email"],
                r["state"],
                "on" if r["second"] else "-",
                r["created"],
                r["seen"],
            )
            for r in rows
        ]
        widths = [max(len(x[i]) for x in [head, *body]) for i in range(len(head))]
        lines = [
            "  ".join(c.ljust(w) for c, w in zip(line, widths, strict=True)).rstrip()
            for line in [head, *body]
        ]
        return "\n".join([*lines, "", self.summary(), self.mode()])

    def feedback(self, count: int) -> str:
        """The latest `count` messages of the traders, the newest last."""
        if count < 1:
            raise UsersError("show at least one")
        rows = self.store.all(
            "SELECT f.sent_ms, f.text, u.id, u.email FROM feedback f JOIN users u "
            "ON u.id = f.user_id ORDER BY f.id DESC LIMIT ?",
            count,
        )
        if not rows:
            return "no feedback yet"
        return "\n\n".join(
            f"{_day(r['sent_ms'])}  account {r['id']} ({r['email']})\n{r['text']}"
            for r in reversed(rows)
        )

    # ---- what the operator does

    def block(self, user_id: int) -> str:
        """No sign-in, every session ended, the key dropped. The recorded data stays."""
        already = self._user(user_id)["blocked_ms"]
        had = self._close(user_id)  # also when blocked: the drop may have failed the last time
        said = "is blocked already" if already else "blocked"
        return f"account {user_id} {said}" + ("; its key was dropped" if had else "")

    def unblock(self, user_id: int) -> str:
        u = self._user(user_id)
        if not u["blocked_ms"]:
            return f"account {user_id} is not blocked"
        with self.store.tx() as db:
            db.execute("UPDATE users SET blocked_ms = NULL WHERE id = ?", (user_id,))
        if invite_only(self.store):
            return f"account {user_id} unblocked; to connect a key it needs: invite {user_id}"
        return f"account {user_id} unblocked; the trader connects the key again"

    def set_invite_only(self, value: str | None) -> str:
        """Turn the beta by invitation "on" or "off" (D211); None only tells. The website reads it
        at every key, so nothing starts again. Who is connected stays, and counts as invited."""
        if value is not None:
            with self.store.tx() as db:
                db.execute("INSERT OR REPLACE INTO settings VALUES ('invite_only', ?)", (value,))
                if value == "on":
                    db.execute(
                        "INSERT OR IGNORE INTO invitations "
                        "SELECT user_id, added_ms, NULL, 0 FROM api_keys"
                    )
        return f"{self.mode()}\n{self.summary()}{self._too_many()}"

    def _places(self) -> tuple[int, int] | None:
        """(keys, places) as the supervisor counts them; None when it tells no limit."""
        if self.supervisor is None:
            return None
        ping = self.supervisor.ask({"op": "ping"})
        return (ping.get("keys", 0), ping["max"]) if "max" in ping else None

    def _taken(self, places: tuple[int, int]) -> int:
        """Keys by the supervisor's count or by `app.db`, whichever has more: a key may have been
        connected since the supervisor was asked."""
        return max(places[0], self.store.one("SELECT COUNT(*) AS n FROM api_keys")["n"])

    def _too_many(self) -> str:
        """A line for the operator when more places are promised than there are."""
        try:
            places = self._places() if self.keys_on else None
        except SupervisorDown:
            return ""
        if places is None or self._taken(places) + len(promised(self.store)) <= places[1]:
            return ""
        return "\nmore places are promised than are free: some invited traders will have to wait"

    def _promise(self, db: Any, user_id: int) -> None:
        """The invitation, and the same in the form that 0.4.27 and older read."""
        now = self.accounts.now()
        db.execute(
            "INSERT OR REPLACE INTO invitations VALUES (?, ?, "
            "(SELECT mailed_ms FROM invitations WHERE user_id = ?), 1)",
            (user_id, now, user_id),
        )
        if db.execute("SELECT 1 FROM api_keys WHERE user_id = ?", (user_id,)).fetchone() is None:
            db.execute(
                "INSERT OR IGNORE INTO waitlist (user_id, joined_ms) VALUES (?, ?)", (user_id, now)
            )
            db.execute("UPDATE waitlist SET invited_ms = ? WHERE user_id = ?", (now, user_id))

    def _tell_invited(self, user_id: int, email: str) -> bool:
        """The mail of an invitation. One that did not go out is not noted as sent, so that
        `invite` sends it again."""
        sent = self.accounts.mail.send(
            email,
            "A place is ready for you on Trade Blackbox",
            "A place for recording with your own key is ready. Sign in and connect your key "
            f"in Settings: {self.accounts.site_url}/app#connection\n\n"
            "The place is kept for you; if you no longer want it, just ignore this message.",
        )
        if sent:
            with self.store.tx() as db:
                db.execute(
                    "UPDATE invitations SET mailed_ms = ? WHERE user_id = ?",
                    (self.accounts.now(), user_id),
                )
        return sent

    def invite(self, user_id: int) -> str:
        """Keep a place for this account, whether or not it asked for one, and tell it by mail."""
        self._user(user_id)
        if not self.keys_on:
            raise UsersError("this server takes no keys (BLACKBOX_KEYS is empty): nobody invited")
        down, places = False, None
        try:
            places = self._places()
        except SupervisorDown:
            down = True
        with self.store.tx() as db:
            u = self._user(user_id)
            if u["blocked_ms"]:
                raise UsersError(f"account {user_id} is blocked: unblock it first")
            if not u["confirmed_ms"]:
                raise UsersError(f"account {user_id} has not confirmed its address yet")
            before = self.store.one("SELECT * FROM invitations WHERE user_id = ?", user_id)
            keyed = self.store.one("SELECT 1 FROM api_keys WHERE user_id = ?", user_id) is not None
            if not keyed and not is_invited(self.store, user_id):
                if down:
                    raise UsersError("the supervisor does not answer: nothing was changed")
                kept = len(promised(self.store))
                if places is not None and self._taken(places) + kept >= places[1]:
                    raise UsersError(
                        f"every place is taken or promised ({places[1]} places, "
                        f"{self._taken(places)} keys, {kept} promised): nothing was changed"
                    )
            if before is None or not before["by_operator"]:
                self._promise(db, user_id)
        if keyed:
            return f"account {user_id} has a key connected and keeps its place; no mail was sent"
        if before is not None and before["mailed_ms"]:
            return f"account {user_id} is invited already; no second mail was sent"
        if not self._tell_invited(user_id, u["email"]):
            return (
                f"account {user_id} is invited, but the mail could not be sent: run the command "
                f"again, or write to {u['email']} yourself"
            )
        return f"account {user_id} is invited; the mail went to {u['email']}"

    def uninvite(self, user_id: int) -> str:
        """Withdraw an invitation; the account leaves the waiting list too, and may ask again."""
        self._user(user_id)
        with self.store.tx() as db:
            if self.store.one("SELECT 1 FROM api_keys WHERE user_id = ?", user_id) is not None:
                raise UsersError(
                    f"account {user_id} has a key connected: nothing was changed. "
                    f"`block {user_id}` stops the recording and drops the key"
                )
            if self.store.one("SELECT 1 FROM invitations WHERE user_id = ?", user_id) is None:
                raise UsersError(f"account {user_id} is not invited")
            for table in ("invitations", "waitlist"):
                db.execute(f"DELETE FROM {table} WHERE user_id = ?", (user_id,))
        return f"the invitation of account {user_id} is withdrawn; no mail was sent"

    def admit(self, count: int) -> str:
        """Invite the first `count` traders of the waiting list by mail."""
        if count < 1:
            raise UsersError("admit at least one")
        with self.store.tx() as db:
            ids = queue(self.store)[:count]
            for user_id in ids:
                self._promise(db, user_id)
        if not ids:
            return "nobody is waiting"
        failed = [i for i in ids if not self._tell_invited(i, self._user(i)["email"])]
        said = f"invited {len(ids)}: " + ", ".join(map(str, ids))
        for user_id in failed:
            said += f"\nthe mail to account {user_id} could not be sent: run `invite {user_id}`"
        return said + self._too_many()

    def remove(self, user_id: int, email: str) -> str:
        """The account and everything of it in `app.db`, after the key is dropped. `email` must be
        the account's own: a typo in the number deletes nothing."""
        u = self._user(user_id)
        if (email or "").strip().lower() != u["email"]:
            raise UsersError(f"account {user_id} has another address: nothing was deleted")
        self._close(user_id)
        with self.store.tx() as db:
            db.execute("DELETE FROM users WHERE id = ?", (user_id,))
        if self.home is not None:
            shutil.rmtree(self.home / "users" / str(int(user_id)), ignore_errors=True)
        self.accounts.mail.send(
            u["email"],
            "Your Trade Blackbox account is deleted",
            "Your account, your key and your recorded data were deleted from Trade Blackbox. "
            "If you connected a key, revoke it at the firm too (API Key Settings).",
        )
        return f"account {user_id} deleted"
