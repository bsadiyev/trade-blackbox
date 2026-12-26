"""What was traded in each market in 24 hours: the order of the website's market list (D144).

`GET /markets` carries no volume. The market data socket does: channel `marketStats`, field
`dayNtlVlm`, in USD (docs/api-notes.md, sandbox 2026-12-24). It is read once after the market list,
on a connection of its own that is closed as soon as the snapshots are complete, so the prices on
the other connection are not touched. The volumes decide the order of a list and nothing else: a
read that fails leaves the volumes read before.

Every frame goes to the raw log as received, inside a `meta` line of the type `market_stats`: a
`market` line is a price, and the price files are read as such (D128).
"""

from __future__ import annotations

import asyncio
import json
import math
import random
from typing import Any

from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed, InvalidHandshake

from .market_stream import Market, subscribe_messages
from .rawlog import RawLog, embed
from .reconnect import scrub

CHANNEL = "marketStats"
FIELD = "dayNtlVlm"
WAIT_S = 20.0  # for the whole read; on the sandbox it took 1.4 s
FRESH_MS = 6 * 3_600_000  # a restart does not read them again
TRIES, RETRY_S = 3, 300
# The firm admits a limited number of new connections a minute from one address, and all workers of
# a server start together and see the same midnight: each waits its own while.
SPREAD_FIRST_S, SPREAD_S = 60.0, 600.0


def wait_before(read_ms: int | None, now: int) -> float | None:
    """Seconds to wait before a read, or None when the volumes read at `read_ms` are fresh."""
    if read_ms is None:
        return random.uniform(0, SPREAD_FIRST_S)
    if 0 <= now - read_ms < FRESH_MS:
        return None
    return random.uniform(0, SPREAD_S)


def volumes_of(frame: Any) -> dict[str, float]:
    """`provider:coin` to the volume, from one frame of the channel. An event is a patch: a field it
    leaves out says nothing."""
    out: dict[str, float] = {}
    events = frame.get("events") if isinstance(frame, dict) else None
    for event in events if isinstance(events, list) else []:
        if not isinstance(event, dict) or event.get("type") != CHANNEL:
            continue
        volume = event.get(FIELD)
        if isinstance(volume, bool) or not isinstance(volume, (int, float)):
            continue
        if math.isfinite(volume) and volume >= 0:
            out[f"{event.get('provider')}:{event.get('symbol')}"] = float(volume)
    return out


async def read_volumes(
    url: str, api_key: str, markets: list[Market], log: RawLog, *, wait_s: float = WAIT_S
) -> tuple[dict[str, float], str | None]:
    """The volumes and why the read ended early (None: every snapshot is complete)."""
    volumes: dict[str, float] = {}
    messages = subscribe_messages(markets, CHANNEL)
    waiting = {msg["id"] for msg in messages}
    headers = {"Authorization": f"Bearer {api_key}"}
    error: str | None = None
    try:
        async with asyncio.timeout(wait_s), connect(url, additional_headers=headers) as ws:
            for msg in messages:
                await ws.send(json.dumps(msg, separators=(",", ":")))
            while waiting:
                text, frame = embed(await ws.recv())
                log.write_text("meta", f'{{"type": "market_stats", "frame": {text}}}')
                volumes.update(volumes_of(frame))
                if isinstance(frame, dict) and frame.get("op") in ("snapshot_end", "sub_err"):
                    if frame["op"] == "sub_err":
                        error = "a subscription was refused"
                    waiting.discard(frame.get("id"))
    except TimeoutError:
        error = f"not complete after {wait_s:g} s"
    except (OSError, InvalidHandshake, ConnectionClosed) as exc:
        error = scrub(f"{type(exc).__name__}: {exc}", headers)
    return volumes, error
