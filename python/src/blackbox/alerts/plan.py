"""Day plan (stage 10b, D55): the trader's numbers for one trading day, set before the session.

The rules in `alerts.toml` are a ceiling under the settings lock (D38). The plan may only match
them or be stricter: a value looser than the settings never takes effect. Until the day's first
fill the plan can be edited freely within that ceiling; after it, only tightened, and the
session start no longer moves.

The plan is the trader's own note, like the presses (D53): it goes to its own local file,
`plan_<trading-day>.jsonl` beside the raw log, never into the raw log. Every save appends the
whole plan as one line, so the file is the history of the day's plan:

    {"type": "plan", "recv_ms": 1796977945558,
     "rules": {"size_vs_base": {"base_usd": 40.0}, "max_trades": {"max": 4.0}},
     "start": "09:30",
     "state": {"sleep": 4, "pressure": 3, "composure": null}}

`rules` holds only the plannable settings (`FIELDS`) of rules in force, by rule name. `start` is
the session start, New York time, or null: the session then starts at the first fill. It is one
start for the deadline, the break and the warm-up. `state` is three 1-5 scales, each optional;
it is stored, never judged. The engine applies a version from its `recv_ms` on (PC time, as in
the raw log), to that trading day only.

"No session today" is a line of its own, `{"type": "no_session", "recv_ms": ...}`, with the answers
under `state` when the trader gave any (D145). It is not a plan: a later Start that day opens the
plan again.
"""

from __future__ import annotations

import json
import re
import threading
from collections.abc import Iterable
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any
from zoneinfo import ZoneInfo

from ..accounts import DISPLAY_FILE
from ..days import NEW_YORK, trading_day, trading_day_start_ms
from ..files import is_file, lines_of, open_text, read_text
from ..logfiles import open_log
from .engine import TEMPLATES, RuleSpec, params_id
from .layout import line_for
from .params import NO_MAX, Param, SettingsError, compare
from .words import rule_title

if TYPE_CHECKING:
    from .modes import Today

# What the plan may set, in the order of the form. Other settings stay as in alerts.toml.
FIELDS: tuple[tuple[str, str], ...] = (
    ("size_vs_base", "base_usd"),
    ("daily_limit", "max"),
    ("risk_zone", "threshold"),
    ("loss_streak", "losses"),
    ("loss_streak", "countdown_sec"),
    ("session_deadline", "minutes"),
    ("scheduled_break", "after_min"),
    ("scheduled_break", "minutes"),
)
# one start for all three, and what the page calls them
SESSION_TEMPLATES = {"session_deadline": "session", "scheduled_break": "break", "warmup": "warm-up"}
PLAN_TZ = "America/New_York"
STATE = ("sleep", "pressure", "composure")
STATE_RANGE = (1, 5)
LOOKBACK_DAYS = 14  # how far back the form looks for the last plan to prefill from
_START = re.compile(r"([01]?\d|2[0-3]):([0-5]\d)")
_LIMIT_ORDER = ("loss_r", "loss_usd", "trades", "losses", "breaks")
_write_lock = threading.Lock()


def plan_path(data_dir: Path, day: str) -> Path:
    return Path(data_dir) / f"plan_{day}.jsonl"


def _param(template: str, name: str) -> Param:
    return next(p for p in TEMPLATES[template].schema() if p.name == name)


def _plannable(spec: RuleSpec) -> list[str]:
    return [param for t, param in FIELDS if t == spec.template]


def parse_start(raw: Any) -> str | None:
    """Parse a start time: "9:30" -> "09:30", empty -> None; ValueError for anything else."""
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return None
    m = _START.fullmatch(raw.strip()) if isinstance(raw, str) else None
    if m is None:
        raise ValueError("a time of day, HH:MM")
    return f"{int(m[1]):02d}:{m[2]}"


