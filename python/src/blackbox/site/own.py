"""A trader's own screens on the website (stage H4 part C1, D75): the app of the PC under `/my/`,
on the recording of the trader's own worker.

The website only reads the trader's folder (`traders/<id>/`): the raw log, the alerts, the day
files, the reports, and the day view the worker writes while a page is open (`companion.py`).
What the trader does (a press, a plan, a check-out, the rules, the process mode) is checked here
as on the PC, then handed to the worker through `inputs/<id>/` (`inbox.py`): the worker writes it
into the folder with the same functions the PC uses.

The trader always comes from the web session, never from the request: every method works on the
folders of the one trader the `Own` was made for.
"""

from __future__ import annotations

import json
import re
import time
from collections import Counter
from collections.abc import Callable
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from .. import __version__
from ..alerts import first, parse
from ..alerts.editor import (
    dumps,
    form_data,
    lock_records,
    mode_now,
    page_state,
    read_page,
    silent_sounds,
    sound_data,
    with_sound,
)
from ..alerts.live import read_alert_rows
from ..alerts.lock import traded
from ..alerts.modes import Today, not_read, session_sign, today
from ..alerts.params import SettingsError
from ..alerts.plan import asked
from ..dashboard import mute_body
from ..days import trading_day, trading_day_start_ms
from ..files import is_file, read_text
from ..inbox import (
    DISPLAY_FILE,
    RULES_FILE,
    VIEW_FILE,
    InputError,
    pending,
    put,
    wait_applied,
    waits,
    watch,
)
from ..logfiles import log_file
from ..presses import KINDS, press_path, read_presses
from ..report_days import day_marks, idle, report_days
from ..reports import REPORT_NAME, REPORTS_SHOWN, report_names, with_days
from .demo import DemoError

DAY_NAME = re.compile(r"\d{4}-\d{2}-\d{2}")
VIEW_FRESH_MS = 10_000  # an older view means the worker is not writing it
APPLY_WAIT_S = 3.0  # an answer waits this long for the worker to apply an input
LIVE_MS = 5_000  # a view older than this may miss a trade: the worker writes one every 2 s
QUEUE_MAX = 100  # inputs waiting for a worker that is down
REPORT_LATE_MS = 3_600_000  # the last of a full server is written about 20 minutes after midnight
NO_KEY = "Connect a read-only API key in Settings: recording starts with it."


def _prices_of(markets: list[str]) -> str:
    """The prices a session records: its markets, and those traded on the day (D125)."""
    names = ", ".join(m.split(":", 1)[1] for m in markets)
    return f"{names}, and the markets you trade" if names else "the markets you trade"


def _entered(view: dict[str, Any]) -> bool:
    """Whether the day has an entry of its own: a trade held over midnight is none (D166)."""
    return any(not t.get("carried") for t in view.get("trades") or [])


