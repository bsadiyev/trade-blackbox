"""Telegram (stage 8, D42): alerts and the day summary through the Bot API.

The Bot API takes the token in the URL path (`/bot<token>/sendMessage`), so the URL is a secret:
no message, status line or exception text built here contains it. httpx error texts can carry the
request URL, so only the exception's class name is kept, and its INFO log lines (which print the
URL) are silenced. Chat ids are personal data: they are sent to Telegram and printed by
`telegram chat-id` on the trader's own console, never written to the raw log or a report.

Sending runs on one worker thread with a short queue (the sound's design, stage 7): the
recorder's asyncio thread never waits for the network. When many alerts come at once, messages
beyond the queue are dropped from Telegram only; `alerts_<day>.jsonl` still has every alert.
"""

from __future__ import annotations

import logging
import queue
import threading
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING, Any

import httpx

from .accounts import AccountNo, account_text, with_names, without_digits
from .breaks import alert_label
from .days import NEW_YORK
from .sessions import resume_text

if TYPE_CHECKING:
    from .alerts.engine import Alert

API_URL = "https://api.telegram.org"
TELEGRAM_META = "telegram"  # raw log `meta` record written by `record` at every start
MAX_TEXT = 4000  # the Bot API limit is 4096 characters
QUEUE_SIZE = 20
MIN_GAP_SEC = 1.0  # Telegram allows about one message per second to one chat
MAX_RETRY_AFTER_SEC = 30.0
TIMEOUT_SEC = 10.0
# A network error or a 5xx is tried again after these waits (seen on the owner's link, 2026-12-09:
# about 1 call in 12 failed with ConnectError). A timeout retried may rarely send a message twice.
NETWORK_WAITS_SEC = (1.0, 3.0)
# the color and the shape of the level, as on the screens (D138)
SEVERITY_MARK = {"info": "⚪", "pause": "⚠️", "violation": "♦️", "limit": "🟪"}

# httpx logs every request URL at INFO; the URL holds the token.
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)

Status = Callable[[str], None]


class TelegramError(Exception):
    """A failed Bot API call. The text never contains the token, the URL or a chat id."""


class Transient(TelegramError):
    """A network error or a server error (5xx): worth another try."""


class RateLimited(TelegramError):
    def __init__(self, method: str, retry_after: float | None) -> None:
        super().__init__(f"{method}: too many requests (retry after {retry_after or '?'} s)")
        self.retry_after = retry_after


class Bot:
    """Synchronous Bot API client: `sendMessage`, `getMe`, `getUpdates`. Nothing else."""

    def __init__(
        self,
        token: str,
        *,
        transport: httpx.BaseTransport | None = None,
        timeout: float = TIMEOUT_SEC,
        sleep: Callable[[float], None] = time.sleep,
        waits: tuple[float, ...] = NETWORK_WAITS_SEC,
    ) -> None:
        self._token = token
        self._sleep = sleep
        self._waits = waits
        self._client = httpx.Client(base_url=API_URL, timeout=timeout, transport=transport)

    def close(self) -> None:
        self._client.close()

    def _call(self, method: str, payload: dict[str, Any] | None = None) -> Any:
        """One API call; a `Transient` failure is tried again after each of `waits`."""
        for wait in (*self._waits, None):
            try:
                return self._call_once(method, payload)
            except Transient:
                if wait is None:
                    raise
                self._sleep(wait)

    def _call_once(self, method: str, payload: dict[str, Any] | None) -> Any:
        try:
            resp = self._client.post(f"/bot{self._token}/{method}", json=payload or {})
        except httpx.HTTPError as exc:
            # str(exc) may contain the URL: keep the class name only, and drop the chain
            raise Transient(f"{method}: network error ({type(exc).__name__})") from None
        try:
            body = resp.json()
        except ValueError:
            body = {}
        if not isinstance(body, dict):
            body = {}
        if resp.status_code == 429 or body.get("error_code") == 429:
            retry = (body.get("parameters") or {}).get("retry_after")
            retry = float(retry) if isinstance(retry, (int, float)) else None
            raise RateLimited(method, retry)
        if resp.status_code != 200 or not body.get("ok"):
            text = str(body.get("description") or "")[:200]
            if self._token in text:  # never expected; never printed either
                text = ""
            hint = " (the token was refused: check TG_BOT_TOKEN)" if resp.status_code == 401 else ""
            error = Transient if resp.status_code >= 500 else TelegramError
            raise error(f"{method}: HTTP {resp.status_code} {text}".rstrip() + hint)
        return body.get("result")

    def send(self, chat_id: str, text: str) -> None:
        if len(text) > MAX_TEXT:
            text = text[: MAX_TEXT - 1] + "…"
        self._call(
            "sendMessage",
            {"chat_id": chat_id, "text": text, "disable_web_page_preview": True},
        )

    def username(self) -> str:
        me = self._call("getMe") or {}
        return str(me.get("username") or "")

    def chats(self) -> list[dict[str, str]]:
        """Chats that wrote to the bot recently (getUpdates keeps them about 24 hours)."""
        updates = self._call("getUpdates", {"allowed_updates": ["message"]}) or []
        found: dict[str, dict[str, str]] = {}
        for upd in updates:
            msg = upd.get("message") or upd.get("edited_message") if isinstance(upd, dict) else None
            chat = msg.get("chat") if isinstance(msg, dict) else None
            if not isinstance(chat, dict) or "id" not in chat:
                continue
            name = " ".join(
                str(chat[k]) for k in ("first_name", "last_name") if chat.get(k)
            ) or str(chat.get("title") or "")
            found[str(chat["id"])] = {
                "id": str(chat["id"]),
                "type": str(chat.get("type") or ""),
                "name": name,
                "username": str(chat.get("username") or ""),
            }
        return list(found.values())


