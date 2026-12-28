"""Live alerts inside `record` (stage 7, D34).

`RawLog` hands every record it writes to `LiveAlerts.on_record`, which feeds the same
`AlertSession` that `alerts --replay` uses. Two things differ from a replay, both only in timing:

- a batch (account frames with the same server time) is closed once no frame came for
  `QUIET_MS`, instead of when the next account frame arrives (up to a 15 s heartbeat later);
- between account frames the clock runs on the PC clock, mapped to server time by the offset of
  the latest account frame and held `MARGIN_MS` behind, so a timer (no stop, countdown) fires on
  time instead of at the next heartbeat. An alert carries its due time either way.

On start the day's log so far is replayed silently, so a restart does not repeat alerts and the
rules see the whole day. `alerts_<day>.jsonl` is rewritten from the start of the day and then
appended to. The file of an earlier day, for which trades came late, keeps its lines and gets the
new ones once. Any error in the engine stops the alerts, never the recording.
"""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import Callable, Iterable
from datetime import date, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, TextIO

from ..accounts import (
    AccountNo,
    Accounts,
    account_text,
    accounts_before,
    accounts_hidden,
    read_accounts,
    with_names,
)
from ..breaks import holds_pause, rules_on
from ..days import trading_day, trading_day_start_ms
from ..files import open_text
from ..marked import CODE as MARKED_CODE
from ..marked import RULE as MARK_RULE
from ..marked import consequence, mark, reason
from ..presses import close_times, day_close, press_path, read_presses, record_press
from ..rawlog import now_ms
from ..rebuild import read_log
from ..resting import can_open, still_text
from ..sessions import Session, sessions_before
from ..watch import watched
from .engine import HOLD_MS, MARGIN_MS, QUIET_MS, Alert, AlertSession
from .held import held_before
from .layout import duration
from .lock import LOCK_META, day_versions, lock_records
from .params import SettingsError
from .plan import alert_row, plan_path, read_plans
from .settings import Settings, load
from .signals import kind_of
from .sound import Sound
from .words import loosened_text

if TYPE_CHECKING:
    from ..telegram import Telegram

TICK_SEC = 0.25
NOTIFY_GRACE_MS = 5000  # alerts due before the run started (restart) go to the file only
PLAN_CHECK_MS = 1000  # how often the day plan file is read for a new version (stage 10b)

Status = Callable[[str], None]


def console_line(alert: Alert, names: dict[int, AccountNo] | None = None) -> str:
    names = names or {}
    trade = f", trade {alert.trade_no}" if alert.trade_no is not None else ""
    message = f"ALERT {alert.severity.upper()} {alert.code}: {with_names(alert.message, names)}"
    if alert.account is None:  # an order on an account without a trade today
        return message
    where = f"{account_text(names.get(alert.account, alert.account), capital=False)}{trade}"
    return f"{message} ({where})"


