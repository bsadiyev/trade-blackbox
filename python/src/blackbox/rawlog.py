"""Raw event log: `events_<trading-day>.jsonl`, the source of truth.

One JSON object per line, append-only, flushed after every line:

    {"recv_ms": <epoch ms>, "src": "account" | "market" | "rest" | "meta", "frame": <frame>}

Frames from the sockets are embedded as their **original text**, not parsed and re-serialized,
so numbers keep their exact spelling (`1.10` stays `1.10`). The file follows the New York
trading day of each line's `recv_ms`; at the boundary a `rotate` meta frame closes the old file
and opens the new one. Format: `docs/data-schema.md`.
"""

from __future__ import annotations

import base64
import json
import time
from collections.abc import Callable, Iterator
from datetime import date, timedelta
from pathlib import Path
from typing import Any, TextIO

from .days import trading_day

SOURCES = ("account", "market", "rest", "meta")
HEARD_MAX_MS = 300_000  # `last_heard`: the firm replays about 100 s, older times are of no use
BLOCK = 1 << 20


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


class RawLog:
    """Append-only writer. Single writer by design: all callers run in one asyncio thread."""

    def __init__(self, data_dir: Path, clock: Callable[[], int] = now_ms) -> None:
        self.data_dir = Path(data_dir)
        self.clock = clock
        self._day: date | None = None
        self._file: TextIO | None = None
        # Called with every record after its line is written (stage 7: live alerts). It must not
        # raise: a write comes from a stream, and the log comes first.
        self.listener: Callable[[dict], None] | None = None
        # `meta` frames repeated at the top of every new day file after a rotation (D38: the
        # alert settings in force, so a restart on the new day locks against them).
        self._kept: dict[str, dict[str, Any]] = {}

    @property
    def path(self) -> Path | None:
        return self.path_for(self._day) if self._day else None

    def path_for(self, day: date) -> Path:
        return self.data_dir / f"events_{day.isoformat()}.jsonl"

    def write_text(self, src: str, frame_text: str, recv_ms: int | None = None) -> None:
        """Write one line whose ``frame`` is already valid JSON text without line breaks."""
        if src not in SOURCES:
            raise ValueError(f"unknown source {src!r}")
        if recv_ms is None:
            recv_ms = self.clock()
        self._ensure_file(recv_ms)
        self._line(src, frame_text, recv_ms)

    def write_frame(self, src: str, raw: str | bytes, recv_ms: int | None = None) -> Any:
        """Write a frame as received; return its parsed JSON (None if not JSON)."""
        text, parsed = embed(raw)
        self.write_text(src, text, recv_ms)
        return parsed

    def write_obj(self, src: str, obj: Any, recv_ms: int | None = None) -> None:
        self.write_text(src, json.dumps(obj, ensure_ascii=False), recv_ms)

    def meta(self, kind: str, **fields: Any) -> None:
        self.write_obj("meta", {"type": kind, **fields})

    def keep(self, kind: str, **fields: Any) -> None:
        """Repeat this `meta` frame, marked `carried`, at the top of every new day file."""
        self._kept[kind] = {"type": kind, **fields, "carried": True}

    def roll(self) -> None:
        """Switch to the file of the current day now, instead of with the next line."""
        if self._file is not None:
            self._ensure_file(self.clock())

    def close(self) -> None:
        if self._file is not None:
            self._file.close()
            self._file = None

    def _line(self, src: str, frame_text: str, recv_ms: int) -> None:
        assert self._file is not None
        self._file.write(f'{{"recv_ms":{recv_ms},"src":"{src}","frame":{frame_text}}}\n')
        self._file.flush()
        if self.listener is not None:
            self.listener({"recv_ms": recv_ms, "src": src, "frame": json.loads(frame_text)})

    def _ensure_file(self, recv_ms: int) -> None:
        day = trading_day(recv_ms)
        if day == self._day and self._file is not None:
            return
        old_day = self._day
        rotate = None
        if self._file is not None and old_day is not None:
            rotate = json.dumps(
                {"type": "rotate", "from_day": old_day.isoformat(), "to_day": day.isoformat()}
            )
            self._line("meta", rotate, recv_ms)
            self._file.close()
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self._file = open(self.path_for(day), "a", encoding="utf-8", newline="\n")
        self._day = day
        if rotate is not None:
            self._line("meta", rotate, recv_ms)
            for frame in self._kept.values():
                self._line("meta", json.dumps(frame, ensure_ascii=False), recv_ms)