class Outbox:
    """Queue of (chat id, text) sent one by one on a worker thread."""

    def __init__(
        self,
        bot: Bot,
        *,
        status: Status,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
        queue_size: int = QUEUE_SIZE,
    ) -> None:
        self.bot = bot
        self.status = status
        self.sleep = sleep
        self.clock = clock
        self._queue: queue.Queue[tuple[str, str] | None] = queue.Queue(maxsize=queue_size)
        self._thread: threading.Thread | None = None
        self._last_sent: dict[str, float] = {}  # by chat: the last message, or the next one's turn
        self._turns = threading.Lock()  # `deliver` is also called beside the thread
        self.sent = 0
        self.dropped = 0
        self.errors = 0
        self.last_error: str | None = None

    def put(self, chat_id: str, text: str) -> bool:
        """Queue one message; never blocks. False when the queue is full (message dropped)."""
        if self._thread is None:
            self._thread = threading.Thread(target=self._run, name="telegram", daemon=True)
            self._thread.start()
        try:
            self._queue.put_nowait((chat_id, text))
            return True
        except queue.Full:
            self.dropped += 1
            return False

    def close(self, timeout: float = 5.0) -> None:
        """Send what is queued, waiting at most `timeout` seconds."""
        if self._thread is not None:
            try:
                self._queue.put(None, timeout=timeout)
            except queue.Full:
                pass
            else:
                self._thread.join(timeout)
        if self.dropped or self.errors:
            self.status(
                f"telegram: {self.sent} sent, {self.errors} failed, {self.dropped} dropped "
                "(every alert is still in alerts_<day>.jsonl)"
            )

    def close_bot(self) -> None:
        """Close the connection, after `close`. Not while a message is still on its way: it would
        be lost, and the connection ends with the program anyway."""
        if self._thread is None or not self._thread.is_alive():
            self.bot.close()

    def _run(self) -> None:
        while True:
            item = self._queue.get()
            if item is None:
                return
            try:
                self.deliver(*item)
            except Exception as exc:  # never end the thread; never print exception text
                self.errors += 1
                self.status(f"telegram: message not sent ({type(exc).__name__})")

    def deliver(self, chat_id: str, text: str) -> bool:
        """Send now, keeping the gap per chat; one retry after a 429. True when sent."""
        for attempt in (1, 2):
            with self._turns:  # held only to take a turn, never while a message is sent
                now, last = self.clock(), self._last_sent.get(chat_id)
                wait = 0.0 if last is None else max(0.0, MIN_GAP_SEC - (now - last))
                self._last_sent[chat_id] = now + wait
            if wait > 0:
                self.sleep(wait)
            try:
                self.bot.send(chat_id, text)
            except RateLimited as exc:
                if attempt == 2:
                    return self._failed(exc)
                self.sleep(min(exc.retry_after or MIN_GAP_SEC, MAX_RETRY_AFTER_SEC))
                continue
            except TelegramError as exc:
                return self._failed(exc)
            finally:
                with self._turns:  # a turn taken meanwhile is later than now and stays
                    self._last_sent[chat_id] = max(self._last_sent[chat_id], self.clock())
            self.sent += 1
            return True
        return False

    def _failed(self, exc: TelegramError) -> bool:
        self.errors += 1
        self.last_error = str(exc)
        if self.errors == 1 or self.errors % 10 == 0:
            self.status(f"telegram: message not sent: {exc}")
        return False


# --------------------------------------------------------------------------- texts


def alert_text(
    alert: Alert, *, second: bool = False, names: dict[int, AccountNo] | None = None, more: str = ""
) -> str:
    mark = SEVERITY_MARK.get(alert.severity, "•")
    said = {"code": alert.code, "severity": alert.severity, "message": alert.message}
    head = f"{mark} {alert_label(said)}"
    where = []
    if alert.symbol:
        where.append(alert.symbol)
    if alert.trade_no is not None:
        where.append(f"trade {alert.trade_no}")
    # the last digits of the account number are for the trader only (D114); never an id
    names = {} if second else names or {}
    account = names.get(alert.account, alert.account)
    if account is not None and (account != 1 or getattr(account, "label", None)):
        where.append(account_text(account, capital=False))
    lines = [head, with_names(alert.message, names)]
    if where:
        lines.append(", ".join(where))
    if when := resume_text(alert.data):
        lines.append(when)
    if more:  # the orders that can still fill (D186)
        lines.append(more)
    if second:
        lines.insert(0, "Trade Blackbox, as second recipient:")
    return "\n".join(lines)


