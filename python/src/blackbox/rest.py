"""Read-only REST client. GET only, and only on an allowlist of paths.

Every response is written to the raw log as ``src = rest`` with the frame
``{"method", "path", "status", "body"}``; the body keeps its original text.
Request headers (they carry the key) are never logged.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from typing import Any

import httpx

from .rawlog import RawLog, embed

# The tool is read-only: nothing else may ever be called (CLAUDE.md, safety rules).
# `/markets`: the market list with size steps and minimums, for the size hint (stage 10a, D54).
ALLOWED_PATHS = ("/accounts", "/fills", "/markets")
# One account's risk snapshot, `GET /accounts/{id}` (D25). The id: one path segment, safe chars.
ACCOUNT_PATH = re.compile(r"/accounts/[A-Za-z0-9_-]{1,128}")
FILLS_PAGE_LIMIT = 100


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
    return seconds if seconds is not None and seconds >= 0 else None


class RestReader:
    def __init__(
        self,
        base_url: str,
        api_key: str,
        log: RawLog,
        *,
        status: Callable[[str], None] | None = None,
        timeout: float = 15.0,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.log = log
        self.status = status or (lambda _msg: None)
        self.last_retry_after: float | None = None
        self._client = httpx.AsyncClient(
            headers={"Authorization": f"Bearer {api_key}"}, timeout=timeout
        )

    async def aclose(self) -> None:
        await self._client.aclose()

    async def get(
        self, path: str, params: dict[str, Any] | None = None, *, quiet: bool = False
    ) -> tuple[int | None, Any]:
        """GET ``base_url + path``; log the response; return ``(status, parsed_json_or_None)``.

        ``quiet`` prints a console line only when the answer is not HTTP 200 (periodic reads).
        Afterwards ``last_retry_after`` holds the ``Retry-After`` header in seconds, or None.
        """
        if not is_allowed(path):
            raise ValueError(f"path {_label(path)!r} is not on the read-only allowlist")
        url = self.base_url + path
        self.last_retry_after = None
        try:
            resp = await self._client.get(url, params=params)
        except httpx.HTTPError as exc:
            request_path = httpx.URL(url, params=params).raw_path.decode("ascii")
            frame = {
                "method": "GET",
                "path": request_path,
                "status": None,
                "error": f"{type(exc).__name__}: {exc}",
            }
            self.log.write_obj("rest", frame)
            self.status(f"REST GET {_label(path)}: {type(exc).__name__}")
            return None, None
        request_path = resp.request.url.raw_path.decode("ascii")
        body_text, parsed = embed(resp.content) if resp.content else ('""', None)
        head = json.dumps({"method": "GET", "path": request_path, "status": resp.status_code})
        self.log.write_text("rest", f'{head[:-1]},"body":{body_text}}}')
        self.last_retry_after = _retry_after(resp.headers.get("Retry-After"))
        if not quiet or resp.status_code != 200:
            self.status(f"REST GET {_label(path)}: HTTP {resp.status_code}")
        return resp.status_code, parsed

    async def startup_accounts(self) -> None:
        """GET /accounts. On 404 try once without a trailing `/v1` (api-notes, open question 1)."""
        status, _ = await self.get("/accounts")
        if status == 404 and self.base_url.endswith("/v1"):
            primary = self.base_url
            self.base_url = primary[: -len("/v1")]
            status, _ = await self.get("/accounts")
            if status == 404:
                self.base_url = primary

    async def markets(self) -> int | None:
        """GET /markets?venues=all, logged like every answer; the number of markets, or None."""
        status, body = await self.get("/markets", {"venues": "all"}, quiet=True)
        data = body.get("data") if status == 200 and isinstance(body, dict) else None
        return len(data) if isinstance(data, list) else None

    async def first_fills_page(self, account_ids: list[str]) -> None:
        for account_id in account_ids:
            await self.get("/fills", {"account_id": account_id, "limit": FILLS_PAGE_LIMIT})