def merge(
    specs: Iterable[RuleSpec], rules: Any, start: Any = None, locked: bool = True
) -> tuple[list[RuleSpec], dict[str, dict]]:
    """The rules in force with a plan's values on top, and the values that took effect.

    A value that does not check, or is looser than the setting, is ignored: the settings are the
    ceiling, whatever the file says. Without the settings lock (`locked` false, D105) a looser value
    applies as well. A start time sets the session start of the deadline, the
    break and the warm-up (it has no stricter direction)."""
    rules = rules if isinstance(rules, dict) else {}
    try:
        start = parse_start(start)
    except ValueError:
        start = None
    out: list[RuleSpec] = []
    applied: dict[str, dict] = {}
    for spec in specs:
        wanted = rules.get(spec.name)
        settings = dict(spec.settings)
        if isinstance(wanted, dict):
            for param in _plannable(spec):
                if param not in wanted:
                    continue
                p = _param(spec.template, param)
                try:
                    value = p.check(wanted[param], f"plan.{spec.name}")
                except SettingsError:
                    continue
                direction = compare(p, spec.settings[param], value)
                if direction == "tighter" or (direction == "looser" and not locked):
                    settings[param] = value
                    applied.setdefault(spec.name, {})[param] = value
        if start is not None and spec.template in SESSION_TEMPLATES:
            session = {"mode": "time", "start": start, "timezone": PLAN_TZ}
            settings.update(session)
            applied.setdefault(spec.name, {}).update(session)
        if settings == spec.settings:
            out.append(spec)
        else:
            new_id = params_id(spec.template, settings)
            out.append(RuleSpec(spec.name, spec.template, settings, new_id))
    return out, applied


def _in_force(ceiling: list[RuleSpec]) -> list[RuleSpec]:
    return [s for s in ceiling if s.settings.get("enabled", True)]


def asked(rules: list[RuleSpec]) -> bool:
    """Whether a day plan has something to agree on: a rule with a number that a plan can set, or
    the reminder of the plan (D187). Without one the plan does not come first by itself."""
    return any(s.template == "no_plan" or _plannable(s) for s in _in_force(rules))


def check(
    ceiling: Iterable[RuleSpec],
    body: Any,
    previous: dict[str, Any] | None,
    entered: bool,
    locked: bool = True,
) -> tuple[dict[str, Any], list[str]]:
    """Check a plan posted by the page. Returns `{"rules", "start", "state"}` and the problems.

    Every value must be equal to or stricter than the settings; after the day's first fill
    (`entered`) also equal to or stricter than the plan in force (`previous`), and the start
    stays as it was. Without the settings lock (`locked` false, D105) a value may be looser, before
    and after the first fill: the day's record shows it."""
    errors: list[str] = []
    body = body if isinstance(body, dict) else {}
    posted = body.get("rules") if isinstance(body.get("rules"), dict) else {}
    specs = {s.name: s for s in _in_force(list(ceiling))}
    before = (previous or {}).get("rules") or {}
    rules: dict[str, dict] = {}
    for name, values in posted.items():
        spec = specs.get(name)
        if spec is None or not isinstance(values, dict):
            errors.append(f"{name}: not a rule in force today")
            continue
        for param, raw in values.items():
            if param not in _plannable(spec):
                errors.append(f"{name}.{param}: not part of the day plan")
                continue
            p = _param(spec.template, param)
            label = f"{name}.{param}"
            try:
                value = p.check(raw, name)
            except SettingsError:
                errors.append(f"{label}: expected {p.describe()}")
                continue
            ceiling_value = spec.settings[param]
            if locked and compare(p, ceiling_value, value) == "looser":
                errors.append(f"{label}: above your rule ({_show(ceiling_value)})")
                continue
            if entered and locked:
                now = (before.get(name) or {}).get(param, ceiling_value)
                if compare(p, now, value) == "looser":
                    errors.append(
                        f"{label}: after the first entry the plan can only be tightened "
                        f"({_show(now)} now)"
                    )
                    continue
            if value != ceiling_value:
                rules.setdefault(name, {})[param] = value
    if (
        entered and locked
    ):  # a value left out goes back to the setting: looser, unless it was not tighter
        for name, values in before.items():
            spec = specs.get(name)
            if spec is None or not isinstance(values, dict):
                continue
            for param, old in values.items():
                if param in (rules.get(name) or {}) or param not in _plannable(spec):
                    continue
                if (posted.get(name) or {}).get(param) is not None:
                    continue  # posted and refused above
                p = _param(spec.template, param)
                if compare(p, old, spec.settings[param]) == "looser":
                    rules.setdefault(name, {})[param] = old
    try:
        start = parse_start(body.get("start"))
    except ValueError as exc:
        errors.append(f"session start: {exc}")
        start = None
    if entered:
        kept = (previous or {}).get("start")
        if start != kept and "start" in body:
            errors.append("session start: it can't move after the first entry")
        start = kept
    state, wrong = check_state(body.get("state"))
    return {"rules": rules, "start": start, "state": state}, errors + wrong


