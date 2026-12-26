"""`record` command: account stream + market data + start-up REST reads + account risk snapshots
into the raw log; live alerts on every line written (stage 7).

Runs until Ctrl+C. One asyncio thread, one log writer.
"""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import Callable
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from typing import TYPE_CHECKING

from . import __version__
from .account_stream import AccountStream, FatalStreamError
from .accounts import META as ACCOUNTS_META
from .accounts import Accounts
from .alerts.engine import PLAN_META
from .days import trading_day, trading_day_start_ms
from .market_stream import Market, MarketStream, parse_market
from .market_volume import RETRY_S, TRIES, read_volumes, wait_before
from .prices import Prices
from .rawlog import RawLog, last_heard, now_ms
from .reconnect import Sleep
from .rest import RestReader
from .risk_poll import HOURLY_CAP, RiskPoller
from .session_markets import read_markets, volumes_read_ms, write_markets, write_volumes

if TYPE_CHECKING:
    from .alerts.live import LiveAlerts
    from .companion import Companion
    from .unattended import Unattended

MARKETS_RETRY_SEC = 300
MARKETS_AFTER_MIDNIGHT_MS = 5_000

EXIT_OK = 0
EXIT_KEY_REFUSED = 3
UNATTENDED_META = "unattended"  # every day recorded so carries it (D63)


@dataclass(frozen=True)
class Endpoints:
    account_stream: str
    market_data: str
    rest: str


