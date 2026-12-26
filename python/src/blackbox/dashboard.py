"""Dashboard pages: a static HTML report of one day, and the live session screen while `record`
runs.

Both are built from the same day view (`view.py`). The report (`web/dashboard.html`) embeds the
view as JSON and stays one self-contained file (D52). The session screen (`web/session.html`,
stage 10a) uses the base style and the vendored Web Awesome under `/assets/`, and polls `api/view`
every 2 s; the GitHub Pages demo is the same page with a view embedded and the assets beside it.

The live server binds to 127.0.0.1 only, reads local files only, and needs no API key (D29). Its
one write is the day's `presses_<day>.jsonl`: started empty at the first pause of the day, then a
line per press on the session screen ("I'm back", "Urge to enter", "End the day"); nothing is
sent anywhere (D53, D56).
"""

from __future__ import annotations

import json
import os
import sys
import threading
import time
from collections.abc import Callable, Iterable, Iterator
from datetime import date
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib import resources
from itertools import chain
from pathlib import Path
from typing import IO, Any

from .accounts import Accounts, accounts_hidden, read_accounts
from .alerts.live import feed, read_alert_file, read_alert_rows, rules_view
from .alerts.sound import Sound
from .assets import CSP, PREFIX, asset
from .breaks import alert_word, holds_pause
from .days import trading_day
from .logfiles import PriceReader, day_lines, in_order, log_file, price_lines
from .presses import (
    KINDS,
    day_close,
    press_path,
    read_presses,
    record_press,
    start_presses,
)
from .price_runs import PriceRun, day_runs, in_runs
from .rebuild import _Builder, builder_for, parse_line, read_runs
from .report_view import add_report
from .session import fold_alerts
from .view import _Status, day_views, feed_of, view_of

PLACEHOLDER = "__BLACKBOX_DATA__"
ASSETS = "__BLACKBOX_ASSETS__"
DEFAULT_PORT = 8750
MAX_BODY = 4096


def page(view: dict[str, Any]) -> str:
    """The day report: one self-contained page with the day in it."""
    template = resources.files("blackbox").joinpath("web/dashboard.html").read_text("utf-8")
    data = json.dumps(view, separators=(",", ":"), allow_nan=False)
    # inside <script>: no "</" may close the tag early, and the JSON stays valid
    data = data.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")
    return template.replace(PLACEHOLDER, data, 1)


def session_page(view: dict[str, Any] | None = None, assets: str = PREFIX) -> str:
    """The session screen. Without a view it polls `api/view`; with one it shows that moment (the
    demo). `assets`: where the theme and Web Awesome are served, `/assets/` on the local servers."""
    template = resources.files("blackbox").joinpath("web/session.html").read_text("utf-8")
    data = json.dumps(view, separators=(",", ":"), allow_nan=False) if view is not None else "null"
    data = data.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")
    return template.replace(ASSETS, assets).replace(PLACEHOLDER, data, 1)


def write_report(log_path: Path, out_dir: Path, day: str) -> Path:
    """The alert feed comes from `alerts_<day>.jsonl` in `out_dir`, else beside the log. The
    chronology of the day and the past days beside the log come with it (stage 10d, D58)."""
    rows = read_alert_rows(out_dir / f"alerts_{day}.jsonl")
    if rows is None:
        rows = read_alert_rows(log_path.parent / f"alerts_{day}.jsonl")
    presses = read_presses(press_path(log_path.parent, day))
    html = report_html(
        read_runs(log_path), log_path.parent, day, rows, presses, builder_for(log_path)
    )
    path = out_dir / f"report_{day}.html"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(html, encoding="utf-8", newline="\n")
    return path