class LiveAlerts:
    def __init__(
        self,
        settings: Settings,
        data_dir: Path,
        *,
        status: Status,
        sound: Sound | None = None,
        clock: Callable[[], int] = now_ms,
        lock_record: dict[str, Any] | None = None,
        telegram: Telegram | None = None,
    ) -> None:
        self.settings = settings
        self.lock_record = lock_record  # `alert_settings` meta record that `record` writes (D38)
        self.data_dir = Path(data_dir)
        self.status = status
        self.sound = sound
        # the settings file, looked at while recording: a change of `[sound]` applies at once (D134)
        self.sound_file: Path | None = None
        self.sound_seen: bytes | None = None
        self.telegram = telegram  # stage 8; its outbox is closed by the caller, after `record`
        self.clock = clock
        self.env = ""  # of the key `record` runs with (D114), known before its `start` is written
        self._begin(settings)
        self._read_settings()
        self.sessions_noted: set[str] = set()  # trading days whose carried sessions are written
        # these three by trading day and environment (D114)
        self.marks: dict[tuple[str, int, str], dict[str, Any] | None] = {}
        self.marks_noted: set[tuple[str, str]] = set()  # days whose mark was looked at
        self.marks_told: set[tuple[str, str]] = set()  # marked days that had their first entry
        self.plan_seen: dict[str, int] = {}  # trading day -> plan versions handed to the session
        self.plan_checked = 0  # PC time of the last look at the plan and presses files
        self.closes_seen: set[tuple[str, str]] = set()  # days whose close the session knows
        self.notify_from: float | None = None  # None while catching up
        self.failed = False
        self.count = 0
        self.told: set[tuple] = set()  # alerts told, and those in the alert file of the run before
        self.met: Counter[tuple] = Counter()  # alerts since the day was read from its start
        # found while catching up at a change of the rules, as a limit already passed: news, told
        # once that is done (D156)
        self.found: list[tuple[Alert, tuple]] = []
        # unattended (D63): the settings for a trading day that begins while recording, as
        # (settings, `alert_settings` record), or None to keep the ones in force
        self.day_settings: Callable[[str], tuple[Settings, dict[str, Any]] | None] | None = None
        self.on_settings: Callable[[dict[str, Any]], None] | None = None  # into the raw log
        # whether the trader plans the day before the session (D133), None when nobody knows; a
        # change goes into the raw log, and from there to the rules, as in a replay
        self.day_plan: Callable[[], bool | None] | None = None
        self.on_day_plan: Callable[[bool], None] | None = None
        self.day_plan_told: bool | None = None
        self.day = trading_day(self.clock()).isoformat()
        self._files: dict[str, TextIO] = {}
        self._begun: set[str] = set()  # days whose file this run has opened
        self.whole_from = self.day  # the first day this run reads from its start
        self._there: dict[str, set] = {}  # earlier day -> what its file had when it was opened

    def _begin(self, settings: Settings, versions: Iterable[tuple[int, Settings]] = ()) -> None:
        """A session that starts with `settings`; `versions` take effect later in the day."""
        self.file_settings = settings  # the config line of an alert file opened from now on
        self.session = AlertSession(
            settings.outcome,
            settings.rules,
            sink=self._sink,
            on_plan=self._plan_applied,
            marks=self._mark,
            locked=settings.locked,
            versions=versions,
            on_settings=self._settings_applied,
        )
        self.session.engine.on_session = self._session_row

    def _day_so_far(self, log_path: Path) -> None:
        """A rule loosened today counts from when it was loosened (D105): the replay begins with the
        settings of the day's start. The run's own record is not in the log yet at a start."""
        if self.lock_record is None:
            return
        logged = list(lock_records(log_path))
        mine = {"type": LOCK_META, **self.lock_record}
        if not logged or logged[-1].get("frame") != mine:
            logged.append({"src": "meta", "recv_ms": self.clock(), "frame": mine})
        versions = day_versions(logged)
        if len(versions) > 1:
            self._begin(versions[0][1], versions[1:])

    def _settings_applied(self, settings: Settings, row: dict) -> None:
        self.file_settings = settings
        self._write(row["trading_day"], row)
        if self.notify_from is not None:
            self._tell_marks(row["loosened"])

    def _tell_marks(self, marks: list[dict]) -> None:
        for mark_ in marks:
            self.status(f"limits loosened today: {loosened_text(mark_)}")

    def _read_settings(self) -> None:
        rules = self.settings.rules
        self.channels = {s.name: set(s.settings["channels"]) for s in rules}
        # the day after a day of violations (stage 10c part B): the rule's settings when it is on
        self.mark_rule = next(
            (s.settings for s in rules if s.name == MARK_RULE and s.settings["enabled"]), None
        )

    # ---- start and stop

    def catch_up(self, log_path: Path, day: str, heard: float | None = None) -> int:
        """Replay the day's log so far without notifying; return the number of alerts found.
        The prices are left out: no rule reads them, and nothing is recorded until this is done.
        `heard`: the last server time of the run before, when the events missed since are asked for
        (D120). What they show is told although it is older than this start."""
        if heard is not None:
            rows = read_alert_rows(self.data_dir / f"alerts_{day}.jsonl") or []
            self.met.clear()
            self.told = {self._key(r) for r in rows if r.get("type") == "alert"}
        self.met.clear()
        self.whole_from = day
        self._day_so_far(log_path)
        self._file(day)
        before = self.count
        self._load_plans(day)
        known = read_accounts(log_path)  # the presses of the day so far, by environment
        self._load_close(day, known)
        for env in sorted({env for _, env in known.starts} | {self.env or known.env}):
            self._note_mark(day, env)
        self.session.know(accounts_before(log_path))
        try:
            self.session.engine.sessions = sessions_before(self.data_dir, day)
        except (OSError, EOFError) as exc:  # a damaged old log must not stop today's rules
            self.status(f"alerts: the day before not read ({type(exc).__name__})")
        try:
            open_then = held_before(log_path, self.settings)
        except (OSError, EOFError) as exc:
            self.status(f"alerts: a trade held over midnight not read ({type(exc).__name__})")
        else:
            if open_then is not None:
                self.session.go_on_from(open_then)
        self._note_sessions(day)
        if log_path.is_file():
            for rec in read_log(log_path, market=False):
                self.on_record(rec)
            if not self.failed:
                self.session.flush_batch()  # the log's last action is earlier too
        self.notify_from = self.clock() - NOTIFY_GRACE_MS
        if heard is not None:
            self.notify_from = min(self.notify_from, heard)
            self.session.hold_until = self.clock() + HOLD_MS  # what was missed comes first
        self._guard(lambda: self.session.apply_plans(self.clock()))
        self._guard(self._tell_found)
        return self.count - before

    def _tell_found(self) -> None:
        while self.found:
            self._tell(*self.found.pop(0))

    # ---- day plan (stage 10b, D55)

    def _load_plans(self, day: str) -> None:
        """Hand the day's plan versions not seen yet to the session."""
        versions = read_plans(plan_path(self.data_dir, day))
        seen = self.plan_seen.get(day, 0)
        if len(versions) > seen:
            self.session.add_plans(versions[seen:])
            self.plan_seen[day] = len(versions)

    def look_at_day_plan(self) -> None:
        """Log whether the day plan is on, at the start and when the trader changes it."""
        on = self.day_plan() if self.day_plan is not None else None
        if on is None or on == self.day_plan_told or self.on_day_plan is None:
            return
        self.day_plan_told = on
        self.on_day_plan(on)

    # ---- sounds (D134)

    def _look_at_sounds(self) -> None:
        if self.sound is None or self.sound_file is None:
            return
        # the text, not the time of the file: on Windows two writes in a row may carry one time
        try:
            text = self.sound_file.read_bytes()
        except FileNotFoundError:
            text = None
        except OSError:
            return  # held by another program for a moment: the next look reads it
        if text == self.sound_seen:
            return
        self.sound_seen = text
        try:
            self.sound.configure(load(self.sound_file).sound)
        except SettingsError:
            self.status("alerts: the settings file does not read; the sounds stay as they were")

    def _stand(self) -> None:
        """Which causes are still there, for the sounds that repeat. Without a connection nobody
        knows: a repeat stops, and goes on once the stream tells what happens again."""
        if self.sound is None:
            return
        causes = self.session.engine.causes() if self.session.connected else []
        self.sound.stand(c for c in causes if "sound" in self.channels.get(c.alert.rule, ()))

    # ---- the day closed by the trader (stage 10c, D56)

    def _load_close(self, day: str, accounts: Accounts) -> None:
        """Hand the day's "End the day" press to the session, once in each environment."""
        if (day, accounts.env) in self.closes_seen:
            return
        presses = read_presses(press_path(self.data_dir, day))
        for env, at in close_times(presses, accounts).items():
            if (day, env) in self.closes_seen:
                continue
            self.closes_seen.add((day, env))
            self.session.engine.close_day(day, at, env)
            if self.notify_from is not None:
                self.status("day ended by you: a new entry today is reported as a rule break")

    def _close_by_limit(self, alert: Alert, day: str) -> None:
        """The limit on rule breaks closes the day (D99): the line a press would write."""
        known = self.session.engine.accounts
        try:
            presses = read_presses(press_path(self.data_dir, day))
            if day_close(known.presses(presses, alert.env)) is not None:
                return  # closed already, or the day is read again after a restart
            recv = int(alert.time + (self.session.offset or 0))
            if trading_day(recv).isoformat() != day:  # at midnight the clocks may name two days
                recv = int(alert.time)
            record_press(self.data_dir, "close", recv, alert.time, by="limit", env=alert.env)
        except OSError as exc:  # the rules go on: the entries after the limit are still reported
            self.status(f"alerts: the end of the day not written ({type(exc).__name__})")
            return
        self.status("day ended by your limit on rule breaks")

    # ---- the day after a day of violations (stage 10c part B, D57)

    @property
    def mark_action(self) -> str | None:
        return self.mark_rule["action"] if self.mark_rule else None

    def _mark(self, day: str, threshold: int, env: str) -> dict[str, Any] | None:
        key = (day, threshold, env)
        if key not in self.marks:
            self.marks[key] = mark(self.data_dir, day, threshold, env)
        return self.marks[key]

    def _note_mark(self, day: str, env: str) -> None:
        """Write why the day is marked to its alert file, once in each environment, for the session
        screen. Only when the day before is over: its own alert file is closed by the first line of
        this one."""
        if (day, env) in self.marks_noted:
            return
        self.marks_noted.add((day, env))
        found = self._mark(day, self.mark_rule["violations"], env) if self.mark_rule else None
        if found is None:
            return
        told = self.telegram is not None and self.telegram.second_reachable
        row = {
            "type": "marked",
            **({"env": env} if env else {}),
            **found,
            "action": self.mark_action,
            "message": self.mark_action == "message" and told,
        }
        self._write(day, row)
        if env == (self.env or env):
            self.status(
                f"today is marked: yesterday {reason(found)}; {consequence(self.mark_action)}"
            )

    # ---- a session that runs past midnight (D93)

    def _note_sessions(self, day: str) -> None:
        """Write the sessions of the day before that the new day began with, once a day, for the
        session screen: before its first trade an account has no number yet."""
        if day in self.sessions_noted:
            return
        self.sessions_noted.add(day)
        begin = trading_day_start_ms(date.fromisoformat(day))
        for s in self.session.engine.sessions.values():
            if s.day < day and s.goes_on(begin):
                self._session_row(day, None, s)

    def _session_row(self, day: str, account: int | None, s: Session) -> None:
        row = {
            "type": "session",
            "trading_day": day,
            **({"env": s.env} if s.env else {}),
            "account": account,
            "start_ms": s.start,
            "last_exit_ms": s.last_exit,
            "open": bool(s.open),
        }
        self._write(day, row)

    def _plan_applied(self, version: dict, applied: dict, marks: list[dict]) -> None:
        self._write(version["day"], alert_row(version, applied, marks))
        if self.notify_from is not None:
            values = ", ".join(
                f"{rule}.{param} {_amount(value) if isinstance(value, (int, float)) else value}"
                for rule, params in applied.items()
                for param, value in params.items()
            )
            self.status(f"day plan applied: {values or 'as the rules'}")
            self._tell_marks(marks)

    def _guard(self, action: Callable[[], None]) -> None:
        if self.failed:
            return
        try:
            action()
        except Exception as exc:
            self._fail(exc)

    def close(self) -> None:
        for fh in self._files.values():
            fh.close()
        self._files.clear()
        if self.sound is not None:
            self.sound.close()

    def reload(self, settings: Settings, lock_record: dict[str, Any], log_path: Path) -> int:
        """Rules saved while recording (the hosted version, D75): the day so far is replayed under
        `settings`, as `record` does at a new start, and the alert file is written again. Alerts
        already told are not told again. Returns the number of alerts found."""
        for fh in self._files.values():
            fh.close()
        self._files.clear()
        self._begun.clear()
        self.settings = settings
        self.lock_record = lock_record
        self._begin(settings)
        self._read_settings()
        self.sessions_noted = set()
        self.marks = {}
        self.marks_noted = set()
        self.marks_told = set()
        self.plan_seen = {}
        self.plan_checked = 0
        self.closes_seen = set()
        self.notify_from = None
        self.failed = False
        self.day = trading_day(self.clock()).isoformat()
        return self.catch_up(log_path, self.day)

    # ---- input

    def on_record(self, rec: dict) -> None:
        if self.failed:
            return
        try:
            if self.day_settings is not None:
                self._day_begins(rec)
            self.session.feed(rec)
        except Exception as exc:
            self._fail(exc)

    def tick(self) -> None:
        """Called every `TICK_SEC` while recording."""
        if self.failed:
            return
        try:
            now = self.clock()
            if self.session.recv is not None and now - self.session.recv >= QUIET_MS:
                self.session.flush_batch()
            if now - self.plan_checked >= PLAN_CHECK_MS:
                self.plan_checked = now
                today = trading_day(int(now)).isoformat()
                self._load_plans(today)
                self._load_close(today, self.session.engine.accounts)
                self.session.apply_plans(now)
                self.look_at_day_plan()
                self._look_at_sounds()
            if self.session.offset is not None:
                self.session.advance(float(now - self.session.offset - MARGIN_MS), now)
            clock = self.session.engine.now
            if clock:  # past midnight on the server's clock, with every earlier alert written
                day = trading_day(int(clock)).isoformat()
                if day > self.day and trading_day(int(now)).isoformat() >= day:
                    self._new_day(day)  # both clocks: the raw log has changed its file as well
                self._note_mark(day, self.session.engine.accounts.env)
                self._note_sessions(day)
            self._stand()
        except Exception as exc:
            self._fail(exc)

    def _day_begins(self, rec: dict) -> None:
        """The first account frame of a new day: its settings come first, so an entry in the first
        second after midnight is judged by them. Everything of the old day is settled before."""
        frame = rec.get("frame")
        if rec.get("src") != "account" or not isinstance(frame, dict):
            return
        t = frame.get("time")
        if not isinstance(t, (int, float)) or isinstance(t, bool):
            return
        day = trading_day(int(t)).isoformat()
        if day <= self.day or trading_day(int(rec["recv_ms"])).isoformat() < day:
            return
        self.session.flush_batch()
        self.session.advance(float(trading_day_start_ms(date.fromisoformat(day)) - 1))
        self._new_day(day)

    def _new_day(self, day: str) -> None:
        """New York midnight while recording. The new day has its alert file from here on: a day
        without one is a day the alerts did not run, on every screen."""
        self.day = day
        self._take_settings(day)
        self._file(day)

    def _take_settings(self, day: str) -> None:
        """The trader's settings for the new day. The lock holds within a day (D38), so a looser
        rule applies from here."""
        try:
            found = self.day_settings(day) if self.day_settings is not None else None
        except Exception as exc:  # the rules go on as they are
            self.status(
                f"alerts: settings of {day} not read ({type(exc).__name__}), kept as before"
            )
            return
        if found is None:
            return
        settings, record = found
        self.settings = settings
        self._read_settings()
        self.file_settings = settings
        self.session.locked = settings.locked
        engine = self.session.engine
        engine.outcome = settings.outcome
        engine.specs = [s for s in settings.rules if s.settings["enabled"]]
        if self.telegram is not None:
            self.telegram.summary = bool(settings.telegram["summary"])
            self.telegram.second_on = bool(settings.telegram["second_recipient"])
        if self.on_settings is not None:
            self.on_settings(record)
        self.status(f"alerts: settings of {day} in force")

    async def run(self) -> None:
        import asyncio

        while True:
            await asyncio.sleep(TICK_SEC)
            self.tick()

    # ---- output

    def _sink(self, alert: Alert) -> None:
        row = alert.as_dict()
        if row["trading_day"] < self.whole_from:
            row["trade_no"] = None  # numbered in this log: another trade of that day has the number
        key = self._key(row)
        self._write(row["trading_day"], row, key)
        self.count += 1
        if alert.code == "daily_limit" and alert.data.get("count") == "breaks":
            self._close_by_limit(alert, row["trading_day"])
        marked_day = (row["trading_day"], alert.env)
        first_marked = alert.code == MARKED_CODE and marked_day not in self.marks_told
        if first_marked:
            self.marks_told.add(marked_day)  # also when found in the log after a restart
        if self.notify_from is None:
            if self.session.changing:
                self.found.append((alert, key))
        elif self._tell(alert, key) and first_marked and self.mark_action == "message":
            if self.telegram is not None:
                self.telegram.marked_day(alert.time)

    def _key(self, row: dict, met: Counter[tuple] | None = None) -> tuple:
        """What an alert is known by when the day is read again: after a restart, or when a rule
        changes. Not its text, which a new version may word anew (D158). Two of one moment that
        have all of this in common are told apart by their order."""
        key = tuple(row.get(k) for k in ("time_utc", "account", "rule", "code", "trade_no"))
        met = self.met if met is None else met
        met[key] += 1
        return (*key, met[key])

    def _tell(self, alert: Alert, key: tuple) -> bool:
        """Notify of an alert, once and only while it is news."""
        # an entry nobody watched is told when it is found, though it is older (D119)
        if (alert.seen or alert.time) < self.notify_from or key in self.told:
            return False
        self.told.add(key)
        # a rule of yesterday, no longer there today, may still judge a held trade (D168)
        channels = self.channels.get(alert.rule, set(alert.channels))
        names = self.session.engine.names(hide=accounts_hidden(self.data_dir))
        if "console" in channels:
            self.status(console_line(alert, names))
        if "sound" in channels and self.sound is not None:
            self.sound.play(kind_of(alert.code, alert.severity, alert.data))
        if self.telegram is not None:
            more = self._still_waiting(alert) if "telegram" in channels else ""
            self.telegram.alert(alert, to_trader="telegram" in channels, names=names, more=more)
        return True

    def _still_waiting(self, alert: Alert) -> str:
        """The entry orders that wait when a limit or a pause begins (D186): the trader may be away
        from the screen that shows them."""
        row = {"code": alert.code, "severity": alert.severity}
        if alert.severity != "limit" and not holds_pause(row):
            return ""
        orders = [
            r for r in can_open(self.session.builder)
            if self.session.engine.accounts.env_of(r.account_id) == alert.env
            and self.session.engine.barred(r, alert.time)
        ]  # fmt: skip
        return still_text(orders)

    def _write(self, day: str, row: dict, key: tuple | None = None) -> None:
        """One line into the file of `day`; `key`: of an alert (`_key`)."""
        fh = self._file(day)
        line = json.dumps(row, ensure_ascii=False)
        if (line if key is None else key) in self._there.get(day, ()):
            return  # from a run before this one, which read the same late trades
        fh.write(line + "\n")
        fh.flush()

    def _file(self, day: str) -> TextIO:
        """First use in this run rewrites the file: the catch-up replays the day from its start.
        A day that comes again (a late row after midnight) goes on where it was, and so does an
        earlier day: this run sees only the trades of it that came late."""
        fh = self._files.get(day)
        if fh is None:
            for old in self._files.values():
                old.close()
            self._files.clear()
            self.data_dir.mkdir(parents=True, exist_ok=True)
            path = self.data_dir / f"alerts_{day}.jsonl"
            goes_on = day in self._begun or (day < self.whole_from and self._keep(day, path))
            fh = open(path, "a" if goes_on else "w", encoding="utf-8", newline="\n")
            self._files[day] = fh
            self._begun.add(day)
            if not goes_on:
                fh.write(json.dumps(self.file_settings.config_record(), ensure_ascii=False) + "\n")
                fh.flush()
        return fh

    def _keep(self, day: str, path: Path) -> bool:
        """Note what the file of an earlier day has; False when there is nothing to keep."""
        rows = read_alert_rows(path)
        if not rows:
            return False
        met: Counter[tuple] = Counter()
        self._there[day] = {
            self._key(r, met) if r.get("type") == "alert" else json.dumps(r, ensure_ascii=False)
            for r in rows
        }
        with open(path, "rb+") as fh:  # a line cut short by a crash must not swallow the next one
            fh.seek(-1, 2)
            if fh.read(1) != b"\n":
                fh.write(b"\n")
        return True

    def _fail(self, exc: Exception) -> None:
        self.failed = True
        if self.sound is not None:
            self.sound.stand(())  # nobody watches the causes any more
        self.status(
            f"alerts stopped: {type(exc).__name__}: {exc}. Recording goes on; "
            "`python -m blackbox alerts --replay` rebuilds them from the log later."
        )


