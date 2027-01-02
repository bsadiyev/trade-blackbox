"""Connecting a trader's API key on the website (stage H4 part A, D70).

The website checks the form of the key, seals it with the supervisor's public key and hands it over;
from then on it keeps only the environment, the mask and the time. It cannot open the key again.
The trader comes from the web session only, never from the request.
"""

from __future__ import annotations

import base64
import contextlib
import threading
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from nacl.public import PublicKey

from ..alerts import first
from ..files import guard, is_file
from ..inbox import RULES_FILE
from .accounts import BLOCKED, AccountError, Accounts, Session
from .disk import DiskGuard
from .invitations import invite_only, is_invited, promised, queue
from .keys import NOTICE_VERSION, KeyFormError, check_key, masked, seal
from .supervisor import BUSY, FULL, REFUSED, UNREACHABLE, SupervisorClient, SupervisorDown

DOWN = "The recording service does not answer. Try again in a minute."
BY_INVITATION = "The beta is by invitation."
WHY = {
    REFUSED: "The firm refused this key. Check that it is active and of the chosen environment.",
    BUSY: "The firm asks to slow down. Try again in a few minutes.",
    UNREACHABLE: "The firm did not answer the check. Try again in a few minutes.",
    "env": "Keys of this environment cannot be connected on this server.",
    FULL: "This server takes no more keys for now. Try again later.",
}


def waiting_text(position: int) -> str:
    return (
        f"The server is full for now. You are number {position} on the waiting list; we will "
        "email you when a place is ready, then connect your key here."
    )


@dataclass(frozen=True)
class Place:
    """What a trader's place rested on before the firm checked the key."""

    invited: bool
    most: int | None  # the places of this server; None when the supervisor tells no limit


class NoPlace(Exception):
    """The place went to somebody else while the firm checked the key."""