def report_html(
    records: Iterable[dict | PriceRun],
    folder: Path,
    day: str,
    rows: list[dict] | None,
    presses: list[dict] | None,
    builder: Any = None,
) -> str:
    """The report page of one day from its records, its alert rows and its presses. `folder`: where
    the past days are, for the day ends; the website's demo builds it from a day in memory."""
    alerts = None if rows is None else {"feed": feed(rows), **rules_view(rows)}
    every = None if rows is None else feed(rows, everything=True)
    views = day_views(records, day, alerts, presses, builder, accounts_hidden(folder))
    for view in views:
        nos, others = ([a["no"] for v in vs for a in v["accounts"]]
                       for vs in ([view], [v for v in views if v is not view]))  # fmt: skip
        add_report(view, None if every is None else feed_of(every, nos, others), folder, rows)
        by_trade: dict[tuple, list[dict]] = {}
        for a in view["alerts"] or []:
            a["word"] = alert_word(a)
            by_trade.setdefault((a.get("account"), a.get("trade_no")), []).append(a)
        for t in view["trades"]:  # the tags of its row; the list of alerts keeps each one
            t["tags"] = fold_alerts(by_trade.get((t["account"], t["trade_no"]), []))
    # sandbox and live traded on one day: two days on one page, each with its own totals (D114)
    return page({**views[0], "others": views[1:]} if len(views) > 1 else views[0])


class LogTail:
    """The records of a raw log that grows, read incrementally (only complete lines), the prices
    from their own files (D128) in the same order as `read_log` gives them.

    Without a `sink` the records are kept in `records`; with one each new record is handed to it
    and not kept, so a long day of prices is not held twice (the day view keeps what it needs).
    `runs`: the prices come as `read_runs` gives them (D146)."""

    def __init__(
        self,
        path: Path,
        sink: Callable[[dict | PriceRun], None] | None = None,
        runs: bool = False,
    ) -> None:
        self.path = path
        self.records: list[dict | PriceRun] = []
        self._sink = sink if sink is not None else self.records.append
        self._runs = runs
        self._offset = 0
        self._prices = PriceReader(path, growing=True)
        self._early: list[tuple[int, bytes]] = []  # prices from after the events read so far

    def poll(self) -> int:
        """Read lines appended since the last call; return how many records were added."""
        if self.path.suffix == ".gz":  # a finished day: read once
            if self._offset:
                return 0
            self._offset = 1
            return self._hand(day_runs(self.path) if self._runs else day_lines(self.path))
        try:
            fh = open(self.path, "rb")
        except FileNotFoundError:
            return 0
        with fh:
            # The events file is measured first: every price written before its last line is on the
            # disk by now, so no line is handed over before a price that came earlier.
            size = os.fstat(fh.fileno()).st_size
            events, prices = self._events(fh, size), self._due(size)
            return self._hand((in_runs if self._runs else in_order)(events, prices, self._prices))

    def _hand(self, lines: Iterable[bytes | PriceRun]) -> int:
        added = 0
        for line in lines:
            rec = line if isinstance(line, PriceRun) else parse_line(line)
            if rec is not None:
                self._sink(rec)
                added += 1
        return added

    def _events(self, fh: IO[bytes], size: int) -> Iterator[tuple[int, bytes]]:
        fh.seek(self._offset)
        for line in fh:
            if not line.endswith(b"\n") or self._offset + len(line) > size:
                return  # finished by a later write
            self._offset += len(line)
            yield self._offset, line

    def _due(self, size: int) -> Iterator[tuple[int | None, bytes]]:
        early, self._early = self._early, []
        read = self._prices.blocks() if self._runs else self._prices.read()
        for place, data in chain(early, read):
            if place is None:
                last = self._prices.last  # places only grow: the last one speaks for the block
                if last is None or last[0] <= size:
                    yield None, data
                    continue
                lines = price_lines(data)
            else:
                lines = [(place, data)]
            for at, line in lines:
                if at > size:
                    self._early.append((at, line))
                else:
                    yield at, line


