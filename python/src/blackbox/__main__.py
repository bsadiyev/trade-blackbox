"""Command line entry point: ``python -m blackbox <command>``."""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import json
import os
import re
import sys
import threading
import time
from collections.abc import Mapping
from datetime import date, timedelta
from functools import partial
from pathlib import Path

from . import __version__
from .config import ConfigError, load_config, load_telegram_config
from .dashboard import DEFAULT_PORT
from .days import trading_day
from .logfiles import log_file
from .market_stream import Market, parse_market
from .record import EXIT_KEY_REFUSED, Endpoints, record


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
    try:
        tg = load_telegram_config()
    except ConfigError as exc:
        print(f"Config error: {exc}", file=sys.stderr)
        return 2
    print(f"telegram     : {_telegram_line(tg)}")
    print("OK: configuration is valid. No network calls were made.")
    return 0


def _telegram_line(tg) -> str:
    if tg is None:
        return "off (TG_BOT_TOKEN not set)"
    chat = "chat id set" if tg.chat_id else "TG_CHAT_ID not set"
    second = "second chat id set" if tg.second_chat_id else "no second chat id"
    return f"bot {tg.masked_token()}, {chat}, {second}"


def _market_arg(text: str) -> Market:
    try:
        return parse_market(text)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from exc


def _alert_settings(config_arg: str | None, default: Path | None = None):
    """Settings from `--config`, else `default` (./alerts.toml unless given; defaults when the file
    is missing). None after an error."""
    from .alerts import DEFAULT_FILE, SettingsError, load

    config = Path(config_arg) if config_arg else (default or Path.cwd() / DEFAULT_FILE)
    if config_arg and not config.is_file():
        print(f"settings not found: {config}", file=sys.stderr)
        return None
    try:
        return load(config)
    except SettingsError as exc:
        print(f"alert settings error: {exc}", file=sys.stderr)
        return None


def _live_alerts(
    config_arg: str | None, data_dir: Path, status, default: Path | None = None, sound=None
):
    from .alerts import DEFAULT_FILE
    from .alerts.live import LiveAlerts
    from .alerts.lock import describe_change, lock_for_day
    from .days import trading_day
    from .rawlog import now_ms

    settings = _alert_settings(config_arg, default)
    if settings is None:
        return None
    day = trading_day(now_ms()).isoformat()
    settings, lock_record = lock_for_day(settings, data_dir / f"events_{day}.jsonl")
    if lock_record["changes"]:
        print(f"rules: changes against the settings in force today ({day}):")
        for change in lock_record["changes"]:
            print(f"  {describe_change(change)}")
        if not all(c["applied"] for c in lock_record["changes"]):
            from .days import next_day_start_local

            when = next_day_start_local(date.fromisoformat(day))
            print(f"  the next trading day starts at {when} this PC's time (midnight in New York)")
    sound = sound or _sound()
    sound.begin(settings.sound, data_dir)
    rules = sum(1 for s in settings.rules if s.settings["enabled"])
    where = "console, dashboard" + (", sound" if sound.available else "")
    print(f"alerts: {rules} rules from {settings.source} -> {where}")
    live = LiveAlerts(settings, data_dir, status=status, sound=sound, lock_record=lock_record)
    live.sound_file = Path(config_arg) if config_arg else (default or Path.cwd() / DEFAULT_FILE)
    return live


def _sound(page: bool = False):
    """The sounds of a recording (D134): the Windows program plays them itself, a worker of the
    website leaves them to the page of the session screen."""
    from .alerts.sound import Sound, winsound_player

    return Sound(page=True) if page else Sound(player=winsound_player())