class KeyService:
    def __init__(
        self,
        accounts: Accounts,
        allowed: tuple[str, ...],
        public: PublicKey | None,
        supervisor: SupervisorClient | None,
        *,
        traders: Path | None = None,
        inputs: Path | None = None,
        disk: DiskGuard | None = None,
        status: Callable[[str], None] = print,
    ) -> None:
        """`traders`, `inputs`: where workers record and where the website hands them the
        traders' inputs (D75); None = no own screens. `disk`: the room for one more trader.
        `status`: the site's log."""
        if allowed and (public is None or supervisor is None):
            raise ValueError("keys need the supervisor's public key and address")
        self.accounts = accounts
        self.store = accounts.store
        self.allowed = allowed
        self.public = public
        self.supervisor = supervisor
        self.traders = traders
        self.inputs = inputs
        for root in (traders, inputs):  # others write there: plain files only (D175)
            if root is not None:
                guard(root, lambda text: status(f"site: {text}"))
        self.disk = disk
        self.status = status
        self._changing: set[int] = set()  # traders whose key is being connected or removed now
        self._change_lock = threading.Lock()

    @contextlib.contextmanager
    def _change(self, user_id: int) -> Iterator[None]:
        """One change of a trader's key at a time: two tabs must not leave the website and the
        supervisor with two different keys."""
        with self._change_lock:
            if user_id in self._changing:
                raise AccountError("Your key is being changed already. Wait a moment.", 409)
            self._changing.add(user_id)
        try:
            yield
        finally:
            with self._change_lock:
                self._changing.discard(user_id)

    def _row(self, user_id: int) -> Any:
        return self.store.one("SELECT * FROM api_keys WHERE user_id = ?", user_id)

    def own(self, s: Session):
        """The trader's own screens (D75), or None on a site without them. The trader is the one
        of the web session; the folders are named by the account's number only."""
        from .own import Own

        if self.traders is None or self.inputs is None:
            return None
        uid = s.user_id
        return Own(
            uid,
            self.traders / str(uid),
            self.inputs / str(uid),
            recording=lambda: self.recording(uid),
            key_env=lambda: row["env"] if (row := self._row(uid)) else None,
            key_info=lambda: (
                {"env": row["env"], "masked": row["masked"], "added_ms": row["added_ms"]}
                if (row := self._row(uid))
                else None
            ),
        )

    # ---- the waiting list of the small beta (H5a, D112): first come, first invited

    def waiting(self, user_id: int) -> dict[str, Any] | None:
        """The trader's place on the waiting list: None when not on it. An invited trader has no
        number: the place is theirs."""
        row = self.store.one("SELECT joined_ms FROM waitlist WHERE user_id = ?", user_id)
        if is_invited(self.store, user_id):
            row = row or self.store.one(
                "SELECT invited_ms AS joined_ms FROM invitations WHERE user_id = ?", user_id
            )
            return {
                "joined_ms": row["joined_ms"] if row else None,
                "invited": True,
                "position": None,
            }
        if row is None:
            return None
        return {
            "joined_ms": row["joined_ms"],
            "invited": False,
            "position": self._behind(user_id) + 1,
        }

    def _behind(self, user_id: int) -> int:
        """How many traders wait before this one: all of them when it is not on the list."""
        line = queue(self.store)
        return line.index(user_id) if user_id in line else len(line)

    def _join(self, s: Session) -> AccountError:
        """Put the trader on the waiting list (once) and tell the operator; the error to raise. An
        invited one is on no list: the place is kept."""
        with self.store.tx() as db:
            if is_invited(self.store, s.user_id):
                return AccountError(WHY[FULL], 409)
            added = db.execute(
                "INSERT OR IGNORE INTO waitlist (user_id, joined_ms) VALUES (?, ?)",
                (s.user_id, self.accounts.now()),
            ).rowcount
            waiting = len(queue(self.store))
            position = self._behind(s.user_id) + 1
        if added:
            self.accounts.tell_owner(
                "the waiting list",
                f"Account {s.user_id} ({s.email}) joined the waiting list. Waiting: {waiting}. "
                "To invite: blackbox users admit",
            )
        return AccountError(waiting_text(position), 409)

    def recording(self, user_id: int) -> dict[str, Any] | None:
        """What the trader's worker is doing, as the supervisor tells it; None when it does not
        answer. Never anything of the key."""
        if self.supervisor is None:
            return None
        try:
            answer = self.supervisor.ask({"op": "status", "uid": user_id})
        except SupervisorDown:
            return None
        worker = answer.get("worker") if answer.get("ok") else None
        if not isinstance(worker, dict):
            return {"state": "none", "since_ms": None}
        return {"state": str(worker.get("state")), "since_ms": worker.get("since_ms")}

    def _has_rules(self, user_id: int) -> bool:
        """Rules were chosen with an earlier key: they stay with the next one (D140)."""
        folder = self.traders / str(user_id) if self.traders is not None else None
        return folder is not None and is_file(folder / RULES_FILE) and not first.offered(folder)

    def state(self, s: Session) -> dict[str, Any]:
        row = self._row(s.user_id)
        notice = self.store.one(
            "SELECT confirmed_ms FROM notices WHERE user_id = ? AND version = ?",
            s.user_id,
            NOTICE_VERSION,
        )
        return {
            "allowed": list(self.allowed),
            "notice_version": NOTICE_VERSION,
            "notice_confirmed_ms": notice["confirmed_ms"] if notice else None,
            "second_step": s.totp_on,
            "rules": self._has_rules(s.user_id),
            "waiting": None if row else self.waiting(s.user_id),
            "key": (
                {
                    "env": row["env"],
                    "masked": row["masked"],
                    "added_ms": row["added_ms"],
                    "recording": self.recording(s.user_id),
                }
                if row
                else None
            ),
        }

    def _places(self) -> tuple[int, int] | None:
        """(keys, places) as the supervisor counts them; None when it has no limit."""
        if self.supervisor is None:
            return None
        try:
            ping = self.supervisor.ask({"op": "ping"})
        except SupervisorDown:
            raise AccountError(DOWN, 503) from None
        keys, most = ping.get("keys"), ping.get("max")
        return (keys, most) if isinstance(keys, int) and isinstance(most, int) else None

    def _check_place(self, user_id: int, place: Place) -> None:
        """Called in the transaction that stores the key: what held before the firm's check may
        have changed meanwhile. `NoPlace` when it did."""
        if is_invited(self.store, user_id):
            return
        if invite_only(self.store):
            raise AccountError(BY_INVITATION, 403)
        if place.invited and self._behind(user_id):  # withdrawn: in the line like everyone else
            raise NoPlace
        kept = len(promised(self.store))
        if kept and place.most is not None:
            others = self.store.one(
                "SELECT COUNT(*) AS n FROM api_keys WHERE user_id != ?", user_id
            )["n"]
            if others + 1 + kept > place.most:
                raise NoPlace

    def connect(self, s: Session, env: str, text: str, notice: Any, read_only: Any) -> dict:
        with self._change(s.user_id):
            return self._connect(s, env, text, notice, read_only)

    def _connect(self, s: Session, env: str, text: str, notice: Any, read_only: Any) -> dict:
        if not self.allowed:
            raise AccountError("Connecting keys is not open on this server yet.", 403)
        if env not in self.allowed:
            raise AccountError(WHY["env"], 403)
        if invite_only(self.store) and not is_invited(self.store, s.user_id):
            del text
            raise AccountError(BY_INVITATION, 403)  # before the key goes anywhere (D211)
        if notice != NOTICE_VERSION:
            raise AccountError("The notice has changed. Reload the page and read it again.", 409)
        if read_only is not True:
            raise AccountError("Confirm that the key is Read Only.")
        if env == "live" and not s.totp_on:
            raise AccountError("Turn on the second step at sign-in before connecting a live key.")
        if self._row(s.user_id) is not None:
            raise AccountError("A key is connected already. Disconnect it first.", 409)
        try:
            key = check_key(text, env)
        except KeyFormError as exc:
            raise AccountError(str(exc)) from None
        self.accounts._limit(f"key:{s.user_id}", 5, 3600)
        places = self._places()
        place = Place(is_invited(self.store, s.user_id), places[1] if places else None)
        later = False
        if not place.invited:
            kept = len(promised(self.store))
            only_kept = bool(kept) and places is not None and places[1] - places[0] <= kept
            later = self._behind(s.user_id) > 0 or only_kept
        if later or (self.disk is not None and self.disk.full()):
            del key, text
            raise self._join(s)
        now = self.accounts.now()
        with self.store.tx() as db:
            db.execute(
                "INSERT OR IGNORE INTO notices (user_id, version, confirmed_ms) VALUES (?,?,?)",
                (s.user_id, NOTICE_VERSION, now),
            )
        assert self.public is not None and self.supervisor is not None
        sealed = base64.b64encode(seal(self.public, s.user_id, env, key)).decode("ascii")
        mask = masked(key)
        del key, text
        with self.store.tx() as db:  # should this website end before both sides agree (D190)
            db.execute("INSERT OR REPLACE INTO key_changes VALUES (?, ?)", (s.user_id, now))
        try:
            answer = self.supervisor.ask(
                {"op": "put", "uid": s.user_id, "env": env, "sealed": sealed}
            )
        except SupervisorDown:
            # it may have taken the key and only the answer was lost: nobody would know of it
            self._forget(s.user_id)
            raise AccountError(DOWN, 503) from None
        if not answer.get("ok"):
            self._agreed(s.user_id)  # the supervisor has taken nothing
            reason = answer.get("reason")
            if reason == FULL:
                raise self._join(s)
            raise AccountError(WHY.get(reason, "The key could not be connected."), 400)
        try:
            kept = self._keep(s, env, mask, place)
        except AccountError:
            self._forget(s.user_id)
            raise
        except NoPlace:
            self._forget(s.user_id)
            raise self._join(s) from None
        if not kept:
            raise self._give_back(s, env, mask)
        self.accounts.mail.send(
            s.email,
            "An API key was connected to Trade Blackbox",
            f"A {env} key ({mask}) was connected to your account.\n\n"
            "If you did not do this, revoke the key at the firm now (API Key Settings) and reset "
            f"your password: {self.accounts.site_url}/reset",
        )
        return self.state(s)

    def _keep(self, s: Session, env: str, mask: str, place: Place | None) -> bool:
        """Write down the key the supervisor has taken. False, and nothing written, when it is a
        live one and the second step was turned off while the firm checked it: asked in the same
        transaction, as `totp_disable` asks for the key. AccountError when the account was blocked
        or deleted meanwhile, or the beta became one by invitation; NoPlace when the place is gone.
        `place` None: a key that could not be given back, written down without these questions."""
        with self.store.tx() as db:
            row = db.execute(
                "SELECT totp_secret, blocked_ms FROM users WHERE id = ?", (s.user_id,)
            ).fetchone()
            if row is None or row["blocked_ms"] is not None:
                raise AccountError(BLOCKED, 403)
            if place is not None:
                self._check_place(s.user_id, place)
                if env == "live" and row["totp_secret"] is None:
                    return False
            db.execute("DELETE FROM waitlist WHERE user_id = ?", (s.user_id,))
            db.execute(
                "INSERT OR REPLACE INTO api_keys (user_id, env, masked, added_ms) VALUES (?,?,?,?)",
                (s.user_id, env, mask, self.accounts.now()),
            )
            db.execute("DELETE FROM key_changes WHERE user_id = ?", (s.user_id,))
        return True

    def _agreed(self, user_id: int) -> None:
        with self.store.tx() as db:
            db.execute("DELETE FROM key_changes WHERE user_id = ?", (user_id,))

    def _give_back(self, s: Session, env: str, mask: str) -> AccountError:
        """A live key that came without the second step leaves the supervisor again; the error to
        raise. One that cannot be removed now is shown as connected: the trader can disconnect
        it."""
        off = "The second step was turned off while the key was checked."
        if self._forget(s.user_id):
            return AccountError(f"{off} Turn it on and connect the key again.", 409)
        self._keep(s, env, mask, None)
        return AccountError(f"{off} Disconnect the key, or turn the second step on again.", 409)

    def _forget(self, user_id: int) -> bool:
        """Ask the supervisor to drop a key it should not have; False when it does not answer:
        `take_back` asks again."""
        assert self.supervisor is not None
        try:
            done = bool(self.supervisor.ask({"op": "drop", "uid": user_id}).get("ok"))
        except SupervisorDown:
            return False
        if done:
            self._agreed(user_id)
        return done

    def take_back(self) -> None:
        """Drop the keys whose connecting did not come to an end: the supervisor may have taken one
        that the website knows nothing of (D190). Asked again until the supervisor confirms."""
        for row in self.store.all("SELECT user_id FROM key_changes ORDER BY user_id"):
            user_id = row["user_id"]
            try:
                with self._change(user_id):
                    if self.store.one("SELECT 1 FROM key_changes WHERE user_id = ?", user_id):
                        if not self._forget(user_id):
                            return  # nor for the others now
                        self.status(f"site: trader {user_id}: a key left half connected is removed")
            except AccountError:
                continue  # it is being connected now

    def disconnect(self, s: Session) -> dict:
        with self._change(s.user_id):
            return self._disconnect(s)

    def _disconnect(self, s: Session) -> dict:
        row = self._row(s.user_id)
        if row is None:
            left = self.store.one("SELECT 1 FROM key_changes WHERE user_id = ?", s.user_id)
            if left and not self._forget(s.user_id):
                raise AccountError(DOWN, 503)
            return self.state(s)
        try:
            answer = (
                self.supervisor.ask({"op": "drop", "uid": s.user_id}) if self.supervisor else {}
            )
        except SupervisorDown:
            raise AccountError(DOWN, 503) from None
        if self.supervisor is not None and not answer.get("ok"):
            raise AccountError(DOWN, 503)
        with self.store.tx() as db:
            db.execute("DELETE FROM api_keys WHERE user_id = ?", (s.user_id,))
        self.accounts.mail.send(
            s.email,
            "The API key was disconnected from Trade Blackbox",
            f"The {row['env']} key ({row['masked']}) was removed from your account; your recorded "
            "data stays. To be sure it is never used again, revoke it at the firm too.",
        )
        return self.state(s)
