"""Local fake servers for the recorder tests. No network beyond 127.0.0.1, no extra dependencies:
WebSocket servers come from `websockets` (already a dependency), REST from `http.server`.
"""

from __future__ import annotations

import asyncio
import json
import threading
from collections.abc import Awaitable, Callable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from websockets.asyncio.server import ServerConnection, serve

from blackbox.logfiles import day_lines

Script = Callable[[ServerConnection, int], Awaitable[None]]

# Built from parts so no key-shaped literal appears in the source (see test_no_secrets.py).
FAKE_KEY = "fp_test_" + "FAKEkey" + "0nly" + "4tests" + "Zq9x"


def earlier_trade(folder: Path) -> None:
    """The folder of a trader who has traded before, so the settings lock holds (D140)."""
    folder.joinpath("fills_2026-01-05.csv").write_text("trading_day\n2026-01-05\n", "utf-8")


class FakeWs:
    """WebSocket server; ``script(ws, n)`` handles the n-th connection (0-based)."""

    def __init__(self, script: Script, process_request: Callable | None = None) -> None:
        self.script = script
        self.process_request = process_request
        self.requests: list[dict[str, Any]] = []
        self.received: list[str] = []
        self._server = None

    @property
    def url(self) -> str:
        assert self._server is not None
        port = self._server.sockets[0].getsockname()[1]
        return f"ws://127.0.0.1:{port}/stream"

    async def __aenter__(self) -> FakeWs:
        self._server = await serve(
            self._handler, "127.0.0.1", 0, process_request=self._process_request
        )
        return self

    async def __aexit__(self, *exc: object) -> None:
        assert self._server is not None
        self._server.close()
        await self._server.wait_closed()

    def _process_request(self, connection, request):
        self.requests.append(
            {
                "path": request.path,
                "headers": {k.lower(): v for k, v in request.headers.raw_items()},
            }
        )
        if self.process_request is not None:
            return self.process_request(connection, request)
        return None

    async def _handler(self, ws: ServerConnection) -> None:
        index = len(self.requests) - 1
        await self.script(ws, index)

    async def recv(self, ws: ServerConnection) -> str:
        msg = await ws.recv()
        self.received.append(msg if isinstance(msg, str) else msg.decode())
        return self.received[-1]


class FakeRest:
    """HTTP server in a thread. ``routes`` maps path-with-query to ``(status, body_bytes)``.

    ``once`` holds answers given before the route's own: path to a list of
    ``(status, body_bytes, headers)``."""

    def __init__(self, routes: dict[str, tuple[int, bytes]]) -> None:
        self.routes = routes
        self.once: dict[str, list[tuple[int, bytes, dict[str, str]]]] = {}
        self.requests: list[dict[str, Any]] = []
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def _any(self) -> None:
                fake.requests.append(
                    {
                        "method": self.command,
                        "path": self.path,
                        "headers": {k.lower(): v for k, v in self.headers.items()},
                    }
                )
                status, body = fake.routes.get(self.path, (404, b'{"error":"not_found"}'))
                headers: dict[str, str] = {}
                if fake.once.get(self.path):
                    status, body, headers = fake.once[self.path].pop(0)
                self.send_response(status)
                for name, value in headers.items():
                    self.send_header(name, value)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = _any

            def log_message(self, *args: object) -> None:
                pass

        self._httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._thread = threading.Thread(target=self._httpd.serve_forever, daemon=True)

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self._httpd.server_address[1]}/v1"

    def __enter__(self) -> FakeRest:
        self._thread.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self._httpd.shutdown()
        self._httpd.server_close()


def read_log(data_dir: Path) -> list[dict]:
    lines: list[dict] = []
    for path in sorted(data_dir.glob("events_*.jsonl")):
        lines += [json.loads(line) for line in day_lines(path)]
    return lines


def metas(lines: list[dict], kind: str | None = None) -> list[dict]:
    out = [ln["frame"] for ln in lines if ln["src"] == "meta"]
    return [f for f in out if kind is None or f["type"] == kind]


async def wait_for(predicate: Callable[[], bool], timeout: float = 5.0) -> None:
    """Poll until `predicate` holds. Only time the event loop was running counts: a CI machine can
    freeze for seconds, and what was waited for is then done but not looked at yet."""
    loop = asyncio.get_running_loop()
    waited, last = 0.0, loop.time()
    while not predicate():
        if waited >= timeout:
            raise TimeoutError(f"not reached within {timeout:g} s")
        await asyncio.sleep(0.01)
        now = loop.time()
        waited += min(now - last, 0.1)
        last = now


async def no_sleep(_delay: float) -> None:
    await asyncio.sleep(0)


def frame(obj: dict) -> str:
    return json.dumps(obj)