def _record(
    markets: list[Market],
    rebuild_after: bool = True,
    dashboard_port: int | None = None,
    alerts: bool = True,
    alerts_config: str | None = None,
    *,
    environ: Mapping[str, str] | None = None,
    alerts_default: Path | None = None,
    stop: threading.Event | None = None,
    unattended: bool = False,
    inputs_dir: Path | None = None,
    place: int = 0,
    sound=None,
) -> int:
    """`record` from the command line, or from the app (stage 9): there `environ` holds the
    settings from the app's own store, `alerts_default` its alerts.toml, and `stop` ends the run.
    `inputs_dir`: a worker of the hosted version takes the website's inputs from there (D75);
    `place`: its turn to close a day (D131). `sound`: the app's, shared with its pages (D134)."""
    try:
        cfg = load_config(environ)
    except ConfigError as exc:
        print(f"Config error: {exc}", file=sys.stderr)
        return 2

    def status(msg: str) -> None:
        print(f"{time.strftime('%H:%M:%S')} {msg}", flush=True)

    try:
        tg_cfg = load_telegram_config(environ)
    except ConfigError as exc:
        print(f"Config error: {exc}", file=sys.stderr)
        return 2

    print(f"Trade Blackbox {__version__} record: {cfg.env}, key {cfg.masked_key()}")
    how = "Stop with Ctrl+C." if stop is None else "Stop it on the app page."
    if unattended and stop is None:
        stop = _stop_on_sigterm()
        how = "Runs until the service stops it."
    if inputs_dir is not None:  # a worker: the trader picks them with "Start session" (D76)
        chosen = "those of the session and of open positions"
    else:
        chosen = ", ".join(str(m) for m in markets) or "none"
    print(f"markets: {chosen}. {how}")
    live = None
    if alerts:
        sound = sound or _sound(page=inputs_dir is not None)
        live = _live_alerts(alerts_config, cfg.data_dir, status, alerts_default, sound)
        if live is None:
            print("Fix the file or start with --no-alerts.", file=sys.stderr)
            return 2
        tg_settings = live.settings.telegram
    else:
        print("alerts: off (--no-alerts)")
        tg_settings = _telegram_settings(alerts_config, cfg.data_dir, alerts_default)
    telegram = _telegram(tg_cfg, tg_settings, status)
    if live is not None:
        from .alerts.plan import day_plan_on

        live.telegram = telegram
        # the website offers the day plan unless it is turned off; a `record` started by hand has
        # no plan screen, so it goes by the file alone
        live.day_plan = partial(day_plan_on, cfg.data_dir, True if inputs_dir is not None else None)
    telegram_meta = {
        "trader": telegram is not None and bool(telegram.chat_id),
        "summary": bool(tg_settings["summary"]),
        "second_recipient": bool(tg_settings["second_recipient"]),
        "second_reachable": telegram is not None and telegram.second_reachable,
    }
    if live is not None and live.mark_action == "message" and not telegram_meta["second_reachable"]:
        print(
            "telegram: after_violations is set to message, but the second recipient is not reached"
        )
    watch = None
    if unattended:
        watch = _unattended(cfg.data_dir, telegram, status, place)
        if live is not None:
            live.day_settings = partial(
                _settings_of_new_day, alerts_config, alerts_default, cfg.data_dir, watch
            )
    companion = None
    if inputs_dir is not None:
        companion = _companion(cfg.data_dir, inputs_dir, live, alerts_default, status)
    if dashboard_port is not None:
        _start_dashboard(
            cfg.data_dir, None, dashboard_port, open_browser=True, background=True, sound=sound
        )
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
        status=status,
        alerts=live,
        alerts_off=not alerts,
        telegram_meta=telegram_meta,
        unattended=watch,
        companion=companion,
        prices=inputs_dir is not None,  # the hosted version: prices by session and position
    )
    start_ms = int(time.time() * 1000)
    try:
        code = asyncio.run(coro if stop is None else _until_stopped(coro, stop))
    except KeyboardInterrupt:
        code = 0
    stop_ms = int(time.time() * 1000)
    if telegram is not None:
        telegram.outbox.close()
    if unattended:  # the day is closed after midnight, not at a stop: a restart may follow
        if telegram is not None:
            if code == EXIT_KEY_REFUSED and telegram.chat_id:
                telegram.outbox.deliver(telegram.chat_id, KEY_REFUSED_TEXT)
            telegram.outbox.close_bot()
        return code
    if rebuild_after:
        _rebuild_after_record(cfg.data_dir, start_ms, stop_ms)
    if telegram is not None:
        try:
            _telegram_summaries(cfg.data_dir, start_ms, stop_ms, telegram)
        except KeyboardInterrupt:
            print("telegram: day summary skipped (Ctrl+C)")
        telegram.outbox.close_bot()
    return code


KEY_REFUSED_TEXT = (
    "Trade Blackbox\nThe firm refused the API key: it was revoked or has expired. Recording has "
    "stopped and does not start again by itself. Put a new read-only key in and start the recorder."
)


def _stop_on_sigterm() -> threading.Event:
    """A server stops a program with SIGTERM: end like Ctrl+C, with the log closed properly."""
    import signal

    stop = threading.Event()
    with contextlib.suppress(ValueError):  # not the main thread (tests)
        signal.signal(signal.SIGTERM, lambda *_: stop.set())
    return stop


def _unattended(data_dir: Path, telegram, status, place: int = 0):
    from .unattended import Unattended

    print("unattended: days are closed after midnight in New York; risk snapshots are off")
    if telegram is None or not telegram.chat_id:
        print("unattended: Telegram is not set up, so no one is told when recording breaks")
    elif not telegram.summary:
        print("unattended: the day summary is off, so a server that is down goes unnoticed")
    return Unattended(data_dir, telegram, status=status, place=place)


def _companion(data_dir: Path, inputs_dir: Path, live, alerts_default, status):
    """The website's inputs and day view for a worker (D75); saved rules under the lock."""
    from .alerts.lock import describe_change, lock_for_day
    from .companion import Companion
    from .rawlog import now_ms

    def reload_rules() -> None:
        if live is None:
            return
        settings = _alert_settings(None, alerts_default)
        if settings is None:
            status("alerts: the rules saved on the website do not read; the rules in force stay")
            return
        log_path = data_dir / f"events_{trading_day(now_ms()).isoformat()}.jsonl"
        settings, record = lock_for_day(settings, log_path)
        if live.on_settings is not None:
            live.on_settings(record)  # into the raw log, as at a start
        live.reload(settings, record, log_path)
        held = [c for c in record["changes"] if not c["applied"]]
        status(f"alerts: rules saved on the website in force, {len(held)} held until tomorrow")
        for change in held:
            status(f"  {describe_change(change)}")

    sound = live.sound if live is not None else None
    return Companion(data_dir, inputs_dir, status=status, reload_rules=reload_rules, sound=sound)


def _settings_of_new_day(config_arg, default, data_dir: Path, watch, day: str):
    """alerts.toml as it is at midnight; None keeps the settings in force (it cannot be read)."""
    from .alerts.lock import settings_for_new_day

    settings = _alert_settings(config_arg, default)
    if settings is None:
        watch.notices.tell(
            "The alert settings file has an error, so the rules of the day before stay in force."
        )
        return None
    return settings_for_new_day(settings, log_file(data_dir, day))


async def _until_stopped(coro, stop: threading.Event) -> int:
    """Run `record` until it ends or `stop` is set; a stop works like Ctrl+C (reason
    `interrupted`)."""
    task = asyncio.ensure_future(coro)
    while not task.done():
        await asyncio.wait({task}, timeout=0.25)
        if stop.is_set() and not task.done():
            task.cancel()
            break
    try:
        return await task
    except asyncio.CancelledError:
        return 0


