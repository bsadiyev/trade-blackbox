"""Sessions of the hosted version (stage H4 part C3): "Start session" and the website's markets.

Prices are recorded while a session is on or a position is open, not around the clock (D76).
A session starts when the trader presses "Start session" on the website, with up to three markets,
and ends at "End the day" (the `close` press, D56) or at midnight in New York. The start is the
trader's action, so it goes to a file of its own beside the raw log, as the presses do (D53):
`session_<trading-day>.jsonl`, one JSON object per line:

    {"type": "session", "kind": "start", "markets": ["composite:XYZ100"], "recv_ms": 1797310000000}

A second start on the same day replaces the markets. A start after "End the day" is kept in the file
but starts nothing: the day is over.

`markets.json` is the market list the website offers: the worker writes it from each
`GET /markets` answer, with the fields seen in sandbox frames only (`provider`, `symbol`, `coin`,
`default_venue`), as the PC's picker does (D44). The website has no key and cannot read it itself.
Beside each market stands what was traded in it in 24 hours, `day_volume_usd` (D144,
`market_volume.py`): the website offers the trader's recent markets first, then the most traded.
"""

from __future__ import annotations

import json
import os
import threading
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from .days import trading_day
from .market_stream import parse_market

MAX_MARKETS = 3
MARKETS_FILE = "markets.json"
MAX_RECENT = 6  # markets of earlier sessions offered before the others
RECENT_FILES = 30
_write_lock = threading.Lock()


def session_path(data_dir: Path, day: str) -> Path:
    return Path(data_dir) / f"session_{day}.jsonl"


def check_markets(raw: Any) -> list[str]:
    """The markets of a start, as `provider:SYMBOL` texts, in the trader's order without repeats.
    Raises ValueError for anything else or more than MAX_MARKETS."""
    if not isinstance(raw, list):
        raise ValueError("markets must be a list")
    out: list[str] = []
    for item in raw:
        if not isinstance(item, str):
            raise ValueError("a market must be text")
        text = str(parse_market(item))
        if text not in out:
            out.append(text)
    if len(out) > MAX_MARKETS:
        raise ValueError(f"at most {MAX_MARKETS} markets")
    return out


def record_start(data_dir: Path, markets: list[str], recv_ms: int) -> dict[str, Any]:
    """Append a session start to the day's file and return it."""
    row = {
        "type": "session",
        "kind": "start",
        "markets": check_markets(markets),
        "recv_ms": int(recv_ms),
    }
    path = session_path(data_dir, trading_day(int(recv_ms)).isoformat())
    with _write_lock:
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "a", encoding="utf-8", newline="\n") as fh:
            fh.write(json.dumps(row) + "\n")
    return row


def read_starts(path: Path) -> list[dict[str, Any]]:
    """The starts of one day, oldest first; a line that does not read is skipped."""
    try:
        lines = Path(path).read_text("utf-8").splitlines()
    except FileNotFoundError:
        return []
    out = []
    for line in lines:
        try:
            row = json.loads(line)
            markets = check_markets(row.get("markets"))
        except (ValueError, AttributeError):
            continue
        recv = row.get("recv_ms")
        if row.get("kind") != "start" or not isinstance(recv, int) or isinstance(recv, bool):
            continue
        out.append({"kind": "start", "markets": markets, "recv_ms": recv})
    out.sort(key=lambda r: r["recv_ms"])
    return out


def session_now(
    data_dir: Path, day: str, close_ms: int | None
) -> tuple[bool, list[str], int | None]:
    """(on, markets, started_ms) for a trading day: on from the first start until "End the day"
    (`close_ms`, the PC time of the close press), with the markets of the newest start before it."""
    starts = [
        s
        for s in read_starts(session_path(data_dir, day))
        if close_ms is None or s["recv_ms"] < close_ms
    ]
    if not starts:
        return False, [], None
    return close_ms is None, starts[-1]["markets"], starts[0]["recv_ms"]


def last_markets(data_dir: Path) -> list[str]:
    """The markets of the newest start on any day: what the next start offers first."""
    for path in sorted(Path(data_dir).glob("session_*.jsonl"), reverse=True):
        starts = read_starts(path)
        if starts:
            return starts[-1]["markets"]
    return []


def recent_markets(data_dir: Path) -> list[str]:
    """The markets chosen for the last sessions, the newest first."""
    out: list[str] = []
    for path in sorted(Path(data_dir).glob("session_*.jsonl"), reverse=True)[:RECENT_FILES]:
        for start in reversed(read_starts(path)):
            out += [m for m in start["markets"] if m not in out]
            if len(out) >= MAX_RECENT:
                return out[:MAX_RECENT]
    return out


