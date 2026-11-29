"""Read-only REST client. GET only, and only on an allowlist of paths.

Every response is written to the raw log as ``src = rest`` with the frame
``{"method", "path", "status", "body"}``; the body keeps its original text.
Request headers (they carry the key) are never logged.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

import httpx

from .rawlog import RawLog, embed

# The tool is read-only: nothing else may ever be called (CLAUDE.md, safety rules).
ALLOWED_PATHS = ("/accounts", "/fills")
FILLS_PAGE_LIMIT = 100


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
        self._client = httpx.AsyncClient(
            headers={"Authorization": f"Bearer {api_key}"}, timeout=timeout
        )

    async def aclose(self) -> None:
        await self._client.aclose()

    async def get(self, path: str, params: dict[str, Any] | None = None) -> tuple[int | None, Any]:
        """GET ``base_url + path``; log the response; return ``(status, parsed_json_or_None)``."""
        if path not in ALLOWED_PATHS:
            raise ValueError(f"path {path!r} is not on the read-only allowlist")
        url = self.base_url + path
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
            self.status(f"REST GET {path}: {type(exc).__name__}")
            return None, None
        request_path = resp.request.url.raw_path.decode("ascii")
        body_text, parsed = embed(resp.content) if resp.content else ('""', None)
        head = json.dumps({"method": "GET", "path": request_path, "status": resp.status_code})
        self.log.write_text("rest", f'{head[:-1]},"body":{body_text}}}')
        self.status(f"REST GET {path}: HTTP {resp.status_code}")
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

    async def first_fills_page(self, account_ids: list[str]) -> None:
        for account_id in account_ids:
            await self.get("/fills", {"account_id": account_id, "limit": FILLS_PAGE_LIMIT})