def check_state(raw: Any) -> tuple[dict[str, int | None], list[str]]:
    """The three answers as posted, each 1-5 or empty, and the problems."""
    errors: list[str] = []
    state: dict[str, int | None] = {}
    raw_state = raw if isinstance(raw, dict) else {}
    for key in STATE:
        value = raw_state.get(key)
        if value is None or value == "":
            state[key] = None
        elif (
            isinstance(value, int)
            and not isinstance(value, bool)
            and STATE_RANGE[0] <= value <= STATE_RANGE[1]
        ):
            state[key] = value
        else:
            errors.append(f"{key}: a whole number {STATE_RANGE[0]}-{STATE_RANGE[1]}, or empty")
    return state, errors


def _show(v: Any) -> str:
    return f"{v:g}" if isinstance(v, float) else str(v)


# --------------------------------------------------------------------------- the files


def _append(data_dir: Path, row: dict[str, Any]) -> dict[str, Any]:
    path = plan_path(data_dir, trading_day(int(row["recv_ms"])).isoformat())
    with _write_lock:
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "a", encoding="utf-8", newline="\n") as fh:
            fh.write(json.dumps(row) + "\n")
    return row


def save(data_dir: Path, plan: dict[str, Any], recv_ms: int) -> dict[str, Any]:
    """Append one plan version to the file of the trading day of `recv_ms`; return the line."""
    row = {
        "type": "plan",
        "recv_ms": int(recv_ms),
        "rules": plan["rules"],
        "start": plan.get("start"),
        "state": plan["state"],
    }
    return _append(data_dir, row)


def save_no_session(
    data_dir: Path, recv_ms: int, state: dict[str, int | None] | None = None
) -> dict[str, Any]:
    """Note "No session today": a line of its own in the day's plan file, with the answers about
    the trader's state when there are any (D145)."""
    row: dict[str, Any] = {"type": "no_session", "recv_ms": int(recv_ms)}
    if any((state or {}).values()):
        row["state"] = state
    return _append(data_dir, row)


def _lines(path: Path) -> list[dict[str, Any]]:
    try:
        with open_text(path) as fh:
            lines = fh.readlines()
    except FileNotFoundError:
        return []
    out = []
    for line in lines:
        try:
            row = json.loads(line)
        except ValueError:
            continue
        recv = row.get("recv_ms") if isinstance(row, dict) else None
        if isinstance(recv, int) and not isinstance(recv, bool):
            out.append(row)
    return out


def read_plans(path: Path) -> list[dict[str, Any]]:
    """The plan versions of one day, oldest first, each with its `day`; [] without a file.
    A line that does not parse is skipped."""
    out = []
    for row in _lines(path):
        if row.get("type") != "plan":
            continue
        recv = row["recv_ms"]
        rules = row.get("rules") if isinstance(row.get("rules"), dict) else {}
        state = row.get("state") if isinstance(row.get("state"), dict) else {}
        try:
            start = parse_start(row.get("start"))
        except ValueError:
            start = None
        out.append(
            {
                "recv_ms": recv,
                "day": trading_day(recv).isoformat(),
                "rules": rules,
                "start": start,
                "state": {k: state.get(k) for k in STATE},
            }
        )
    out.sort(key=lambda v: v["recv_ms"])
    return out