# --------------------------------------------------------------------------- dashboard feed


def _ms(stamp: Any) -> float | None:
    if not isinstance(stamp, str):
        return None
    try:
        return datetime.fromisoformat(stamp.replace("Z", "+00:00")).timestamp() * 1000
    except ValueError:
        return None


def feed(rows: Iterable[dict], everything: bool = False) -> list[dict[str, Any]]:
    """Alerts for the dashboard from the lines of `alerts_<day>.jsonl`: rules whose `channels`
    include "dashboard" (with `everything`, all rules), oldest first."""
    channels: dict[str, list] = {}
    out = []
    for row in rows:
        if row.get("type") in ("config", "settings"):
            rules = row.get("rules") or {}
            if row["type"] == "config":
                channels, out = {}, []  # one config per file; a new one starts over
            # settings changed during the day (D105): the alerts before keep their channels
            channels |= {
                name: (r.get("params") or {}).get("channels", []) for name, r in rules.items()
            }
        elif row.get("type") == "alert" and (
            everything or "dashboard" in channels.get(row.get("rule"), [])
        ):
            out.append(
                {
                    "time_ms": _ms(row.get("time_utc")),
                    "account": row.get("account"),
                    "rule": row.get("rule"),
                    "code": row.get("code"),
                    "severity": row.get("severity"),
                    "message": row.get("message"),
                    "trade_no": row.get("trade_no"),
                    "symbol": row.get("symbol"),
                    "side": row.get("side"),  # None: recorded before D169
                    # numbers the rule measured (countdown, seconds, sizes); never an id
                    "data": row.get("data") if isinstance(row.get("data"), dict) else {},
                }
            )
    return out


