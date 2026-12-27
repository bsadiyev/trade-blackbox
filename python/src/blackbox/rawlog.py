"""Raw event log: `events_<trading-day>.jsonl`, the source of truth, and beside it the prices of the
day, `prices_<trading-day>/<NN>.jsonl`, a file for each hour (D128, `logfiles.py`).

One JSON object per line, append-only, flushed after every line:

    {"recv_ms": <epoch ms>, "src": "account" | "market" | "rest" | "meta", "frame": <frame>}

Frames from the sockets are embedded as their **original text**, not parsed and re-serialized,
so numbers keep their exact spelling (`1.10` stays `1.10`). A price line also says how long the
events file was when it was written (`"at": <bytes>`, after `src`). The file follows the New York
trading day of each line's `recv_ms`; at the boundary a `rotate` meta frame closes the old file
and opens the new one, and a `midnight` one says what was open then and at which prices
(`midnight.py`). Format: `docs/data-schema.md`.
"""

from __future__ import annotations

import base64
import json
import os
import time
from collections.abc import Callable, Iterator
from datetime import date, timedelta
from pathlib import Path
from typing import IO, Any

from .days import trading_day, trading_day_start_ms
from .logfiles import (
    PART_META,
    PRICE,
    copy_path,
    next_part,
    packed_path,
    part_path,
    price_parts,
)
from .midnight import Watch

SOURCES = ("account", "market", "rest", "meta")
HEARD_MAX_MS = 300_000  # `last_heard`: the firm replays about 100 s, older times are of no use
BLOCK = 1 << 20
HOUR_MS = 3_600_000
PAD_MAX = 1 << 20


def now_ms() -> int:
    return int(time.time() * 1000)


def _reject_constant(name: str) -> Any:
    raise ValueError(f"non-standard JSON constant {name}")


def embed(raw: str | bytes) -> tuple[str, Any]:
    """Return ``(json_text, parsed)`` for a frame received as ``raw``.

    Valid JSON keeps its original text; line breaks are replaced by spaces, which is safe because
    valid JSON cannot hold raw control characters inside strings. Anything else is stored as a
    JSON string (binary that is not UTF-8 as ``{"binary_base64": ...}``); ``parsed`` is then None.
    """
    if isinstance(raw, bytes):
        try:
            raw = raw.decode("utf-8")
        except UnicodeDecodeError:
            text = json.dumps({"binary_base64": base64.b64encode(raw).decode("ascii")})
            return text, None
    try:
        parsed = json.loads(raw, parse_constant=_reject_constant)
    except ValueError:
        return json.dumps(raw, ensure_ascii=False), None
    text = raw.replace("\r", " ").replace("\n", " ").strip()
    return text, parsed


def last_heard(data_dir: Path, now: int, env: str) -> int | None:
    """Server `time` of the newest account frame in the log: up to it a restarted recorder missed
    nothing (D120). None when the log ends more than `HEARD_MAX_MS` ago, or when the last run had a
    key of another environment. Replayed frames do not count: the replay may have been cut."""
    newest = None
    today = trading_day(now)
    for day in (today, today - timedelta(days=1)):
        path = Path(data_dir) / f"events_{day.isoformat()}.jsonl"
        for line in _lines_from_end(path) if path.is_file() else ():
            head = line[:60]
            if newest is not None and b'"src":"meta"' not in head:
                continue
            try:
                rec = json.loads(line)
                src, frame, recv = rec["src"], rec["frame"], rec["recv_ms"]
            except (ValueError, KeyError, TypeError):
                continue  # a line cut by a crash
            if newest is None and now - recv > HEARD_MAX_MS:
                return None
            if not isinstance(frame, dict):
                continue
            if src == "account" and newest is None:
                if type(frame.get("time")) is int and frame.get("replay") is not True:
                    newest = frame["time"]
            elif src == "meta" and frame.get("type") == "start":
                if frame.get("env") != env:
                    return None
                if newest is not None:
                    return newest
    return None


