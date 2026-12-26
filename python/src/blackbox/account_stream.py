"""Account stream: authenticated WebSocket, every frame written to the raw log as received.

Only these fields are read from the frames (confirmed in sandbox, see docs/api-notes.md):
`type`, `seq`, `time`, `replay`, `stream_id` (hello), `account_id` (snapshot).
On disconnect the stream is resumed with `resume`, `last_seq`, `since`; close codes decide
whether to reconnect at once, back off, start a new stream or stop. A new stream, also the first
one after a restart, asks for the missed events with `since` alone (D120). 45 s without any frame
(the server's heartbeat is 15 s) closes the connection and resumes (watchdog).
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlencode

from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed, InvalidHandshake, InvalidStatus

from .rawlog import RawLog
from .reconnect import NETWORK_CAP_S, Backoff, Sleep, scrub

CLOSE_SNAPSHOT_FAILED = 1011
CLOSE_RESTART = 1012
CLOSE_KEY_REVOKED = 4001
CLOSE_TOO_SLOW = 4008
CLOSE_AT_CAPACITY = 4013
FATAL_HTTP = (401, 403)

# Snapshots carry every working order and open position; allow more than the 1 MiB default.
MAX_FRAME_BYTES = 16 * 1024 * 1024
# The server sends `heartbeat` every 15 s; 45 s without any frame = a dead link (api-notes).
WATCHDOG_S = 45.0
# `since` is this much before the last time heard: an event may be on its way when a heartbeat with
# a later time arrives. What was received already is sent once more, and `rebuild` skips it.
SINCE_MARGIN_MS = 2000


class _Watchdog(Exception):
    pass


class FatalStreamError(Exception):
    """The server refused the key (close 4001 or HTTP 401/403). Retrying will not help."""


def _int(value: Any) -> int | None:
    return value if type(value) is int else None


@dataclass
class StreamState:
    stream_id: str | None = None
    last_seq: int | None = None
    # newest server `time` received, heartbeats included: up to it nothing was missed. The firm
    # replays about 100 s, and the last event of a quiet account is older than that (D120)
    heard: int | None = None

    def resume_query(self) -> dict[str, Any] | None:
        """To go on with the same stream; None before its first numbered frame."""
        if self.stream_id is None or self.last_seq is None:
            return None
        return {"resume": self.stream_id, "last_seq": self.last_seq, **self.since_query()}

    def since_query(self) -> dict[str, Any]:
        """For a new stream: its snapshots, then the events since."""
        return {} if self.heard is None else {"since": self.heard - SINCE_MARGIN_MS}


class AccountStream:
    def __init__(
        self,
        url: str,
        api_key: str,
        log: RawLog,
        *,
        on_snapshot_end: Callable[[list[str]], None] | None = None,
        on_frame: Callable[[dict], None] | None = None,
        status: Callable[[str], None] | None = None,
        sleep: Sleep = asyncio.sleep,
        backoff: Backoff | None = None,
        watchdog_s: float = WATCHDOG_S,
        heard: int | None = None,
    ) -> None:
        """`heard`: the last server `time` the recorder heard before it was restarted."""
        self.url = url
        self.watchdog_s = watchdog_s
        self._headers = {"Authorization": f"Bearer {api_key}"}
        self.log = log
        self.on_snapshot_end = on_snapshot_end
        self.on_frame = on_frame
        self.status = status or (lambda _msg: None)
        self.sleep = sleep
        self.backoff = backoff or Backoff()
        self.state = StreamState(heard=heard)
        self._snapshot_accounts: list[str] = []
        self._got_hello = False

    async def run(self) -> None:
        """Run until cancelled; raises FatalStreamError when the key is refused."""
        use_resume = False
        while True:
            query = self.state.resume_query() if use_resume else None
            query = query or self.state.since_query()
            url = f"{self.url}?{urlencode(query)}" if query else self.url
            if query:
                self.log.meta("resume", stream="account", **query)
            self._got_hello = False
            code: int | None = None
            http: int | None = None
            reason = ""
            try:
                async with connect(
                    url, additional_headers=self._headers, max_size=MAX_FRAME_BYTES
                ) as ws:
                    self.log.meta("connect", stream="account", resume=bool(query))
                    self.status("account stream: connected" + (" (resume)" if query else ""))
                    while True:
                        try:
                            raw = await asyncio.wait_for(ws.recv(), self.watchdog_s)
                        except TimeoutError:
                            raise _Watchdog from None
                        self._handle(self.log.write_frame("account", raw))
            except ConnectionClosed as exc:
                if exc.rcvd is not None:
                    code, reason = exc.rcvd.code, exc.rcvd.reason
                else:
                    reason = f"{type(exc).__name__}: {exc}"
            except _Watchdog:
                reason = f"watchdog: no frames for {self.watchdog_s:g} s"
            except InvalidStatus as exc:
                http = exc.response.status_code
                reason = f"HTTP {http}"
            except (OSError, TimeoutError, InvalidHandshake) as exc:
                reason = f"{type(exc).__name__}: {exc}"

            reason = scrub(reason, self._headers)
            action, delay = self._decide(code, http)
            if action == "new":
                self.state = StreamState(heard=self.state.heard)
            nxt = action
            if action == "resume" and self.state.resume_query() is None:
                nxt = "new"
            self.log.meta(
                "disconnect",
                stream="account",
                code=code,
                http_status=http,
                reason=reason,
                next=nxt,
                delay_s=delay,
            )
            label = f"code {code}" if code is not None else (f"HTTP {http}" if http else reason)
            if action == "stop":
                self.status(f"account stream: refused ({label}), stopping")
                raise FatalStreamError(label)
            self.status(f"account stream: disconnected ({label}), reconnect in {delay:g} s ({nxt})")
            use_resume = action == "resume"
            if delay:
                await self.sleep(delay)

    def _decide(self, code: int | None, http: int | None) -> tuple[str, float]:
        if code == CLOSE_KEY_REVOKED or http in FATAL_HTTP:
            return "stop", 0.0
        if code in (CLOSE_TOO_SLOW, CLOSE_RESTART):
            # Reconnect at once, but only if this connection got as far as hello and it is the
            # first time since the stream last worked: a server repeating the code is not hammered.
            again = self.backoff.attempt > 0
            delay = self.backoff.next_delay()
            if self._got_hello and not again:
                delay = 0.0
            return ("new" if code == CLOSE_TOO_SLOW else "resume"), delay
        if code is None and http is None:
            # Network error, ping timeout or watchdog: retry soon, while a resume may still work.
            return "resume", self.backoff.next_delay(NETWORK_CAP_S)
        # 1011 snapshot failed, 4013 at capacity, other HTTP refusals: back off up to the full cap.
        return "resume", self.backoff.next_delay()

    def _handle(self, frame: Any) -> None:
        if not isinstance(frame, dict):
            return
        kind = frame.get("type")
        seq = _int(frame.get("seq"))
        if seq is not None:
            self.state.last_seq = seq
        ts = _int(frame.get("time"))
        if ts is not None and frame.get("replay") is not True:
            self.state.heard = ts  # a replayed frame carries the time it was sent again
        if kind == "hello":
            stream_id = frame.get("stream_id")
            if isinstance(stream_id, str):
                self.state.stream_id = stream_id
            self._got_hello = True
            self._snapshot_accounts = []
            if frame.get("resumed") is True:
                self.backoff.reset()  # no snapshots follow
        elif kind == "snapshot":
            account_id = frame.get("account_id")
            if isinstance(account_id, str):
                self._snapshot_accounts.append(account_id)
        elif kind == "snapshot_end":
            # Only now the stream works: with 1011 the server closes after hello, before this.
            self.backoff.reset()
            if self.on_snapshot_end is not None:
                self.on_snapshot_end(list(self._snapshot_accounts))
        if self.on_frame is not None:
            # After the frame is logged and the stream state updated; the observer only reads, and
            # its failure must not end the recording.
            try:
                self.on_frame(frame)
            except Exception as exc:
                self.status(f"account stream: an observer failed ({type(exc).__name__})")