class Own:
    """The screens of one signed-in trader. `recording`: what the supervisor says of the trader's
    worker, {"state": ...} or None when it does not answer."""

    def __init__(
        self,
        user_id: int,
        folder: Path,
        inputs: Path,
        recording: Callable[[], dict[str, Any] | None],
        key_env: Callable[[], str | None],
        clock: Callable[[], float] = time.time,
        key_info: Callable[[], dict[str, Any] | None] = lambda: None,
        wait: float = APPLY_WAIT_S,
    ) -> None:
        self.user_id = user_id
        self.folder = Path(folder)
        self.inputs = Path(inputs)
        self.recording = recording
        self.key_env = key_env
        self.key_info = key_info  # the key's environment, mask and date, never the key
        self.clock = clock
        self.wait = wait

    def __repr__(self) -> str:
        return f"Own(user_id={self.user_id})"

    # ---- helpers

    def has_key(self) -> bool:
        return self.key_env() is not None

    def _now_ms(self) -> int:
        return int(self.clock() * 1000)

    def _today(self) -> date:
        return trading_day(self._now_ms())

    def _log(self, day: date | str) -> Path:
        return log_file(self.folder, day)

    def _hand(self, item: dict[str, Any]) -> bool:
        """Queue an input for the worker; True once applied, False while it waits."""
        if not self.has_key():
            raise DemoError(NO_KEY, 409)
        if len(pending(self.inputs)) >= QUEUE_MAX:
            raise DemoError("The recorder is not taking inputs now. Try again later.", 503)
        try:
            path = put(self.inputs, item)
        except InputError as exc:
            raise DemoError(str(exc).capitalize() + ".", 400) from None
        return wait_applied(path, self.wait)

    @staticmethod
    def _later(done: bool, message: str) -> str:
        if done:
            return message
        return message + " The recorder is not running now: it is applied when it starts."

    def _read_view(self) -> dict[str, Any] | None:
        try:
            view = json.loads(read_text(self.folder / VIEW_FILE))
        except (OSError, ValueError):
            return None
        if not isinstance(view, dict) or not isinstance(view.get("written_ms"), int):
            return None
        return view

    def _fresh_view(self) -> dict[str, Any] | None:
        view = self._read_view()
        if view is None or self._now_ms() - view["written_ms"] > VIEW_FRESH_MS:
            return None
        return view

    def _running(self) -> bool:
        found = self.recording()
        return found is not None and found.get("state") == "running"

    def _close(self) -> dict[str, Any] | None:
        """What ended today for the key in use: the trader's press or a limit."""
        from ..presses import day_close, presses_in

        path = press_path(self.folder, self._today().isoformat())
        return day_close(presses_in(read_presses(path), self.key_env()))

    def _session(self) -> dict[str, Any]:
        """Today's session (stage H4 part C3, D76): on from "Start session" until "End the day"."""
        from ..session_markets import session_now

        day, close = self._today().isoformat(), self._close()
        on, markets, started = session_now(self.folder, day, close["recv_ms"] if close else None)
        return {
            "on": on,
            "closed": close is not None,
            "closed_ms": close["recv_ms"] if close else None,
            "markets": markets,
            "started_ms": started,
        }

    def _market_choices(self) -> list[dict[str, Any]]:
        """The markets the page offers, in its order (D144); `recent`: chosen for a last session."""
        from ..session_markets import offered_markets, recent_markets

        recent = recent_markets(self.folder)
        return [
            {
                "market": m["market"],
                "symbol": m.get("symbol"),
                "provider": m.get("provider"),
                "recent": m["market"] in recent,
            }
            for m in offered_markets(self.folder)
        ]

    # ---- the session screen

    def view(self) -> dict[str, Any]:
        """The day view the worker wrote; asking for it keeps the worker writing it."""
        watch(self.inputs)
        view = self._fresh_view()
        if view is None:
            if not self.has_key():
                raise DemoError(NO_KEY, 503, recording=False)
            raise DemoError(
                "Reading today's recording: the first time each day it takes a moment.",
                503,
                recording=self._running(),
            )
        view.pop("written_ms", None)
        if (view.get("rules") or {}).get("on"):
            known = bool(view["trades"]) or traded(self._log(self._today()))
            view["settings"]["mode"] = session_sign(view, self._rules()[0], known)
        return {
            **view,
            "plan_page": True,
            "own": True,
            "prices": self._day_so_far(view),
            "plan_first": self.plan_first(view),
            "choose": self.choose(),
        }

    def _day_so_far(self, view: dict[str, Any]) -> dict[str, Any]:
        """The session, and what the advice under the header needs (D166): whether the day has a
        plan and an entry, and whether a plan or a session of the day before ended with it."""
        from ..alerts.plan import plan_path, read_plans
        from ..session_markets import session_now

        today = self._today()
        before = (today - timedelta(days=1)).isoformat()
        return {
            **self._session(),
            "planned": bool(read_plans(plan_path(self.folder, today.isoformat()))),
            "entered": _entered(view),
            "day_start_ms": trading_day_start_ms(today),
            "before": {
                "plan": bool(read_plans(plan_path(self.folder, before))),
                "session": session_now(self.folder, before, None)[2] is not None,
            },
        }

    def press(self, kind: str) -> None:
        if kind not in KINDS:
            raise DemoError("Unknown press.", 400)
        now = self._now_ms()
        view = self._fresh_view()
        server = None
        if view is not None and isinstance(view.get("now_ms"), (int, float)):
            server = float(view["now_ms"]) + now - view["written_ms"]  # what the screen shows
        done = self._hand({"kind": "press", "press": kind, "server_ms": server, "recv_ms": now})
        if done:  # the next view shows the press
            deadline = time.monotonic() + self.wait
            while time.monotonic() < deadline:
                seen = self._read_view()
                if seen is None or seen["written_ms"] >= now:
                    break
                time.sleep(0.05)

    # ---- the app page

    def _displayed(self) -> dict[str, Any]:
        try:
            saved = json.loads(read_text(self.folder / DISPLAY_FILE))
        except (OSError, ValueError):
            return {}
        return saved if isinstance(saved, dict) else {}

    def display(self) -> dict[str, bool]:
        """`day_plan` goes by the rules until the trader sets the switch (D187)."""
        saved = self._displayed()
        plan = saved.get("day_plan")
        return {
            "process_mode": saved.get("process_mode") is not False,
            "day_plan": plan if isinstance(plan, bool) else asked(self._rules()[0].rules),
            "hide_accounts": saved.get("hide_accounts") is True,
        }

    def set_display(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        names = {
            "process_mode": "process mode",
            "day_plan": "day plan first",
            "hide_accounts": "hide account numbers",
        }
        if len(body) != 1 or not all(k in names and isinstance(v, bool) for k, v in body.items()):
            return 400, {"ok": False, "message": f"{' or '.join(names)}: true or false"}
        ((key, on),) = body.items()
        done = self._hand({"kind": "display", key: on, "recv_ms": self._now_ms()})
        return 200, {
            "ok": True,
            "message": self._later(done, f"{names[key]} {'on' if on else 'off'}"),
        }

    def plan_first(self, view: dict[str, Any] | None = None) -> bool:
        """Whether the day plan is offered before the screens (D79): the setting is on and the
        trading day has no plan, no "No session today", no session and no entry yet. Not on the day
        of the first rules, whose numbers were just given, unless the trader turned it on (D187).
        `view`: the worker's day view, for the entries; without it, the last one written, if of
        today."""
        from ..alerts.plan import no_session_ms, plan_path, read_plans

        if not self.display()["day_plan"]:
            return False
        if self._displayed().get("day_plan") is not True and first.chosen_on(
            self.folder, self._today()
        ):
            return False
        day = self._today().isoformat()
        path = plan_path(self.folder, day)
        if read_plans(path) or no_session_ms(path) is not None:
            return False
        session = self._session()
        if session["on"] or session["closed"]:
            return False
        view = view if view is not None else self._read_view()
        if view is not None and view.get("day") == day:
            # a day with an entry has a session already; an open position is never kept waiting
            return not (_entered(view) or view.get("positions"))
        return True

    def reports(self) -> list[str]:
        return report_names(self.folder)

    def report_days(self, names: list[str]) -> dict[str, Any]:
        """What each of these days had, for the list of the reports (D173)."""
        return report_days(self.folder, names, self._today().isoformat())

    def report_due(self, found: dict[str, Any] | None) -> dict[str, Any] | None:
        """The last finished day whose report the worker still has to write: its log is plain until
        the day is closed. `late`: it should be there by now; a day that could not be closed is
        tried again after the next midnight. `found`: the worker's state."""
        if (found or {}).get("state") not in ("running", "starting", "waiting"):
            return None  # nobody writes it now
        today = self._today()
        logs = {p.name for p in self.folder.glob("events_*.jsonl")}
        for back in range(1, 8):
            day = today - timedelta(days=back)
            if f"events_{day}.jsonl" not in logs:
                continue
            if is_file(self.folder / f"report_{day}.html"):
                return None
            since = max(trading_day_start_ms(today), found.get("since_ms") or 0)
            return {
                "day": day.isoformat(),
                "weekday": day.strftime("%a"),
                "late": self._now_ms() - since > REPORT_LATE_MS,
            }
        return None

    def state(self) -> dict[str, Any]:
        """The app page's state, in the shape the PC sends, with `site` for what differs."""
        reports = self.reports()
        found = self.recording()
        env = self.key_env()
        key = env is not None
        worker = (found or {}).get("state") if key else "none"
        display = self.display()
        return {
            "version": __version__,
            "configured": True,
            "problems": [],
            "home": "",
            "protection": "",
            "settings": {
                "env": env or "",
                "markets": [],
                "data_dir": "",
                "tg_chat_id": "",
                "tg_second_chat_id": "",
                "tg_name": "",
                "process_mode": display["process_mode"],
                "day_plan": display["day_plan"],
                "hide_accounts": display["hide_accounts"],
            },
            "key": {"saved": key, "masked": "", "error": None},
            "telegram": {"saved": False, "masked": "", "error": None},
            "dotenv": None,
            "alerts_file": RULES_FILE,
            "alerts_file_exists": True,
            "recording": {
                "state": "recording" if worker == "running" else "idle",
                "since_ms": (found or {}).get("since_ms"),
                "markets": [],
                "last_exit": None,
            },
            "reports": reports[:REPORTS_SHOWN],
            "reports_all": len(reports),
            "report_days": self.report_days(reports[:REPORTS_SHOWN]),
            "console": [],
            "site": {
                "own": True,
                "signed_in": True,
                "day": self._today().isoformat(),
                "key": key,
                "worker": worker if found is not None or not key else "unknown",
                "plan_first": key and self.plan_first(),
                "first_rules": self.first_rules(),
                "choose": self.choose(),
                "today": self.today_state() if key else None,
                "report_due": self.report_due(found) if key else None,
                "key_info": self.key_info() if key else None,
            },
        }

    def today_state(self) -> dict[str, Any]:
        """The overview's card of the trading day (D88): the plan, the session, the alerts and the
        check-out, and the last earlier day with a trade when its check-out is still empty. The
        session and the alerts are those of the key in use; `others` has the other environment of
        the day (D117), once it has an alert or was closed."""
        from ..alerts.live import read_alert_rows
        from ..alerts.plan import no_session_ms, plan_path, read_plans
        from ..checkout import checkout_path, read_checkout

        day = self._today()
        name = day.isoformat()
        versions = read_plans(plan_path(self.folder, name))
        session = self._session()
        lines = read_alert_rows(self.folder / f"alerts_{name}.jsonl")
        ran, rows = lines is not None, lines or []
        presses = read_presses(press_path(self.folder, name)) or []
        env = self.key_env() or ""
        found = {r.get("env") for r in rows if r.get("type") == "alert"}
        others = sorted((found | {p.get("env") for p in presses}) - {env, "", None})
        saved = read_checkout(checkout_path(self.folder, name))
        open_day = None
        for back in range(1, 8):  # a weekend or a holiday between: the last day with a trade
            prior = (day - timedelta(days=back)).isoformat()
            if is_file(self._log(prior)):
                marks = day_marks(self.folder, prior)
                if not marks["checkout"] and idle(marks):
                    continue  # nothing to check out (D173)
                if not marks["checkout"]:
                    open_day = {"day": prior, "weekday": date.fromisoformat(prior).strftime("%a")}
                break
        return {
            "day": name,
            "weekday": day.strftime("%a"),
            "plan_ms": versions[-1]["recv_ms"] if versions else None,
            "no_session_ms": no_session_ms(plan_path(self.folder, name)),
            "session": session,
            "alerts_ran": ran,  # false: "None" would say that nothing was wrong
            **self._env_day(rows, presses, env),
            "others": [self._env_day(rows, presses, e) for e in others],
            "checkout_ms": saved["recv_ms"] if saved else None,
            "open_checkout": open_day,
        }

    @staticmethod
    def _env_day(rows: list[dict], presses: list[dict], env: str) -> dict[str, Any]:
        """One environment of the day: its close and its alerts, counted as the session screen
        lists them, where the close is a line too."""
        from ..accounts import ENV_NAMES
        from ..alerts.live import feed
        from ..presses import day_close, presses_in
        from ..session import alert_rows

        mine = [r for r in rows if r.get("type") != "alert" or r.get("env", env) == env]
        shown = alert_rows(feed(mine))
        close = day_close(presses_in(presses, env))
        return {
            "env": ENV_NAMES.get(env, env.capitalize()),
            "alerts": len(shown) + (close is not None),
            "levels": dict(Counter(a["level"] for a in shown)),
            "closed_ms": close["recv_ms"] if close else None,
        }

    # ---- rules, under the settings lock as on the PC: the worker applies them at once

    def _rules(self):
        path = self.folder / RULES_FILE
        settings, error = first.current(path)
        if error is not None:
            error = error.replace(str(path), RULES_FILE)
        return settings, error

    def _rules_day(self):
        day = self._today()
        return day, day + timedelta(days=1), self._log(day)

    def _choosing(self) -> Path | None:
        """The folder of the first rules while they can still be chosen (D140): with a key, and not
        while a choice waits for the worker."""
        waiting = waits(self.inputs, "first_rules") or waits(self.inputs, "rules")
        return self.folder if self.has_key() and not waiting else None

    def choose(self) -> bool:
        """Whether the first question waits for its answer (D187)."""
        folder = self._choosing()
        if folder is None:
            return False
        settings, error = self._rules()
        return error is None and first.due(folder, settings)

    def first_rules(self) -> bool:
        """Whether the home page leads to it: before the first trade only, since a trader in a trade
        is never kept waiting. After it the question waits as a card."""
        return self.choose() and not traded(self._log(self._today()))

    def _today_view(self, wait: bool) -> dict[str, Any] | None:
        """The day view for a page that asks what the day has. Asking makes the worker write it, as
        the session screen does; wait: until it is of now. None: the recorder runs, and its last
        view may miss a trade."""
        watch(self.inputs)
        day, deadline = self._today().isoformat(), time.monotonic() + (self.wait if wait else 0)
        while True:
            view = self._read_view()
            if view is not None and (view.get("day") != day or not view.get("now_ms")):
                view = None
            if view is not None and self._now_ms() - view["written_ms"] <= LIVE_MS:
                return view
            if not self._running():
                return view  # nothing is added to the day
            if time.monotonic() >= deadline:
                return None
            time.sleep(0.05)

    def _today_so_far(self, wait: bool = True) -> Today | None:
        """What today has so far, from the worker's view, the alert file and the plan. Without a
        view or alerts nothing is known of the day (D179)."""
        from ..alerts.plan import plan_path, read_plans

        day = self._today().isoformat()
        rows = read_alert_rows(self.folder / f"alerts_{day}.jsonl")
        view = None if rows is None else self._today_view(wait)
        if view is None:
            return None
        plans = read_plans(plan_path(self.folder, day))
        now = view["now_ms"] + self._now_ms() - view["written_ms"]
        return today(view, rows, plans[-1] if plans else None, self._close() is not None, now)

    def rules_state(self) -> dict[str, Any]:
        settings, error = self._rules()
        day, next_day, log = self._rules_day()
        return {
            **page_state(
                settings,
                error,
                log,
                self._choosing(),
                site=True,
                day=self._today_so_far(wait=False),
            ),
            "defaults": form_data(parse({}, "defaults")),
            "file": RULES_FILE,
            "exists": is_file(self.folder / RULES_FILE) and not first.offered(self.folder),
            "error": error,
            "day": day.isoformat(),
            "next_day": next_day.isoformat(),
            "next_start_ms": trading_day_start_ms(next_day),
            "own": True,
            "now_ms": self._now_ms(),
            "recording": False,  # saved rules apply at once: nothing waits for a restart
        }

    def rules_action(self, save: bool, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        choice = body.get("first") is True  # the first question, answered once (D187)
        if save and choice and not self.choose():
            return 409, {"ok": False, "chosen": True, "message": first.CHOSEN}
        day, next_day, log = self._rules_day()
        try:
            so_far = self._today_so_far()
            new, preview = read_page(body, self._rules()[0], log, site=True, day=so_far)
            if so_far is None and not preview["first"] and self._running():
                preview["notes"] += not_read(preview["edits"], new)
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
        text = dumps(new, date.today().isoformat())
        done = self._hand({"kind": "rules", "toml": text, "recv_ms": self._now_ms()})
        if answers is not None or first.offered(self.folder):
            answers = answers or {}
            self._hand({"kind": "first_rules", "answers": answers, "recv_ms": self._now_ms()})
        answer["applied"] = done
        answer["message"] = self._later(done, preview["saved"] or "Saved to your account.")
        return 200, answer

    def rules_none(self) -> tuple[int, dict[str, Any]]:
        """ "Just record": the first question answered with no rule (D187). It is written out, so
        nothing turns a rule on later but the trader."""
        if not self.choose():
            return 409, {"ok": False, "chosen": True, "message": first.CHOSEN}
        text = dumps(first.none(self._rules()[0]), date.today().isoformat())
        done = self._hand({"kind": "rules", "toml": text, "recv_ms": self._now_ms()})
        self._hand({"kind": "first_rules", "answers": {}, "recv_ms": self._now_ms()})
        return 200, {"ok": True, "applied": done, "message": self._later(done, "")}

    # ---- sounds (D134): no rules, so nothing is held or replayed

    def sounds_state(self) -> dict[str, Any]:
        settings, error = self._rules()
        return {
            "values": sound_data(settings, files=False),
            **({} if error else silent_sounds(settings, self._rules_day()[2])),
            "error": error,
            "available": True,
        }

    def sounds_save(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        existing, error = self._rules()
        if error is not None:
            return 409, {"ok": False, "message": error}
        try:
            new = with_sound(existing, body, files=False)
        except SettingsError as exc:
            return 400, {"ok": False, "message": str(exc)}
        done = self._hand({"kind": "sounds", "values": body, "recv_ms": self._now_ms()})
        message = "" if done else self._later(done, "Saved.")
        return 200, {"ok": True, "message": message, "values": sound_data(new, files=False)}

    def mute(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        given = mute_body(body)
        if given is None:
            return 400, {"ok": False, "message": "unknown sound"}
        done = self._hand(
            {"kind": "mute", "id": given[0], "on": given[1], "recv_ms": self._now_ms()}
        )
        return (200 if done else 503), {"ok": done, "message": ""}

    # ---- day plan

    def _ceiling(self):
        from ..alerts.lock import in_force, last_lock

        settings, error = self._rules()
        log = self._log(self._today())
        settings, _, _ = in_force(settings, last_lock(lock_records(log)), log)
        return [s for s in settings.rules if s.settings["enabled"]], settings.locked, error

    def plan_state(self) -> dict[str, Any]:
        from ..alerts.plan import first_entry_ms, last_plan, page_state, plan_path
        from ..checkout import last_note
        from ..session_markets import MAX_MARKETS, last_markets, volumes_read_ms

        ceiling, locked, error = self._ceiling()
        session = self._session()
        day = self._today()
        path = plan_path(self.folder, day.isoformat())
        first_ms, last = first_entry_ms(self._log(day)), last_plan(self.folder, day)
        close, so_far = self._close(), self._today_so_far(wait=first_ms is not None)
        return {
            **page_state(ceiling, locked, day, path, last, first_ms, close, so_far),
            "mode": mode_now(self._rules()[0], self._log(day), site=True),
            "enabled": True,
            "last_note": last_note(self.folder, day),
            "marked": self._marked(ceiling, day),
            "error": error,
            # the recorder runs by itself; "Start" here starts the session and its prices (D76)
            "recording": session["on"],
            "rec": self._running(),  # REC in the casing: the recorder, as on every other page
            "markets": {
                "choices": self._market_choices(),
                "volumes": volumes_read_ms(self.folder) is not None,  # false: the list is by name
                "chosen": session["markets"] if session["on"] else last_markets(self.folder),
                "max": MAX_MARKETS,
            },
            "plan_first": self.plan_first(),  # the account page leads with "Plan today" (D79)
            "now_ms": self._now_ms(),  # the trading day turns by this clock, not by the device's
        }

    def _marked(self, ceiling, day: date) -> dict[str, Any] | None:
        from ..marked import RULE, consequence, mark, reason

        rule = next((s.settings for s in ceiling if s.name == RULE), None)
        env = self.key_env() or ""
        found = mark(self.folder, day.isoformat(), rule["violations"], env) if rule else None
        if found is None:
            return None
        return {**found, "reason": reason(found), "consequence": consequence(rule["action"])}

    def plan_save(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        from ..alerts.plan import check, first_entry_ms, plan_path, read_plans

        ceiling, locked, _ = self._ceiling()
        day = self._today()
        versions = read_plans(plan_path(self.folder, day.isoformat()))
        latest = versions[-1] if versions else None
        entered = first_entry_ms(self._log(day)) is not None
        session = self._session()
        if session["closed"]:
            return 409, {"ok": False, "message": "The day is ended."}
        plan, errors = check(ceiling, body, latest, entered, locked)
        # "Start session" (D76); a second start changes nothing. While the session is on, its
        # markets change with the plan when they are posted with it (D145)
        start = body.get("record") is True and not session["on"]
        change = session["on"] and "markets" in body and body.get("record") is not True
        markets = self._check_markets(body, errors) if start or change else []
        if errors:
            return 400, {"ok": False, "message": "; ".join(errors)}
        now = self._now_ms()
        done = self._hand({"kind": "plan", "plan": plan, "recv_ms": now})
        if change:
            done = self._hand({"kind": "session", "markets": markets, "recv_ms": now}) and done
        if not start:
            answer = {"ok": True, "message": self._later(done, "Day plan saved.")}
            return 200, answer | {"applied": done, "at_ms": now}
        done = self._hand({"kind": "session", "markets": markets, "recv_ms": now}) and done
        prices = _prices_of(markets)
        return 200, {
            "ok": True,
            "message": self._later(done, f"Session started. Prices: {prices}."),
            "applied": done,
            "at_ms": now,
        }

    def _check_markets(self, body: dict[str, Any], errors: list[str]) -> list[str]:
        from ..session_markets import check_markets

        try:
            markets = check_markets(body.get("markets", []))
        except ValueError as exc:
            errors.append(f"markets: {exc}")
            return []
        offered = {m["market"] for m in self._market_choices()}
        unknown = [m for m in markets if m not in offered]
        if unknown:
            errors.append(f"markets: not in the firm's list: {', '.join(unknown)}")
        return markets

    def plan_markets(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        """The markets of a session that is on, changed: a new start line replaces them (D76)."""
        session = self._session()
        if not session["on"]:
            why = "The day is ended." if session["closed"] else "Start the session first."
            return 409, {"ok": False, "message": why}
        errors: list[str] = []
        markets = self._check_markets(body, errors)
        if errors:
            return 400, {"ok": False, "message": "; ".join(errors)}
        done = self._hand({"kind": "session", "markets": markets, "recv_ms": self._now_ms()})
        prices = _prices_of(markets)
        return 200, {
            "ok": True,
            "message": self._later(done, f"Markets saved. Prices: {prices}."),
            "applied": done,
        }

    def plan_no_session(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        from ..alerts.plan import check_state

        state, errors = check_state(body.get("state"))
        if errors:
            return 400, {"ok": False, "message": "; ".join(errors)}
        now = self._now_ms()
        done = self._hand({"kind": "no_session", "state": state, "recv_ms": now})
        return 200, {
            "ok": True,
            "message": self._later(done, "No session today, noted."),
            "at_ms": now,
        }

    # ---- check-out

    def checkout_shown(self, raw: Any) -> Any:
        """The day of a check-out opened with `?day=raw`, not checked: today without one."""
        return self._today().isoformat() if raw in (None, "") else raw

    def _checkout_day(self, raw: Any) -> str:
        today = self._today().isoformat()
        day = self.checkout_shown(raw)
        if not isinstance(day, str) or not DAY_NAME.fullmatch(day) or day > today:
            raise DemoError("No recording for this day.", 404)
        if not is_file(self._log(day)):
            raise DemoError("No recording for this day.", 404)
        return day

    def checkout_state(self, raw_day: Any) -> tuple[int, dict[str, Any]]:
        from ..accounts import accounts_hidden
        from ..alerts.live import read_alert_file
        from ..checkout import checkout_path, day_facts, read_checkout, report_of
        from ..rebuild import builder_for, read_log
        from ..view import day_views

        day = self._checkout_day(raw_day)
        today = self._today().isoformat()
        presses = read_presses(press_path(self.folder, day))
        log = self._log(day)
        alerts = read_alert_file(self.folder / f"alerts_{day}.jsonl")
        views = day_views(  # the facts need no prices: the market data, most of a log, is skipped
            read_log(log, market=False),
            day,
            alerts,
            presses,
            builder_for(log),
            accounts_hidden(self.folder),
        )
        return 200, {
            "ok": True,
            "day": day,
            "weekday": date.fromisoformat(day).strftime("%a"),
            "today": day == today,
            "today_open": is_file(self._log(today)),  # an earlier day leads to it
            "recording": self._running(),
            **day_facts(views),
            "saved": read_checkout(checkout_path(self.folder, day)),
            "report": report_of(self.folder, day),
            "site": True,
            "stored": "Kept in your account, beside the recording.",
        }

    def checkout_save(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        from ..checkout import check

        day = self._checkout_day(body.get("day"))
        answers, errors = check(body)
        if errors:
            return 400, {"ok": False, "message": "; ".join(errors)}
        now = self._now_ms()
        done = self._hand({"kind": "checkout", "day": day, "answers": answers, "recv_ms": now})
        return 200, {"ok": True, "message": self._later(done, "Check-out saved."), "at_ms": now}

    # ---- reports

    def report_rules(self, name: str) -> list[dict] | None:
        """The lines of the alert file of the day of a report."""
        day = name.removeprefix("report_").removesuffix(".html")
        try:
            return read_alert_rows(self.folder / f"alerts_{day}.jsonl")
        except (OSError, ValueError):
            return None

    def report(self, name: str) -> str | None:
        if not REPORT_NAME.fullmatch(name):
            return None
        try:
            html = read_text(self.folder / name)
        except (OSError, ValueError):
            return None
        return with_days(html, name, report_names(self.folder), all_reports=False)
