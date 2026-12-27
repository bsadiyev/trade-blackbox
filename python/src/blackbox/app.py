"""`blackbox app` (stage 9): the recorder with a local page in the browser instead of a console.

The first start opens a setup page (key, markets, data folder, Telegram); after that the page starts
and stops recording, shows the live dashboard and the day reports. Settings are kept by `appstore`.

The page is served on 127.0.0.1 only and is guarded against other sites in the same browser (D43):
- a random token per run; the browser is opened at ``/?t=<token>``, which sets an HttpOnly,
  SameSite=Strict cookie and redirects to a URL without the token;
- every request needs that cookie and a ``Host`` of 127.0.0.1 or localhost on this port (DNS
  rebinding); every POST needs a JSON body, the ``X-Blackbox`` header and, when the browser sends
  one, an ``Origin`` of this page.
The API key and the bot token are write-only here: no response ever carries them, only masks.
"""

from __future__ import annotations

import collections
import contextlib
import hmac
import json
import re
import secrets
import sys
import threading
import time
import webbrowser
from functools import partial
from http.server import BaseHTTPRequestHandler
from importlib import resources
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx
from dotenv import dotenv_values, find_dotenv

from . import __version__
from .accounts import accounts_hidden, set_display
from .appstore import AppSettings, AppStore, SecretError, app_home, protection_name
from .assets import CSP, PREFIX, asset
from .config import (
    ENVIRONMENTS,
    ConfigError,
    load_config,
    load_telegram_config,
    mask_key,
    mask_token,
)
from .dashboard import LiveView, LocalServer, mute_body, session_page
from .days import trading_day_start_ms
from .logfiles import log_file
from .market_stream import parse_market
from .presses import KINDS
from .reports import REPORT_NAME, REPORTS_SHOWN, report_names, with_days

APP_PORT = 8760
PORT_TRIES = 10
URL_FILE = "app.url"  # the running instance's start link, so a second start opens it
DAY_NAME = re.compile(r"\d{4}-\d{2}-\d{2}")
CONSOLE_LINES = 300
MAX_BODY = 64 * 1024

# 'self' for scripts and styles: the vendored Web Awesome files and the theme under /assets/ (D52).
# connect-src 'self' also covers the icon files Web Awesome fetches.
# --------------------------------------------------------------------------- console capture


class Console:
    """Keeps the last lines printed by any thread, for the page; still prints to the console."""

    def __init__(self, size: int = CONSOLE_LINES) -> None:
        self.lines: collections.deque[str] = collections.deque(maxlen=size)
        self.lock = threading.Lock()
        self._partial = ""

    def feed(self, text: str) -> None:
        with self.lock:
            self._partial += text
            *done, self._partial = self._partial.split("\n")
            self.lines.extend(line.rstrip("\r") for line in done)

    def tail(self) -> list[str]:
        with self.lock:
            return list(self.lines)


class _Tee:
    def __init__(self, inner, console: Console) -> None:
        self.inner = inner
        self.console = console

    def write(self, text: str) -> int:
        if self.inner is not None:
            self.inner.write(text)
        self.console.feed(text)
        return len(text)

    def flush(self) -> None:
        if self.inner is not None:
            self.inner.flush()

    def __getattr__(self, name: str) -> Any:
        return getattr(self.inner, name)


# --------------------------------------------------------------------------- recorder thread


class Recorder:
    """One `record` run at a time, in a background thread of this process."""

    def __init__(self, store: AppStore, run=None) -> None:
        self.store = store
        self.sound = _sound()  # one for every recording, for the pages and for "Listen" (D134)
        self._run = run or partial(_run_record, sound=self.sound)
        self.lock = threading.Lock()
        self.thread: threading.Thread | None = None
        self.stop_event = threading.Event()
        self.since_ms: int | None = None
        self.markets: list[str] = []
        self.last_exit: int | None = None

    @property
    def state(self) -> str:
        with self.lock:
            if self.thread is None or not self.thread.is_alive():
                return "idle"
            return "stopping" if self.stop_event.is_set() else "recording"

    def start(self) -> str | None:
        """Start a run; returns a reason when it cannot start."""
        with self.lock:
            if self.thread is not None and self.thread.is_alive():
                return "already recording"
            problems = self.store.problems()
            if problems:
                return "; ".join(problems)
            settings = self.store.settings()
            environ = self.store.environ()
            with contextlib.suppress(OSError):  # unknown to `record`, it reports no missing plan
                # by the rules (None): with no reminder of a plan on, nobody asks for it
                set_display(settings.data_path(), "day_plan", settings.day_plan is not False)
            self.stop_event = threading.Event()
            self.markets = list(settings.markets)
            self.since_ms = int(time.time() * 1000)
            self.last_exit = None
            stop = self.stop_event

            def target() -> None:
                code = 1
                try:
                    code = self._run(settings.markets, environ, self.store.alerts_path, stop)
                except Exception as exc:  # report, never print the text: it could carry a URL
                    print(f"record failed: {type(exc).__name__}", file=sys.stderr, flush=True)
                finally:
                    self.last_exit = code

            self.thread = threading.Thread(target=target, name="record", daemon=True)
            self.thread.start()
            return None

    def stop(self, wait: float | None = None) -> None:
        with self.lock:
            thread = self.thread
            self.stop_event.set()
        if thread is not None and wait:
            thread.join(wait)


def _sound():
    from .alerts.sound import Sound, winsound_player

    return Sound(player=winsound_player())


def _run_record(markets: list[str], environ: dict, alerts_path: Path, stop, sound=None) -> int:
    from .__main__ import _record

    return _record(
        [parse_market(m) for m in markets],
        environ=environ,
        alerts_default=alerts_path,
        stop=stop,
        sound=sound,
    )