def marked_text(name: str, entry_ms: float) -> str:
    """The message to the second recipient at the first entry on a marked day (D57). No account,
    no amount, no pronoun."""
    who = name or "the trader"
    start = name or "The trader"
    at = datetime.fromtimestamp(entry_ms / 1000, NEW_YORK).strftime("%H:%M")
    return "\n\n".join(
        [
            f"This is a message {who} set up in Trade Blackbox.",
            f"Yesterday's trading broke the rules {who} had set. {start} asked that you be told "
            f"about a trade the next day, and opened one today at {at}, New York time.",
            f"You could message {who}.",
        ]
    )


def summary_text(summary: Iterable[str], notes: Iterable[str], *, second: bool = False) -> str:
    head = "Trade Blackbox, day summary" + (" (as second recipient)" if second else "")
    lines = [head, *summary]
    notes = list(notes)
    if notes:
        lines.append("")
        lines.extend(notes)
    return "\n".join(lines)


@dataclass
class Telegram:
    """Who gets what (D38, D42). The trader: alerts of rules whose `channels` include "telegram",
    and the day summary when `summary` is on. The second recipient, when `second_recipient` is on
    and TG_SECOND_CHAT_ID is set: `limit` alerts (whatever the rule's channels), the summary and,
    when `after_violations` is set to "message", one message on a marked day (D57)."""

    outbox: Outbox
    chat_id: str
    second_chat_id: str
    summary: bool
    second_on: bool
    name: str = ""  # the trader's name in the message about a marked day; "" = "the trader"

    @property
    def second_reachable(self) -> bool:
        return self.second_on and bool(self.second_chat_id)

    def alert(
        self,
        alert: Alert,
        *,
        to_trader: bool,
        names: dict[int, AccountNo] | None = None,
        more: str = "",
    ) -> None:
        if to_trader and self.chat_id:
            self.outbox.put(self.chat_id, alert_text(alert, names=names, more=more))
        if self.second_reachable and alert.severity == "limit":
            self.outbox.put(self.second_chat_id, alert_text(alert, second=True))

    def marked_day(self, entry_ms: float) -> None:
        """The one message of a marked day, at its first entry (the caller keeps it to one)."""
        if self.second_reachable:
            self.outbox.put(self.second_chat_id, marked_text(self.name, entry_ms))

    def summary_messages(self, summary: list[str], notes: list[str]) -> list[tuple[str, str, str]]:
        """The day summary as (recipient, chat id, text), for everyone it is meant for."""
        targets = []
        if self.summary and self.chat_id:
            targets.append(("you", self.chat_id, summary_text(summary, notes)))
        if self.second_reachable:
            text = summary_text(without_digits(summary), notes, second=True)
            targets.append(("the second recipient", self.second_chat_id, text))
        return targets

    def day_summary(self, summary: list[str], notes: list[str]) -> list[tuple[str, str | None]]:
        """Send now, on the calling thread (after `record` stopped and the outbox closed).
        Returns (recipient, error or None) for each recipient it was meant for."""
        results = []
        for who, chat_id, text in self.summary_messages(summary, notes):
            sent = self.outbox.deliver(chat_id, text)
            results.append((who, None if sent else self.outbox.last_error or "not sent"))
        return results


def session_notes(records: Iterable[dict]) -> list[str]:
    """What the second recipient should see about the day besides the trades (D38, D41): settings
    changed during the day, starts without alerts, a second recipient set but not reachable."""
    from .alerts.lock import LOCK_META, OFF_META

    changes = waiting = at_once = off = unreachable = 0
    for rec in records:
        frame = rec.get("frame")
        if rec.get("src") != "meta" or not isinstance(frame, dict):
            continue
        kind = frame.get("type")
        if kind == LOCK_META and not frame.get("carried"):
            for c in frame.get("changes") or []:
                if isinstance(c, dict):
                    changes += 1
                    waiting += not c.get("applied")
                    at_once += bool(c.get("applied")) and c.get("direction") == "looser"
        elif kind == OFF_META:
            off += 1
        elif (
            kind == TELEGRAM_META
            and frame.get("second_recipient")
            and not frame.get("second_reachable")
        ):
            unreachable += 1
    notes = []
    if changes:
        word = "change" if changes == 1 else "changes"
        looser = f"{waiting} looser (from tomorrow)"
        if at_once:  # in the mode Flexible (D105)
            looser = f"{at_once} looser at once" + (f", {looser}" if waiting else "")
        notes.append(f"settings: {changes} {word} during the day, {looser}")
    if off:
        notes.append(f"started without alerts: {off} time" + ("s" if off > 1 else ""))
    if unreachable:
        notes.append("second recipient on, but not reachable at a start (no chat id or token)")
    return notes