def _amount(x: float) -> str:
    return f"{x:,.0f}".replace(",", " ") if x == int(x) else f"{x:,.2f}".replace(",", " ")


def _hhmm(start: str, minutes: float) -> str:
    h, m = (int(x) for x in start.split(":"))
    total = (h * 60 + m + int(minutes)) % 1440
    return f"{total // 60:02d}:{total % 60:02d}"


def plan_chips(rules: dict) -> list[dict[str, str]]:
    """What the trader set before the session, a name and a value each, for the plan in the card
    "Today" (stage 10a; the order of the 10b mock-ups): usual risk, the daily limit, the pause after
    losses, the stop rule, the session, the break, the risk zone, the trade limit. Every number is
    in the value (D184): the page marks the numbers there as the trader's own."""
    out: list[dict[str, str]] = []
    nums = (int, float)
    by_template: dict[str, list[dict]] = {}
    for r in rules.values():
        params = r.get("params") or {}
        if params.get("enabled", True):
            by_template.setdefault(r.get("template"), []).append(params)
    for p in by_template.get("size_vs_base", []):
        if isinstance(p.get("base_usd"), nums) and p["base_usd"] > 0:
            value = f"${_amount(p['base_usd'])}"
            if isinstance(p.get("k"), nums):  # where "Risk within" and the alert begin (D171)
                value += f" · alert above ${_amount(p['base_usd'] * p['k'])}"
            out.append({"label": "Usual risk", "value": value})
            break
    limits = {
        k: [p["max"] for p in by_template.get("daily_limit", [])
            if p.get("count") == k and isinstance(p.get("max"), nums)]
        for k in ("loss_r", "loss_usd", "trades", "losses", "breaks")
    }  # fmt: skip
    for v in limits["loss_r"]:
        out.append({"label": "Daily limit", "value": f"{_amount(v)} R"})
    for v in limits["loss_usd"]:
        out.append({"label": "Daily limit", "value": f"${_amount(v)}"})
    for p in by_template.get("loss_streak", [])[:1]:
        if isinstance(p.get("losses"), nums) and isinstance(p.get("countdown_sec"), nums):
            out.append(
                {
                    "label": "Pause",
                    "value": f"{duration(p['countdown_sec'])} after {p['losses']:g} losses",
                }
            )
    stops = [
        p["seconds"]
        for p in by_template.get("stop_within", [])
        if isinstance(p.get("seconds"), nums)
    ]
    if stops:
        out.append({"label": "Stop within", "value": duration(min(stops))})
    else:
        naked = [
            p["alert_sec"]
            for p in by_template.get("no_stop", [])
            if isinstance(p.get("alert_sec"), nums)
        ]
        if naked:
            out.append({"label": "No stop alert", "value": f"{duration(min(naked))} after entry"})
    timed = [
        p for t in ("session_deadline", "scheduled_break", "warmup")
        for p in by_template.get(t, []) if p.get("mode") == "time"
    ]  # fmt: skip
    start = timed[0].get("start") if timed and isinstance(timed[0].get("start"), str) else None
    for p in by_template.get("session_deadline", [])[:1]:
        if isinstance(p.get("minutes"), nums):
            if p.get("mode") == "time" and isinstance(p.get("start"), str):
                value = f"{p['start']}–{_hhmm(p['start'], p['minutes'])}"
            else:
                value = f"{p['minutes']:g} min"
            out.append({"label": "Session", "value": value})
            break
    else:
        if start:
            out.append({"label": "Session", "value": f"from {start}"})
    for p in by_template.get("scheduled_break", [])[:1]:  # stage 10b
        after, minutes = p.get("after_min"), p.get("minutes")
        if isinstance(after, nums) and isinstance(minutes, nums):
            if p.get("mode") == "time" and isinstance(p.get("start"), str):
                begin = _hhmm(p["start"], after)
                out.append({"label": "Break", "value": f"{begin}–{_hhmm(begin, minutes)}"})
            else:
                out.append({"label": "Break", "value": f"{minutes:g} min after {after:g} min"})
    for p in by_template.get("risk_zone", [])[:1]:
        if isinstance(p.get("threshold"), nums):
            out.append({"label": "Risk zone", "value": f"${_amount(p['threshold'])}"})
    for v in limits["trades"]:
        out.append({"label": "Trade limit", "value": _amount(v)})
    for v in limits["losses"]:
        out.append({"label": "Losing-trade limit", "value": _amount(v)})
    for v in limits["breaks"]:
        unit = "rule break" if v == 1 else "rule breaks"
        out.append({"label": "End the day after", "value": f"{_amount(v)} {unit}"})
    return out