def no_session(path: Path) -> dict[str, Any] | None:
    """The day's last "No session today": `recv_ms` and `state`, or None."""
    rows = [r for r in _lines(path) if r.get("type") == "no_session"]
    if not rows:
        return None
    row = max(rows, key=lambda r: r["recv_ms"])
    state = row.get("state") if isinstance(row.get("state"), dict) else {}
    return {"recv_ms": row["recv_ms"], "state": {k: state.get(k) for k in STATE}}


def no_session_ms(path: Path) -> int | None:
    """PC time of the day's last "No session today", or None."""
    found = no_session(path)
    return found["recv_ms"] if found else None


def day_plan_on(data_dir: Path, default: bool | None = None) -> bool | None:
    """Whether the trader wants a day plan before the session (`day_plan` in `display.json`);
    `default` when nothing says so."""
    try:
        saved = json.loads(read_text(Path(data_dir) / DISPLAY_FILE))
    except (OSError, ValueError):
        return default
    on = saved.get("day_plan") if isinstance(saved, dict) else None
    return on if isinstance(on, bool) else default


def last_plan(data_dir: Path, day: date) -> dict[str, Any] | None:
    """The last plan version of the latest day before `day` that has one, within
    `LOOKBACK_DAYS`: what the form is prefilled from."""
    for back in range(1, LOOKBACK_DAYS + 1):
        versions = read_plans(plan_path(data_dir, (day - timedelta(days=back)).isoformat()))
        if versions:
            return versions[-1]
    return None


def plan_marks(
    before: Iterable[RuleSpec], after: Iterable[RuleSpec], base: Iterable[RuleSpec], entered: bool
) -> list[dict[str, Any]]:
    """What a plan version made looser (D105): against the settings (`base`), and after the day's
    first entry against the plan in force as well. Before it a plan may change within them."""
    from .lock import loosened

    after = list(after)
    against = before if entered else base
    return [
        c
        for c in loosened(against, after)
        if (c["template"], c["param"]) in FIELDS
        and any(
            p["rule"] == c["rule"] and p["param"] == c["param"] for p in loosened(before, after)
        )
    ]


def alert_row(
    version: dict[str, Any], applied: dict[str, dict], marks: Iterable[dict] = ()
) -> dict[str, Any]:
    """The line `alerts_<day>.jsonl` gets when a plan version takes effect: the values in force,
    and what it made looser."""
    return {
        "type": "plan",
        "recv_ms": version["recv_ms"],
        "trading_day": version["day"],
        "start": version.get("start"),
        "rules": applied,
        "loosened": list(marks),
    }


def first_entry_ms(log_path: Path) -> int | None:
    """PC time of the fill that tells of the day's first entry in the raw log, or None: whether the
    plan is still free. Closing a trade held over midnight, or adding to it, is no entry (D166)."""
    from ..rebuild import _Builder

    if not is_file(log_path):
        return None
    builder = _Builder()
    goes_on = None  # the recorder ran through midnight: a trade of unknown entry is an older one
    looked = 0  # trades looked at
    last = 0  # PC time of the last frame read: a fill still in the pending batch came by then

    def entered() -> bool:
        nonlocal looked
        if not builder.fills or len(builder.trades) == looked:
            return False
        new, looked = builder.trades[looked:], len(builder.trades)
        return any(not t.carried and (t.entry_known or not goes_on) for t in new)

    with open_log(log_path) as fh:
        for line in lines_of(fh, log_path):
            if b'"src":"market"' in line:
                continue  # price ticks: most of a day's log, never a fill
            try:
                rec = json.loads(line)
            except ValueError:
                continue
            if not isinstance(rec, dict):
                continue
            if goes_on is None:
                frame = rec.get("frame")
                goes_on = isinstance(frame, dict) and frame.get("type") == "rotate"
            builder.feed(rec)
            last = int(rec.get("recv_ms") or last)
            if entered():
                return last
    builder.flush()
    return last if entered() else None