# --------------------------------------------------------------------------- actions


# The only calls the app makes to the firm: both GET, both read-only (D43, D44).
FIRM_PATHS = ("/accounts", "/markets")
START_CHECK_SEC = 5.0  # a start does not wait longer for a firm that does not answer
KEY_REFUSED_EXIT = 3  # how `record` ends when the firm refuses the key
NOT_STARTED = "Recording did not start: the firm refused the key. Put a new one in Settings."


def _firm_get(
    environ: dict[str, str], path: str, params: dict[str, str] | None = None, timeout: float = 10.0
) -> tuple[httpx.Response | None, str, str]:
    """GET one allowed path with the stored key: ``(response or None, environment, error)``."""
    if path not in FIRM_PATHS:
        raise ValueError(f"path {path!r} is not allowed")
    try:
        cfg = load_config(environ)
    except ConfigError as exc:
        return None, "", str(exc)
    base = cfg.rest_url
    headers = {"Authorization": f"Bearer {cfg.api_key}"}
    try:
        with httpx.Client(headers=headers, timeout=timeout) as client:
            resp = client.get(base + path, params=params)
            if resp.status_code == 404 and base.endswith("/v1"):  # api-notes, open question 1
                resp = client.get(base[: -len("/v1")] + path, params=params)
    except (httpx.HTTPError, httpx.InvalidURL, ValueError) as exc:
        return None, cfg.env, f"no answer from {cfg.env} ({type(exc).__name__})"
    return resp, cfg.env, ""


def _refused(env: str, resp: httpx.Response) -> str:
    if resp.status_code in (401, 403):
        return f"key refused by {env} (HTTP {resp.status_code})"
    if resp.status_code == 429:
        return f"{env} refuses more requests for now (HTTP 429), try again in a few minutes"
    return f"unexpected answer from {env}: HTTP {resp.status_code}"


def check_key(environ: dict[str, str]) -> tuple[bool, str]:
    """GET /accounts with the stored key: a read-only call that says whether the key works.

    Only the HTTP status is reported: nothing from the body, no account ids.
    """
    resp, env, error = _firm_get(environ, "/accounts")
    if resp is None:
        return False, error
    if resp.status_code == 200:
        return True, f"key accepted by {env} (HTTP 200)"
    return False, _refused(env, resp)


def key_refused(environ: dict[str, str]) -> bool:
    """Whether the firm refuses the stored key, asked before a recording starts (D167). No answer,
    or any other answer, is not a refusal: the recorder starts and connects when it can."""
    resp, _, _ = _firm_get(environ, "/accounts", timeout=START_CHECK_SEC)
    return resp is not None and resp.status_code in (401, 403)


def list_markets(environ: dict[str, str]) -> tuple[bool, Any]:
    """GET /markets?venues=all: the tradable markets, for the market picker (D44).

    Fields as seen in sandbox frames (api-notes, "Markets, Composite and NAS100"): `provider`,
    `symbol`, `coin`, `default_venue` in `{"data": [...]}`. Only these are passed on. A market is
    offered as ``provider:coin``, the form `record --market` takes; a coin that form cannot carry
    (``xyz:XYZ100`` on Hyperliquid) is listed as unsupported rather than guessed.
    """
    resp, env, error = _firm_get(environ, "/markets", {"venues": "all"})
    if resp is None:
        return False, error
    if resp.status_code != 200:
        return False, _refused(env, resp)
    try:
        data = resp.json()["data"]
    except (ValueError, KeyError, TypeError):
        return False, f"unexpected market list from {env}"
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
                "default_venue": m.get("default_venue") is True,
                "supported": supported,
            }
        )
    markets.sort(key=lambda m: (m["symbol"].upper(), not m["default_venue"], m["provider"]))
    return True, {"env": env, "markets": markets}


def telegram_chats(environ: dict[str, str]) -> tuple[bool, Any]:
    from .telegram import Bot, TelegramError

    try:
        tg = load_telegram_config(environ)
    except ConfigError as exc:
        return False, str(exc)
    if tg is None:
        return False, "save the bot token first"
    bot = Bot(tg.token)
    try:
        name = bot.username()
        chats = bot.chats()
    except TelegramError as exc:
        return False, str(exc)
    finally:
        bot.close()
    return True, {"bot": name, "chats": chats}


def telegram_test(environ: dict[str, str]) -> tuple[bool, str]:
    from .telegram import Bot, TelegramError

    try:
        tg = load_telegram_config(environ)
    except ConfigError as exc:
        return False, str(exc)
    if tg is None:
        return False, "save the bot token first"
    targets = [(tg.chat_id, "you"), (tg.second_chat_id, "the second recipient")]
    if not any(chat for chat, _ in targets):
        return False, "set your chat id first"
    bot = Bot(tg.token)
    sent, failed = [], []
    try:
        for chat, who in targets:
            if not chat:
                continue
            try:
                bot.send(chat, f"Trade Blackbox: test message for {who}. Telegram works.")
                sent.append(who)
            except TelegramError as exc:
                failed.append(f"{who}: {exc}")
    finally:
        bot.close()
    if failed:
        return False, "; ".join(failed)
    return True, "test message sent to " + " and ".join(sent)


# --------------------------------------------------------------------------- the app


