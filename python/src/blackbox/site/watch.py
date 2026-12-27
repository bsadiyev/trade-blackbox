"""A mail to the trader when recording stopped, and one when it is back (D132).

Once a minute the website asks the supervisor how each connected key is doing:

- nothing recorded for 5 minutes: a mail, and another when recording is back. At most two such
  interruptions within 24 hours, so a long trouble at the firm does not use up the mail service
  that sign-in needs;
- the key refused by the firm: a mail at once, because recording does not come back by itself;
- a supervisor that does not answer: its workers ended with it, so it counts as nothing recorded.

What was told is kept in `app.db`: a restart of the website neither repeats a mail nor forgets that
the return is still to be told. A mail holds no key and no trade data (D65). The workers know
nothing of mail: the website, which has the address, sends it.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from typing import Any

from ..days import lasted, new_york_clock, trading_day
from .accounts import DAY, MINUTE, Accounts
from .supervisor import SupervisorDown

EVERY_S = 60.0
SILENT_MS = 5 * MINUTE
MOST_A_DAY = 2
STUCK = ("failed", "none")  # it does not start again by itself


def _when(ms: int, now: int) -> str:
    """The time in New York, with the date when that is not today."""
    text, day = f"{new_york_clock(ms)} New York time", trading_day(ms)
    return text if day == trading_day(now) else f"{text} on {day.day} {day:%B}"


class RecordingWatch:
    def __init__(
        self,
        accounts: Accounts,
        supervisor: Any,
        *,
        status: Callable[[str], None] = print,
        also: Callable[[], None] = lambda: None,
    ) -> None:
        """`supervisor`: the `SupervisorClient`. `also`: done before each look."""
        self.accounts = accounts
        self.supervisor = supervisor
        self.status = status
        self.also = also
        # when a trader was first seen not recording: for a supervisor that is down or started
        # again and does not know since when
        self.first: dict[int, int] = {}

    def _ask(self, user_id: int) -> tuple[str, bool | None, int | None]:
        """(state, whether it records, since when), None where the supervisor does not say."""
        answer = self.supervisor.ask({"op": "status", "uid": user_id})
        if not answer.get("ok"):
            return "", None, None
        if not answer.get("key"):
            return "none", False, None
        worker = answer.get("worker")
        if not isinstance(worker, dict):
            return "", False, None  # its turn to start has not come yet
        recording = worker.get("recording")
        if not isinstance(recording, bool):
            return "", None, None  # a release that does not say
        return str(worker.get("state")), recording, worker.get("changed_ms") or None

    def look(self) -> None:
        """One look at every connected key."""
        now = self.accounts.now()
        store = self.accounts.store
        with store.tx() as db:
            # over: the trader disconnected the key, or connected another one since
            db.execute(
                "UPDATE interruptions SET back_ms = ? WHERE back_ms IS NULL AND NOT EXISTS "
                "(SELECT 1 FROM api_keys k WHERE k.user_id = interruptions.user_id "
                "AND k.added_ms <= interruptions.down_ms)",
                (now,),
            )
            db.execute(
                "DELETE FROM interruptions WHERE back_ms IS NOT NULL AND told_ms <= ?", (now - DAY,)
            )
        keys = store.all(
            "SELECT k.user_id, k.added_ms, u.email FROM api_keys k JOIN users u "
            "ON u.id = k.user_id ORDER BY k.user_id"
        )
        self.first = {k["user_id"]: self.first.get(k["user_id"], 0) for k in keys}
        answers = True
        for k in keys:
            uid = k["user_id"]
            state, recording, changed = "", False, None
            if answers:
                try:
                    state, recording, changed = self._ask(uid)
                except SupervisorDown:
                    answers = False  # nor for the others: no waiting for each of them
            if recording is not False:
                self.first[uid] = 0
                if recording:
                    self._back(uid, k["email"], changed, now)
                continue
            self.first[uid] = self.first[uid] or now
            since = max(min(changed or now, self.first[uid]), k["added_ms"])
            self._down(uid, k["email"], state, since, now)

    def _open(self, user_id: int) -> Any:
        """The interruption the trader was told of and that is not over."""
        return self.accounts.store.one(
            "SELECT * FROM interruptions WHERE user_id = ? AND back_ms IS NULL", user_id
        )

    def _down(self, user_id: int, email: str, state: str, since: int, now: int) -> None:
        told = self._open(user_id)
        if state == "refused":
            if told is None or not told["refused"]:
                self._refused(user_id, email, told, since, now)
            return
        if told is not None or now - since < SILENT_MS:
            return
        with self.accounts.store.tx() as db:
            before = db.execute(
                "SELECT COUNT(*) FROM interruptions WHERE user_id = ? AND NOT refused "
                "AND told_ms > ?",
                (user_id, now - DAY),
            ).fetchone()[0]
            if before >= MOST_A_DAY:
                return
            # noted before it is sent: a mail is never repeated
            db.execute(
                "INSERT INTO interruptions (user_id, down_ms, told_ms) VALUES (?,?,?)",
                (user_id, since, now),
            )
        text = (
            f"Recording stopped at {_when(since, now)}. While this lasts, trades are not recorded "
            "and no alert can come. "
        )
        if state in STUCK:
            text += (
                "It does not start again by itself. Disconnect the key in Settings and connect it "
                f"again: {self.accounts.site_url}/app#connection\nIf that does not help, use "
                '"Send feedback" in Settings.'
            )
        else:
            text += "It keeps trying by itself."
        if before + 1 == MOST_A_DAY:
            text += (
                "\n\nThis is the second interruption within 24 hours. No mail comes about a third "
                "one; the session screen always shows whether recording runs."
            )
        self._send(user_id, email, "recording stopped", text)

    def _refused(self, user_id: int, email: str, told: Any, since: int, now: int) -> None:
        with self.accounts.store.tx() as db:
            if told is None:
                db.execute(
                    "INSERT INTO interruptions (user_id, down_ms, told_ms, refused) "
                    "VALUES (?,?,?,1)",
                    (user_id, since, now),
                )
            else:
                db.execute("UPDATE interruptions SET refused = 1 WHERE id = ?", (told["id"],))
        self._send(
            user_id,
            email,
            "the firm refused your API key",
            "The firm refused your API key, so recording has stopped. It may have been revoked or "
            "have expired. Connect a new Read Only key in Settings: "
            f"{self.accounts.site_url}/app#connection",
        )

    def _back(self, user_id: int, email: str, changed: int | None, now: int) -> None:
        told = self._open(user_id)
        if told is None:
            return
        back = max(min(changed or now, now), told["down_ms"])
        with self.accounts.store.tx() as db:
            db.execute("UPDATE interruptions SET back_ms = ? WHERE id = ?", (back, told["id"]))
        self._send(
            user_id,
            email,
            "recording is back",
            f"Recording is back since {_when(back, now)}, after {lasted(back - told['down_ms'])}. "
            "A trade that closed or changed in between is flagged.",
        )

    def _send(self, user_id: int, email: str, subject: str, text: str) -> None:
        self.status(f"site: trader {user_id}: {subject}, told by mail")
        self.accounts.mail.send(email, f"Trade Blackbox: {subject}", text)

    def start(self, every_s: float = EVERY_S) -> threading.Thread:
        """Look now and then, beside the website, until it ends."""

        def run() -> None:
            while True:
                for step in (self.also, self.look):
                    try:
                        step()
                    except Exception as exc:  # the next one comes all the same
                        self.status(f"site: recordings: {type(exc).__name__}")
                time.sleep(every_s)

        thread = threading.Thread(target=run, name="recordings", daemon=True)
        thread.start()
        return thread
