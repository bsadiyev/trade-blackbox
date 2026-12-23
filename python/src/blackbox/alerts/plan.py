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

"No session today" is a line of its own, `{"type": "no_session", "recv_ms": ...}`. It is not a
plan: a later Start that day opens the plan again.
"""

from __future__ import annotations

import json
import re
import threading
from collections.abc import Iterable
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from ..accounts import DISPLAY_FILE
from ..days import trading_day
from .engine import TEMPLATES, RuleSpec, params_id
from .params import Param, SettingsError, compare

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
SESSION_TEMPLATES = ("session_deadline", "scheduled_break", "warmup")  # one start for all three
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
    state: dict[str, int | None] = {}
    raw_state = body.get("state") if isinstance(body.get("state"), dict) else {}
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
    return {"rules": rules, "start": start, "state": state}, errors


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


def save_no_session(data_dir: Path, recv_ms: int) -> dict[str, Any]:
    """Note "No session today": a line of its own in the day's plan file."""
    return _append(data_dir, {"type": "no_session", "recv_ms": int(recv_ms)})


def _lines(path: Path) -> list[dict[str, Any]]:
    try:
        with open(path, encoding="utf-8") as fh:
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


def no_session_ms(path: Path) -> int | None:
    """PC time of the day's last "No session today", or None."""
    times = [r["recv_ms"] for r in _lines(path) if r.get("type") == "no_session"]
    return max(times) if times else None


def day_plan_on(data_dir: Path, default: bool | None = None) -> bool | None:
    """Whether the trader wants a day plan before the session (`day_plan` in `display.json`);
    `default` when nothing says so."""
    try:
        saved = json.loads((Path(data_dir) / DISPLAY_FILE).read_text("utf-8"))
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


def first_fill_ms(log_path: Path) -> int | None:
    """PC time of the day's first fill in the raw log, or None: whether the plan is still free."""
    from ..rebuild import _Builder

    if not log_path.is_file():
        return None
    builder = _Builder()
    last = 0  # PC time of the last frame read: a fill still in the pending batch came by then
    with open(log_path, "rb") as fh:
        for line in fh:
            if b'"src":"market"' in line:
                continue  # price ticks: most of a day's log, never a fill
            try:
                rec = json.loads(line)
            except ValueError:
                continue
            if not isinstance(rec, dict):
                continue
            builder.feed(rec)
            last = int(rec.get("recv_ms") or last)
            if builder.fills:
                return last
    builder.flush()
    return last if builder.fills else None


# --------------------------------------------------------------------------- the form


def _num(x: float) -> str:
    return f"{x:,.0f}".replace(",", " ") if float(x).is_integer() else f"{x:g}"


def _clock(sec: float) -> str:
    sec = int(sec)
    return f"{sec // 60}:{sec % 60:02d}"


def _input(spec: RuleSpec, param: str, value: Any, ceiling: Any, prev: Any, **extra) -> dict:
    p = _param(spec.template, param)
    return {
        "id": f"{spec.name}.{param}",
        "rule": spec.name,
        "param": param,
        "kind": p.kind,
        "min": p.min,
        "max": p.max,
        "tighter": p.tighter,
        "off": p.off,  # the value that turns the rule off: from it, any other value is stricter
        "value": value,
        "ceiling": ceiling,
        "prev": prev,
        "format": "number",
        "prefix": "",
        "width": 96,
        **extra,
    }


