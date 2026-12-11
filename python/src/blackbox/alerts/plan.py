"""Day plan (stage 10b, D55): the trader's numbers for one trading day, set before the session.

The rules in `alerts.toml` are a ceiling under the settings lock (D38). The plan may only match
them or be stricter: a value looser than the settings never takes effect. Until the day's first
fill the plan can be edited freely within that ceiling; after it, only tightened.

The plan is the trader's own note, like the presses (D53): it goes to its own local file,
`plan_<trading-day>.jsonl` beside the raw log, never into the raw log. Every save appends the
whole plan as one line, so the file is the history of the day's plan:

    {"type": "plan", "recv_ms": 1796977945558,
     "rules": {"size_vs_base": {"base_usd": 40.0}, "max_trades": {"max": 4.0}},
     "state": {"sleep": 4, "stress": 2, "mood": null}}

`rules` holds only the plannable settings (`FIELDS`) of rules in force, by rule name. `state` is
sleep, stress and mood on a 1-5 scale, each optional; it is stored, never judged. The engine
applies a version from its `recv_ms` on (PC time, as in the raw log), to that trading day only.
"""

from __future__ import annotations

import json
import threading
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from ..days import trading_day
from .engine import TEMPLATES, RuleSpec, params_id
from .params import Param, SettingsError, compare

# What the plan may set: (template, setting, label). Other settings stay as in alerts.toml.
FIELDS: tuple[tuple[str, str, str], ...] = (
    ("size_vs_base", "base_usd", "Base risk per trade, USD"),
    ("daily_limit", "max", ""),  # labelled by its kind, see `_label`
    ("stop_within", "seconds", "Stop within, seconds after the entry"),
    ("session_deadline", "minutes", "Session length after the first fill, minutes"),
    ("risk_zone", "threshold", "Risk zone from: a typical good day"),
    ("scheduled_break", "after_min", "Break after, minutes from the session start"),
    ("scheduled_break", "minutes", "Break length, minutes"),
)
STATE = ("sleep", "stress", "mood")
STATE_RANGE = (1, 5)
_LIMIT_LABEL = {
    "trades": "Max trades today",
    "losses": "Max losing trades today",
    "loss_usd": "Max loss today, USD",
    "loss_r": "Max loss today, R",
}
_write_lock = threading.Lock()


def plan_path(data_dir: Path, day: str) -> Path:
    return Path(data_dir) / f"plan_{day}.jsonl"


def _param(template: str, name: str) -> Param:
    return next(p for p in TEMPLATES[template].schema() if p.name == name)


def _plannable(spec: RuleSpec) -> list[tuple[str, str]]:
    return [(param, label) for t, param, label in FIELDS if t == spec.template]


def _label(spec: RuleSpec, param: str, label: str) -> str:
    if spec.template == "daily_limit":
        return _LIMIT_LABEL.get(spec.settings.get("count"), f"Daily limit ({spec.name})")
    if spec.template == "risk_zone":
        return f"{label}, {'USD' if spec.settings.get('unit') == 'usd' else 'R'}"
    return label


def fields(ceiling: Iterable[RuleSpec]) -> list[dict[str, Any]]:
    """The plan form: every plannable setting of the rules in force, with its ceiling, in the
    order of `FIELDS`."""
    out = []
    for spec in ceiling:
        if not spec.settings.get("enabled", True):
            continue
        for param, label in _plannable(spec):
            p = _param(spec.template, param)
            out.append(
                {
                    "rule": spec.name,
                    "template": spec.template,
                    "param": param,
                    "label": _label(spec, param, label),
                    "kind": p.kind,
                    "min": p.min,
                    "max": p.max,
                    "tighter": p.tighter,
                    "off": p.off,
                    "ceiling": spec.settings[param],
                    "help": p.help,
                }
            )
    order = [(t, param) for t, param, _ in FIELDS]
    out.sort(key=lambda f: order.index((f["template"], f["param"])))  # stable: rule order within
    return out


def merge(specs: Iterable[RuleSpec], rules: Any) -> tuple[list[RuleSpec], dict[str, dict]]:
    """The rules in force with a plan's values on top, and the values that took effect.

    A value that does not check, or is looser than the setting, is ignored: the settings are the
    ceiling, whatever the file says."""
    rules = rules if isinstance(rules, dict) else {}
    out: list[RuleSpec] = []
    applied: dict[str, dict] = {}
    for spec in specs:
        wanted = rules.get(spec.name)
        settings = dict(spec.settings)
        if isinstance(wanted, dict):
            for param, _ in _plannable(spec):
                if param not in wanted:
                    continue
                p = _param(spec.template, param)
                try:
                    value = p.check(wanted[param], f"plan.{spec.name}")
                except SettingsError:
                    continue
                if compare(p, spec.settings[param], value) == "tighter":
                    settings[param] = value
                    applied.setdefault(spec.name, {})[param] = value
        if settings == spec.settings:
            out.append(spec)
        else:
            new_id = params_id(spec.template, settings)
            out.append(RuleSpec(spec.name, spec.template, settings, new_id))
    return out, applied