async def record(
    *,
    env: str,
    api_key: str,
    data_dir: Path,
    markets: list[Market],
    endpoints: Endpoints,
    status: Callable[[str], None] = print,
    sleep: Sleep = asyncio.sleep,
    alerts: LiveAlerts | None = None,
    alerts_off: bool = False,
    telegram_meta: dict | None = None,
    unattended: Unattended | None = None,
    companion: Companion | None = None,
    prices: bool = False,
    full_copy: bool = False,
    clock: Callable[[], int] = now_ms,
) -> int:
    """Record until cancelled (Ctrl+C) or until the key is refused. Returns the exit code.
    `unattended` (stage H2, D63): closes finished days and reports trouble; risk snapshots only
    after midnight.
    `companion` (stage H4 part C1, D75): the inputs and the day view of the website's screens.
    `prices` (stage H4 part C3, D76): the markets change while recording, by the session and the
    open positions (`prices.py`); `markets` is then ignored.
    `full_copy` (D128): also the whole log as one file, compared when a day is closed."""
    log = RawLog(data_dir, clock, copy=full_copy)
    accounts = Accounts()

    def learn(rec: dict) -> None:
        """A file opened at midnight begins with the environment and the account numbers (D114):
        neither comes again before the next start."""
        if rec["src"] == "market":
            return
        accounts.feed(rec)
        known = accounts.kept()
        if known is not None:
            log.keep(ACCOUNTS_META, **known)

    listeners: list[Callable[[dict], None]] = [learn]

    def to_all(rec: dict) -> None:
        for listener in listeners:
            listener(rec)

    log.listener = to_all
    heard = last_heard(data_dir, log.clock(), env)  # before this run writes its first line
    if alerts is not None:
        alerts.env = env
        day = trading_day(log.clock())
        found = alerts.catch_up(log.path_for(day), day.isoformat(), heard)
        if found:
            status(f"alerts: {found} earlier today, replayed from the log (no sound)")
        listeners.append(alerts.on_record)
    rest = RestReader(endpoints.rest, api_key, log, status=status)
    tasks: list[asyncio.Task] = []

    def for_a_while(task: asyncio.Task) -> None:
        """A task that ends by itself: cancelled at the stop, forgotten when it is done."""

        def done(task: asyncio.Task) -> None:
            tasks.remove(task)
            if not task.cancelled():
                task.exception()  # looked at, so that asyncio does not print it

        tasks.append(task)
        task.add_done_callback(done)

    fills_task: asyncio.Task | None = None
    fills_again: list[str] | None = None  # a new stream arrived while a fills read was running
    stop_reason = "interrupted"
    exit_code = EXIT_OK

    log.meta(
        "start",
        version=__version__,
        env=env,
        markets=[str(m) for m in markets],
        channel="ticks",
    )
    if alerts is not None and alerts.lock_record is not None:
        # settings lock (D38): what is in force, and what changed against the day's last start
        log.meta("alert_settings", **alerts.lock_record)
        log.keep(
            "alert_settings", effective=alerts.lock_record["effective"], first=False, changes=[]
        )

        def new_settings(record: dict) -> None:  # unattended: read again at midnight
            log.meta("alert_settings", **record)
            log.keep("alert_settings", effective=record["effective"], first=False, changes=[])

        alerts.on_settings = new_settings
    elif alerts_off:
        log.meta("alerts_off")
    if alerts is not None:

        def day_plan(on: bool) -> None:  # an entry without a plan is judged by this (D133)
            log.meta(PLAN_META, on=on)
            log.keep(PLAN_META, on=on)

        alerts.on_day_plan = day_plan
        alerts.look_at_day_plan()
    if unattended is not None:
        log.meta(UNATTENDED_META)
        log.keep(UNATTENDED_META)
    if telegram_meta is not None:  # stage 8 (D42): who gets messages; never a token or chat id
        log.meta("telegram", **telegram_meta)
    status(f"recording to {log.path}")

    market: MarketStream | None = None
    watcher: Prices | None = None
    if prices:
        market = MarketStream(
            endpoints.market_data, api_key, [], log, status=status, sleep=sleep, dynamic=True
        )
        watcher = Prices(data_dir, market, status=status, clock=clock, env=env)
        watcher.start()  # the positions open now, before any new frame
        listeners.append(watcher.on_record)
    elif markets:
        market = MarketStream(
            endpoints.market_data, api_key, markets, log, status=status, sleep=sleep
        )

    accounts_task = asyncio.create_task(rest.startup_accounts(), name="rest-accounts")
    tasks.append(accounts_task)

    async def fills_after_accounts(account_ids: list[str]) -> None:
        nonlocal fills_again
        with contextlib.suppress(Exception):
            await accounts_task
        while True:
            await rest.first_fills_page(account_ids)
            if fills_again is None:
                return
            account_ids, fills_again = fills_again, None

    async def volumes_once() -> None:
        # What was traded in each market (D144): only the order of the website's list needs it.
        wait = wait_before(volumes_read_ms(data_dir), log.clock())
        if wait is None:
            return
        await sleep(wait)
        for attempt in range(TRIES):
            if attempt:
                await sleep(RETRY_S)
            listed = [
                parse_market(m["market"]) for m in read_markets(data_dir) if m.get("supported")
            ]
            if not listed:
                return
            volumes, error = await read_volumes(endpoints.market_data, api_key, listed, log)
            log.meta("market_volume", markets=len(volumes), error=error)
            status(f"market volumes: {len(volumes)} read{f' ({error})' if error else ''}")
            if volumes and (error is None or attempt == TRIES - 1):
                with contextlib.suppress(OSError):
                    write_volumes(data_dir, volumes, log.clock())
            if error is None:
                return

    async def markets_every_day() -> None:
        # The market list at start and again on each new trading day: the website's market picker
        # reads it, and every day's log carries it (D54, D116). A failed read is retried.
        volumes_task: asyncio.Task | None = None
        with contextlib.suppress(Exception):
            await accounts_task  # the base URL may change there (api-notes, question 1)
        while True:
            count = await rest.markets()
            now = log.clock()
            if count is not None and prices:  # the website's market picker
                with contextlib.suppress(OSError):
                    write_markets(data_dir, rest.market_list, now)
                if volumes_task is None or volumes_task.done():
                    volumes_task = asyncio.create_task(volumes_once(), name="market-volumes")
                    for_a_while(volumes_task)
            if count is None:
                status(f"markets: not read; again in {MARKETS_RETRY_SEC} s")
                await asyncio.sleep(MARKETS_RETRY_SEC)
                continue
            status(f"markets: {count} read")
            tomorrow = trading_day(now) + timedelta(days=1)
            wait_ms = trading_day_start_ms(tomorrow) + MARKETS_AFTER_MIDNIGHT_MS - now
            await asyncio.sleep(max(wait_ms, 1_000) / 1000)

    tasks.append(asyncio.create_task(markets_every_day(), name="rest-markets"))

    def on_snapshot_end(account_ids: list[str]) -> None:
        # Every new stream (start-up, or after a gap the server could not replay) reads the first
        # fills page per account, so fills missed during an outage reach the log (stage 3).
        nonlocal fills_task, fills_again
        if fills_task is not None and not fills_task.done():
            fills_again = account_ids  # read once more when the running read finishes
            return
        fills_task = asyncio.create_task(fills_after_accounts(account_ids), name="rest-fills")
        for_a_while(fills_task)

    # Unattended: one risk snapshot after midnight for an account with a position (D168) and no
    # other. A server and a PC recording the same trader share the firm's hourly limit of GET
    # requests (D60, D63).
    risk = RiskPoller(rest, hourly_cap=HOURLY_CAP[env], status=status)
    listeners.append(risk.on_record)
    account = AccountStream(
        endpoints.account_stream,
        api_key,
        log,
        on_snapshot_end=on_snapshot_end,
        on_frame=risk.handle_frame if unattended is None else unattended.on_frame,
        status=status,
        sleep=sleep,
        heard=heard,
    )
    account_task = asyncio.create_task(account.run(), name="account-stream")
    tasks.append(account_task)
    tasks.append(asyncio.create_task(risk.run(), name="risk-snapshots"))
    if unattended is not None:
        tasks.append(asyncio.create_task(unattended.run(log), name="unattended"))
    if alerts is not None:
        tasks.append(asyncio.create_task(alerts.run(), name="alerts"))
    if companion is not None:
        tasks.append(asyncio.create_task(companion.run(), name="screens"))
    if watcher is not None:
        tasks.append(asyncio.create_task(watcher.run(), name="prices"))
    if market is not None:
        market_task = asyncio.create_task(market.run(), name="market-data")
        tasks.append(market_task)
        if unattended is not None:
            # it ends by itself only when the firm refused the connection

            def market_ended(task: asyncio.Task) -> None:
                if not task.cancelled():
                    unattended.prices_stopped()

            market_task.add_done_callback(market_ended)

    try:
        await account_task
    except FatalStreamError as exc:
        stop_reason = f"key refused ({exc})"
        exit_code = EXIT_KEY_REFUSED
    except asyncio.CancelledError:
        stop_reason = "interrupted"
        raise
    except Exception as exc:  # unexpected bug: record it, then stop
        stop_reason = f"error: {type(exc).__name__}: {exc}"
        raise
    finally:
        pending = list(tasks)
        for task in pending:
            task.cancel()
        for task in pending:
            with contextlib.suppress(BaseException):
                await task
        await rest.aclose()
        log.meta("stop", reason=stop_reason)
        log.close()
        if alerts is not None:
            alerts.close()
        status(f"stopped: {stop_reason}")
    return exit_code