# --------------------------------------------------------------------------- the market list


def market_choices(data: Any) -> list[dict[str, Any]]:
    """The markets of a `GET /markets` answer as the website offers them; the PC's rules (D44):
    offered as `provider:coin`, a coin that form cannot carry listed as unsupported."""
    markets, seen = [], set()
    for m in data if isinstance(data, list) else []:
        if not isinstance(m, dict):
            continue
        provider, coin = m.get("provider"), m.get("coin")
        symbol = m.get("symbol") or coin
        if not (isinstance(provider, str) and isinstance(coin, str) and isinstance(symbol, str)):
            continue
        text = f"{provider}:{coin}"
        if text in seen:
            continue
        seen.add(text)
        try:
            parse_market(text)
            supported = True
        except ValueError:
            supported = False
        markets.append(
            {
                "market": text,
                "provider": provider,
                "symbol": symbol,
                "coin": coin,
                "default_venue": m.get("default_venue") is True,
                "supported": supported,
            }
        )
    markets.sort(key=lambda m: (m["symbol"].upper(), not m["default_venue"], m["provider"]))
    return markets


def write_markets(data_dir: Path, data: Any, recv_ms: int) -> int:
    """`markets.json` from a `GET /markets` answer; returns how many markets it holds. The volumes
    read before stay until new ones come."""
    markets = market_choices(data)
    volumes = {m["market"]: _volume(m) for m in read_markets(data_dir)}
    _save_markets(data_dir, int(recv_ms), markets, volumes, volumes_read_ms(data_dir))
    return len(markets)


def write_volumes(data_dir: Path, volumes: dict[str, float], recv_ms: int) -> int:
    """What was traded in each market in 24 hours, into `markets.json` (D144); returns how many
    markets of the list have a volume. A market without one keeps none, not an old one."""
    saved = _saved_markets(data_dir)
    markets = read_markets(data_dir)
    if not markets:
        return 0
    _save_markets(data_dir, saved.get("recv_ms"), markets, volumes, int(recv_ms))
    return sum(m["market"] in volumes for m in markets)


def _save_markets(
    data_dir: Path,
    recv_ms: int | None,
    markets: list[dict[str, Any]],
    volumes: Mapping[str, float | None],
    volume_ms: int | None,
) -> None:
    rows = [{**m, "day_volume_usd": volumes.get(m["market"])} for m in markets]
    path = Path(data_dir) / MARKETS_FILE
    tmp = path.with_name(path.name + ".tmp")
    text = json.dumps({"recv_ms": recv_ms, "volume_ms": volume_ms, "markets": rows})
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def _saved_markets(data_dir: Path) -> dict[str, Any]:
    try:
        saved = json.loads((Path(data_dir) / MARKETS_FILE).read_text("utf-8"))
    except (OSError, ValueError):
        return {}
    return saved if isinstance(saved, dict) else {}


def read_markets(data_dir: Path) -> list[dict[str, Any]]:
    markets = _saved_markets(data_dir).get("markets")
    return [m for m in markets or [] if isinstance(m, dict) and isinstance(m.get("market"), str)]


def volumes_read_ms(data_dir: Path) -> int | None:
    read = _saved_markets(data_dir).get("volume_ms")
    return read if type(read) is int else None


def _volume(market: dict[str, Any]) -> float | None:
    volume = market.get("day_volume_usd")
    return volume if type(volume) in (int, float) else None


def offered_markets(data_dir: Path) -> list[dict[str, Any]]:
    """The markets the website offers, in its order (D144): the trader's recent ones, then by what
    was traded in 24 hours, then those without a volume by name."""
    recent = {m: i for i, m in enumerate(recent_markets(data_dir))}
    markets = [m for m in read_markets(data_dir) if m.get("supported") is True]
    # `markets.json` is by name, and a sort keeps the order of equals
    markets.sort(key=lambda m: (recent.get(m["market"], len(recent)), -(_volume(m) or 0)))
    return markets


def coin_of(choices: list[dict[str, Any]], provider: str, symbol: str) -> str:
    """The coin to subscribe with (the firm's docs: subscribe with the coin, the stream name) for a
    position whose fill carries `symbol`: the coin itself, or the market's short name. The `symbol`
    itself when the list knows neither."""
    for key in ("coin", "symbol"):
        for m in choices:
            if m.get("provider") == provider and m.get(key) == symbol and m.get("supported"):
                return str(m["coin"])
    return symbol