def _with_plan(config: dict, plan: dict) -> dict[str, dict]:
    """The rules of a config or settings line with the values of the day plan over them."""
    rules = {}
    for name, r in (config.get("rules") or {}).items():
        over = plan.get(name)
        if isinstance(r, dict) and isinstance(over, dict):
            r = {**r, "params": {**(r.get("params") or {}), **over}}
        rules[name] = r
    return rules


def _step(steps: list[tuple[float | None, dict]], at: float | None, rules: dict) -> None:
    """The rules in force from PC time `at` on. After new settings the line of the plan comes again
    with its own, earlier time: the two are one change."""
    before = steps[-1][0] if steps else None
    if before is not None:
        at = max(at or before, before)
    if steps and at == before:
        steps.pop()
    steps.append((at, rules))


def rule_steps(rows: Iterable[dict]) -> list[tuple[float | None, dict]]:
    """The rules in force through a day, the values of the day plan over the settings: each step
    with the PC time it began at, the first one None."""
    config: dict = {}
    plan: dict = {}
    steps: list[tuple[float | None, dict]] = []
    for row in rows:
        kind = row.get("type")
        if kind == "config":
            config, plan, steps = row, {}, []  # one config per file; a new one starts over
        elif kind == "settings":
            config, plan = row, {}  # the plan's line follows
        elif kind == "plan" and isinstance(row.get("rules"), dict):
            plan = row["rules"]
        else:
            continue
        if config:
            now = _with_plan(config, plan)
            _step(steps, None if kind == "config" else row.get("recv_ms"), now)
    return steps


