"""Raw log files on disk. One trading day is

- `events_<day>.jsonl`: the account stream, the REST answers and the recorder's own lines;
- `prices_<day>/<NN>.jsonl`: the price lines, a file for each hour of the day (D128). `<NN>` counts
  the hours since midnight in New York.

Either may be compressed (`.gz`, about 17 to 1): the lines inside stay byte for byte the same, and
every reader opens both forms (D62). An hour is compressed when it is over, the events file when the
day is; what is being written never is.

A price line says how many bytes the events file had when it was written (`at`), so both are read
back in the exact order of writing, also when two lines have the same time or the clock was set.
Days recorded before D128 have the prices in the events file; they are read the same way.
"""

from __future__ import annotations

import contextlib
import gzip
import io
import os
import re
import shutil
import zlib
from collections.abc import Iterable, Iterator
from datetime import date
from itertools import zip_longest
from pathlib import Path
from typing import IO

from .files import is_file, lines_of, open_file

CHUNK = 1 << 20
BLOCK = 1 << 17  # prices read at a time; a damaged file loses at most this before the damage
MARKET = b'"src":"market"'
PRICE = re.compile(rb'(\{"recv_ms":(\d+),"src":"market"),"at":(\d+)')
PART = re.compile(r"(\d{2,})\.jsonl(\.gz)?")
# written into the events file when a price file is opened: a missing file is noticed by it
PART_META = "price_file"
_PART_LINE = re.compile(
    rb'\{"recv_ms":(\d+),"src":"meta","frame":\{"type": "price_file", "part": (\d+)'
)
LOST_META = "prices_lost"  # never in a file: a reader puts it where prices cannot be read
COPY_DIR = "check"
UNREADABLE = (OSError, EOFError, zlib.error)


class CompressError(Exception):
    """The log stays as it was; the text says why."""


def log_file(data_dir: Path, day: date | str) -> Path:
    """The raw log of a day: the plain file, or the compressed one when only that exists.
    With neither, the plain name (the caller checks `is_file`)."""
    plain = Path(data_dir) / f"events_{day}.jsonl"
    packed = packed_path(plain)
    return packed if not is_file(plain) and is_file(packed) else plain


def log_day(path: Path) -> str | None:
    """The trading day in the name of a log, `events_<day>.jsonl`; None for another name."""
    day = path.name.split(".")[0].removeprefix("events_")
    try:
        return date.fromisoformat(day).isoformat()
    except ValueError:
        return None


def packed_path(plain: Path) -> Path:
    return plain.with_name(plain.name + ".gz")


class _Packed(gzip.GzipFile):
    """A compressed log over a file already open, closed with it."""

    def __init__(self, fh: IO[bytes]) -> None:
        self._under = fh
        super().__init__(fileobj=fh, mode="rb")

    def close(self) -> None:
        try:
            super().close()
        finally:
            self._under.close()


def open_log(path: Path) -> IO[bytes]:
    fh = open_file(path, whole=False)
    return _Packed(fh) if path.suffix == ".gz" else fh


# --------------------------------------------------------------------------- the prices of a day


def price_folder(log: Path) -> Path | None:
    """Where the prices of a day are, from its events file. None for a file of another name."""
    name = log.name.split(".")[0]
    if not name.startswith("events_"):
        return None
    return log.with_name("prices_" + name.removeprefix("events_"))


def part_path(log: Path, part: int) -> Path:
    folder = price_folder(log)
    assert folder is not None
    return folder / f"{part:02d}.jsonl"


def price_parts(log: Path) -> list[tuple[int, Path]]:
    """The price files of a day in order, each once: the plain one when both forms are there."""
    folder = price_folder(log)
    try:
        names = sorted(os.listdir(folder)) if folder is not None else []
    except (FileNotFoundError, NotADirectoryError):
        return []
    found: dict[int, Path] = {}
    for name in names:  # "07.jsonl" sorts before "07.jsonl.gz"
        m = PART.fullmatch(name)
        if m:
            found.setdefault(int(m[1]), folder / name)
    return sorted(found.items())


def next_part(log: Path, hour: int) -> int:
    """The price file to write in this hour. Never one before the newest, and never one already
    compressed: after a restart or with the clock set back the next number is taken."""
    part = max([hour, *(n for n, _ in price_parts(log))])
    while packed_path(part_path(log, part)).exists():
        part += 1
    return part


