"""The demo of the website (stage H3 parts B and C, D67, D68): a recorded sandbox day replayed live.

The day is a raw log in the package (`demo/`): a copy of the anonymized test fixture of that day.
It is read once and shared. Each open demo has its own clock and its own folder, and nothing else:

- the day starts a minute before its first fill and runs at the real pace; the records received
  before it are given to the rules at once, as `record` replays a day on start;
- a new demo joins that day right after its first loss (D180), shortly before the first alert that
  speaks up. The first request plays the day up to there, step by step as any other stretch, so the
  alerts are those of a day watched from its start. A replay starts at the start of the day;
- every request moves the demo to its time: the records received by then go to the same
  `LiveAlerts` that `record` runs, in steps of `TICK_SEC`, and the timers fire on time;
- the session screen gets the same day view as on the PC, with `demo` added for its banner;
- the presses ("Urge to enter", "I'm back", "End the day"), the day plan and the check-out go to
  the demo's day folder and the rules see them, as on the PC; a replay starts that folder anew,
  with a day plan saved: the numbers of the rules it runs with (D157).

The screens of the PC app work on the demo (part C): the rules, the day plan, the check-out, the
report of the day and the process mode. The rules and the screen settings are kept apart from the
day: a guest's in the demo's folder, gone with it; a signed-in trader's in the account's own folder
(`users/<id>/`), kept for the next demo. Saved rules apply when the day is replayed: a demo has no
money at stake, so the settings lock of the PC does not hold anything back here.

The report is open from the first second (D157): until the replay is over it is the one of the
whole recorded day, by the saved rules, then the one of this replay. The first is made once for
each set of rules and shared (`DayReports`), so it holds nothing of anybody's replay. One address
has at most `REPORTS_PER_MINUTE` made a minute; one that is there already is given at once.

A demo lives while its page asks: one not asked for `LEASE_SEC` is stopped and its folder deleted.
At most `max_demos` run at once, at most `MAX_PER_ADDRESS` of them from one address, and one address
starts at most `STARTS_PER_MINUTE` a minute.
No key, no network: a demo reads the package and writes only below its folders.
"""

from __future__ import annotations

import json
import secrets
import shutil
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import date, timedelta
from importlib import resources
from pathlib import Path
from typing import Any

from .. import __version__
from ..alerts import parse
from ..alerts.editor import current, form_data, mode_now, page_state, read_page, write
from ..alerts.engine import PLAN_META
from ..alerts.live import TICK_SEC, LiveAlerts, read_alert_file, read_alert_rows
from ..alerts.modes import Today, session_sign, today
from ..alerts.params import SettingsError
from ..alerts.settings import Settings
from ..breaks import holds_pause
from ..dashboard import report_html
from ..days import trading_day_start_ms
from ..files import write_whole
from ..presses import KINDS, day_close, press_path, read_presses, record_press, start_presses
from ..rebuild import read_log
from ..report_days import report_days
from ..reports import with_days
from ..view import day_view
from .limits import Limited, Limits
from .store import digest

DEMO_DAY = "2026-12-02"
DEMO_LOG = f"demo/scenario_{DEMO_DAY}.jsonl.gz"  # the test fixture of that day
# a usual risk, so that the plan and the risk limit show one; the other rules are at their defaults
DEMO_RULES = {"rules": {"size_vs_base": {"base_usd": 100}}}
LEAD_MS = 60_000  # the day starts this long before the first fill
AFTER_LOSS_MS = 25_000  # and a new demo joins it this long after the first exit at a loss
STEP_MS = int(TICK_SEC * 1000)
LEASE_SEC = 90  # a background tab asks about once a minute
MAX_DEMOS = 30  # the recorded day is read once and shared; a demo holds its own replay state only
MAX_PER_ADDRESS = 3  # demos open at once from one address: one office may share it
STARTS_PER_MINUTE = 10  # one office may share an address
REPORTS_PER_MINUTE = 10  # made for one address: each is a whole day played through
RULES_FILE = "alerts.toml"
DISPLAY_FILE = "display.json"
REPORTS_KEPT = 32  # sets of rules whose report of the whole day is kept, about 140 KB each
# over the report of the whole day; `app.html` says the same under the list of reports
MARK_AT = '<main class="wrap">'
MARK = (
    '<p id="whole-day" style="margin:0;padding:10px var(--space-casing);font-size:14px;'
    "line-height:1.5;color:var(--dim);background:var(--panel);border-bottom:1px solid var(--line)"
    '"><b style="color:var(--text)">The same recorded day, complete.</b> It goes by the rules as '
    "they are set now. When the replay is over, the report of your own replay is here.</p>"
)