def rules_view(rows: Iterable[dict]) -> dict[str, Any]:
    """What the dashboard shows of the settings in the config line: the outcome bands, the trade
    limit of the day, the stop deadline and the usual risk, when the trader set them (D35); the
    plan chips of the session screen (D53)."""
    config: dict = {}
    plan: dict = {}
    marks: list[dict] = []
    sessions: list[dict] = []
    looser: list[dict] = []  # limits loosened during the day (D105)
    since: dict[str, tuple[float | None, Any]] = {}  # a trade's limit -> (its value, from when)
    rows = list(rows)
    steps = rule_steps(rows)
    for row in rows:
        if row.get("type") in ("plan", "settings"):
            looser += [
                {"recv_ms": row.get("recv_ms"), "by": row["type"], "text": loosened_text(c)}
                for c in row.get("loosened") or []
            ]
        if row.get("type") == "config":
            config, plan, marks, sessions, looser, since = row, {}, [], [], [], {}
        elif row.get("type") == "settings":
            config, plan = row, {}  # the plan's line follows
        elif row.get("type") == "marked":
            marks.append({k: v for k, v in row.items() if k != "type"})
        elif row.get("type") == "session":
            sessions.append({k: v for k, v in row.items() if k != "type"})
        elif row.get("type") == "plan" and isinstance(row.get("rules"), dict):
            plan = row["rules"]  # the day plan in force: its values over the config's (stage 10b)
        if row.get("type") in ("config", "settings", "plan"):
            now = _with_plan(config, plan)
            for key, limit in _trade_limits(now).items():
                before, at = since.get(key, (None, None))
                if limit is not None and (before is None or limit < before):
                    # turned on or stricter from here on (D156)
                    at = None if row["type"] == "config" else row.get("recv_ms")
                since[key] = (limit, at)
    rules = _with_plan(config, plan)
    trade = _trade_limits(rules)
    limits = []
    base, closing, minutes = None, False, None
    across = False
    breaks = []
    reentry = None
    for r in rules.values():
        params = r.get("params") or {}
        if not params.get("enabled", True):
            continue
        if r.get("template") == "daily_limit" and params.get("count") == "trades":
            limits.append(params.get("max"))
        elif r.get("template") == "daily_limit" and params.get("count") == "breaks":
            breaks.append(params.get("max"))
        elif r.get("template") == "day_closed":
            closing = True
        elif r.get("template") == "cross_account":
            across = params.get("severity") != "info"
        elif r.get("template") == "fast_reentry" and "dashboard" in params.get("channels", []):
            reentry = params.get("window_sec")
        elif r.get("template") == "session_deadline" and params.get("mode") == "first_fill":
            minutes = params.get("minutes")
        elif r.get("template") == "size_vs_base" and isinstance(
            params.get("base_usd"), int | float
        ):
            base = params["base_usd"] if params["base_usd"] > 0 else None
    nums = (int, float)
    limits = [x for x in limits if isinstance(x, nums)]
    breaks = [x for x in breaks if isinstance(x, nums)]
    lock = config.get("lock") if isinstance(config.get("lock"), dict) else {}
    return {
        "locked": bool(lock.get("enabled", True)),  # the settings lock (D105)
        "outcome": config.get("outcome") if isinstance(config.get("outcome"), dict) else None,
        "trade_limit": min(limits) if limits else None,
        "stop_within_sec": trade["stop_within_sec"],
        "break_limit": min(breaks) if breaks else None,  # rule breaks per day (D99)
        "no_stop_alert_sec": trade["no_stop_alert_sec"],
        "base_risk_usd": base,
        "risk_limit_usd": trade["risk_limit_usd"],  # above it the trade is reported
        # PC time from which each of these three judges, when it was turned on or made stricter
        # during the day (D156)
        "judged_since": {k: at for k, (limit, at) in since.items() if limit and at is not None},
        "cross_account": across,  # a limit on one account is reported on the others too
        "day_closed": closing,  # an entry after "End the day" is reported (stage 10c)
        # how many rules are on: with none there is nothing a mode could hold (D179)
        "on": rules_on((r.get("template"), r.get("params") or {}) for r in rules.values()),
        "watch": watched(steps, bool(marks)),  # when something could be broken (D161)
        # no new entry this soon after a loss, shown beside the time since it (D160)
        "reentry_sec": reentry if isinstance(reentry, nums) else None,
        "session_minutes": minutes if isinstance(minutes, nums) else None,
        "sessions": sessions,  # going on since the day before (D93)
        "loosened": looser,
        "marked": marks[-1] if marks else None,
        "marks": marks,  # why today is marked after yesterday (stage 10c part B), by environment
        "plan": plan_chips(rules),
    }