# --------------------------------------------------------------------------- the form


def _input(spec: RuleSpec, param: str, value: Any, ceiling: Any, **extra) -> dict[str, Any]:
    """One number of the form, described as on the Rules page (`layout`): the unit, the prefix and
    what the page accepts."""
    p = _param(spec.template, param)
    line = line_for(spec.name, spec.template, spec.settings)
    f = next(f for f in line.fields if f.param == param)
    return {
        "id": f"{spec.name}.{param}",
        "rule": spec.name,
        "param": param,
        "kind": p.kind,
        "min": p.min if f.least is None else f.least,
        "max": None if p.max is None or p.max >= NO_MAX else p.max,
        "above": f.above,
        "whole": f.whole or p.kind == "int",
        "seconds": f.seconds,
        "prefix": f.prefix,
        "unit": f.unit,
        "tighter": p.tighter,
        "off": p.off,  # the value that turns the rule off: from it, any other value is stricter
        "value": value,
        "ceiling": ceiling,  # what the value may not be looser than: the rule, or the plan in force
        "setting": spec.settings[param],
        **extra,
    }


def rule_start(spec: RuleSpec, day: date) -> str | None:
    """The start a rule itself has by the clock, in New York time on `day`; None: the first fill."""
    s = spec.settings
    if s.get("mode") != "time":
        return None
    moment = datetime.combine(day, time.fromisoformat(s["start"]))
    local = s["timezone"] == "local"
    moment = moment.astimezone() if local else moment.replace(tzinfo=ZoneInfo(s["timezone"]))
    return moment.astimezone(NEW_YORK).strftime("%H:%M")


def form(
    ceiling: list[RuleSpec],
    today: dict[str, Any] | None,
    last: dict[str, Any] | None,
    entered: bool,
    locked: bool = True,
    day: date | None = None,
) -> list[dict[str, Any]]:
    """The rows of the plan page, each a rule with its title: `key`, `name`, `inputs`, and `words`
    before the inputs where there are two.

    An input's `value` is today's plan, else the last plan within today's ceiling, else the
    setting; its `ceiling` is the setting, or after the first entry the plan in force. Without the
    settings lock today's plan may be looser than its ceiling; the last plan is still offered
    within it. The row `start` has the session start in New York time instead: `value` (null: the
    rules' own), `fixed` (the start in the rules, null: the first trade) and `counts`, the rules
    in force that count from it."""
    specs = _in_force(ceiling)
    _, now_vals = merge(specs, (today or {}).get("rules"), locked=locked)
    _, last_vals = merge(specs, (last or {}).get("rules"))
    fresh = today is None and not entered

    def number(spec: RuleSpec, param: str, **extra) -> dict[str, Any]:
        setting = spec.settings[param]
        in_force = (now_vals.get(spec.name) or {}).get(param, setting)
        before = (last_vals.get(spec.name) or {}).get(param, setting)
        value = before if fresh else in_force
        return _input(spec, param, value, in_force if entered else setting, **extra)

    by_template: dict[str, list[RuleSpec]] = {}
    for s in specs:
        by_template.setdefault(s.template, []).append(s)
    rows: list[dict[str, Any]] = []

    def row(key: str, spec: RuleSpec, inputs: list[dict], words: tuple[str, ...] = ()) -> None:
        name = rule_title(spec.name if spec.template == "daily_limit" else spec.template)
        rows.append({"key": key, "name": name, "inputs": inputs, "words": list(words)})

    for spec in by_template.get("size_vs_base", [])[:1]:
        row("base", spec, [number(spec, "base_usd")])
        # the row is named after its number, not the rule; an alert comes above `k` times it
        quiet = spec.settings.get("severity") == "info"
        rows[-1] |= {"name": "Usual risk", "k": spec.settings["k"], "quiet": quiet}
    limits = sorted(
        by_template.get("daily_limit", []),
        key=lambda s: (
            _LIMIT_ORDER.index(s.settings.get("count"))
            if s.settings.get("count") in _LIMIT_ORDER
            else len(_LIMIT_ORDER)
        ),
    )
    for spec in limits:
        row(f"limit.{spec.name}", spec, [number(spec, "max")])
    for spec in by_template.get("session_deadline", [])[:1]:
        row("session", spec, [number(spec, "minutes")])
    timed = [s for t in SESSION_TEMPLATES for s in by_template.get(t, [])[:1]]
    if timed:
        starts = [rule_start(s, day or date.today()) for s in timed]
        rows.append(
            {
                "key": "start",
                "name": "Session start",
                "inputs": [],
                "value": ((last if fresh else today) or {}).get("start"),
                "fixed": next((s for s in starts if s is not None), None),
                "counts": [SESSION_TEMPLATES[s.template] for s in timed],
            }
        )
    for spec in by_template.get("scheduled_break", [])[:1]:
        row("break", spec, [number(spec, "after_min"), number(spec, "minutes")], ("after", "for"))
    for spec in by_template.get("loss_streak", [])[:1]:
        losses = number(spec, "losses", unit="losses")
        row("pause", spec, [losses, number(spec, "countdown_sec")], ("after", "pause"))
    for spec in by_template.get("risk_zone", [])[:1]:
        row("risk_zone", spec, [number(spec, "threshold")])
    return rows