def _telegram_settings(config_arg: str | None, data_dir: Path, default: Path | None = None) -> dict:
    """`[telegram]` in force today when `record` runs with --no-alerts: the file under the settings
    lock (D38); with a broken file, the day's locked settings, else the defaults."""
    from .alerts.lock import last_lock, lock_for_day, settings_from_record
    from .alerts.settings import TELEGRAM_PARAMS
    from .rebuild import read_log

    log_path = data_dir / f"events_{trading_day(int(time.time() * 1000)).isoformat()}.jsonl"
    new = _alert_settings(config_arg, default)
    if new is not None:
        return lock_for_day(new, log_path)[0].telegram
    logged = last_lock(read_log(log_path, market=False)) if log_path.is_file() else None
    locked = settings_from_record(logged["effective"]) if logged else None
    if locked is not None:
        return locked.telegram
    return {p.name: p.default for p in TELEGRAM_PARAMS}


def _telegram(tg_cfg, tg_settings: dict, status):
    """The Telegram sender for this run, or None when TG_BOT_TOKEN is not set (stage 8, D42)."""
    from .telegram import Bot, Outbox, Telegram

    second_on = bool(tg_settings["second_recipient"])
    if tg_cfg is None:
        print("telegram: off (TG_BOT_TOKEN not set)")
        if second_on:
            print("telegram: second recipient is on in alerts.toml but cannot be reached")
        return None
    telegram = Telegram(
        outbox=Outbox(Bot(tg_cfg.token), status=status),
        chat_id=tg_cfg.chat_id,
        second_chat_id=tg_cfg.second_chat_id,
        summary=bool(tg_settings["summary"]),
        second_on=second_on,
        name=tg_cfg.name,
    )
    you = "alerts" + (", day summary" if telegram.summary else "") if tg_cfg.chat_id else None
    if you is None:
        print("telegram: TG_CHAT_ID not set; run `python -m blackbox telegram chat-id`")
    second = "off"
    if second_on:
        second = "limit alerts, day summary" if telegram.second_reachable else "NOT reachable"
    print(f"telegram: you: {you or 'nothing'}; second recipient: {second}")
    if second_on and not telegram.second_reachable:
        print("telegram: second recipient is on, but TG_SECOND_CHAT_ID is not set")
    return telegram


def _telegram_summaries(data_dir: Path, start_ms: int, stop_ms: int, telegram) -> None:
    """Day summary of every trading day the run touched, to Telegram. Never fails `record`."""
    from .accounts import accounts_hidden
    from .rebuild import read_log, rebuild_log, trade_row
    from .summary import summary_lines
    from .telegram import session_notes

    if not (telegram.summary and telegram.chat_id) and not telegram.second_reachable:
        return
    day = trading_day(start_ms)
    while day <= trading_day(stop_ms):
        log_path = log_file(data_dir, day)
        if log_path.is_file():
            try:
                result = rebuild_log(log_path)
                rows = [trade_row(t) for t in result.trades]
                hide = accounts_hidden(data_dir)
                lines = summary_lines(day.isoformat(), rows, result.accounts, hide)
                notes = session_notes(read_log(log_path, market=False))
                for who, error in telegram.day_summary(lines, notes):
                    if error is None:
                        print(f"telegram: day summary {day} sent to {who}")
                    else:
                        print(f"telegram: day summary {day} NOT sent to {who}: {error}")
            except Exception as exc:  # never print the text: it could carry a URL
                print(f"telegram: day summary {day} not sent ({type(exc).__name__})")
        day += timedelta(days=1)


def _telegram_cmd(action: str) -> int:
    """`telegram chat-id` and `telegram test`. Needs TG_BOT_TOKEN only; no MyFundedPerps calls."""
    from .telegram import Bot, TelegramError

    try:
        tg = load_telegram_config()
    except ConfigError as exc:
        print(f"Config error: {exc}", file=sys.stderr)
        return 2
    if tg is None:
        print(
            "TG_BOT_TOKEN is not set: create a bot with @BotFather, put its token in .env "
            "(see docs/runbook.md)",
            file=sys.stderr,
        )
        return 2
    bot = Bot(tg.token)
    try:
        name = bot.username()
        print(f"bot @{name} ({tg.masked_token()})")
        if action == "chat-id":
            chats = bot.chats()
            if not chats:
                print(f"No messages yet. Open @{name} in Telegram, send /start, run this again.")
                print("Each recipient (you, and a second recipient if you use one) sends /start.")
                return 1
            print("Chats that wrote to the bot (put the right id in .env):")
            for c in chats:
                user = f" @{c['username']}" if c["username"] else ""
                print(f"  {c['id']}  {c['type']}  {c['name']}{user}")
            print("TG_CHAT_ID = your own id; TG_SECOND_CHAT_ID = the second recipient's id.")
            return 0
        targets = [
            ("TG_CHAT_ID", tg.chat_id, "you"),
            ("TG_SECOND_CHAT_ID", tg.second_chat_id, "the second recipient"),
        ]
        if not any(chat for _, chat, _ in targets):
            print(
                "TG_CHAT_ID is not set: run `python -m blackbox telegram chat-id`", file=sys.stderr
            )
            return 2
        failed = 0
        for var, chat, who in targets:
            if not chat:
                print(f"{var}: not set, skipped")
                continue
            try:
                bot.send(chat, f"Trade Blackbox: test message for {who}. Telegram works.")
                print(f"{var}: test message sent")
            except TelegramError as exc:
                failed += 1
                print(f"{var}: not sent: {exc}", file=sys.stderr)
        return 1 if failed else 0
    except TelegramError as exc:
        print(f"telegram: {exc}", file=sys.stderr)
        return 1
    finally:
        bot.close()