def _open_part(path: Path) -> IO[bytes]:
    try:
        return open_log(path)
    except FileNotFoundError:
        if path.suffix == ".gz":
            raise
        return open_log(packed_path(path))  # compressed since the folder was listed


def _lost(recv_ms: int, part: int) -> bytes:
    return b'{"recv_ms":%d,"src":"meta","frame":{"type":"%s","part":%d}}\n' % (
        recv_ms,
        LOST_META.encode(),
        part,
    )


def price_line(line: bytes) -> tuple[int, bytes] | None:
    """(place in the events file, the line without it), None for a line cut short."""
    m = PRICE.match(line)
    return (int(m[3]), m[1] + line[m.end() :]) if m else None


def price_lines(block: bytes) -> Iterator[tuple[int, bytes]]:
    """`price_line` of each line of a block."""
    for line in io.BytesIO(block):
        found = price_line(line)
        if found is not None:
            yield found


class PriceReader:
    """The price lines of a day in the order they were written. `growing`: read again while the day
    is recorded, it goes on where it stopped."""

    def __init__(self, log: Path, growing: bool = False) -> None:
        self.log = log
        self.growing = growing
        self.part = 0  # the file being read, how far, and the place and time of its last price
        self.offset = 0
        self.last: tuple[int, int] | None = None
        self.broken: set[int] = set()  # files without one readable line

    def read(self) -> Iterator[tuple[int, bytes]]:
        """Each line with its place in the events file."""
        for place, data in self.blocks():
            if place is None:
                yield from price_lines(data)
            else:
                yield place, data

    def blocks(self) -> Iterator[tuple[int | None, bytes]]:
        """Whole lines as they are in the files, many at a time, with None for a place. A file that
        cannot be read to its end adds a mark, which has a place."""
        for part, path in price_parts(self.log):
            if part < self.part:
                continue
            if part > self.part:
                self._go_to(part)
            packed = path.suffix == ".gz"
            try:
                with _open_part(path) as fh:
                    packed = isinstance(fh, gzip.GzipFile)
                    fh.seek(self.offset)
                    rest = b""  # a line without its end: more to read, being written, or cut
                    while data := fh.read1(BLOCK):
                        data = rest + data
                        end = data.rfind(b"\n") + 1
                        block, rest = data[:end], data[end:]
                        if block:
                            self.offset += end
                            self._note_last(block)
                            yield None, block
            except UNREADABLE:
                if self.growing and not packed:
                    return  # the file being written: the next look goes on here
                if self.last is not None:
                    yield self.last[0], _lost(self.last[1], part)
                else:
                    self.broken.add(part)
                packed = True  # the other files are read all the same
            if packed:  # it grows no more
                self._go_to(part + 1)

    def _note_last(self, block: bytes) -> None:
        end = len(block)
        while end:
            start = block.rfind(b"\n", 0, end - 1) + 1
            m = PRICE.match(block, start)
            if m:
                self.last = int(m[3]), int(m[2])
                return
            end = start

    def _go_to(self, part: int) -> None:
        self.part, self.offset, self.last = part, 0, None

    def lost_at(self, line: bytes) -> bytes | None:
        """The mark to put after this line of the events file: it opens a price file which is gone
        or cannot be read at all."""
        m = _PART_LINE.match(line)
        if m is None:
            return None
        part = int(m[2])
        path = part_path(self.log, part) if price_folder(self.log) is not None else None
        if path is not None and part not in self.broken:
            if path.exists() or packed_path(path).exists():
                return None
        return _lost(int(m[1]), part)


class EventLines:
    """The lines of the events file, handed out as the prices reach their places. `events`: each
    line with the place where it ends."""

    def __init__(self, events: Iterator[tuple[int, bytes]], reader: PriceReader) -> None:
        self._events = events
        self._reader = reader
        self._next()

    def _next(self) -> None:
        self.due, self._line = next(self._events, (float("inf"), b""))

    def until(self, place: float) -> Iterator[bytes]:
        """The lines written before a price of this place."""
        while self.due <= place and self._line:
            line = self._line
            yield line
            lost = self._reader.lost_at(line)
            if lost is not None:
                yield lost
            self._next()


