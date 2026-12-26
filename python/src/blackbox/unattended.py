"""`record --unattended` (stage H2 part B, D63): recording around the clock, no one at the screen.

What a person does on a PC happens by itself here:

- **the day is closed** a few minutes after New York midnight, one trader of a server after the
  other (D131): tables and report rebuilt, the
  summary sent, the raw log compressed. The work runs in a process of its own, so the recorder
  never waits for it and the memory is given back. A day left open by a reboot is closed at the
  next start: an unattended day whose log is still uncompressed;
- **the prices of an hour are compressed** as soon as it is over (D128), so a day of them never
  waits on the disk;
- **trouble is told** by Telegram: no account stream for 5 minutes, the stream back, prices
  stopped, the key refused, a day that could not be closed. A message that cannot be sent, as
  when the whole connection is down, is tried again for a day;
- **the trader's settings** of the new day are read at midnight (`LiveAlerts.new_day`), so a
  looser rule does not wait for a restart.

A server that is down cannot say so. The summary comes every day, with no trades too: when it does
not, the server needs a look.
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import pickle
import re
import sys
import time
from collections.abc import Awaitable, Callable
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, field
from datetime import timedelta
from multiprocessing import get_context
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .days import lasted, new_york_clock, trading_day, trading_day_start_ms
from .logfiles import CompressError, compare_copy, compress_log
from .logfiles import compress_day as compress_files
from .rawlog import RawLog, now_ms
from .record import UNATTENDED_META

if TYPE_CHECKING:
    from .telegram import Telegram

META = UNATTENDED_META
SILENT_SEC = 300.0  # no account frame for this long (a heartbeat comes every 15 s): tell the trader
CHECK_SEC = 5.0
HOUR_MS = 3_600_000
PACK_AFTER_MS = 60_000  # after the hour
CLOSE_AFTER_MS = 3 * 60_000  # after midnight: late frames and the last alerts are written by then
CLOSE_STEP_MS = 20_000  # between two traders of one server (D131): a big day closes in about 11 s
RETRY_SEC = 60.0
KEEP_TRYING_SEC = 24 * 3600.0
STREAM_LINE = (
    "account stream: "  # "up" or "down since <ms>": read by the supervisor (`site/workers.py`)
)
PLAIN_LOG = re.compile(r"events_(\d{4}-\d\d-\d\d)\.jsonl")

Status = Callable[[str], None]
Runner = Callable[..., Awaitable[Any]]


# --------------------------------------------------------------------------- work on a finished day


def _is_unattended(path: Path) -> bool:
    from .rebuild import read_log

    for rec in read_log(path, market=False):
        frame = rec["frame"]
        if rec.get("src") == "meta" and isinstance(frame, dict) and frame.get("type") == META:
            return True
    return False


def open_days(data_dir: Path, today: str) -> list[str]:
    """Finished days recorded unattended and not closed yet, oldest first. Days recorded by hand
    on a PC are left alone: they were closed when that recording stopped."""
    found = []
    for path in sorted(Path(data_dir).glob("events_*.jsonl")):
        m = PLAIN_LOG.fullmatch(path.name)
        if m and m[1] < today and _is_unattended(path):
            found.append(m[1])
    return found


def rebuild_day(data_dir: Path, day: str) -> tuple[list[str], list[str]]:
    """Tables and report of one day. Returns the summary lines and the notes for the message."""
    from .accounts import accounts_hidden
    from .dashboard import write_report
    from .logfiles import log_file
    from .rebuild import read_log, rebuild_file, trade_row
    from .summary import summary_lines
    from .telegram import session_notes

    log = log_file(data_dir, day)
    _, _, result = rebuild_file(log, Path(data_dir), day)
    write_report(log, Path(data_dir), day)
    rows = [trade_row(t) for t in result.trades]
    lines = summary_lines(day, rows, result.accounts, accounts_hidden(data_dir))
    return lines, session_notes(read_log(log, market=False))


def compress_day(data_dir: Path, day: str) -> None:
    compress_files(Path(data_dir) / f"events_{day}.jsonl")


def _gently() -> None:
    """The recorder comes first on a server with one core."""
    if hasattr(os, "nice"):
        with contextlib.suppress(OSError):
            os.nice(10)


async def in_process(work: Callable[..., Any], *args: Any) -> Any:
    """Run `work` in a process of its own, which ends with it (`workproc`, D74). A plain child
    process: `multiprocessing` would keep a helper process of about 15 MB beside every recorder.
    Cancelled, the child is stopped; a day it was closing stays open and is closed at the next
    start."""
    if getattr(sys, "frozen", False):  # a frozen program has no `python -m`
        return await _in_pool(work, *args)
    proc = await asyncio.create_subprocess_exec(
        sys.executable,
        "-m",
        "blackbox.workproc",
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
    )
    try:
        out, _ = await proc.communicate(pickle.dumps((work, args)))
    except BaseException:
        with contextlib.suppress(ProcessLookupError):
            proc.kill()
        await proc.wait()  # its end is taken, no dead process stays
        raise
    if proc.returncode != 0 or not out:
        raise RuntimeError(f"the work process ended with code {proc.returncode}")
    ok, value = pickle.loads(out)
    if ok:
        return value
    raise value


async def _in_pool(work: Callable[..., Any], *args: Any) -> Any:
    pool = ProcessPoolExecutor(1, mp_context=get_context("spawn"), initializer=_gently)
    try:
        return await asyncio.get_running_loop().run_in_executor(pool, work, *args)
    finally:
        pool.shutdown(wait=False, cancel_futures=True)


# --------------------------------------------------------------------------- messages


@dataclass(eq=False)
class Notice:
    chat_id: str
    text: str
    since: float
    sending: bool = field(default=False)


class Notices:
    """Messages that must arrive: each is tried again every minute, for up to a day."""

    def __init__(
        self,
        telegram: Telegram | None,
        *,
        status: Status,
        retry_sec: float = RETRY_SEC,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.telegram = telegram
        self.status = status
        self.retry_sec = retry_sec
        self.clock = clock
        self.pending: list[Notice] = []
        self._wake = asyncio.Event()

    def add(self, chat_id: str, text: str) -> Notice:
        notice = Notice(chat_id, text, self.clock())
        self.pending.append(notice)
        self._wake.set()
        return notice

    def tell(self, text: str) -> Notice | None:
        """To the trader; also a line in the console."""
        self.status(text.replace("\n", " "))
        if self.telegram is None or not self.telegram.chat_id:
            return None
        return self.add(self.telegram.chat_id, f"Trade Blackbox\n{text}")

    def withdraw(self, notice: Notice | None) -> bool:
        """Take back a message that was not sent yet. False when it was, or is being sent."""
        if notice is None or notice.sending or notice not in self.pending:
            return False
        self.pending.remove(notice)
        return True

    async def run(self) -> None:
        while True:
            await self._wake.wait()
            self._wake.clear()
            for notice in list(self.pending):
                if notice not in self.pending:
                    continue  # withdrawn meanwhile
                notice.sending = True
                try:
                    sent = await asyncio.to_thread(
                        self.telegram.outbox.deliver, notice.chat_id, notice.text
                    )
                except Exception as exc:  # the next messages must go out; its text is not shown
                    sent = False
                    self.status(f"telegram: message not sent ({type(exc).__name__})")
                finally:
                    notice.sending = False
                if sent or self.clock() - notice.since > KEEP_TRYING_SEC:
                    self.pending.remove(notice)
            if self.pending:
                with contextlib.suppress(TimeoutError):  # a new message is tried at once
                    await asyncio.wait_for(self._wake.wait(), self.retry_sec)
                self._wake.set()


# --------------------------------------------------------------------------- beside the recorder


class Unattended:
    """Runs inside `record`: watches the account stream and closes the days."""

    def __init__(
        self,
        data_dir: Path,
        telegram: Telegram | None,
        *,
        status: Status,
        clock: Callable[[], int] = now_ms,
        run_work: Runner = in_process,
        silent_sec: float = SILENT_SEC,
        check_sec: float = CHECK_SEC,
        retry_sec: float = RETRY_SEC,
        place: int = 0,
    ) -> None:
        """`place`: this trader's turn among those of the server, 0 = the first (D131). Their days
        end at the same moment, and closing one takes as much memory as recording it."""
        self.data_dir = Path(data_dir)
        self.telegram = telegram
        self.status = status
        self.clock = clock
        self.run_work = run_work
        self.silent_ms = silent_sec * 1000
        self.check_sec = check_sec
        self.notices = Notices(telegram, status=status, retry_sec=retry_sec)
        self.last_frame: int = clock()
        self.heard = False  # a frame came since the start: said once in the console
        self.down_since: int | None = None
        self.down_notice: Notice | None = None
        self.turn_ms = place * CLOSE_STEP_MS
        # the next look for finished days: at the start, or at midnight when that comes first
        now = clock()
        first = now + self.turn_ms
        self.close_at: int = first if trading_day(first) == trading_day(now) else self._night(now)
        self.pack_at: int = 0  # and for finished hours of prices
        self.summed: set[str] = set()  # days whose summary went out: it goes once in a run

    def _night(self, now: int) -> int:
        """This trader's turn after the next midnight."""
        tomorrow = trading_day(now) + timedelta(days=1)
        return trading_day_start_ms(tomorrow) + CLOSE_AFTER_MS + self.turn_ms

    # ---- the account stream

    def on_frame(self, _frame: dict) -> None:
        now = self.clock()
        if self.down_since is not None or not self.heard:
            self.heard = True
            self.status(f"{STREAM_LINE}up")
        if self.down_since is not None:
            self._back(now)
        self.last_frame = now

    def check_stream(self) -> None:
        if self.down_since is None and self.clock() - self.last_frame >= self.silent_ms:
            self.down_since = self.last_frame
            self.status(f"{STREAM_LINE}down since {self.down_since}")
            self.down_notice = self.notices.tell(
                f"No connection to the account stream since {new_york_clock(self.down_since)} "
                "New York time. Nothing is recorded and no alert can come. It keeps trying."
            )

    def _back(self, now: int) -> None:
        assert self.down_since is not None
        gap = lasted(now - self.down_since)
        flagged = "A trade closed or changed in between is flagged."
        if self.notices.withdraw(self.down_notice):  # the trader never heard of it: one message
            text = (
                f"There was no connection to the account stream from "
                f"{new_york_clock(self.down_since)} to {new_york_clock(now)} "
                f"New York time ({gap}). "
                f"Recording goes on. {flagged}"
            )
        else:
            text = f"The account stream is back after {gap}. Recording goes on. {flagged}"
        self.down_since = self.down_notice = None
        self.notices.tell(text)

    def prices_stopped(self) -> None:
        self.notices.tell(
            "The firm refused the market data connection, so prices are no longer recorded. "
            "Max moves against you and your way won't be recorded. Trades and alerts go on. "
            "Restart the recorder to try again."
        )

    # ---- finished days

    async def close_days(self, log: RawLog) -> None:
        log.roll()  # with nothing received since midnight the old file would still be open
        today = trading_day(self.clock()).isoformat()
        for day in await self.run_work(open_days, self.data_dir, today):
            try:
                lines, notes = await self.run_work(rebuild_day, self.data_dir, day)
            except Exception as exc:
                self.notices.tell(
                    f"Day {day} could not be closed ({type(exc).__name__}). Its raw log is "
                    "intact; it is tried again after the next midnight."
                )
                continue
            for line in lines:
                self.status(line)
            if self.telegram is not None and day not in self.summed:
                for _who, chat_id, text in self.telegram.summary_messages(lines, notes):
                    self.notices.add(chat_id, text)
            self.summed.add(day)  # a day that was not compressed comes here again the next night
            try:  # only with the full copy on (`BLACKBOX_CHECK_LOG`, D128)
                compared = await self.run_work(compare_copy, self.data_dir, day)
            except Exception as exc:
                compared = f"day {day}: full log not compared ({type(exc).__name__}), it stays"
            if compared:
                self.status(compared)
            # compressed last: an uncompressed log is what marks a day as not closed
            try:
                await self.run_work(compress_day, self.data_dir, day)
            except (CompressError, OSError) as exc:
                self.notices.tell(f"The raw log of {day} was not compressed: {exc}")
            else:
                self.status(f"day {day} closed, raw log compressed")

    async def pack_prices(self, log: RawLog) -> None:
        """The prices of the hours that are over. In a thread: an hour is a few megabytes, and a
        process of its own would need more memory than that. One left plain is tried again after
        the next hour, and at the latest when the day is closed."""
        for path in log.finished_prices():
            try:
                await asyncio.to_thread(compress_log, path)
            except (CompressError, OSError) as exc:
                self.status(f"prices not compressed: {exc}")

    async def run(self, log: RawLog) -> None:
        """Until cancelled. An error here never ends the recording."""
        sender = asyncio.create_task(self.notices.run(), name="notices")
        closing: asyncio.Task | None = None
        packing: asyncio.Task | None = None
        try:
            while True:
                self.check_stream()
                if closing is not None and closing.done():
                    if not closing.cancelled() and closing.exception() is not None:
                        name = type(closing.exception()).__name__
                        self.notices.tell(f"Closing finished days failed ({name}).")
                    closing = None
                now = self.clock()
                if closing is None and now >= self.close_at:
                    self.close_at = self._night(now)
                    closing = asyncio.create_task(self.close_days(log), name="close-days")
                if packing is not None and packing.done():
                    if not packing.cancelled() and packing.exception() is not None:
                        self.status(f"prices: {type(packing.exception()).__name__} at the hour")
                    packing = None
                if packing is None and now >= self.pack_at:
                    self.pack_at = now - now % HOUR_MS + HOUR_MS + PACK_AFTER_MS
                    packing = asyncio.create_task(self.pack_prices(log), name="pack-prices")
                await asyncio.sleep(self.check_sec)
        finally:
            for task in (sender, closing, packing):
                if task is not None:
                    task.cancel()
                    with contextlib.suppress(BaseException):
                        await task
