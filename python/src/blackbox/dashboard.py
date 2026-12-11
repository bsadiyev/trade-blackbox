"""Dashboard page: a static HTML report of one day, and a live local page while `record` runs.

Both use the same page (`web/dashboard.html`) and the same day view (`view.py`). The report embeds
the view as JSON; the live page polls `api/view` every 2 s.

The live server binds to 127.0.0.1 only, reads local files only, and needs no API key (D29).
"""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Callable
from datetime import date
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib import resources
from pathlib import Path
from typing import Any

from .alerts.live import read_alert_file
from .assets import asset
from .days import trading_day
from .rebuild import read_log
from .view import day_view

PLACEHOLDER = "__BLACKBOX_DATA__"
DEFAULT_PORT = 8750


def page(view: dict[str, Any] | None) -> str:
    """The dashboard page; with a view it is a self-contained report, without one it polls."""
    template = resources.files("blackbox").joinpath("web/dashboard.html").read_text("utf-8")
    data = json.dumps(view, separators=(",", ":"), allow_nan=False) if view is not None else "null"
    # inside <script>: no "</" may close the tag early, and the JSON stays valid
    data = data.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")
    return template.replace(PLACEHOLDER, data, 1)


def write_report(log_path: Path, out_dir: Path, day: str) -> Path:
    """The alert feed comes from `alerts_<day>.jsonl` in `out_dir`, else beside the log."""
    alerts = read_alert_file(out_dir / f"alerts_{day}.jsonl")
    if alerts is None:
        alerts = read_alert_file(log_path.parent / f"alerts_{day}.jsonl")
    view = day_view(read_log(log_path), day, alerts=alerts)
    path = out_dir / f"report_{day}.html"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(page(view), encoding="utf-8", newline="\n")
    return path


class LogTail:
    """The records of a raw log that grows, read incrementally (only complete lines)."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.records: list[dict] = []
        self._offset = 0
        self._partial = b""

    def poll(self) -> int:
        """Read lines appended since the last call; return how many records were added."""
        try:
            with open(self.path, "rb") as fh:
                fh.seek(self._offset)
                chunk = fh.read()
        except FileNotFoundError:
            return 0
        if not chunk:
            return 0
        self._offset += len(chunk)
        data = self._partial + chunk
        lines = data.split(b"\n")
        self._partial = lines.pop()  # incomplete last line, finished by a later write
        added = 0
        for line in lines:
            try:
                rec = json.loads(line)
            except ValueError:
                continue
            if isinstance(rec, dict) and isinstance(rec.get("frame"), (dict, list, str)):
                self.records.append(rec)
                added += 1
        return added


class LiveView:
    """Day view of the log that `record` is writing now. Follows New York midnight unless fixed."""

    def __init__(
        self,
        data_dir: Path,
        day: date | None = None,
        clock: Callable[[], int] = lambda: int(time.time() * 1000),
    ) -> None:
        self.data_dir = data_dir
        self.fixed_day = day
        self.clock = clock
        self.lock = threading.Lock()
        self.tail: LogTail | None = None

    def current(self) -> dict[str, Any]:
        with self.lock:
            now = self.clock()
            day = self.fixed_day or trading_day(now)
            path = self.data_dir / f"events_{day.isoformat()}.jsonl"
            if self.tail is None or self.tail.path != path:
                self.tail = LogTail(path)
            self.tail.poll()
            alerts = read_alert_file(self.data_dir / f"alerts_{day.isoformat()}.jsonl")
            return day_view(self.tail.records, day.isoformat(), pc_now_ms=now, alerts=alerts)


def make_server(live: LiveView, port: int) -> ThreadingHTTPServer:
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802 (http.server API)
            route = self.path.split("?", 1)[0]
            if route in ("/", "/index.html"):
                self._send(200, "text/html; charset=utf-8", page(None).encode("utf-8"))
            elif route == "/api/view":
                body = json.dumps(live.current(), allow_nan=False).encode("utf-8")
                self._send(200, "application/json", body)
            elif (found := asset(route)) is not None:
                self._send(200, *found)
            else:
                self._send(404, "text/plain; charset=utf-8", b"not found")

        def _send(self, status: int, ctype: str, body: bytes) -> None:
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            pass  # no request log in the console

    return ThreadingHTTPServer(("127.0.0.1", port), Handler)
