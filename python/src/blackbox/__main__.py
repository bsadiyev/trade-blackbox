"""Command line entry point: ``python -m blackbox <command>``."""

from __future__ import annotations

import argparse
import asyncio
import os
import sys
import time

from . import __version__
from .config import ConfigError, load_config
from .days import trading_day
from .market_stream import Market, parse_market
from .record import Endpoints, record


def _check() -> int:
    try:
        cfg = load_config()
    except ConfigError as exc:
        print(f"Config error: {exc}", file=sys.stderr)
        return 2

    now_ms = int(time.time() * 1000)
    print(f"Trade Blackbox {__version__}")
    print(f"environment  : {cfg.env}")
    print(f"api key      : {cfg.masked_key()}")
    print(f"REST         : {cfg.rest_url}")
    print(f"account WS   : {cfg.account_stream_url}")
    print(f"market data  : {cfg.market_data_url}")
    print(f"data folder  : {cfg.data_dir}")
    print(f"trading day  : {trading_day(now_ms).isoformat()} (New York)")
    print("OK: configuration is valid. No network calls were made.")
    return 0


def _market_arg(text: str) -> Market:
    try:
        return parse_market(text)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from exc


def _record(markets: list[Market]) -> int:
    try:
        cfg = load_config()
    except ConfigError as exc:
        print(f"Config error: {exc}", file=sys.stderr)
        return 2

    print(f"Trade Blackbox {__version__} record: {cfg.env}, key {cfg.masked_key()}")
    print(f"markets: {', '.join(str(m) for m in markets) or 'none'}. Stop with Ctrl+C.")
    endpoints = Endpoints(
        account_stream=cfg.account_stream_url,
        market_data=cfg.market_data_url,
        rest=cfg.rest_url,
    )
    coro = record(
        env=cfg.env,
        api_key=cfg.api_key,
        data_dir=cfg.data_dir,
        markets=markets,
        endpoints=endpoints,
        status=lambda msg: print(f"{time.strftime('%H:%M:%S')} {msg}", flush=True),
    )
    try:
        return asyncio.run(coro)
    except KeyboardInterrupt:
        return 0


def _rebuild(day: str | None, file: str | None, out: str | None) -> int:
    """Rebuild fills and trades CSV from a raw log. Reads only local files; no key, no network."""
    from datetime import date
    from pathlib import Path

    from dotenv import find_dotenv, load_dotenv

    from .config import default_data_dir
    from .rebuild import rebuild_file

    load_dotenv(find_dotenv(usecwd=True), override=False)  # for FP_DATA_DIR; the key is not used
    data_dir = Path(os.environ.get("FP_DATA_DIR", "").strip() or default_data_dir())
    if file:
        log_path = Path(file)
        name = log_path.name.split(".")[0]
        day_text = name.removeprefix("events_") if name.startswith("events_") else name
    else:
        day_text = day or trading_day(int(time.time() * 1000)).isoformat()
        try:
            date.fromisoformat(day_text)
        except ValueError:
            print(f"--day must be YYYY-MM-DD, got {day_text!r}", file=sys.stderr)
            return 2
        log_path = data_dir / f"events_{day_text}.jsonl"
    if not log_path.is_file():
        print(f"log not found: {log_path}", file=sys.stderr)
        return 2
    out_dir = Path(out) if out else data_dir
    fills_path, trades_path, result = rebuild_file(log_path, out_dir, day_text)
    open_trades = sum(1 for t in result.trades if t.exit_time is None)
    print(f"read {log_path}")
    print(f"fills : {len(result.fills)} -> {fills_path}")
    print(f"trades: {len(result.trades)} ({open_trades} still open) -> {trades_path}")
    return 0


def _anonymize(src: str, dst: str) -> int:
    from pathlib import Path

    from .anonymize import AnonymizeError, anonymize_file

    try:
        counts = anonymize_file(Path(src), Path(dst))
    except (AnonymizeError, OSError, ValueError) as exc:
        print(f"anonymize failed: {exc}", file=sys.stderr)
        return 2
    print(f"wrote {dst}: " + ", ".join(f"{k} {v}" for k, v in counts.items()))
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="blackbox",
        description="Read-only trade recorder and behavior alerts for MyFundedPerps.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("check", help="validate the configuration; makes no network calls")
    rec = sub.add_parser(
        "record", help="write account stream and market data frames to the raw log until Ctrl+C"
    )
    rec.add_argument(
        "--market",
        action="append",
        type=_market_arg,
        default=[],
        metavar="PROVIDER:SYMBOL",
        help="market for price ticks, e.g. binance:BTCUSDT (repeat for more)",
    )

    reb = sub.add_parser(
        "rebuild", help="rebuild fills_<day>.csv and trades_<day>.csv from the raw log (offline)"
    )
    src = reb.add_mutually_exclusive_group()
    src.add_argument("--day", metavar="YYYY-MM-DD", help="trading day to rebuild (default: today)")
    src.add_argument("--file", metavar="PATH", help="raw log file (.jsonl or .jsonl.gz)")
    reb.add_argument("--out", metavar="DIR", help="output folder (default: the data folder)")

    anon = sub.add_parser(
        "anonymize", help="turn a sandbox raw log into an anonymized .jsonl.gz test fixture"
    )
    anon.add_argument("source", help="raw log (.jsonl or .jsonl.gz)")
    anon.add_argument("target", help="output file (.jsonl.gz)")

    args = parser.parse_args(argv)
    if args.command == "anonymize":
        return _anonymize(args.source, args.target)
    if args.command == "check":
        return _check()
    if args.command == "record":
        return _record(args.market)
    if args.command == "rebuild":
        return _rebuild(args.day, args.file, args.out)
    parser.error(f"unknown command {args.command!r}")
    return 2


if __name__ == "__main__":
    sys.exit(main())