def _trade_limits(rules: dict[str, dict]) -> dict[str, float | None]:
    """What the rules ask of every single trade: a stop in time, a stop all along, a risk within
    the base times `k`."""
    nums = (int, float)
    found: dict[str, list[float]] = {
        "stop_within_sec": [], "no_stop_alert_sec": [], "risk_limit_usd": []
    }  # fmt: skip
    for r in rules.values():
        p = r.get("params") or {}
        if not p.get("enabled", True):
            continue
        if r.get("template") == "stop_within" and isinstance(p.get("seconds"), nums):
            found["stop_within_sec"].append(p["seconds"])
        elif r.get("template") == "no_stop" and isinstance(p.get("alert_sec"), nums):
            found["no_stop_alert_sec"].append(p["alert_sec"])
        elif r.get("template") == "size_vs_base":
            base, k = p.get("base_usd"), p.get("k")
            if isinstance(base, nums) and isinstance(k, nums) and base > 0:
                found["risk_limit_usd"].append(base * k)
    return {key: min(values) if values else None for key, values in found.items()}


def read_alert_rows(path: Path) -> list[dict] | None:
    """The lines of one day's alert file; None when there is no file (alerts did not run)."""
    try:
        with open_text(path, errors="replace") as fh:
            lines = fh.readlines()
    except FileNotFoundError:
        return None
    rows = []
    for line in lines:
        try:
            row = json.loads(line)
        except ValueError:
            continue  # a line still being written
        if isinstance(row, dict):
            rows.append(row)
    return rows


def read_alert_file(path: Path) -> dict[str, Any] | None:
    """One day's alert file for the dashboard: `feed` plus `rules_view`, or None."""
    rows = read_alert_rows(path)
    return None if rows is None else {"feed": feed(rows), **rules_view(rows)}