class App:
    def __init__(self, store: AppStore, console: Console, recorder: Recorder | None = None) -> None:
        self.store = store
        self.console = console
        self.recorder = recorder or Recorder(store)
        self.token = secrets.token_urlsafe(32)
        self.port = 0
        self._live: LiveView | None = None
        self.settings_lock = threading.Lock()  # alerts.toml is written by two forms
        self.quit_event = threading.Event()

    @property
    def cookie_name(self) -> str:
        return f"blackbox_{self.port}"  # cookies are shared across ports on one host

    def live(self) -> LiveView:
        data_dir = self.store.settings().data_path()
        if self._live is None or self._live.data_dir != data_dir:
            self._live = LiveView(
                data_dir,
                process_mode=lambda: self.store.settings().process_mode,
                sound=self.recorder.sound,
            )
        return self._live

    def state(self) -> dict[str, Any]:
        s = self.store.settings()
        key_error = token_error = None
        try:
            key = self.store.secret("FP_API_KEY")
        except SecretError as exc:
            key, key_error = "", str(exc)
        try:
            token = self.store.secret("TG_BOT_TOKEN")
        except SecretError as exc:
            token, token_error = "", str(exc)
        data_dir = s.data_path()
        reports = []
        if data_dir.is_dir():
            reports = report_names(data_dir)
        rec = self.recorder
        return {
            "version": __version__,
            "configured": bool(key) and not self.store.problems(),
            "problems": self.store.problems() if key or key_error else [],
            "home": str(self.store.home),
            "protection": protection_name(),
            "settings": {
                "env": s.env,
                "markets": s.markets,
                "data_dir": str(data_dir),
                "tg_chat_id": s.tg_chat_id,
                "tg_second_chat_id": s.tg_second_chat_id,
                "tg_name": s.tg_name,
                "process_mode": s.process_mode,
                "hide_accounts": accounts_hidden(s.data_path()),
                "day_plan": self._day_plan(),
            },
            "key": {"saved": bool(key), "masked": mask_key(key) if key else "", "error": key_error},
            "telegram": {
                "saved": bool(token),
                "masked": mask_token(token) if token else "",
                "error": token_error,
            },
            "dotenv": find_dotenv(usecwd=True) or None,
            "alerts_file": str(self.store.alerts_path),
            "alerts_file_exists": self.store.alerts_path.is_file(),
            "recording": {
                "state": rec.state,
                "since_ms": rec.since_ms,
                "markets": rec.markets,
                "last_exit": rec.last_exit,
            },
            "reports": reports[:REPORTS_SHOWN],
            "reports_all": len(reports),
            "report_days": self.report_days(reports[:REPORTS_SHOWN]),
            "console": self.console.tail(),
        }

    def report_days(self, names: list[str]) -> dict[str, Any]:
        """What each of these days had, for the list of the reports (D173)."""
        from .days import trading_day
        from .report_days import report_days

        today = trading_day(int(time.time() * 1000)).isoformat()
        return report_days(self.store.settings().data_path(), names, today)

    def save_setup(self, body: dict[str, Any]) -> tuple[bool, str]:
        """Validate the whole form first; write nothing unless all of it is valid."""
        if self.recorder.state != "idle":
            return False, "stop recording before changing the settings"
        old = self.store.settings()
        env = str(body.get("env", old.env)).strip().lower()
        if env not in ENVIRONMENTS:
            return False, f"environment must be one of {', '.join(ENVIRONMENTS)}"
        given = body.get("markets", old.markets)
        if not isinstance(given, list) or not all(isinstance(m, str) for m in given):
            return False, "markets must be a list of provider:SYMBOL"
        markets = [m.strip() for m in given if m.strip()]
        for text in markets:
            try:
                parse_market(text)
            except ValueError as exc:
                return False, str(exc)
        data_dir = str(body.get("data_dir", old.data_dir) or "").strip()
        new = AppSettings(
            env=env,
            markets=markets,
            data_dir=data_dir,
            tg_chat_id=str(body.get("tg_chat_id", old.tg_chat_id) or "").strip(),
            tg_second_chat_id=str(
                body.get("tg_second_chat_id", old.tg_second_chat_id) or ""
            ).strip(),
            tg_name=" ".join(str(body.get("tg_name", old.tg_name) or "").split()),
            process_mode=old.process_mode,
            day_plan=old.day_plan,
        )
        try:
            key = str(body.get("api_key") or "").strip() or self.store.secret("FP_API_KEY")
        except SecretError as exc:
            return False, f"API key: {exc}. Enter the key again."
        if body.get("clear_telegram"):
            token = ""
            new.tg_chat_id = new.tg_second_chat_id = new.tg_name = ""
        else:
            try:
                token = str(body.get("tg_token") or "").strip() or self.store.secret("TG_BOT_TOKEN")
            except SecretError as exc:
                return False, f"Telegram token: {exc}. Enter the token again."
        environ = {
            "FP_ENV": new.env,
            "FP_API_KEY": key,
            "FP_DATA_DIR": str(new.data_path()),
            "TG_BOT_TOKEN": token,
            "TG_CHAT_ID": new.tg_chat_id,
            "TG_SECOND_CHAT_ID": new.tg_second_chat_id,
            "TG_YOUR_NAME": new.tg_name,
        }
        try:
            load_config(environ)
            load_telegram_config(environ)
        except ConfigError as exc:
            return False, str(exc)
        try:
            new.data_path().mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            return False, f"data folder cannot be created ({type(exc).__name__})"
        self.store.save_settings(new)
        self.store.set_secret("FP_API_KEY", key)
        self.store.set_secret("TG_BOT_TOKEN", token)
        if body.get("api_key") or env != old.env:
            self.recorder.last_exit = None  # how the last run ended says nothing about another key
        return True, "saved"

    def import_dotenv(self) -> tuple[bool, str]:
        """Take the key, data folder and Telegram settings from a `.env` file (the one the commands
        use: this folder or a parent), through the same checks as the form. Values never reach the
        page or the message, only the names of what was taken."""
        path = find_dotenv(usecwd=True)
        if not path:
            return False, f"no .env file found in {Path.cwd()} or its parent folders"
        values = {k: (v or "").strip() for k, v in dotenv_values(path).items()}
        fields = {
            "FP_ENV": ("env", "environment"),
            "FP_API_KEY": ("api_key", "API key"),
            "FP_DATA_DIR": ("data_dir", "data folder"),
            "TG_BOT_TOKEN": ("tg_token", "bot token"),
            "TG_CHAT_ID": ("tg_chat_id", "your chat id"),
            "TG_SECOND_CHAT_ID": ("tg_second_chat_id", "second chat id"),
            "TG_YOUR_NAME": ("tg_name", "your name"),
        }
        body, taken = {}, []
        for name, (field_name, label) in fields.items():
            if values.get(name):
                body[field_name] = values[name]
                taken.append(label)
        if not taken:
            return False, f"{path} has none of the settings the app uses"
        ok, message = self.save_setup(body)
        if not ok:
            return False, f"not imported from {path}: {message}"
        note = self._import_alerts(Path(path).parent)
        return True, f"imported from {path}: {', '.join(taken)}" + (f". {note}" if note else "")

    def _import_alerts(self, folder: Path) -> str:
        """Copy `alerts.toml` from beside the `.env` when the app has none yet. An existing app file
        is never overwritten; a file that does not load is not copied. The settings lock applies
        to the copied rules as to any change (D38)."""
        from .alerts import DEFAULT_FILE, SettingsError, first, load

        source = folder / DEFAULT_FILE
        if not source.is_file():
            return ""
        target = self.store.alerts_path
        if target.exists() and not first.offered(target.parent):
            return f"alert rules: kept the app's own {target.name}, {source} not copied"
        try:
            load(source)
        except SettingsError as exc:
            return f"alert rules not copied: {source}: {exc}"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(source.read_bytes())
        first.save(target.parent, {}, int(time.time() * 1000))  # these are the trader's rules
        return f"alert rules copied from {source}"

    # ---- sounds (D134): saved at once, a recording that runs reads the file again

    def sounds_state(self) -> dict[str, Any]:
        from .alerts.editor import silent_sounds, sound_data

        settings, error = self._saved_rules()
        return {
            "values": sound_data(settings, files=True),
            **({} if error else silent_sounds(settings, self._rules_day()[2])),
            "error": error,
            "available": self.recorder.sound.available,
        }

    def sounds_save(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        from datetime import date

        from .alerts.editor import sound_data, with_sound, write
        from .alerts.params import SettingsError

        path = self.store.alerts_path
        with self.settings_lock:
            self._offer()
            existing, error = self._saved_rules()
            if error is not None:  # saving would replace a file the trader has to put right
                return 409, {"ok": False, "message": error}
            try:
                new = with_sound(existing, body, files=True)
                write(new, path, date.today().isoformat())
            except SettingsError as exc:
                return 400, {"ok": False, "message": str(exc)}
            except OSError as exc:
                return 500, {"ok": False, "message": f"not saved: {exc}"}
        self.recorder.sound.configure(new.sound)
        return 200, {"ok": True, "message": "", "values": sound_data(new, files=True)}

    def sound_listen(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        from .alerts.signals import BY_NAME

        kind, volume = body.get("kind"), body.get("volume")
        whole = isinstance(volume, int) and not isinstance(volume, bool)
        if kind not in BY_NAME or not whole or not 10 <= volume <= 100:
            return 400, {"ok": False, "message": "unknown sound"}
        ok = self.recorder.sound.listen(kind, volume)
        return 200, {"ok": ok, "message": "" if ok else "The sound could not be played."}

    # ---- alert rules (stage 9b, D45)

    def _rules_day(self):
        from datetime import timedelta

        from .days import trading_day

        day = trading_day(int(time.time() * 1000))
        log = self.store.settings().data_path() / f"events_{day.isoformat()}.jsonl"
        return day, day + timedelta(days=1), log

    def _today_so_far(self, day):
        """What today has so far, from the session screen, the alert file and the plan (D179)."""
        from .alerts.live import read_alert_rows
        from .alerts.modes import today
        from .alerts.plan import plan_path, read_plans

        data = self.store.settings().data_path()
        rows = read_alert_rows(data / f"alerts_{day.isoformat()}.jsonl")
        if rows is None:
            return None  # nothing recorded with alerts today
        view = self.live().current()
        plans = read_plans(plan_path(data, day.isoformat()))
        now = view["now_ms"] or time.time() * 1000
        closed = self._plan_close(day) is not None
        return today(view, rows, plans[-1] if plans else None, closed, now)

    def session_view(self) -> dict[str, Any]:
        """The day view for the session screen, with the mode in force (D179)."""
        from .alerts.editor import current
        from .alerts.modes import session_sign

        view = self.live().current()
        if view["rules"]["on"]:
            saved, traded = current(self.store.alerts_path)[0], self._traded(view)
            view["settings"]["mode"] = session_sign(view, saved, traded, site=False)
        return {**view, "plan_page": True, "choose": self.choose()}

    # ---- the first step (D187)

    def _saved_rules(self):
        """The saved rules and the file's error; no rule is on in a home nobody has used yet."""
        from .alerts import first

        return first.current(self.store.alerts_path, self.store.settings().data_path())

    def _offer(self) -> None:
        """Before the first start or the first saving in a new home: no rule until the answer."""
        from .alerts import first

        first.prepare(
            self.store.alerts_path.parent,
            int(time.time() * 1000),
            self.store.settings().data_path(),
        )

    def choose(self) -> bool:
        """Whether the first question waits for its answer."""
        from .alerts import first

        settings, error = self._saved_rules()
        logs = self.store.settings().data_path()
        return error is None and first.due(self.store.alerts_path.parent, settings, logs)

    def _day_plan(self) -> bool:
        """The day plan before the first start: the trader's switch, else by the rules."""
        from .alerts.plan import asked

        on = self.store.settings().day_plan
        return on if on is not None else asked(self._saved_rules()[0].rules)

    def _plan_comes_first(self, day) -> bool:
        """Not on the day of the first rules, whose numbers were just given, unless the trader
        turned the switch on."""
        from .alerts import first

        if self.store.settings().day_plan is None and first.chosen_on(
            self.store.alerts_path.parent, day
        ):
            return False
        return self._day_plan()

    def _traded(self, view: dict[str, Any]) -> bool:
        from .alerts.lock import traded

        return bool(view["trades"]) or traded(self._rules_day()[2])

    def rules_state(self) -> dict[str, Any]:
        from .alerts.editor import form_data, page_state
        from .alerts.settings import parse

        path = self.store.alerts_path
        settings, error = self._saved_rules()
        day, next_day, log = self._rules_day()
        logs = self.store.settings().data_path()
        return {
            **page_state(settings, error, log, path.parent, day=self._today_so_far(day), logs=logs),
            "defaults": form_data(parse({}, "defaults")),
            "file": str(path),
            "exists": path.is_file(),
            "error": error,
            "day": day.isoformat(),
            "next_day": next_day.isoformat(),
            "next_start_ms": trading_day_start_ms(next_day),
            "now_ms": int(time.time() * 1000),
            "recording": self.recorder.state != "idle",
        }

    def rules_mode(self) -> dict[str, Any]:
        """The mode in force, as the plan page and the guide show it."""
        from .alerts.editor import mode_now

        return mode_now(self._saved_rules()[0], self._rules_day()[2])

    def rules_action(self, save: bool, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        from datetime import date

        from .alerts import first
        from .alerts.editor import read_page, write
        from .alerts.params import SettingsError

        path = self.store.alerts_path
        choice = body.get("first") is True  # the first question, answered once (D187)
        if save and choice and not self.choose():
            return 409, {"ok": False, "chosen": True, "message": first.CHOSEN}
        day, next_day, log = self._rules_day()
        try:
            saved = self._saved_rules()[0]
            new, preview = read_page(body, saved, log, day=self._today_so_far(day))
            answers = first.check(body["answers"]) if "answers" in body else None
        except SettingsError as exc:
            return 400, {"ok": False, "message": str(exc)}
        answer: dict[str, Any] = {
            "ok": True,
            "preview": preview,
            "next_day": next_day.isoformat(),
            "next_start_ms": trading_day_start_ms(next_day),
        }
        if not save:
            return 200, answer
        try:
            with self.settings_lock:
                self._offer()
                # the card "Sounds" may have saved meanwhile
                new.sound = self._saved_rules()[0].sound
                backup = write(new, path, date.today().isoformat())
                if answers is not None or first.offered(path.parent):
                    first.save(path.parent, answers or {}, int(time.time() * 1000))
        except (SettingsError, OSError) as exc:
            return 500, {"ok": False, "message": f"not saved: {exc}"}
        answer["message"] = preview["saved"]
        if backup:
            answer["message"] += f" The previous file was kept as {backup}."
        return 200, answer

    def rules_none(self) -> tuple[int, dict[str, Any]]:
        """ "Just record": the first question answered with no rule (D187)."""
        from datetime import date

        from .alerts import first
        from .alerts.editor import write

        path = self.store.alerts_path
        try:
            with self.settings_lock:
                if not self.choose():
                    return 409, {"ok": False, "chosen": True, "message": first.CHOSEN}
                self._offer()
                write(first.none(self._saved_rules()[0]), path, date.today().isoformat())
                first.save(path.parent, {}, int(time.time() * 1000))
        except OSError as exc:
            return 500, {"ok": False, "message": f"not saved: {exc}"}
        return 200, {"ok": True, "message": ""}

    # ---- day plan (stage 10b, D55)

    def _plan_ceiling(self):
        """The settings in force today: the file under the settings lock, as `record` starts with
        them. The day plan may only match the rules or be stricter."""
        from .alerts.editor import lock_records
        from .alerts.lock import in_force, last_lock

        settings, error = self._saved_rules()
        _, _, log = self._rules_day()
        settings, _, _ = in_force(settings, last_lock(lock_records(log)), log)
        return [s for s in settings.rules if s.settings["enabled"]], settings.locked, error

    def _plan_now(self):
        """Today, today's plan in force (or None), the PC time of the first entry (or None)."""
        from .alerts.plan import first_entry_ms, plan_path, read_plans

        day, _, log = self._rules_day()
        versions = read_plans(plan_path(self.store.settings().data_path(), day.isoformat()))
        return day, (versions[-1] if versions else None), first_entry_ms(log)

    def _plan_close(self, day) -> dict[str, Any] | None:
        """What ended the day for the key in use: from then on the plan is read only (D145)."""
        from .presses import day_close, press_path, presses_in, read_presses

        s = self.store.settings()
        return day_close(
            presses_in(read_presses(press_path(s.data_path(), day.isoformat())), s.env)
        )

    def plan_state(self) -> dict[str, Any]:
        """What the plan page shows (stage 10b, D55, D145)."""
        from .alerts.plan import last_plan, page_state, plan_path
        from .checkout import last_note

        data = self.store.settings().data_path()
        ceiling, locked, error = self._plan_ceiling()
        day, _, first_ms = self._plan_now()
        path = plan_path(data, day.isoformat())
        close, day_now = self._plan_close(day), self._today_so_far(day)
        return {
            **page_state(
                ceiling, locked, day, path, last_plan(data, day), first_ms, close, day_now
            ),
            "mode": self.rules_mode(),
            "enabled": self._plan_comes_first(day),
            "last_note": last_note(data, day),  # from the last check-out (stage 10c)
            "marked": self._marked(ceiling, data, day, self.store.settings().env),
            "error": error,
            "recording": self.recorder.state != "idle",
        }

    @staticmethod
    def _marked(ceiling, data: Path, day, env: str) -> dict[str, Any] | None:
        """Today marked after a day of violations (stage 10c part B, D57), for the plan screen."""
        from .marked import RULE, consequence, mark, reason

        rule = next((s.settings for s in ceiling if s.name == RULE), None)
        found = mark(data, day.isoformat(), rule["violations"], env) if rule else None
        if found is None:
            return None
        return {**found, "reason": reason(found), "consequence": consequence(rule["action"])}

    def _refused_start(self) -> bool:
        """Ask the firm about the key before a start: a refused one would end the run seconds
        later, after the trader has made a day plan for it. Kept as the end of a run, so the page
        says why recording is off until another key is saved."""
        if self.recorder.state != "idle" or self.store.problems():
            return False  # `start` gives the reason
        if not key_refused(self.store.environ()):
            return False
        self.recorder.last_exit = KEY_REFUSED_EXIT
        print("recording not started: the firm refused the key", flush=True)
        return True

    def plan_save(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        from .alerts.plan import check, save

        ceiling, locked, _ = self._plan_ceiling()
        day, latest, first_ms = self._plan_now()
        if self._plan_close(day):
            return 409, {"ok": False, "message": "The day is ended."}
        plan, errors = check(ceiling, body, latest, first_ms is not None, locked)
        if errors:
            return 400, {"ok": False, "message": "; ".join(errors)}
        save(self.store.settings().data_path(), plan, int(time.time() * 1000))
        message = "Day plan saved."
        if self.recorder.state != "idle":
            message += " It applies within a second."
        if body.get("record"):
            if self._refused_start():
                return 409, {"ok": False, "message": f"{message} {NOT_STARTED}"}
            reason = self.recorder.start()
            if reason is not None:
                return 409, {"ok": False, "message": f"{message} Not started: {reason}"}
            message += " Recording started."
        return 200, {"ok": True, "message": message}

    def plan_no_session(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        """Note "No session today" and the answers about the trader's state in the day's plan file;
        nothing starts, nothing is judged."""
        from .alerts.plan import check_state, save_no_session

        state, errors = check_state(body.get("state"))
        if errors:
            return 400, {"ok": False, "message": "; ".join(errors)}
        now = int(time.time() * 1000)
        save_no_session(self.store.settings().data_path(), now, state)
        return 200, {"ok": True, "message": "No session today, noted.", "at_ms": now}

    # ---- check-out (stage 10c, D56)

    def _checkout_day(self, raw: Any) -> str | None:
        """The day asked for (today when none is given), or None: only a day with a recording."""
        today = self._rules_day()[0].isoformat()
        day = today if raw in (None, "") else raw
        if not isinstance(day, str) or not DAY_NAME.fullmatch(day) or day > today:
            return None
        log = log_file(self.store.settings().data_path(), day)
        return day if log.is_file() else None

    def checkout_state(self, raw_day: Any) -> tuple[int, dict[str, Any]]:
        """What the check-out screen shows: the facts of the day and the answers saved so far."""
        from datetime import date

        from .alerts.live import read_alert_file
        from .checkout import checkout_path, day_facts, read_checkout, report_of
        from .presses import press_path, read_presses
        from .rebuild import builder_for, read_log
        from .view import day_views

        day = self._checkout_day(raw_day)
        if day is None:
            return 404, {"ok": False, "message": "No recording for this day."}
        data = self.store.settings().data_path()
        today = self._rules_day()[0].isoformat()
        presses = read_presses(press_path(data, day))
        log = log_file(data, day)
        views = day_views(  # the facts need no prices: the market data is skipped
            read_log(log, market=False),
            day,
            read_alert_file(data / f"alerts_{day}.jsonl"),
            presses,
            builder_for(log),
            accounts_hidden(data),
        )
        return 200, {
            "ok": True,
            "day": day,
            "weekday": date.fromisoformat(day).strftime("%a"),
            "today": day == today,
            "today_open": log_file(data, today).is_file(),  # an earlier day leads to it
            "recording": self.recorder.state != "idle",
            **day_facts(views),
            "saved": read_checkout(checkout_path(data, day)),
            "report": report_of(data, day),
        }

    def checkout_save(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        from .checkout import check, save

        day = self._checkout_day(body.get("day"))
        if day is None:
            return 404, {"ok": False, "message": "No recording for this day."}
        answers, errors = check(body)
        if errors:
            return 400, {"ok": False, "message": "; ".join(errors)}
        row = save(self.store.settings().data_path(), day, answers, int(time.time() * 1000))
        return 200, {"ok": True, "message": "Check-out saved.", "at_ms": row["recv_ms"]}

    def environ(self) -> dict[str, str] | str:
        try:
            return self.store.environ()
        except SecretError as exc:
            return str(exc)

    def action(self, route: str, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        if route == "/api/setup":
            ok, msg = self.save_setup(body)
            return (200 if ok else 400), {"ok": ok, "message": msg}
        if route == "/api/record/start":
            if self._refused_start():
                return 409, {"ok": False, "key_refused": True, "message": NOT_STARTED}
            if self.recorder.state == "idle" and not self.store.problems():
                self._offer()
                day, plan, _ = self._plan_now()
                # the first start of a trading day asks for the day plan (stage 10b, D55); a day
                # that was ended without one has none to make
                if self._plan_comes_first(day) and not plan and self._plan_close(day) is None:
                    message = "Set the day plan first."
                    return 409, {"ok": False, "need_plan": True, "message": message}
            reason = self.recorder.start()
            return (200 if reason is None else 409), {"ok": reason is None, "message": reason or ""}
        if route == "/api/plan/save":
            return self.plan_save(body)
        if route == "/api/checkout/save":
            return self.checkout_save(body)
        if route == "/api/plan/no-session":
            return self.plan_no_session(body)
        if route == "/api/record/stop":
            self.recorder.stop()
            return 200, {"ok": True, "message": "stopping"}
        if route == "/api/import-env":
            ok, msg = self.import_dotenv()
            return (200 if ok else 400), {"ok": ok, "message": msg}
        if route in ("/api/rules/preview", "/api/rules/save"):
            return self.rules_action(route.endswith("save"), body)
        if route == "/api/rules/none":
            return self.rules_none()
        if route == "/api/display":
            # screen settings, not rules: no settings lock, no need to stop recording (D53, D55)
            names = {
                "process_mode": "process mode",
                "day_plan": "day plan before the session",
                "hide_accounts": "hide account numbers",
            }
            given = {k: body[k] for k in names if k in body}
            if not given or not all(isinstance(v, bool) for v in given.values()):
                return 400, {"ok": False, "message": f"{' or '.join(names)}: true or false"}
            s = self.store.settings()
            for k, v in given.items():
                if k != "process_mode":  # beside the days: the reports and `record` read it there
                    set_display(s.data_path(), k, v)
                if k != "hide_accounts":
                    setattr(s, k, v)
            self.store.save_settings(s)
            text = "; ".join(f"{names[k]} {'on' if v else 'off'}" for k, v in given.items())
            return 200, {"ok": True, "message": text}
        if route == "/dashboard/api/press":
            kind = body.get("kind")
            if kind not in KINDS:
                return 400, {"ok": False, "message": "unknown press"}
            self.live().press(kind)
            return 200, {"ok": True, "message": ""}
        if route == "/dashboard/api/mute":
            given = mute_body(body)
            if given is None:
                return 400, {"ok": False, "message": "unknown sound"}
            self.recorder.sound.mute(*given)
            return 200, {"ok": True, "message": ""}
        if route == "/api/sounds":
            return self.sounds_save(body)
        if route == "/api/sounds/listen":
            return self.sound_listen(body)
        if route == "/api/quit":
            self.quit_event.set()
            return 200, {"ok": True, "message": "closing"}
        environ = self.environ()
        if isinstance(environ, str):
            return 400, {"ok": False, "message": environ}
        if route == "/api/key/check":
            ok, msg = check_key(environ)
            return 200, {"ok": ok, "message": msg}
        if route == "/api/markets":
            ok, data = list_markets(environ)
            return 200, {"ok": ok, "message": "" if ok else data, "data": data if ok else None}
        if route == "/api/telegram/chats":
            ok, data = telegram_chats(environ)
            return 200, {"ok": ok, "message": "" if ok else data, "data": data if ok else None}
        if route == "/api/telegram/test":
            ok, msg = telegram_test(environ)
            return 200, {"ok": ok, "message": msg}
        return 404, {"ok": False, "message": "not found"}


def styled_page(name: str) -> str:
    """A screen in the base style, with the theme and Web Awesome under `/assets/`: the app page
    (`app.html`, 10e), the day plan (`plan.html`, 10b), the check-out (`checkout.html`, 10c)."""
    from .dashboard import ASSETS

    page = resources.files("blackbox").joinpath(f"web/{name}").read_text("utf-8")
    return page.replace(ASSETS, PREFIX)


def make_handler(app: App) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        server_version = "TradeBlackbox"
        sys_version = ""

        # ---- guards
        def _host_ok(self) -> bool:
            host = (self.headers.get("Host") or "").lower()
            return host in (f"127.0.0.1:{app.port}", f"localhost:{app.port}")

        def _cookie_ok(self) -> bool:
            raw = self.headers.get("Cookie") or ""
            for part in raw.split(";"):
                name, _, value = part.strip().partition("=")
                if name == app.cookie_name and hmac.compare_digest(value, app.token):
                    return True
            return False

        def _origin_ok(self) -> bool:
            origin = self.headers.get("Origin")
            if origin is None:
                return True
            return origin.lower() in (
                f"http://127.0.0.1:{app.port}",
                f"http://localhost:{app.port}",
            )

        # ---- GET
        def do_GET(self) -> None:  # noqa: N802 (http.server API)
            if not self._host_ok():
                return self._text(403, "Forbidden: wrong host.")
            url = urlsplit(self.path)
            route = url.path
            if route == "/" and not self._cookie_ok():
                given = parse_qs(url.query).get("t", [""])[0]
                if given and hmac.compare_digest(given, app.token):
                    self.send_response(303)
                    self.send_header(
                        "Set-Cookie",
                        f"{app.cookie_name}={app.token}; HttpOnly; SameSite=Strict; Path=/",
                    )
                    self.send_header("Location", "/")
                    self.send_header("Content-Length", "0")
                    self._common_headers()
                    self.end_headers()
                    return None
                return self._text(
                    403,
                    "Open Trade Blackbox with the link in its program window, or start the "
                    "program again: it opens the page for you.",
                )
            if not self._cookie_ok():
                return self._text(403, "Forbidden: open the page with the link from the program.")
            if route == "/":
                page = styled_page("app.html")
                return self._send(200, "text/html; charset=utf-8", page.encode("utf-8"))
            if route == "/api/state":
                return self._json(200, app.state())
            if route == "/api/reports":  # all of them; the state has the last ones
                names = report_names(app.store.settings().data_path())
                return self._json(200, {"reports": names, "report_days": app.report_days(names)})
            if route == "/api/rules":
                return self._json(200, app.rules_state())
            if route == "/api/sounds":
                return self._json(200, app.sounds_state())
            if route == "/api/plan":
                return self._json(200, app.plan_state())
            if route == "/plan/":
                page = styled_page("plan.html")
                return self._send(200, "text/html; charset=utf-8", page.encode("utf-8"))
            if route == "/checkout/":
                page = styled_page("checkout.html")
                return self._send(200, "text/html; charset=utf-8", page.encode("utf-8"))
            if route == "/api/checkout":
                return self._json(*app.checkout_state(parse_qs(url.query).get("day", [None])[0]))
            if route == "/dashboard/":
                return self._send(200, "text/html; charset=utf-8", session_page().encode("utf-8"))
            if route == "/dashboard/api/view":
                # the app serves the plan screen too: the session screen links to it (stage 10b)
                return self._json(200, {**app.session_view()})
            if route.startswith(PREFIX):
                found = asset(route)
                if found is not None:
                    return self._send(200, *found)
            if route.startswith("/reports/"):
                name = route[len("/reports/") :]
                path = app.store.settings().data_path() / name
                if REPORT_NAME.fullmatch(name) and path.is_file():
                    html = with_days(path.read_text("utf-8"), name, report_names(path.parent))
                    return self._send(200, "text/html; charset=utf-8", html.encode("utf-8"))
            return self._text(404, "Not found.")

        # ---- POST
        def do_POST(self) -> None:  # noqa: N802 (http.server API)
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                length = -1
            if not 0 <= length <= MAX_BODY:
                self.close_connection = True
                return self._json(413, {"ok": False, "message": "body too large"})
            raw = self.rfile.read(length)  # read before any refusal: the client sees the answer
            if not (self._host_ok() and self._cookie_ok() and self._origin_ok()):
                return self._json(403, {"ok": False, "message": "forbidden"})
            ctype = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
            if ctype != "application/json" or self.headers.get("X-Blackbox") != "1":
                return self._json(403, {"ok": False, "message": "forbidden"})
            try:
                body = json.loads(raw or b"{}")
            except ValueError:
                return self._json(400, {"ok": False, "message": "body is not JSON"})
            if not isinstance(body, dict):
                return self._json(400, {"ok": False, "message": "body must be an object"})
            status, answer = app.action(urlsplit(self.path).path, body)
            return self._json(status, answer)

        # ---- responses
        def _common_headers(self) -> None:
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Security-Policy", CSP)
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")

        def _send(self, status: int, ctype: str, body: bytes) -> None:
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self._common_headers()
            self.end_headers()
            self.wfile.write(body)

        def _json(self, status: int, data: Any) -> None:
            body = json.dumps(data, allow_nan=False).encode("utf-8")
            self._send(status, "application/json", body)

        def _text(self, status: int, text: str) -> None:
            self._send(status, "text/plain; charset=utf-8", text.encode("utf-8"))

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            pass  # no request log in the console: start links carry the token

    return Handler


def make_server(app: App, port: int) -> LocalServer:
    server = LocalServer(("127.0.0.1", port), make_handler(app))
    app.port = server.server_address[1]
    return server


def _bind(app: App, first_port: int) -> LocalServer | None:
    for port in range(first_port, first_port + PORT_TRIES):
        try:
            return make_server(app, port)
        except OSError:
            continue
    return None


def run_app(port: int = APP_PORT, open_browser: bool = True) -> int:
    store = AppStore(app_home())
    url_file = store.home / URL_FILE
    running = _running_instance(url_file)
    if running is not None:
        print("Trade Blackbox is already running; opening its page.")
        if open_browser:
            webbrowser.open(running)
        return 0

    console = Console()
    terminal = sys.stdout
    sys.stdout = _Tee(terminal, console)
    sys.stderr = _Tee(sys.stderr, console)
    app = App(store, console)
    server = _bind(app, port)
    if server is None:
        print(f"no free port in {port}-{port + PORT_TRIES - 1}", file=sys.stderr)
        return 2
    start_url = f"http://127.0.0.1:{app.port}/?t={app.token}"
    store.home.mkdir(parents=True, exist_ok=True)
    from .appstore import _write_private

    _write_private(url_file, start_url + "\n")
    print(f"Trade Blackbox {__version__}: read-only recorder and behavior alerts.")
    print(f"settings: {store.home}")
    if terminal is not None:  # past the console of the page: its lines are copied into reports
        print(f"page: {start_url}", file=terminal, flush=True)
    print("Keep this window open while you trade. Close the app from its page, or press Ctrl+C.")
    threading.Thread(target=server.serve_forever, name="app-server", daemon=True).start()
    if open_browser:
        webbrowser.open(start_url)
    try:
        while not app.quit_event.wait(0.5):
            pass
    except KeyboardInterrupt:
        pass
    finally:
        if app.recorder.state != "idle":
            print("stopping the recorder: rebuild and day summary...", flush=True)
            app.recorder.stop(wait=120)
        server.shutdown()
        server.server_close()
        url_file.unlink(missing_ok=True)
        print("Trade Blackbox closed.")
    return 0


def _running_instance(url_file: Path) -> str | None:
    """The start link of an instance that still answers on its port, else None."""
    try:
        url = url_file.read_text(encoding="utf-8").strip()
    except OSError:
        return None
    parts = urlsplit(url)
    if parts.hostname != "127.0.0.1" or not parts.port:
        return None
    try:
        # never through a proxy of the system: it does not reach this computer's own programs
        resp = httpx.get(f"http://127.0.0.1:{parts.port}/api/state", timeout=1.0, trust_env=False)
    except httpx.HTTPError:
        return None
    if not resp.headers.get("Server", "").startswith("TradeBlackbox"):
        return None  # another program took the port
    return url
