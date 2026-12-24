"""The prices of a day, many lines at a time (D146).

Prices are about 98% of a day, and most of the time to read one went into parsing each line as
JSON. The rebuild and the recorder status need four things of a price line: market, price, server
time and arrival. Here one regular expression takes them out of a whole block of lines, and all
prices between two lines of the events file come as one `PriceRun`.

The expression knows one form of a line, the one recorded from the server (docs/api-notes.md), with
one or two prices. A line in any other form is handed over as it is and parsed as before: another
form of the server's frames makes the reading slower, not wrong. The order is that of `day_lines`.
"""

from __future__ import annotations

import re
from array import array
from collections.abc import Iterable, Iterator
from pathlib import Path

from .logfiles import EventLines, PriceReader, open_log, price_line, with_ends

# Plain ASCII without quotes and backslashes: such text means the same inside JSON and outside.
_TEXT = r"[ !#-\[\]-~]*"
_NAME = r"([!#-\[\]-~]+)"
_INT = r"([1-9][0-9]{0,17})"
_TICK = (
    rf'\{{"type":"tick","provider":"{_NAME}","symbol":"{_NAME}","kind":"{_TEXT}",'
    rf'"price":"([0-9]+(?:\.[0-9]+)?)","time":{_INT},"receivedAt":"{_TEXT}"\}}'
)
# a price line in the known form, else the whole line in the last group
_ROW = re.compile(
    rf'\{{"recv_ms":{_INT},"src":"market","at":([0-9]+),"frame":\{{"op":"events",'
    rf'"sub":"{_TEXT}(?:\\["\\/]{_TEXT})*","events":\[{_TICK}(?:,{_TICK})?\]\}}\}}\n|(.*\n)'
)


class PriceRun:
    """Price lines with no other line between them."""

    __slots__ = ("ticks", "first", "newest", "newest_recv", "recv")

    def __init__(self, first: int) -> None:
        # server times and prices of each (provider, symbol), in the order of arrival
        self.ticks: dict[tuple[str, str], tuple[array, array]] = {}
        self.first = first  # server time of the first price
        self.newest = first  # the newest server time, and when the last line with it arrived
        self.newest_recv = 0
        self.recv = 0  # when the last line arrived

    def add(self, provider: str, symbol: str, price: str, time: int) -> None:
        series = self.ticks.get((provider, symbol))
        if series is None:
            series = self.ticks[provider, symbol] = array("q"), array("d")
        series[0].append(time)
        series[1].append(float(price))


def in_runs(
    events: Iterator[tuple[int, bytes]],
    prices: Iterable[tuple[int | None, bytes]],
    reader: PriceReader,
) -> Iterator[bytes | PriceRun]:
    """`in_order` for `PriceReader.blocks`: the prices as runs, every other line as it is."""
    lines = EventLines(events, reader)
    for place, data in prices:
        if place is not None:
            yield from lines.until(place)
            yield data
            continue
        run: PriceRun | None = None
        for row in _ROW.findall(data.decode("latin-1")):
            recv, at, provider, symbol, price, time, provider2, symbol2, price2, time2, other = row
            if other:
                found = price_line(other.encode("latin-1"))
                if found is None:
                    continue  # cut by a crash
                if run is not None:
                    yield run
                    run = None
                yield from lines.until(found[0])
                yield found[1]
                continue
            if int(at) >= lines.due:
                if run is not None:
                    yield run
                    run = None
                yield from lines.until(int(at))
            t = int(time)
            if run is None:
                run = PriceRun(t)
            run.add(provider, symbol, price, t)
            if time2:
                t2 = int(time2)
                run.add(provider2, symbol2, price2, t2)
                t = max(t, t2)
            run.recv = int(recv)
            if t >= run.newest:
                run.newest, run.newest_recv = t, run.recv
        if run is not None:
            yield run
    yield from lines.until(float("inf"))


def day_runs(log: Path) -> Iterator[bytes | PriceRun]:
    """A day as it was written, like `day_lines`, with its prices as runs."""
    with open_log(log) as fh:
        reader = PriceReader(log)
        yield from in_runs(with_ends(fh), reader.blocks(), reader)
