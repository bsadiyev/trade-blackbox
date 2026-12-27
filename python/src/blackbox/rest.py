"""Read-only REST client. GET only, and only on an allowlist of paths.

Every response is written to the raw log as ``src = rest`` with the frame
``{"method", "path", "status", "body"}``; the body keeps its original text.
Request headers (they carry the key) are never logged. Of the response headers only the rate limit
ones are, as ``limits``, and only when the firm sends them (D60).

The firm limits GET requests per user: 300 per rolling hour on the sandbox, 600 live (api-notes,
request budgets). `GetBudget` counts what this run sent and holds the pause after an HTTP 429.
"""

from __future__ import annotations

import asyncio
import json
import re
import time
from collections import deque
from collections.abc import Callable
from typing import Any

import httpx

from .rawlog import RawLog, embed
from .reconnect import scrub

# The tool is read-only: nothing else may ever be called (CLAUDE.md, safety rules).
# `/markets`: the market list, for the market picker (D44, D76) and the raw log (D54).
ALLOWED_PATHS = ("/accounts", "/fills", "/markets")
# One account's risk snapshot, `GET /accounts/{id}` (D25). The id: one path segment, safe chars.
ACCOUNT_PATH = re.compile(r"/accounts/[A-Za-z0-9_-]{1,128}")
FILLS_PAGE_LIMIT = 100

HOUR_S = 3600.0
DEFAULT_RETRY_AFTER_S = 60.0
MIN_RETRY_AFTER_S = 5.0  # a zero or tiny Retry-After must not turn the retry into a loop
WARNING_HEADER = "X-RateLimit-Warning"
LIMIT_HEADERS = (WARNING_HEADER, "X-RateLimit-Scope", "X-RateLimit-Limit", "Retry-After")


def is_allowed(path: str) -> bool:
    return path in ALLOWED_PATHS or ACCOUNT_PATH.fullmatch(path) is not None


def account_path(account_id: str) -> str:
    """``/accounts/{id}``; raises ValueError if the id is not a plain path segment."""
    path = f"/accounts/{account_id}"
    if ACCOUNT_PATH.fullmatch(path) is None:
        raise ValueError("account id is not a plain path segment")
    return path


def _label(path: str) -> str:
    # The console never shows account ids (screenshots); the raw log keeps the real path.
    return "/accounts/{id}" if ACCOUNT_PATH.fullmatch(path) else path


def _retry_after(value: str | None) -> float | None:
    try:
        seconds = float(value) if value is not None else None
    except ValueError:
        return None
    return min(seconds, HOUR_S) if seconds is not None and seconds >= 0 else None