def _lines_from_end(path: Path) -> Iterator[bytes]:
    """The lines of a file, last one first, read in blocks."""
    with open(path, "rb") as fh:
        at, rest = fh.seek(0, 2), b""
        while at:
            size = min(BLOCK, at)
            at -= size
            fh.seek(at)
            lines = (fh.read(size) + rest).split(b"\n")
            rest = lines[0]
            yield from (x for x in reversed(lines[1:]) if x)
        if rest:
            yield rest


def _appending(path: Path) -> IO[bytes]:
    """Open to append, on a line of its own when a crash cut the last one."""
    fh = open(path, "ab")
    size = os.fstat(fh.fileno()).st_size
    if size:
        with open(path, "rb") as old:
            old.seek(size - 1)
            if old.read(1) != b"\n":
                _put(fh, "\n")
    return fh


def _put(fh: IO[bytes], text: str) -> None:
    fh.write(text.encode("utf-8"))
    fh.flush()


def _last_place(log: Path) -> int:
    """The place in the events file that the newest price line names."""
    parts = price_parts(log)
    if not parts or parts[-1][1].suffix == ".gz":
        return 0
    for line in _lines_from_end(parts[-1][1]):
        m = PRICE.match(line)
        if m:
            return int(m[3])
    return 0


class RawLog:
    """Append-only writer. Single writer by design: all callers run in one asyncio thread.

    `copy`: the whole log also as one file, `check/events_<day>.jsonl`, to compare the price files
    with when the day is closed (D128)."""

    def __init__(
        self, data_dir: Path, clock: Callable[[], int] = now_ms, *, copy: bool = False
    ) -> None:
        self.data_dir = Path(data_dir)
        self.clock = clock
        self.copy = copy
        self._day: date | None = None
        self._day_start = 0
        self._file: IO[bytes] | None = None
        self._copy: IO[bytes] | None = None
        self._prices: IO[bytes] | None = None
        self._part = 0  # no price goes into a file before this one any more
        # Called with every record after its line is written (stage 7: live alerts). It must not
        # raise: a write comes from a stream, and the log comes first.
        self.listener: Callable[[dict], None] | None = None
        # `meta` frames repeated at the top of every new day file after a rotation (D38: the
        # alert settings in force, so a restart on the new day locks against them).
        self._kept: dict[str, dict[str, Any]] = {}
        self._watch = Watch()  # what the first lines of a new day say of midnight (D168)

    @property
    def path(self) -> Path | None:
        return self.path_for(self._day) if self._day else None

    def path_for(self, day: date) -> Path:
        return self.data_dir / f"events_{day.isoformat()}.jsonl"

    def write_text(
        self, src: str, frame_text: str, recv_ms: int | None = None, parsed: Any = None
    ) -> None:
        """Write one line whose ``frame`` is already valid JSON text without line breaks.
        `parsed`: the same frame when the caller has read it already, for the listener."""
        if src not in SOURCES:
            raise ValueError(f"unknown source {src!r}")
        if recv_ms is None:
            recv_ms = self.clock()
        self._ensure_file(recv_ms)
        if src in ("market", "account"):
            parsed = json.loads(frame_text) if parsed is None else parsed
            self._watch.see(src, parsed)
        if src == "market":
            self._price(frame_text, recv_ms, parsed)
        else:
            self._line(src, frame_text, recv_ms, parsed=parsed)

    def write_frame(self, src: str, raw: str | bytes, recv_ms: int | None = None) -> Any:
        """Write a frame as received; return its parsed JSON (None if not JSON)."""
        text, parsed = embed(raw)
        self.write_text(src, text, recv_ms, parsed)
        return parsed

    def write_obj(self, src: str, obj: Any, recv_ms: int | None = None) -> None:
        self.write_text(src, json.dumps(obj, ensure_ascii=False), recv_ms)

    def meta(self, kind: str, **fields: Any) -> None:
        self.write_obj("meta", {"type": kind, **fields})

    def keep(self, kind: str, **fields: Any) -> None:
        """Repeat this `meta` frame, marked `carried`, at the top of every new day file."""
        self._kept[kind] = {"type": kind, **fields, "carried": True}

    def roll(self) -> None:
        """Switch to the files of the current day and hour now, instead of with the next line."""
        if self._file is not None:
            now = self.clock()
            self._ensure_file(now)
            hour = self._hour(now)
            if hour > self._part:
                self._close_prices()
                self._part = hour

    def finished_prices(self) -> list[Path]:
        """The price files of today that nothing is written to any more, not compressed yet."""
        self.roll()
        if self.path is None:
            return []
        parts = price_parts(self.path)
        return [path for n, path in parts if n < self._part and path.suffix != ".gz"]

    def close(self) -> None:
        self._close_prices()
        for fh in (self._file, self._copy):
            if fh is not None:
                fh.close()
        self._file = self._copy = None

    def _line(
        self, src: str, frame_text: str, recv_ms: int, copied: bool = True, parsed: Any = None
    ) -> None:
        assert self._file is not None
        line = f'{{"recv_ms":{recv_ms},"src":"{src}","frame":{frame_text}}}\n'
        _put(self._file, line)
        if copied and self._copy is not None:
            _put(self._copy, line)
        self._tell(src, frame_text, recv_ms, parsed)

    def _tell(self, src: str, frame_text: str, recv_ms: int, parsed: Any) -> None:
        if self.listener is not None:
            frame = json.loads(frame_text) if parsed is None else parsed
            self.listener({"recv_ms": recv_ms, "src": src, "frame": frame})

    def _price(self, frame_text: str, recv_ms: int, parsed: Any) -> None:
        assert self._file is not None
        hour = self._hour(recv_ms)
        if self._prices is None or hour > self._part:
            self._open_prices(max(hour, self._part), recv_ms)
        assert self._prices is not None
        place = os.fstat(self._file.fileno()).st_size
        head, rest = f'{{"recv_ms":{recv_ms},"src":"market"', f',"frame":{frame_text}}}\n'
        _put(self._prices, f'{head},"at":{place}{rest}')
        if self._copy is not None:
            _put(self._copy, head + rest)
        self._tell("market", frame_text, recv_ms, parsed)

    def _hour(self, recv_ms: int) -> int:
        return (recv_ms - self._day_start) // HOUR_MS

    def _open_prices(self, hour: int, recv_ms: int) -> None:
        self._close_prices()
        assert self.path is not None
        self._part = next_part(self.path, hour)
        path = part_path(self.path, self._part)
        path.parent.mkdir(exist_ok=True)
        self._prices = _appending(path)
        # after the file is there: a reader that finds this line and no file knows it is gone
        text = json.dumps({"type": PART_META, "part": self._part})
        self._line("meta", text, recv_ms, copied=False)

    def _close_prices(self) -> None:
        if self._prices is not None:
            self._prices.close()
            self._prices = None

    def _ensure_file(self, recv_ms: int) -> None:
        day = trading_day(recv_ms)
        if self._file is not None and self._day is not None:
            if day < self._day and packed_path(self.path_for(day)).exists():
                return  # the clock was set back: a closed day stays closed, its file is whole
            if day == self._day:
                return
        old_day = self._day
        rotate = None
        if self._file is not None and old_day is not None:
            rotate = json.dumps(
                {"type": "rotate", "from_day": old_day.isoformat(), "to_day": day.isoformat()}
            )
            self._line("meta", rotate, recv_ms)
            self.close()
        self.data_dir.mkdir(parents=True, exist_ok=True)
        path = self.path_for(day)
        self._file = _appending(path)
        self._day, self._day_start, self._part = day, trading_day_start_ms(day), 0
        size = os.fstat(self._file.fileno()).st_size
        # A power cut can lose the end of the events file and keep prices written after it. Blank
        # lines take its place, so no price comes to stand among the lines of this run.
        missing = _last_place(path) - size
        if 0 < missing <= PAD_MAX:
            _put(self._file, "\n" * missing)
        if self.copy:
            copy = copy_path(self.data_dir, day)
            if not size or copy.is_file():  # begun with the day, or not at all
                copy.parent.mkdir(exist_ok=True)
                self._copy = _appending(copy)
        if rotate is not None:
            self._line("meta", rotate, recv_ms)
            for frame in self._kept.values():
                self._line("meta", json.dumps(frame, ensure_ascii=False), recv_ms)
            midnight = json.dumps(self._watch.line(self._day_start), ensure_ascii=False)
            self._line("meta", midnight, recv_ms)