def _rebuild_after_record(data_dir: Path, start_ms: int, stop_ms: int) -> None:
    """Rebuild every trading day the run touched. A failure here never touches the raw log."""
    day = trading_day(start_ms)
    last = trading_day(stop_ms)
    while day <= last:
        log_path = log_file(data_dir, day)
        if log_path.is_file():
            print()
            try:
                _rebuild_and_report(log_path, data_dir, day.isoformat())
            except Exception as exc:  # the raw log is intact; the owner can rerun rebuild
                print(f"rebuild failed: {type(exc).__name__}: {exc}", file=sys.stderr)
                print(f"The raw log is intact: run `python -m blackbox rebuild --day {day}`.")
        day += timedelta(days=1)


def _rebuild_and_report(log_path: Path, out_dir: Path, day_text: str) -> None:
    from .accounts import accounts_hidden
    from .dashboard import write_report
    from .rebuild import rebuild_file, trade_row
    from .summary import summary_lines

    fills_path, trades_path, result = rebuild_file(log_path, out_dir, day_text)
    report_path = write_report(log_path, out_dir, day_text)
    open_trades = sum(1 for t in result.trades if t.exit_time is None)
    print(f"read {log_path}")
    print(f"fills : {len(result.fills)} -> {fills_path}")
    print(f"trades: {len(result.trades)} ({open_trades} still open) -> {trades_path}")
    print(f"report: {report_path}")
    rows = [trade_row(t) for t in result.trades]
    hide = accounts_hidden(log_path.parent)
    for line in summary_lines(day_text, rows, result.accounts, hide):
        print(line)


def _local_data_dir() -> Path:
    """The data folder, for commands that read only local files: no key, no network."""
    from dotenv import find_dotenv, load_dotenv

    from .config import default_data_dir

    load_dotenv(find_dotenv(usecwd=True), override=False)  # for FP_DATA_DIR; the key is not used
    return Path(os.environ.get("FP_DATA_DIR", "").strip() or default_data_dir())


def _start_dashboard(
    data_dir: Path,
    day: date | None,
    port: int,
    *,
    open_browser: bool,
    background: bool,
    sound=None,
):
    """Serve the live dashboard on 127.0.0.1. In the background a failure never stops `record`."""
    import threading
    import webbrowser

    from .dashboard import LiveView, make_server

    try:
        server = make_server(LiveView(data_dir, day, sound=sound), port)
    except OSError as exc:
        print(f"dashboard not started: port {port}: {exc}", file=sys.stderr)
        return None
    url = f"http://127.0.0.1:{port}/"
    print(f"dashboard: {url}", flush=True)
    if background:
        threading.Thread(target=server.serve_forever, name="dashboard", daemon=True).start()
    if open_browser:
        webbrowser.open(url)
    return server