class GetBudget:
    """GET requests of this run over the rolling hour, and the pause after an HTTP 429."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self.clock = clock
        self.blocked_until = 0.0
        self._sent: deque[float] = deque()

    def sent(self) -> None:
        self._sent.append(self.clock())

    def refused(self, retry_after: float | None) -> float:
        """Note an HTTP 429; returns the pause in seconds."""
        wait = DEFAULT_RETRY_AFTER_S if retry_after is None else retry_after
        wait = max(wait, MIN_RETRY_AFTER_S)
        self.blocked_until = max(self.blocked_until, self.clock() + wait)
        return wait

    def ready_at(self, cap: int) -> float:
        """The clock time from which fewer than ``cap`` requests lie in the past hour."""
        now = self.clock()
        while self._sent and self._sent[0] <= now - HOUR_S:
            self._sent.popleft()
        if len(self._sent) < cap:
            return now
        return self._sent[-cap] + HOUR_S


class RestReader:
    def __init__(
        self,
        base_url: str,
        api_key: str,
        log: RawLog,
        *,
        status: Callable[[str], None] | None = None,
        timeout: float = 15.0,
        budget: GetBudget | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        headers = {"Authorization": f"Bearer {api_key}"}
        self._headers = headers
        self.log = log
        self.status = status or (lambda _msg: None)
        self.budget = budget or GetBudget()
        self._warned_at: float | None = None
        self.market_list: list = []  # the newest GET /markets data
        self._client = httpx.AsyncClient(headers=headers, timeout=timeout)

    async def aclose(self) -> None:
        await self._client.aclose()

    async def get(
        self, path: str, params: dict[str, Any] | None = None, *, quiet: bool = False
    ) -> tuple[int | None, Any]:
        """GET ``base_url + path``; log the response; return ``(status, parsed_json_or_None)``.

        ``quiet`` prints a console line only when the answer is not HTTP 200 (periodic reads).
        An HTTP 429 sets the pause in ``budget``; callers decide whether to read again.
        """
        if not is_allowed(path):
            raise ValueError(f"path {_label(path)!r} is not on the read-only allowlist")
        url = self.base_url + path
        self.budget.sent()
        try:
            resp = await self._client.get(url, params=params)
        except httpx.HTTPError as exc:
            request_path = httpx.URL(url, params=params).raw_path.decode("ascii")
            frame = {
                "method": "GET",
                "path": request_path,
                "status": None,
                "error": scrub(f"{type(exc).__name__}: {exc}", self._headers),
            }
            self.log.write_obj("rest", frame)
            self.status(f"REST GET {_label(path)}: {type(exc).__name__}")
            return None, None
        request_path = resp.request.url.raw_path.decode("ascii")
        body_text, parsed = embed(resp.content) if resp.content else ('""', None)
        fields = {"method": "GET", "path": request_path, "status": resp.status_code}
        limits = {h: resp.headers[h] for h in LIMIT_HEADERS if h in resp.headers}
        if limits:
            fields["limits"] = limits
        head = json.dumps(fields)
        self.log.write_text("rest", f'{head[:-1]},"body":{body_text}}}')
        if resp.status_code == 429:
            wait = self.budget.refused(_retry_after(resp.headers.get("Retry-After")))
            self.status(f"REST: the firm's request limit is reached, pause {wait:g} s")
        elif WARNING_HEADER in limits:
            self._warn()
        if not quiet or resp.status_code != 200:
            self.status(f"REST GET {_label(path)}: HTTP {resp.status_code}")
        return resp.status_code, parsed

    def _warn(self) -> None:
        """One console line an hour while the firm marks answers as above its request limit."""
        now = self.budget.clock()
        if self._warned_at is None or now - self._warned_at >= HOUR_S:
            self._warned_at = now
            self.status("REST: the firm warns that GET requests are above its limit")

    async def startup_accounts(self) -> None:
        """GET /accounts. On 404 try once without a trailing `/v1` (api-notes, open question 1)."""
        status, _ = await self.get("/accounts")
        if status == 404 and self.base_url.endswith("/v1"):
            primary = self.base_url
            self.base_url = primary[: -len("/v1")]
            status, _ = await self.get("/accounts")
            if status != 200:
                self.base_url = primary  # only an answer shows that this is the place

    async def markets(self) -> int | None:
        """GET /markets?venues=all, logged like every answer; the number of markets, or None."""
        status, body = await self.get("/markets", {"venues": "all"}, quiet=True)
        data = body.get("data") if status == 200 and isinstance(body, dict) else None
        if not isinstance(data, list):
            return None
        self.market_list = data  # the newest list, for the hosted version's market picker
        return len(data)

    async def first_fills_page(self, account_ids: list[str]) -> None:
        """The newest fills of each account. A page refused with HTTP 429 is read again after the
        pause: it holds the exits missed during an outage (D26)."""
        for account_id in account_ids:
            while True:
                while (wait := self.budget.blocked_until - self.budget.clock()) > 0:
                    await asyncio.sleep(wait)
                status, _ = await self.get(
                    "/fills", {"account_id": account_id, "limit": FILLS_PAGE_LIMIT}
                )
                if status != 429:
                    break
