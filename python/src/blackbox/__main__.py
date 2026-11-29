"""Command line entry point: ``python -m blackbox <command>``."""

from __future__ import annotations

import argparse
import asyncio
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

    args = parser.parse_args(argv)
    if args.command == "check":
        return _check()
    if args.command == "record":
        return _record(args.market)
    parser.error(f"unknown command {args.command!r}")
    return 2


if __name__ == "__main__":
    sys.exit(main())