class _Reader:
    """The day view's state over one growing log: the rebuild and the recorder status, fed with
    each record once. Every view is drawn from a copy of the rebuild (`_Builder.snapshot`), so the
    records themselves are never kept, and a view costs the new lines, not the whole day."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.builder = builder_for(path)  # with the trades open across midnight (D62)
        self.status = _Status()
        self.tail = LogTail(path, sink=self.feed, runs=True)

    def feed(self, rec: dict | PriceRun) -> None:
        self.builder.feed(rec)
        self.status.feed(rec)


class LiveView:
    """Day view of the log that `record` is writing now. Follows New York midnight unless fixed."""

    def __init__(
        self,
        data_dir: Path,
        day: date | None = None,
        clock: Callable[[], int] = lambda: int(time.time() * 1000),
        process_mode: Callable[[], bool] = lambda: True,
        sound: Sound | None = None,
    ) -> None:
        self.data_dir = data_dir
        self.fixed_day = day
        self.clock = clock
        self.process_mode = process_mode
        self.sound = sound  # of the recording in this process (D134)
        self.lock = threading.Lock()
        self.close_lock = threading.Lock()
        self.reader: _Reader | None = None

    def current(self) -> dict[str, Any]:
        with self.lock:
            now = self.clock()
            day = self.fixed_day or trading_day(now)
            path = log_file(self.data_dir, day)
            if self.reader is not None and self.reader.path != path:
                self.reader = None  # a new day
            if self.reader is None and path.is_file():
                self.reader = _Reader(path)
            if self.reader is not None:
                self.reader.tail.poll()
                builder, status = self.reader.builder.snapshot(), self.reader.status
            else:  # no log yet today
                builder, status = _Builder(), _Status()
            alerts = read_alert_file(self.data_dir / f"alerts_{day.isoformat()}.jsonl")
            press_file = press_path(self.data_dir, day.isoformat())
            presses = read_presses(press_file)
            if presses is None and self.fixed_day is None:
                # no press yet today: the first pause starts the file, so it waits for "I'm back"
                if any(holds_pause(a) for a in (alerts or {}).get("feed", [])):
                    presses = start_presses(press_file)
            view = view_of(
                builder,
                status,
                day.isoformat(),
                pc_now_ms=now,
                alerts=alerts,
                presses=presses,
                process_mode=self.process_mode(),
                hide_accounts=accounts_hidden(self.data_dir),
                held=self.sound.held() if self.sound is not None else (),
            )
            sound = self.sound.state() if self.sound is not None else None
            if sound is not None:
                view["sound"] = sound
            # "End the day" is offered for today only, never on a past day opened on purpose
            return {**view, "can_close": self.fixed_day is None}

    def press(self, kind: str) -> dict[str, Any]:
        """Log a press with the server time the screen shows now.

        Raises ValueError for a bad kind."""
        if kind not in KINDS:
            raise ValueError(f"unknown press {kind!r}")
        if kind == "close":
            if self.fixed_day is not None:
                raise ValueError("a past day cannot be closed")
            with self.close_lock:  # no undo and no second close: the first press stays (stage 10c)
                path = press_path(self.data_dir, trading_day(self.clock()).isoformat())
                known = self._accounts()
                env = known.env_at(self.clock())
                done = day_close(known.presses(read_presses(path), env))
                if done is not None:
                    return {"type": "press", **done}
                server_now = self.current()["now_ms"]
                return record_press(self.data_dir, kind, self.clock(), server_now, env=env)
        server_now = self.current()["now_ms"]
        env = self._accounts().env_at(self.clock())
        return record_press(self.data_dir, kind, self.clock(), server_now, env=env)

    def _accounts(self) -> Accounts:
        return read_accounts(log_file(self.data_dir, self.fixed_day or trading_day(self.clock())))


def mute_body(body: Any) -> tuple[str, bool] | None:
    """The press on "Mute" or "Unmute", `{"id": ..., "on": true}`, or None when it is not one."""
    if not isinstance(body, dict):
        return None
    cause, on = body.get("id"), body.get("on")
    ok = isinstance(cause, str) and 0 < len(cause) <= 100 and isinstance(on, bool)
    return (cause, on) if ok else None


def press_body(raw: bytes) -> str | None:
    """The press kind from a request body `{"kind": "back"}`, or None when it is not one."""
    try:
        body = json.loads(raw or b"{}")
    except ValueError:
        return None
    kind = body.get("kind") if isinstance(body, dict) else None
    return kind if kind in KINDS else None


class LocalServer(ThreadingHTTPServer):
    """A page server of this PC. On Windows the address option the library sets lets a second
    program take a port that is in use, and nobody knows which of the two answers; without it that
    program is refused. Elsewhere the option only lets a port be used again after a restart."""

    allow_reuse_address = sys.platform != "win32"


def make_server(live: LiveView, port: int) -> LocalServer:
    class Handler(BaseHTTPRequestHandler):
        def _host_ok(self) -> bool:
            """A `Host` of this server only: a page on another site whose name was made to point at
            127.0.0.1 (DNS rebinding) sends its own name and reads nothing."""
            port = self.server.server_address[1]
            host = (self.headers.get("Host") or "").lower()
            return host in (f"127.0.0.1:{port}", f"localhost:{port}")

        def do_GET(self) -> None:  # noqa: N802 (http.server API)
            if not self._host_ok():
                return self._send(403, "text/plain; charset=utf-8", b"forbidden")
            route = self.path.split("?", 1)[0]
            if route in ("/", "/index.html"):
                self._send(200, "text/html; charset=utf-8", session_page().encode("utf-8"))
            elif route == "/api/view":
                body = json.dumps(live.current(), allow_nan=False).encode("utf-8")
                self._send(200, "application/json", body)
            elif (found := asset(route)) is not None:
                self._send(200, *found)
            else:
                self._send(404, "text/plain; charset=utf-8", b"not found")

        def do_POST(self) -> None:  # noqa: N802 (http.server API)
            """The writes: a press, and "Mute" (D134). Same-origin only: the page sends JSON with a
            custom header, which a page on another site cannot do without a preflight this server
            never answers."""
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                length = -1
            if not 0 <= length <= MAX_BODY:
                self.close_connection = True
                return self._send(413, "text/plain; charset=utf-8", b"body too large")
            raw = self.rfile.read(length)
            port = self.server.server_address[1]
            origin = (self.headers.get("Origin") or "").lower()
            ctype = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
            allowed = (f"127.0.0.1:{port}", f"localhost:{port}")
            if (
                not self._host_ok()
                or (origin and origin not in tuple(f"http://{h}" for h in allowed))
                or ctype != "application/json"
                or self.headers.get("X-Blackbox") != "1"
            ):
                return self._send(403, "text/plain; charset=utf-8", b"forbidden")
            route = self.path.split("?", 1)[0]
            if route == "/api/mute" and live.sound is not None:
                try:
                    given = mute_body(json.loads(raw or b"{}"))
                except ValueError:
                    given = None
                if given is None:
                    return self._send(400, "text/plain; charset=utf-8", b"bad request")
                live.sound.mute(*given)
                return self._send(200, "application/json", b'{"ok": true}')
            if route != "/api/press":
                return self._send(404, "text/plain; charset=utf-8", b"not found")
            kind = press_body(raw)
            if kind is None:
                return self._send(400, "text/plain; charset=utf-8", b"unknown press")
            try:
                live.press(kind)
            except ValueError as exc:  # a past day cannot be closed
                return self._send(400, "text/plain; charset=utf-8", str(exc).encode("utf-8"))
            self._send(200, "application/json", b'{"ok": true}')

        def _send(self, status: int, ctype: str, body: bytes) -> None:
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Security-Policy", CSP)
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            pass  # no request log in the console

    return LocalServer(("127.0.0.1", port), Handler)