def check(
    ceiling: Iterable[RuleSpec],
    body: Any,
    previous: dict[str, Any] | None,
    entered: bool,
) -> tuple[dict[str, Any], list[str]]:
    """Check a plan posted by the page. Returns `{"rules", "state"}` and the problems found.

    Every value must be equal to or stricter than the settings; after the day's first fill
    (`entered`) also equal to or stricter than the plan in force (`previous`)."""
    errors: list[str] = []
    body = body if isinstance(body, dict) else {}
    posted = body.get("rules") if isinstance(body.get("rules"), dict) else {}
    specs = {s.name: s for s in ceiling if s.settings.get("enabled", True)}
    before = (previous or {}).get("rules") or {}
    rules: dict[str, dict] = {}
    for name, values in posted.items():
        spec = specs.get(name)
        if spec is None or not isinstance(values, dict):
            errors.append(f"{name}: not a rule in force today")
            continue
        allowed = {param: label for param, label in _plannable(spec)}
        for param, raw in values.items():
            if param not in allowed:
                errors.append(f"{name}.{param}: not part of the day plan")
                continue
            p = _param(spec.template, param)
            label = _label(spec, param, allowed[param])
            try:
                value = p.check(raw, name)
            except SettingsError:
                errors.append(f"{label}: expected {p.describe()}")
                continue
            ceiling_value = spec.settings[param]
            if compare(p, ceiling_value, value) == "looser":
                errors.append(f"{label}: looser than your rules ({_show(ceiling_value)})")
                continue
            if entered:
                now = (before.get(name) or {}).get(param, ceiling_value)
                if compare(p, now, value) == "looser":
                    errors.append(
                        f"{label}: after the first entry the plan can only be tightened "
                        f"({_show(now)} now)"
                    )
                    continue
            if value != ceiling_value:
                rules.setdefault(name, {})[param] = value
    if entered:  # a value left out goes back to the setting: looser, unless it was not tighter
        for name, values in before.items():
            spec = specs.get(name)
            if spec is None or not isinstance(values, dict):
                continue
            for param, old in values.items():
                if param in (rules.get(name) or {}) or param not in dict(_plannable(spec)):
                    continue
                if (posted.get(name) or {}).get(param) is not None:
                    continue  # posted and refused above
                p = _param(spec.template, param)
                if compare(p, old, spec.settings[param]) == "looser":
                    rules.setdefault(name, {})[param] = old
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
    return {"rules": rules, "state": state}, errors


def _show(v: Any) -> str:
    return f"{v:g}" if isinstance(v, float) else str(v)


def save(data_dir: Path, plan: dict[str, Any], recv_ms: int) -> dict[str, Any]:
    """Append one plan version to the file of the trading day of `recv_ms`; return the line."""
    row = {"type": "plan", "recv_ms": int(recv_ms), "rules": plan["rules"], "state": plan["state"]}
    path = plan_path(data_dir, trading_day(int(recv_ms)).isoformat())
    with _write_lock:
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "a", encoding="utf-8", newline="\n") as fh:
            fh.write(json.dumps(row) + "\n")
    return row


def read_plans(path: Path) -> list[dict[str, Any]]:
    """The plan versions of one day, oldest first, each with its `day`; [] without a file.
    A line that does not parse is skipped."""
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
        if not isinstance(row, dict) or row.get("type") != "plan":
            continue
        recv = row.get("recv_ms")
        if not isinstance(recv, int) or isinstance(recv, bool):
            continue
        rules = row.get("rules") if isinstance(row.get("rules"), dict) else {}
        state = row.get("state") if isinstance(row.get("state"), dict) else {}
        out.append(
            {
                "recv_ms": recv,
                "day": trading_day(recv).isoformat(),
                "rules": rules,
                "state": {k: state.get(k) for k in STATE},
            }
        )
    out.sort(key=lambda v: v["recv_ms"])
    return out


def alert_row(version: dict[str, Any], applied: dict[str, dict]) -> dict[str, Any]:
    """The line `alerts_<day>.jsonl` gets when a plan version takes effect: the values in force."""
    return {
        "type": "plan",
        "recv_ms": version["recv_ms"],
        "trading_day": version["day"],
        "rules": applied,
    }


def alert_rows(specs: Iterable[RuleSpec], versions: Iterable[dict]) -> list[dict[str, Any]]:
    specs = [s for s in specs if s.settings["enabled"]]
    return [alert_row(v, merge(specs, v["rules"])[1]) for v in versions]


def first_fill_ms(log_path: Path) -> int | None:
    """PC time of the day's first fill in the raw log, or None: whether the plan is still free."""
    from ..rebuild import _Builder

    if not log_path.is_file():
        return None
    builder = _Builder()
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
            if builder.fills:
                return int(rec.get("recv_ms") or 0)
    builder.flush()
    return 0 if builder.fills else None