def page_state(
    ceiling: list[RuleSpec],
    locked: bool,
    day: date,
    path: Path,
    last: dict[str, Any] | None,
    first_ms: int | None,
    close: dict[str, Any] | None,
    so_far: Today | None = None,
) -> dict[str, Any]:
    """What the plan page shows of a trading day, the same in the program, on the website and in
    the demo. path: the day's plan file; last: the last earlier plan; first_ms: PC time of the
    first entry; close: the press or the limit that ended the day (`presses.day_close`);
    so_far: what the day has, for the numbers it has passed (`modes.mark_used`)."""
    from .modes import mark_used

    versions, none = read_plans(path), no_session(path)
    today = versions[-1] if versions else None
    last = None if today is not None else last
    entered = first_ms is not None
    if today is not None:
        source = "today"
    elif last is not None:
        prior = day - timedelta(days=1)  # the market never closes: every day is a trading day
        source = "yesterday" if last["day"] == prior.isoformat() else "last"
    else:
        source = "settings"
    # the answers go with what was said last: the plan or "No session today"
    rows = form(ceiling, today, last, entered, locked, day)
    mark_used(rows, ceiling, locked, so_far)
    said = none if none and (today is None or none["recv_ms"] > today["recv_ms"]) else today
    return {
        "day": day.isoformat(),
        "weekday": day.strftime("%a"),
        "day_start_ms": trading_day_start_ms(day),
        "next_start_ms": trading_day_start_ms(day + timedelta(days=1)),
        "source": source,
        "last_day": last["day"] if last else None,
        "saved_ms": today["recv_ms"] if today else None,
        "first_saved_ms": versions[0]["recv_ms"] if versions else None,
        "entered": entered,
        "first_entry_ms": first_ms or None,
        "no_session_ms": none["recv_ms"] if none else None,
        "closed_ms": close["recv_ms"] if close else None,  # from then on the plan is read only
        "closed_by_limit": bool(close and close.get("by")),
        "rows": rows,
        "locked": locked,  # false: a value may be looser than the rules (D105)
        "state": {k: ((said or {}).get("state") or {}).get(k) for k in STATE},
    }


def body_values(rows: list[dict[str, Any]]) -> dict[str, dict]:
    """The rule values of a form as `check` wants them: what Start posts unchanged."""
    out: dict[str, dict] = {}
    for r in rows:
        for i in r["inputs"]:
            out.setdefault(i["rule"], {})[i["param"]] = i["value"]
    return out