def in_order(
    events: Iterator[tuple[int, bytes]], prices: Iterable[tuple[int, bytes]], reader: PriceReader
) -> Iterator[bytes]:
    """Both as one log."""
    lines = EventLines(events, reader)
    for place, price in prices:
        if lines.due <= place:
            yield from lines.until(place)
        yield price
    yield from lines.until(float("inf"))


def with_ends(fh: IO[bytes]) -> Iterator[tuple[int, bytes]]:
    end = 0
    for line in fh:
        end += len(line)
        yield end, line


def day_lines(log: Path, market: bool = True) -> Iterator[bytes]:
    """The lines of a day as they were written. `market=False` leaves the prices out."""
    with open_log(log) as fh:
        if market:
            reader = PriceReader(log)
            yield from in_order(with_ends(fh), reader.read(), reader)
        else:
            for line in lines_of(fh, log):
                if MARKET not in line[:48]:
                    yield line


def one_file(lines: Iterable[bytes]) -> Iterator[bytes]:
    """Without what only a day in several files has: the log as one file, as before D128."""
    return (x for x in lines if x.strip() and not _PART_LINE.match(x))


def day_size(log: Path) -> int:
    """Bytes on the disk: the events file and the prices."""
    size = 0
    for path in [log, *(p for _, p in price_parts(log))]:
        with contextlib.suppress(FileNotFoundError):  # compressed just now
            size += path.stat().st_size
    return size


# --------------------------------------------------------------------------- the full copy (D128)


def copy_path(data_dir: Path, day: date | str) -> Path:
    return Path(data_dir) / COPY_DIR / f"events_{day}.jsonl"


def compare_copy(data_dir: Path, day: str) -> str | None:
    """Whether the files of a day hold what the full copy of its log holds, line by line. An equal
    copy is deleted, a different one stays. None when the day has no copy."""
    copy = copy_path(data_dir, day)
    if not copy.is_file():
        return None
    count = 0
    with open(copy, "rb") as fh:
        full = (x for x in fh if x.strip())
        for mine, theirs in zip_longest(one_file(day_lines(log_file(data_dir, day))), full):
            count += 1
            if mine != theirs:
                return f"day {day}: price files DIFFER from the full log at line {count}; {copy}"
    copy.unlink()
    return f"day {day}: price files hold the same {count} lines as the full log"


# --------------------------------------------------------------------------- compression


def _same(plain: Path, packed: Path) -> bool:
    """Whether the compressed file holds exactly the bytes of the plain one."""
    try:
        with open(plain, "rb") as a, gzip.open(packed, "rb") as b:
            while True:
                x, y = a.read(CHUNK), b.read(CHUNK)
                if x != y:
                    return False
                if not x:
                    return True
    except (OSError, EOFError):
        return False


def compress_log(plain: Path) -> Path:
    """Replace `events_<day>.jsonl` by its `.gz`. The plain file is deleted only after the
    compressed one was written out, read back and found equal. Raises `CompressError`."""
    plain = Path(plain)
    packed = packed_path(plain)
    if packed.is_file():
        # an earlier run stopped before the delete, or the day was recorded again: never overwrite
        if not _same(plain, packed):
            raise CompressError(f"{packed.name} exists and differs from {plain.name}")
    else:
        temp = packed.with_name(packed.name + ".tmp")
        try:
            with open(plain, "rb") as src, open(temp, "wb") as raw:
                with gzip.GzipFile(filename="", mode="wb", fileobj=raw, compresslevel=6) as dst:
                    shutil.copyfileobj(src, dst, CHUNK)
                raw.flush()
                os.fsync(raw.fileno())
            if not _same(plain, temp):
                raise CompressError(f"{plain.name}: the compressed copy differs, nothing changed")
            os.replace(temp, packed)
        except OSError as exc:
            raise CompressError(f"{plain.name}: {type(exc).__name__}, nothing changed") from exc
        finally:
            temp.unlink(missing_ok=True)
    try:
        plain.unlink()
    except OSError as exc:  # Windows: another program still reads it. Both hold the same lines
        raise CompressError(
            f"{plain.name} is in use and stays beside {packed.name}; compress again later"
        ) from exc
    return packed


def compress_day(log: Path) -> Path:
    """Compress the prices of a finished day, then its events file: that one plain is the mark of a
    day not closed yet, so it comes last. Raises `CompressError`."""
    for _, path in price_parts(log):
        if path.suffix != ".gz":
            compress_log(path)
    return compress_log(log)