class DemoError(Exception):
    def __init__(
        self,
        message: str,
        status: int,
        retry_after: float | None = None,
        recording: bool | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.status = status
        self.retry_after = retry_after
        self.recording = recording  # said with the answer when it is known (D170)


@dataclass(frozen=True)
class Day:
    """A recorded day, read once: its records and the stretch the demo plays."""

    day: str
    records: list[dict]
    start_ms: int  # PC time (`recv_ms`) the day begins at
    end_ms: int  # PC time of the recorder's stop after that: the demo ends there
    join_ms: int  # PC time a new demo joins it at; the start for a day without a loss
    join_shown_ms: int | None  # the same by the firm's clock, which the screen shows


def load_day() -> Day:
    """The packaged day."""
    with resources.as_file(resources.files("blackbox").joinpath(DEMO_LOG)) as path:
        records = list(read_log(Path(path)))
    return day_from(DEMO_DAY, records)


def _is_fill(rec: dict) -> bool:
    frame = rec.get("frame")
    return rec.get("src") == "account" and isinstance(frame, dict) and frame.get("type") == "fill"


def _is_loss(rec: dict) -> bool:
    """A fill that closes at a loss."""
    return _is_fill(rec) and float(rec["frame"]["fill"].get("realized_pnl") or 0) < 0


def _is_stop(rec: dict) -> bool:
    frame = rec.get("frame")
    return rec.get("src") == "meta" and isinstance(frame, dict) and frame.get("type") == "stop"


def day_from(day: str, records: list[dict]) -> Day:
    first_fill = next((r["recv_ms"] for r in records if _is_fill(r)), records[0]["recv_ms"])
    start = max(records[0]["recv_ms"], first_fill - LEAD_MS)
    end = next(
        (r["recv_ms"] for r in records if r["recv_ms"] > start and _is_stop(r)),
        records[-1]["recv_ms"],
    )
    loss = next((r for r in records if start < r["recv_ms"] < end and _is_loss(r)), None)
    if loss is None:
        return Day(day, records, start, end, start, None)
    wait = min(AFTER_LOSS_MS, end - loss["recv_ms"])
    shown = int(loss["frame"]["fill"]["time"]) + wait
    return Day(day, records, start, end, loss["recv_ms"] + wait, shown)


def demo_rules():
    return parse(DEMO_RULES, "demo")


class DayReports:
    """The report of the whole recorded day for a set of rules: what a replay with them gives when
    nobody touches it. Made at the first request for these rules and shared by every demo."""

    def __init__(self, folder: Path) -> None:
        self.folder = folder  # of the replay that makes one; gone when it is made
        self._made: dict[tuple[str, str], str] = {}  # the last asked for at the end
        self._lock = threading.Lock()  # of `_made`; never held while one is made
        self._making = threading.Lock()  # one is made at a time

    def get(self, day: Day, rules: Settings, count: Callable[[], None] | None = None) -> str:
        """`count` is called before a new one is made and may refuse it with an exception."""
        rules = replace(rules, source=RULES_FILE)  # not the path of the demo it was read from
        key = (day.day, json.dumps(rules.config_record(), sort_keys=True))
        if (html := self._kept(key)) is not None:
            return html
        if count is not None:
            count()  # before the wait: a refused request holds up nobody
        with self._making:
            html = self._kept(key)  # made while this request waited
            if html is None:
                html = self._make(day, rules)
                with self._lock:
                    self._made[key] = html
                    if len(self._made) > REPORTS_KEPT:
                        del self._made[next(iter(self._made))]
        return html

    def _kept(self, key: tuple[str, str]) -> str | None:
        with self._lock:
            html = self._made.pop(key, None)
            if html is not None:
                self._made[key] = html
        return html

    def _make(self, day: Day, rules: Settings) -> str:
        shutil.rmtree(self.folder, ignore_errors=True)
        write(rules, self.folder / RULES_FILE, day.day)
        demo = Demo(day, self.folder, 0.0)
        try:
            return demo.whole_day().replace(MARK_AT, MARK + MARK_AT, 1)
        finally:
            demo.close()


class Demo:
    """One open demo: its clock, its alert loop, its day folder and where its settings are."""

    def __init__(
        self,
        day: Day,
        folder: Path,
        started: float,
        user_id: int | None = None,
        settings_dir: Path | None = None,
        reports: DayReports | None = None,
        join: bool = False,
    ) -> None:
        """`join`: the first request finds the day at `day.join_ms`, not at its start."""
        self.day = day
        self.folder = folder  # the demo's own; deleted when it ends
        self.data = folder / "day"  # the replay's files, started anew at each replay
        self.user_id = user_id
        self.settings_dir = settings_dir or folder  # rules and screen settings
        self.reports = reports or DayReports(folder / "whole")  # shared by the demos of the site
        self.started = started  # monotonic seconds at the start of the replay
        self.seen = started  # the last request, monotonic
        self.lock = threading.Lock()
        self.settings_dir.mkdir(parents=True, exist_ok=True)
        if not self.rules_path.is_file():
            write(demo_rules(), self.rules_path, date.today().isoformat())
        self._begin(started)
        if join:
            self.from_ms = day.join_ms  # played by the first request, not here: see `Demos.start`

    @property
    def signed_in(self) -> bool:
        return self.user_id is not None

    @property
    def rules_path(self) -> Path:
        return self.settings_dir / RULES_FILE

    def _rules(self):
        """The saved rules and the error of the file, without the server's path in it."""
        settings, error = current(self.rules_path)
        if error is not None:
            settings = demo_rules()
            error = error.replace(str(self.rules_path), RULES_FILE)
        return settings, error

    def _begin(self, started: float) -> None:
        self.started = started
        self.from_ms = self.day.start_ms  # the demo's PC time at `started`
        if self.data.exists():
            shutil.rmtree(self.data)
        self.data.mkdir(parents=True)
        self.vnow = self.day.start_ms  # the demo's PC time
        self.next = 0  # index of the first record not yet received
        self.alerts = LiveAlerts(
            self._rules()[0], self.data, status=lambda _line: None, clock=self._clock
        )
        self._first_plan()
        self.alerts.catch_up(self.data / "none.jsonl", self.day.day)  # the alert file, empty
        meta = {"type": PLAN_META, "on": True}  # the demo always offers the day plan (D133)
        self.alerts.on_record({"recv_ms": self.vnow, "src": "meta", "frame": meta})
        self._receive(self.day.start_ms)  # what came before the start, at once
        self.alerts.tick()

    def _first_plan(self) -> None:
        """The day plan a replay begins with (D157): what the plan page saves when nothing on it is
        changed, so every number is the one of the rules this replay runs with."""
        from ..alerts.plan import check, save

        plan, _errors = check(self._ceiling(), {}, None, False, self.alerts.settings.locked)
        save(self.data, plan, self.vnow)

    def _clock(self) -> int:
        return self.vnow

    def _receive(self, upto: int) -> None:
        records = self.day.records
        while self.next < len(records) and records[self.next]["recv_ms"] <= upto:
            self.alerts.on_record(records[self.next])
            self.next += 1

    def advance(self, mono: float) -> None:
        """Move the demo to its time at monotonic `mono`, step by step as `record` would."""
        target = min(self.day.end_ms, self.from_ms + int((mono - self.started) * 1000))
        while self.vnow < target:
            self.vnow = min(target, self.vnow + STEP_MS)
            self._receive(self.vnow)
            self.alerts.tick()

    def _now(self, mono: float) -> None:
        """A request at monotonic `mono`: the demo is alive and at its time. Under the lock."""
        self.seen = mono
        self.advance(mono)

    @property
    def ended(self) -> bool:
        return self.vnow >= self.day.end_ms

    # ---- the session screen

    def view(self, mono: float) -> dict[str, Any]:
        with self.lock:
            self._now(mono)
            return self._view()

    def _view(self) -> dict[str, Any]:
        day = self.day.day
        alerts = read_alert_file(self.data / f"alerts_{day}.jsonl")
        view = day_view(
            self.day.records[: self.next], day, pc_now_ms=self.vnow, alerts=alerts,
            presses=self._presses(alerts), process_mode=self.display()["process_mode"], replay=True,
        )  # fmt: skip
        mode = session_sign(view, self._rules()[0], True, demo=True)
        view["settings"]["mode"] = mode
        return {
            **view,
            "can_close": not self.ended,
            "plan_page": True,  # the day plan and the check-out open from the screen, as in the app
            "demo": {
                "ended": self.ended,
                "signed_in": self.signed_in,
                "start_ms": self.day.start_ms,
                # None for a replay from the start
                "joined_ms": self.day.join_shown_ms if self.from_ms != self.day.start_ms else None,
                "end_ms": self.day.end_ms,
            },
        }

    def _presses(self, alerts: dict[str, Any] | None) -> list[dict[str, Any]] | None:
        path = press_path(self.data, self.day.day)
        presses = read_presses(path)
        if presses is None and any(holds_pause(a) for a in (alerts or {}).get("feed", [])):
            return start_presses(path)  # as on the PC: "I'm back" needs the file
        return presses

    def press(self, kind: str, mono: float) -> None:
        if kind not in KINDS:
            raise DemoError("Unknown press.", 400)
        with self.lock:
            self._now(mono)
            self._running()
            if kind == "close" and day_close(read_presses(press_path(self.data, self.day.day))):
                return  # the first close stays, as on the PC
            record_press(self.data, kind, self.vnow, self._view()["now_ms"])

    def _running(self) -> None:
        if self.ended:
            raise DemoError("The recorded day is over: replay it first.", 400)

    def restart(self, mono: float) -> None:
        with self.lock:
            self.seen = mono
            self.alerts.close()
            self._begin(mono)

    def close(self) -> None:
        with self.lock:
            self.alerts.close()
            shutil.rmtree(self.folder, ignore_errors=True)

    # ---- the app page (part C): what `blackbox app` answers, for the demo

    def display(self) -> dict[str, bool]:
        """The screen settings: the process mode only (the day plan is always on the demo)."""
        try:
            saved = json.loads((self.settings_dir / DISPLAY_FILE).read_text("utf-8"))
        except (OSError, ValueError):
            saved = {}
        mode = saved.get("process_mode") if isinstance(saved, dict) else None
        return {"process_mode": mode if isinstance(mode, bool) else True}

    def set_display(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        mode = body.get("process_mode")
        if set(body) != {"process_mode"} or not isinstance(mode, bool):
            return 400, {"ok": False, "message": "process_mode: true or false"}
        with self.lock:
            write_whole(self.settings_dir / DISPLAY_FILE, json.dumps({"process_mode": mode}))
        return 200, {"ok": True, "message": f"process mode {'on' if mode else 'off'}"}

    @property
    def report_name(self) -> str:
        return f"report_{self.day.day}.html"

    def state(self, mono: float) -> dict[str, Any]:
        """The app page's state, in the shape the PC sends, with `site` for what differs."""
        with self.lock:
            self._now(mono)
            ended = self.ended
        mode = self.display()["process_mode"]
        return {
            "version": __version__,
            "configured": True,
            "problems": [],
            "home": "",
            "protection": "",
            "settings": {
                "env": "sandbox",
                "markets": [],
                "data_dir": "",
                "tg_chat_id": "",
                "tg_second_chat_id": "",
                "tg_name": "",
                "process_mode": mode,
                "day_plan": True,
            },
            "key": {"saved": False, "masked": "", "error": None},
            "telegram": {"saved": False, "masked": "", "error": None},
            "dotenv": None,
            "alerts_file": RULES_FILE,
            "alerts_file_exists": True,
            "recording": {
                "state": "idle" if ended else "recording",
                "since_ms": self.day.start_ms,
                "markets": [],
                "last_exit": None,
            },
            "reports": [self.report_name],
            # until the replay is over the report is the one of the whole day, not of this replay
            "report_days": report_days(self.data, [self.report_name]) if ended else {},
            "console": [],
            "site": {
                "demo": True,
                "signed_in": self.signed_in,
                "day": self.day.day,
                "ended": ended,
                "start_ms": self.day.start_ms,
                "end_ms": self.day.end_ms,
                "now_ms": self.vnow,
            },
        }

    def _so_far(self) -> Today | None:
        """What the replayed day has by now, for the numbers of the plan it has passed."""
        from ..alerts.plan import plan_path, read_plans

        day = self.day.day
        rows, view = read_alert_rows(self.data / f"alerts_{day}.jsonl"), self._view()
        if rows is None or view["now_ms"] is None:
            return None
        plans = read_plans(plan_path(self.data, day))
        return today(view, rows, plans[-1] if plans else None, bool(self._close()), view["now_ms"])

    def rules_state(self) -> dict[str, Any]:
        settings, error = self._rules()
        next_day = date.fromisoformat(self.day.day) + timedelta(days=1)
        return {
            **page_state(settings, error, None),
            "defaults": form_data(demo_rules()),
            "file": RULES_FILE,
            "exists": True,
            "error": error,
            "day": self.day.day,
            "next_day": next_day.isoformat(),
            "next_start_ms": trading_day_start_ms(next_day),
            "recording": False,
            "site": True,
        }

    def rules_action(self, save: bool, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        try:
            new, preview = read_page(body, self._rules()[0], None, site=True)
        except SettingsError as exc:
            return 400, {"ok": False, "message": str(exc)}
        answer: dict[str, Any] = {"ok": True, "preview": preview}
        if not save:
            return 200, answer
        with self.lock:
            try:
                write(new, self.rules_path, date.today().isoformat())
            except (SettingsError, OSError):
                return 500, {"ok": False, "message": "Not saved: try again."}
        answer["message"] = preview["saved"]
        return 200, answer

    def _ceiling(self):
        """The rules the replay runs with: the plan may match them or be stricter."""
        return [s for s in self.alerts.settings.rules if s.settings["enabled"]]

    def _first_entry_ms(self) -> int | None:
        return next((r["recv_ms"] for r in self.day.records[: self.next] if _is_fill(r)), None)

    def plan_state(self, mono: float) -> dict[str, Any]:
        from ..alerts.plan import page_state, plan_path

        with self.lock:
            self._now(mono)
            day, path = date.fromisoformat(self.day.day), plan_path(self.data, self.day.day)
            first_ms, locked = self._first_entry_ms(), self.alerts.settings.locked
            return {
                **page_state(
                    self._ceiling(),
                    locked,
                    day,
                    path,
                    None,
                    first_ms,
                    self._close(),
                    self._so_far(),
                ),
                "mode": mode_now(self._rules()[0], None, demo=True),
                "enabled": True,
                "last_note": None,
                "marked": None,
                "error": None,
                "recording": not self.ended,
                "now_ms": self.vnow,
                "site": True,
            }

    def _close(self) -> dict[str, Any] | None:
        return day_close(read_presses(press_path(self.data, self.day.day)))

    def plan_save(self, body: dict[str, Any], mono: float) -> tuple[int, dict[str, Any]]:
        from ..alerts.plan import check, plan_path, read_plans, save

        with self.lock:
            self._now(mono)
            self._running()
            if self._close():
                return 409, {"ok": False, "message": "The day is ended."}
            versions = read_plans(plan_path(self.data, self.day.day))
            latest = versions[-1] if versions else None
            entered = self._first_entry_ms() is not None
            locked = self.alerts.settings.locked
            plan, errors = check(self._ceiling(), body, latest, entered, locked)
            if errors:
                return 400, {"ok": False, "message": "; ".join(errors)}
            save(self.data, plan, self.vnow)
        return 200, {"ok": True, "message": "Day plan saved. It applies within a second."}

    def plan_no_session(self, body: dict[str, Any], mono: float) -> tuple[int, dict[str, Any]]:
        from ..alerts.plan import check_state, save_no_session

        state, errors = check_state(body.get("state"))
        if errors:
            return 400, {"ok": False, "message": "; ".join(errors)}
        with self.lock:
            self._now(mono)
            self._running()
            save_no_session(self.data, self.vnow, state)
            at = self.vnow
        return 200, {"ok": True, "message": "No session today, noted.", "at_ms": at}

    def _checkout_day(self, raw: Any) -> str:
        if raw in (None, "", self.day.day):
            return self.day.day
        raise DemoError("No recording for this day.", 404)

    def checkout_state(self, raw_day: Any, mono: float) -> tuple[int, dict[str, Any]]:
        from ..checkout import checkout_path, day_facts, read_checkout

        day = self._checkout_day(raw_day)
        with self.lock:
            self._now(mono)
            view = self._view()
            return 200, {
                "ok": True,
                "day": day,
                "weekday": date.fromisoformat(day).strftime("%a"),
                "today": True,
                "recording": not self.ended,
                **day_facts([view]),
                "saved": read_checkout(checkout_path(self.data, day)),
                "report": self.report_name if self.ended else None,  # of this replay
                "now_ms": self.vnow,
                "site": True,
            }

    def checkout_save(self, body: dict[str, Any], mono: float) -> tuple[int, dict[str, Any]]:
        from ..checkout import check, save

        day = self._checkout_day(body.get("day"))
        answers, errors = check(body)
        if errors:
            return 400, {"ok": False, "message": "; ".join(errors)}
        with self.lock:
            self._now(mono)
            row = save(self.data, day, answers, self.vnow)
        return 200, {"ok": True, "message": "Check-out saved.", "at_ms": row["recv_ms"]}

    def report(self, name: str, mono: float, count: Callable[[], None] | None = None) -> str | None:
        """The report page of the day: of this replay once it is over, as `record` writes it at its
        stop, and until then of the whole recorded day, by the saved rules (D157). `count`: see
        `DayReports.get`."""
        with self.lock:
            self._now(mono)
            if name != self.report_name:
                return None
            if self.ended:
                return self._report()
            day, rules = self.day, self._rules()[0]
        return self.reports.get(day, rules, count)

    def _report(self) -> str:
        day, path = self.day.day, self.data / f"alerts_{self.day.day}.jsonl"
        presses = self._presses(read_alert_file(path))
        records = self.day.records[: self.next]
        html = report_html(records, self.data, day, read_alert_rows(path), presses)
        return with_days(html, self.report_name, [self.report_name], all_reports=False)

    def whole_day(self) -> str:
        """The report of the replay played to its end at once."""
        with self.lock:
            self.advance(self.started + (self.day.end_ms - self.day.start_ms) / 1000 + 1)
            return self._report()


class Demos:
    """The open demos of the site, by the hash of their cookie token."""

    def __init__(
        self,
        home: Path,
        day: Day | None = None,
        max_demos: int = MAX_DEMOS,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.root = home / "demo"
        self.users = home / "users"  # each signed-in trader's rules and screen settings
        self.reports = DayReports(self.root / "whole-day")
        self._day = day
        self.max_demos = max_demos
        self.clock = clock
        self.limits = Limits(clock)
        self._open: dict[str, Demo] = {}
        self._address: dict[str, str] = {}  # the address that started each open demo
        self._lock = threading.Lock()
        shutil.rmtree(self.root, ignore_errors=True)  # folders left by a stopped site

    @property
    def day(self) -> Day:
        if self._day is None:
            self._day = load_day()
        return self._day

    def sweep(self) -> None:
        """Stop the demos whose page has not asked for `LEASE_SEC`."""
        now = self.clock()
        with self._lock:
            gone = [key for key, d in self._open.items() if now - d.seen > LEASE_SEC]
            done = [self._open.pop(key) for key in gone]
            for key in gone:
                self._address.pop(key, None)
        for demo in done:
            demo.close()

    def find(self, token: str | None, user_id: int | None = None) -> Demo | None:
        """The demo of this cookie, when it belongs to the same trader (or guest) as the request:
        after a sign-in or a sign-out the next request starts a demo of its own."""
        self.sweep()
        if not token:
            return None
        with self._lock:
            demo = self._open.get(digest(token))
        return demo if demo is not None and demo.user_id == user_id else None

    def start(self, ip: str, user_id: int | None = None) -> tuple[str, Demo]:
        """A new demo and its cookie token; DemoError when the site is full or the address busy."""
        self.sweep()
        day = self.day  # read outside the lock: the first time takes a moment
        try:
            self.limits.hit(f"demo:{ip}", STARTS_PER_MINUTE, 60)
        except Limited as exc:
            raise DemoError("Too many demos started from here. Try again in a minute.", 429,
                            exc.retry_after) from None  # fmt: skip
        token = secrets.token_urlsafe(24)
        key = digest(token)
        settings = None if user_id is None else self.users / str(int(user_id))
        with self._lock:
            if sum(1 for a in self._address.values() if a == ip) >= MAX_PER_ADDRESS:
                raise DemoError("Too many demos open from here. Close one or try again soon.",
                                429, LEASE_SEC)  # fmt: skip
            if len(self._open) >= self.max_demos:
                raise DemoError("The demo is full right now. Try again in a minute.", 503, 60)
            # the stretch before it joins is played by its first request, under its own lock only
            demo = Demo(
                day, self.root / key[:32], self.clock(), user_id, settings, self.reports, join=True
            )
            self._open[key] = demo
            self._address[key] = ip
        return token, demo

    def count_report(self, ip: str) -> None:
        """A report is about to be made for this address; DemoError when it asked for too many."""
        try:
            self.limits.hit(f"report:{ip}", REPORTS_PER_MINUTE, 60)
        except Limited as exc:
            raise DemoError("Too many reports with new rules from here. Try again in a minute.",
                            429, exc.retry_after) from None  # fmt: skip

    def count(self) -> int:
        with self._lock:
            return len(self._open)

    def close(self) -> None:
        with self._lock:
            done = list(self._open.values())
            self._open.clear()
            self._address.clear()
        for demo in done:
            demo.close()