def form(
    ceiling: list[RuleSpec],
    today: dict[str, Any] | None,
    last: dict[str, Any] | None,
    entered: bool,
    locked: bool = True,
) -> list[dict[str, Any]]:
    """The rows of the plan screen, in the order of the mock-ups (A1).

    Each row: `name`, `parts` (text, or the index of an input), `inputs`, `ceiling_text`, `note`.
    An input's `value` is today's plan, else the last plan within today's ceiling, else the
    setting; its `ceiling` is the setting, or after the first entry the plan in force; `prev` is
    the last plan's value, for "Stricter than yesterday's". Without the settings lock today's plan
    may be looser than its ceiling; the last plan is still offered within it."""
    specs = _in_force(ceiling)
    _, now_vals = merge(specs, (today or {}).get("rules"), locked=locked)
    _, last_vals = merge(specs, (last or {}).get("rules"))

    def values(spec: RuleSpec, param: str) -> tuple[Any, Any, Any]:
        setting = spec.settings[param]
        in_force = (now_vals.get(spec.name) or {}).get(param, setting)
        before = (last_vals.get(spec.name) or {}).get(param, setting) if last else None
        if today is not None or entered:
            value = in_force
        elif last is not None:
            value = before
        else:
            value = setting
        return value, (in_force if entered else setting), (None if entered else before)

    by_template: dict[str, list[RuleSpec]] = {}
    for s in specs:
        by_template.setdefault(s.template, []).append(s)
    rows: list[dict[str, Any]] = []

    def row(key, name, inputs, parts, ceiling_text, note=""):
        rows.append(
            {
                "key": key,
                "name": name,
                "inputs": inputs,
                "parts": parts,
                "ceiling_text": ceiling_text,
                "note": note,
            }
        )

    for spec in by_template.get("size_vs_base", [])[:1]:
        v, c, b = values(spec, "base_usd")
        row(
            "base", "Base risk per trade",
            [_input(spec, "base_usd", v, c, b, prefix="$", width=120, unit="usd")],
            [0], "off in your settings" if c == 0 else f"up to ${_num(c)}",
        )  # fmt: skip
    limits = sorted(
        by_template.get("daily_limit", []),
        key=lambda s: (
            _LIMIT_ORDER.index(s.settings.get("count"))
            if s.settings.get("count") in _LIMIT_ORDER
            else len(_LIMIT_ORDER)
        ),
    )
    for spec in limits:
        v, c, b = values(spec, "max")
        count = spec.settings.get("count")
        if count == "loss_r":
            name, inp, parts, ceil = "Daily limit", {"unit": "r"}, [0, "R"], f"up to {_num(c)} R"
        elif count == "loss_usd":
            name, inp, parts = "Daily limit", {"prefix": "$", "width": 120, "unit": "usd"}, [0]
            ceil = f"up to ${_num(c)}"
        elif count == "trades":
            name, inp, parts, ceil = "Daily trade limit", {}, [0, "trades"], f"up to {_num(c)}"
        elif count == "breaks":
            name, inp, parts = "Close the day after", {}, [0, "rule breaks"]
            ceil = f"up to {_num(c)}"
        else:
            name, inp, parts = "Daily losing-trade limit", {}, [0, "losing trades"]
            ceil = f"up to {_num(c)}"
        row(f"limit.{spec.name}", name, [_input(spec, "max", v, c, b, **inp)], parts, ceil)
    for spec in by_template.get("risk_zone", [])[:1]:
        v, c, b = values(spec, "threshold")
        row(
            "risk_zone", "Risk zone",
            [_input(spec, "threshold", v, c, b, prefix="$", width=120, unit="usd")],
            [0, "per account"], f"up to ${_num(c)}",
            "A typical good day. Past it, the day result is treated as a risk.",
        )  # fmt: skip
    for spec in by_template.get("loss_streak", [])[:1]:
        lv, lc, lb = values(spec, "losses")
        cv, cc, cb = values(spec, "countdown_sec")
        row(
            "pause", "Pause",
            [_input(spec, "losses", lv, lc, lb), _input(spec, "countdown_sec", cv, cc, cb,
                                                        format="clock")],
            [0, "losses in a row, then", 1],
            f"at most {_num(lc)} losses, at least {_clock(cc)}",
        )  # fmt: skip
    deadline = (by_template.get("session_deadline") or [None])[0]
    timed = any(by_template.get(t) for t in SESSION_TEMPLATES)
    if timed:
        fresh = today is None and not entered
        start = (last or {}).get("start") if fresh else (today or {}).get("start")
        inputs: list[dict[str, Any]] = [
            {
                "id": "start",
                "format": "time",
                "value": start or "",
                "disabled": entered,
                "width": 96,
            }
        ]
        parts: list[Any] = ["from", 0]
        ceil = "optional"
        if deadline is not None:
            v, c, b = values(deadline, "minutes")
            inputs.append(_input(deadline, "minutes", v, c, b))
            parts += ["for", 1, "min"]
            ceil = f"up to {_num(c)} min"
        row("session", "Session, NY", inputs, parts, ceil)
    for spec in by_template.get("scheduled_break", [])[:1]:
        av, ac, ab = values(spec, "after_min")
        mv, mc, mb = values(spec, "minutes")
        row(
            "break", "Break",
            [_input(spec, "after_min", av, ac, ab), _input(spec, "minutes", mv, mc, mb)],
            ["after", 0, "min, for", 1, "min"],
            f"after {_num(ac)} min or sooner, {_num(mc)} min or longer",
        )  # fmt: skip
    return rows


def body_values(rows: list[dict[str, Any]]) -> dict[str, dict]:
    """The rule values of a form as `check` wants them: what Start posts unchanged."""
    out: dict[str, dict] = {}
    for r in rows:
        for i in r["inputs"]:
            if i.get("rule"):
                out.setdefault(i["rule"], {})[i["param"]] = i["value"]
    return out