def _dashboard(day: str | None, port: int, open_browser: bool) -> int:
    fixed = None
    if day:
        try:
            fixed = date.fromisoformat(day)
        except ValueError:
            print(f"--day must be YYYY-MM-DD, got {day!r}", file=sys.stderr)
            return 2
    server = _start_dashboard(
        _local_data_dir(), fixed, port, open_browser=open_browser, background=False
    )
    if server is None:
        return 2
    print("Stop with Ctrl+C.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


def _site(port: int | None, host: str) -> int:
    """The website of the hosted version (stage H3): needs the `server` extra."""
    from dotenv import find_dotenv, load_dotenv

    try:
        import uvicorn

        from .site.config import DEFAULT_PORT, build, load_site_config
    except ImportError:
        print('the website needs the server extra: pip install -e ".[server]"', file=sys.stderr)
        return 2
    load_dotenv(find_dotenv(usecwd=True), override=False)
    try:
        cfg = load_site_config()
    except ConfigError as exc:
        print(f"Config error: {exc}", file=sys.stderr)
        return 2
    print(f"Trade Blackbox {__version__} site: {cfg.url}, data in {cfg.home}")
    try:
        app = build(cfg)
    except ConfigError as exc:
        print(f"Config error: {exc}", file=sys.stderr)
        return 2
    uvicorn.run(app, host=host, port=port or DEFAULT_PORT, proxy_headers=True, server_header=False)
    return 0


def _supervisor(
    keygen: Path | None,
    keys_dir: Path | None,
    private: Path | None,
    traders: Path | None,
    inputs: Path | None = None,
    uid_base: int | None = None,
    check_isolation: bool = False,
    control: str | None = None,
) -> int:
    """The supervisor of the hosted version (stage H4, D70): needs the `server` extra.

    With `uid_base` every worker runs under its trader's own user (D81); `check_isolation` starts
    a probe in a worker's place, reports what it reached and stops. `control`: the control socket
    of Docker (D82), with the releases in $BLACKBOX_RELEASES."""
    from dotenv import find_dotenv, load_dotenv

    try:
        from .site import isolation
        from .site import keys as sitekeys
        from .site import releases as rel
        from .site.config import load_keys_settings
        from .site.supervisor import Supervisor, parse_address
        from .site.workers import LocalLauncher, Workers
    except ImportError:
        print('the supervisor needs the server extra: pip install -e ".[server]"', file=sys.stderr)
        return 2
    if keygen is not None:
        try:
            private_path, public_path = sitekeys.keygen(keygen)
        except FileExistsError as exc:
            print(str(exc), file=sys.stderr)
            return 2
        print(f"private key: {private_path} (keep it out of backups)\npublic key: {public_path}")
        return 0
    load_dotenv(find_dotenv(usecwd=True), override=False)
    try:
        allowed, _public, address = load_keys_settings(os.environ)
    except ConfigError as exc:
        print(f"Config error: {exc}", file=sys.stderr)
        return 2
    if private is None:
        creds = os.environ.get("CREDENTIALS_DIRECTORY", "")
        if not creds:
            print("give --private-key, or run it as the systemd service", file=sys.stderr)
            return 2
        private = Path(creds) / sitekeys.PRIVATE_NAME
    try:
        private_key = sitekeys.load_private(private)
    except ValueError as exc:
        print(f"Config error: {exc}", file=sys.stderr)
        return 2
    try:
        max_workers = _whole_number(os.environ, "BLACKBOX_WORKERS_MAX", 20)
        memory_mb = _whole_number(os.environ, "BLACKBOX_WORKER_MEMORY_MB", 1024)
    except ConfigError as exc:
        print(f"Config error: {exc}", file=sys.stderr)
        return 2
    folder = keys_dir or _local_data_dir() / "keys"
    traders = traders or _local_data_dir() / "traders"
    inputs = inputs or traders.parent / "inputs"
    if uid_base is not None and not isolation.available():
        print(
            "Config error: --worker-uid-base needs the supervisor to run as root "
            "(with the capabilities of the install)",
            file=sys.stderr,
        )
        return 2
    if check_isolation:
        if uid_base is None:
            print("--check-isolation needs --worker-uid-base", file=sys.stderr)
            return 2
        kind, where = parse_address(address)
        problems = isolation.check(
            uid_base, traders, inputs, private, folder, where if kind == "unix" else None
        )
        for line in problems:
            print(f"isolation: {line}")
        print("isolation: ok" if not problems else "isolation: FAILED")
        return 1 if problems else 0

    def status(msg: str) -> None:
        print(msg, flush=True)

    releases_dir = os.environ.get("BLACKBOX_RELEASES", "")
    releases = Path(releases_dir) if releases_dir else None
    handoff_text = os.environ.pop(rel.HANDOFF_ENV, "")
    try:
        handoff = json.loads(handoff_text) if handoff_text else None
    except ValueError:
        print("supervisor: the hand-over from the earlier code was unreadable", file=sys.stderr)
        handoff = None
    supervisor = Supervisor(private_key, folder, allowed, status=status)
    supervisor.releases = releases
    supervisor.release = rel.of_path(releases, os.environ.get("PYTHONPATH"))
    supervisor.argv = sys.argv[1:]
    supervisor.workers = Workers(
        supervisor.open_key,
        LocalLauncher(uid_base=uid_base, releases=releases),
        traders,
        inputs_dir=inputs,
        status=status,
        max_workers=max_workers,
        memory_mb=memory_mb,
    )
    supervisor.workers.target = supervisor.release
    print(
        f"Trade Blackbox {__version__} supervisor: keys {', '.join(allowed) or 'off'}, "
        f"folder {folder}; recording into {traders}, at most {max_workers} traders, "
        f"{memory_mb or 'no limit of'} MB each; "
        + ("each under its own user" if uid_base is not None else "under this user")
        + (f"; release {supervisor.release}" if supervisor.release else "")
    )
    try:
        asyncio.run(supervisor.serve(address, control, handoff))
    except KeyboardInterrupt:
        pass
    if supervisor.stopped_by is not None:
        # End by the signal itself, after the workers closed their logs: Docker's `on-failure` then
        # starts it again after a restart of Docker, as it does a website ended by the same signal.
        import signal

        signal.signal(supervisor.stopped_by, signal.SIG_DFL)
        os.kill(os.getpid(), supervisor.stopped_by)
    return 0


def _whole_number(environ: Mapping[str, str], name: str, default: int) -> int:
    raw = environ.get(name, "").strip()
    if not raw:
        return default
    if not raw.isdigit():
        raise ConfigError(f"{name} must be a whole number, got {raw!r}")
    return int(raw)


WORKER_LINE_MAX = 4096


def _worker(data_dir: Path, inputs_dir: Path | None = None) -> int:
    """One trader's recording on the hosted version (stage H4 part B, D73), started by the
    supervisor. The key comes as one JSON line on stdin, never in the arguments or environment."""
    line = sys.stdin.readline(WORKER_LINE_MAX)
    try:
        given = json.loads(line)
        env, key = given["env"], given["key"]
        place = given.get("place", 0)  # its turn to close a day (D131)
        if not isinstance(env, str) or not isinstance(key, str) or type(place) is not int:
            raise TypeError
    except (ValueError, KeyError, TypeError):
        print("worker: no key on stdin", file=sys.stderr)
        return 2
    environ = {"FP_ENV": env, "FP_API_KEY": key, "FP_DATA_DIR": str(data_dir)}
    del line, given, key
    data_dir.mkdir(parents=True, exist_ok=True)
    from .alerts import first

    first.prepare(data_dir, int(time.time() * 1000))  # a new trader: no rule before the answer
    # the trader's own rules: `alerts.toml` in the folder, saved on the website (D75)
    return _record(
        [],
        unattended=True,
        environ=environ,
        alerts_default=data_dir / "alerts.toml",
        inputs_dir=inputs_dir,
        place=max(place, 0),
    )


def _users(args: argparse.Namespace) -> int:
    """`blackbox users` (D112): the operator's tools, run where the website runs."""
    from dotenv import find_dotenv, load_dotenv

    try:
        from .site.config import accounts_of, load_site_config
        from .site.supervisor import SupervisorClient
        from .site.users import Users, UsersError
    except ImportError:
        print('accounts need the server extra: pip install -e ".[server]"', file=sys.stderr)
        return 2
    load_dotenv(find_dotenv(usecwd=True), override=False)
    try:
        cfg = load_site_config()
    except ConfigError as exc:
        print(f"Config error: {exc}", file=sys.stderr)
        return 2
    if not cfg.db_path.exists():
        print(f"no accounts here: {cfg.db_path} does not exist", file=sys.stderr)
        return 2
    quiet = lambda _msg: None  # noqa: E731
    try:
        accounts = accounts_of(cfg, background=False, status=quiet)
    except ConfigError as exc:
        print(f"Config error: {exc}", file=sys.stderr)
        return 2
    # asked also with keys off: one connected before is still recorded
    users = Users(accounts, SupervisorClient(cfg.supervisor), keys_on=bool(cfg.keys), home=cfg.home)
    try:
        if args.action == "list":
            print(users.table())
        elif args.action == "block":
            print(users.block(args.id))
        elif args.action == "unblock":
            print(users.unblock(args.id))
        elif args.action == "invite-only":
            print(users.set_invite_only(args.value))
        elif args.action == "invite":
            print(users.invite(args.id))
        elif args.action == "uninvite":
            print(users.uninvite(args.id))
        elif args.action == "admit":
            print(users.admit(args.count))
        elif args.action == "feedback":
            print(users.feedback(args.count))
        elif args.action == "delete":
            print(users.remove(args.id, args.email))
            print(
                f"Now erase its folders: in Docker docker/users.sh does it; with systemd: "
                f"sudo rm -rf {cfg.traders_dir / str(args.id)} {cfg.inputs_dir / str(args.id)}"
            )
    except UsersError as exc:
        print(exc, file=sys.stderr)
        return 1
    return 0


def _status() -> int:
    """The state of the recorded days, from local files only: for a server (stage H2, D64)."""
    from .logfiles import day_size
    from .rebuild import open_trades, read_log
    from .unattended import open_days

    data_dir = _local_data_dir()
    now = int(time.time() * 1000)
    today = trading_day(now).isoformat()
    print(f"data folder: {data_dir}")
    log = log_file(data_dir, today)
    if not log.is_file():
        print(f"today {today}: no log yet")
        print("open trades: 0")
    else:
        last = None
        for rec in read_log(log, market=False):
            if rec.get("src") == "account":
                last = rec.get("recv_ms")
        size = day_size(log) / 1_000_000
        seen = "none yet" if last is None else f"{max(0, round((now - last) / 1000))} s ago"
        print(f"today {today}: log {size:.1f} MB, last account frame {seen}")
        print(f"open trades: {len(open_trades(log))}")
    waiting = open_days(data_dir, today)
    print(f"days not closed: {', '.join(waiting) if waiting else 'none'}")
    return 0


def _rebuild(day: str | None, file: str | None, out: str | None) -> int:
    """Rebuild fills and trades CSV and the HTML report from a raw log. Local files only."""
    data_dir = _local_data_dir()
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
        log_path = log_file(data_dir, day_text)
    if not log_path.is_file():
        print(f"log not found: {log_path}", file=sys.stderr)
        return 2
    out_dir = Path(out) if out else data_dir
    _rebuild_and_report(log_path, out_dir, day_text)
    return 0


def _compress(day: str | None) -> int:
    """Compress finished days, one or all. The day being recorded is left alone."""
    from .logfiles import CompressError, compress_day, day_size

    data_dir = _local_data_dir()
    today = trading_day(int(time.time() * 1000)).isoformat()
    if day is not None:
        try:
            day = date.fromisoformat(day).isoformat()
        except ValueError:
            print(f"--day must be YYYY-MM-DD, got {day!r}", file=sys.stderr)
            return 2
        if day >= today:
            print(f"{day} is not finished: it ends at midnight in New York", file=sys.stderr)
            return 2
        logs = [data_dir / f"events_{day}.jsonl"]
        if not logs[0].is_file():
            packed = log_file(data_dir, day)
            if packed.is_file():
                print(f"{packed.name}: already compressed")
                return 0
            print(f"log not found: {logs[0]}", file=sys.stderr)
            return 2
    else:
        names = re.compile(r"events_(\d{4}-\d\d-\d\d)\.jsonl")
        logs = sorted(
            p
            for p in data_dir.glob("events_*.jsonl")
            if (m := names.fullmatch(p.name)) and m[1] < today
        )
        if not logs:
            print(f"nothing to compress in {data_dir}")
    failed = 0
    for path in logs:
        size = day_size(path)
        try:
            packed = compress_day(path)
        except CompressError as exc:
            failed += 1
            print(f"not compressed: {exc}", file=sys.stderr)
            continue
        print(f"{packed.name}: {size / 1e6:.1f} MB -> {day_size(packed) / 1e6:.1f} MB")
    return 1 if failed else 0


def _log_path(data_dir: Path, day: str | None, file: str | None) -> tuple[Path, str] | None:
    if file:
        log_path = Path(file)
        name = log_path.name.split(".")[0]
        return log_path, name.removeprefix("events_")
    day_text = day or trading_day(int(time.time() * 1000)).isoformat()
    try:
        date.fromisoformat(day_text)
    except ValueError:
        print(f"--day must be YYYY-MM-DD, got {day_text!r}", file=sys.stderr)
        return None
    return log_file(data_dir, day_text), day_text


def _alerts(args: argparse.Namespace) -> int:
    """Rules listing or replay of a recorded day. Local files only: no key, no network."""
    from .alerts import describe, replay, write_alerts
    from .rebuild import read_log

    if args.list_rules:
        for t in describe():
            kind = "pattern" if t["behavior_pattern"] else "own rule template"
            print(f"{t['template']} ({kind}): {t['title']}")
            print(f"    {t['description']}")
            for p in t["params"]:
                print(
                    f"    {p['name']} = {json.dumps(p['default'])}  # {p['allowed']}. {p['help']}"
                )
            print()
        return 0
    if not args.replay:
        print("nothing to do: use --replay or --list-rules", file=sys.stderr)
        return 2
    data_dir = _local_data_dir()
    found = _log_path(data_dir, args.day, args.file)
    if found is None:
        return 2
    log_path, day_text = found
    if not log_path.is_file():
        print(f"log not found: {log_path}", file=sys.stderr)
        return 2
    settings = None
    versions: list = []
    if not args.config:  # the settings the day ran with, if `record` logged them
        from .alerts.lock import day_versions

        versions = day_versions(read_log(log_path, market=False))
        if versions:
            settings = versions.pop(0)[1]
            settings.source = "the log (in force that day)"
    if settings is None:
        settings = _alert_settings(args.config)
    if settings is None:
        return 2
    from .accounts import account_text, accounts_before, accounts_hidden, read_accounts, with_names
    from .alerts.held import held_before
    from .alerts.plan import plan_path, read_plans
    from .marked import mark
    from .presses import close_times, press_path, read_presses
    from .sessions import sessions_before

    plans = read_plans(plan_path(log_path.parent, day_text))
    known = read_accounts(log_path)
    presses = read_presses(press_path(log_path.parent, day_text))
    closes = {day_text: close_times(presses, known)}
    marks = partial(mark, log_path.parent)
    sessions = sessions_before(log_path.parent, day_text)
    rows: list = []
    before = accounts_before(log_path)
    records = read_log(log_path, market=False)  # no rule reads a price
    alerts = replay(
        records, settings, plans, closes, marks, sessions, versions, rows, before,
        held_before(log_path, settings),
    )  # fmt: skip
    hide = accounts_hidden(log_path.parent)
    names = {int(n): n for n in before.names(before.traded, hide).values()}
    out_dir = Path(args.out) if args.out else data_dir
    out_path = out_dir / f"alerts_{day_text}.jsonl"
    write_alerts(out_path, settings, rows)
    print(f"read {log_path}")
    print(f"settings: {settings.source}")
    if versions:
        print(f"settings changed during the day: {len(versions)} time(s), each from its moment on")
    if plans:
        print(f"day plan: {len(plans)} version(s) from {plan_path(log_path.parent, day_text)}")
    for a in alerts:
        row = a.as_dict()
        trade = f" trade {a.trade_no}" if a.trade_no is not None else ""
        clock = row["time_utc"][11:19]
        no = names.get(a.account, a.account)
        where = f"{account_text(no, capital=False)}{trade}"
        print(f"{clock} UTC  {where}  {a.severity:<7} {a.code}: {with_names(a.message, names)}")
    print(f"alerts: {len(alerts)} -> {out_path}")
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
    web = sub.add_parser("site", help="the website of the hosted version (needs the server extra)")
    web.add_argument("--port", type=int, default=None, help="port (default 8770)")
    web.add_argument("--host", default="127.0.0.1", help="address to listen on (default 127.0.0.1)")
    sup = sub.add_parser(
        "supervisor",
        help="keeps traders' API keys on the hosted version (needs the server extra)",
    )
    sup.add_argument(
        "--keygen",
        metavar="FOLDER",
        type=Path,
        help="create the key pair supervisor.key and supervisor.pub in FOLDER, then stop",
    )
    sup.add_argument(
        "--keys-dir", type=Path, help="folder of the sealed keys (default <data folder>/keys)"
    )
    sup.add_argument(
        "--private-key",
        type=Path,
        help="the private key file (default $CREDENTIALS_DIRECTORY/supervisor.key)",
    )
    sup.add_argument(
        "--traders-dir",
        type=Path,
        help="where each trader's worker records, one folder per trader "
        "(default <data folder>/traders)",
    )
    sup.add_argument(
        "--inputs-dir",
        type=Path,
        help="where the website leaves each trader's inputs (default: inputs beside --traders-dir)",
    )
    sup.add_argument(
        "--worker-uid-base",
        type=int,
        metavar="N",
        help="run each worker under user and group N + trader id (a server; needs root, D81)",
    )
    sup.add_argument(
        "--control",
        metavar="SOCKET",
        help="a control socket for updates, root only (Docker, D82): state, upgrade",
    )
    sup.add_argument(
        "--check-isolation",
        action="store_true",
        help="start a probe in a worker's place, report what it reaches, then stop",
    )
    wrk = sub.add_parser(
        "worker",
        help="one trader's recording on the hosted version; started by the supervisor, "
        "the key comes on stdin",
    )
    wrk.add_argument("--data-dir", type=Path, required=True, help="the trader's own folder")
    wrk.add_argument(
        "--inputs-dir", type=Path, help="what the website hands over for this trader (D75)"
    )
    usr = sub.add_parser(
        "users",
        help="accounts of the website, on the server (D112): list, feedback, invite, admit, block, "
        "delete",
    )
    usr_sub = usr.add_subparsers(dest="action", required=True)
    usr_sub.add_parser("list", help="every account: state, second step, created, last seen")
    for name, text in (
        ("block", "no sign-in, sessions ended, the key dropped; data stays"),
        ("unblock", "allow sign-in again"),
        ("invite", "keep a place for this account and tell it by mail (D211)"),
        ("uninvite", "withdraw the invitation of an account without a key"),
    ):
        one = usr_sub.add_parser(name, help=text)
        one.add_argument("id", type=int, help="the account's number, from `users list`")
    only = usr_sub.add_parser(
        "invite-only", help="whether only invited accounts can connect a key; alone: tell the state"
    )
    only.add_argument("value", nargs="?", choices=("on", "off"))
    adm = usr_sub.add_parser("admit", help="invite the first N of the waiting list by mail")
    adm.add_argument("count", type=int, nargs="?", default=1, help="how many (default 1)")
    fbk = usr_sub.add_parser("feedback", help="the latest messages traders sent on the website")
    fbk.add_argument("count", type=int, nargs="?", default=20, help="how many (default 20)")
    dele = usr_sub.add_parser(
        "delete",
        help="delete an account and its key; then erase its folders (docker/users.sh does it)",
    )
    dele.add_argument("id", type=int, help="the account's number")
    dele.add_argument("email", help="the account's address, to be sure of the number")
    sub.add_parser(
        "status",
        help="today's log, last account frame, open trades, days not closed; local files only",
    )
    sub.add_parser(
        "self-test", help="check that the program has its modules and data; no network calls"
    )
    app = sub.add_parser(
        "app",
        help="the recorder with a local page in the browser: setup, start and stop, reports",
    )
    app.add_argument(
        "--port", type=int, default=None, help="first local port to try (default 8760)"
    )
    app.add_argument("--no-browser", action="store_true", help="do not open the browser")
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
    rec.add_argument(
        "--no-rebuild",
        action="store_true",
        help="on stop, do not rebuild the CSV files and print the day summary",
    )
    rec.add_argument(
        "--unattended",
        action="store_true",
        help="for a server: close each day after midnight in New York (tables, report, summary, "
        "compressed log), tell by Telegram when recording breaks, no account risk snapshots",
    )
    rec.add_argument(
        "--dashboard",
        nargs="?",
        type=int,
        const=DEFAULT_PORT,
        default=None,
        metavar="PORT",
        help=f"also serve the live dashboard on 127.0.0.1 (default port {DEFAULT_PORT})",
    )
    rec.add_argument("--no-alerts", action="store_true", help="record without live alerts")
    rec.add_argument(
        "--config", metavar="PATH", help="alert settings (default: ./alerts.toml if present)"
    )

    dash = sub.add_parser(
        "dashboard", help="live dashboard of the log being recorded, on 127.0.0.1; local files only"
    )
    dash.add_argument("--day", metavar="YYYY-MM-DD", help="trading day (default: follow today)")
    dash.add_argument("--port", type=int, default=DEFAULT_PORT, help="local port")
    dash.add_argument("--no-browser", action="store_true", help="do not open the browser")

    reb = sub.add_parser(
        "rebuild",
        help="rebuild fills_<day>.csv, trades_<day>.csv and report_<day>.html from the raw log, "
        "print the day summary",
    )
    src = reb.add_mutually_exclusive_group()
    src.add_argument("--day", metavar="YYYY-MM-DD", help="trading day to rebuild (default: today)")
    src.add_argument("--file", metavar="PATH", help="raw log file (.jsonl or .jsonl.gz)")
    reb.add_argument("--out", metavar="DIR", help="output folder (default: the data folder)")

    cmp = sub.add_parser(
        "compress",
        help="compress the raw logs of finished days to .jsonl.gz; every command reads both forms",
    )
    cmp.add_argument("--day", metavar="YYYY-MM-DD", help="one day (default: every finished day)")

    alr = sub.add_parser(
        "alerts",
        help="run the alert rules over a recorded day into alerts_<day>.jsonl; list the rules",
    )
    alr.add_argument("--replay", action="store_true", help="run the rules over a raw log")
    alr.add_argument("--list-rules", action="store_true", help="print every rule and its settings")
    alr_src = alr.add_mutually_exclusive_group()
    alr_src.add_argument("--day", metavar="YYYY-MM-DD", help="trading day (default: today)")
    alr_src.add_argument("--file", metavar="PATH", help="raw log file (.jsonl or .jsonl.gz)")
    alr.add_argument(
        "--config",
        metavar="PATH",
        help="alert settings (default: the settings record logged them with, else ./alerts.toml)",
    )
    alr.add_argument("--out", metavar="DIR", help="output folder (default: the data folder)")

    tgp = sub.add_parser(
        "telegram", help="set up Telegram: find your chat id, send a test message (stage 8)"
    )
    tgp.add_argument(
        "action",
        choices=("chat-id", "test"),
        help="chat-id: list chats that sent /start to the bot; test: send a test message",
    )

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
    if args.command == "self-test":
        from .selftest import run

        return run()
    if args.command == "app":
        from .app import APP_PORT, run_app

        return run_app(args.port or APP_PORT, open_browser=not args.no_browser)
    if args.command == "record":
        if args.unattended and (args.dashboard is not None or args.no_rebuild):
            parser.error("--unattended does not go with --dashboard or --no-rebuild")
        return _record(
            args.market,
            not args.no_rebuild,
            args.dashboard,
            not args.no_alerts,
            args.config,
            unattended=args.unattended,
        )
    if args.command == "site":
        return _site(args.port, args.host)
    if args.command == "supervisor":
        return _supervisor(
            args.keygen,
            args.keys_dir,
            args.private_key,
            args.traders_dir,
            args.inputs_dir,
            args.worker_uid_base,
            args.check_isolation,
            args.control,
        )
    if args.command == "worker":
        return _worker(args.data_dir, args.inputs_dir)
    if args.command == "status":
        return _status()
    if args.command == "users":
        return _users(args)
    if args.command == "dashboard":
        return _dashboard(args.day, args.port, not args.no_browser)
    if args.command == "rebuild":
        return _rebuild(args.day, args.file, args.out)
    if args.command == "compress":
        return _compress(args.day)
    if args.command == "alerts":
        return _alerts(args)
    if args.command == "telegram":
        return _telegram_cmd(args.action)
    parser.error(f"unknown command {args.command!r}")
    return 2


if __name__ == "__main__":
    sys.exit(main())
