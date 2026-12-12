"""Settings lock (D38): a change that loosens a rule waits for the next trading day, a change that
tightens it takes effect at once.

`record` writes the settings in force into the raw log as a `meta` record (`alert_settings`) at
every start, with the changes against the settings in force before. The next start on the same
trading day locks against the last of them, so the lock survives a restart and can be read back
from the log. A start with `--no-alerts` writes `alerts_off`.

A rule moves as a whole: if every changed setting of it is stricter, the new rule applies now;
if any one loosens, the rule keeps the locked settings until the next trading day. A rule turned
on, or added, is stricter; turned off, or removed, is looser. Outcome bands have no order: any
change waits. Sounds are not rules and always apply. In `[telegram]` (stage 8, D42) the second
recipient is locked like a rule setting; the trader's own summary always applies.

On a marked day (D57) `after_violations` is also held at the first start: the settings in force
the day before apply if they mark the day and the new ones are looser.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable
from datetime import date
from pathlib import Path
from typing import Any

from ..marked import RULE as MARK_RULE
from ..marked import alerts_before, mark
from ..rebuild import read_log
from .engine import OUTCOME_PARAMS, TEMPLATES, RuleSpec
from .params import Param, SettingsError, compare
from .settings import TELEGRAM_PARAMS, Settings, parse

LOCK_META = "alert_settings"
OFF_META = "alerts_off"


def _change(
    rule: str | None,
    param: str | None,
    old: Any,
    new: Any,
    direction: str,
    applied: bool,
    section: str | None = None,
) -> dict[str, Any]:
    change = {
        "rule": rule,  # None = the outcome bands, or the section below
        "param": param,  # None = the whole rule (added or removed)
        "old": old,
        "new": new,
        "direction": direction,
        "applied": applied,
    }
    if section is not None:
        change["section"] = section  # "telegram" (stage 8)
    return change


def _diffs(params: Iterable[Param], old: dict, new: dict) -> list[tuple[Param, Any, Any]]:
    return [
        (p, old.get(p.name), new.get(p.name)) for p in params if old.get(p.name) != new.get(p.name)
    ]


def apply_lock(locked: Settings, new: Settings) -> tuple[Settings, list[dict[str, Any]]]:
    """Settings in force after a restart with `new` on a day locked at `locked`, and the changes."""
    changes: list[dict[str, Any]] = []

    outcome = dict(new.outcome)
    out_diffs = _diffs(OUTCOME_PARAMS, locked.outcome, new.outcome)
    if out_diffs:
        outcome = dict(locked.outcome)
        for p, old, value in out_diffs:
            changes.append(_change(None, p.name, old, value, compare(p, old, value), False))

    before = {s.name: s for s in locked.rules}
    after = {s.name: s for s in new.rules}
    rules: list[RuleSpec] = []
    for name in [*after, *(n for n in before if n not in after)]:
        old, spec = before.get(name), after.get(name)
        if old is None:
            assert spec is not None
            rules.append(spec)
            if spec.settings["enabled"]:
                changes.append(_change(name, None, None, "added", "tighter", True))
            continue
        old_on = old.settings["enabled"]
        if spec is None:
            if old_on:
                rules.append(old)
                changes.append(_change(name, None, "present", "removed", "looser", False))
            continue
        if not old_on:
            rules.append(spec)  # from off to anything: nothing in force was loosened
            if spec.settings["enabled"]:
                changes.append(_change(name, "enabled", False, True, "tighter", True))
            continue
        if old.template != spec.template:
            rules.append(old)
            changes.append(_change(name, "template", old.template, spec.template, "looser", False))
            continue
        diffs = _diffs(TEMPLATES[spec.template].schema(), old.settings, spec.settings)
        directions = [compare(p, a, b) for p, a, b in diffs]
        applied = all(d == "tighter" for d in directions)
        rules.append(spec if applied else old)
        for (p, a, b), d in zip(diffs, directions, strict=True):
            changes.append(_change(name, p.name, a, b, d, applied))

    telegram = dict(new.telegram)
    for p in TELEGRAM_PARAMS:
        if p.tighter is None:
            continue  # the trader's own messages: always as set now
        old, value = locked.telegram.get(p.name, p.default), new.telegram.get(p.name, p.default)
        direction = compare(p, old, value)
        if direction == "same":
            continue
        applied = direction == "tighter"
        if not applied:
            telegram[p.name] = old
        changes.append(_change(None, p.name, old, value, direction, applied, section="telegram"))

    effective = Settings(outcome, rules, new.source, new.sound, telegram)
    return effective, changes


def settings_from_record(effective: dict[str, Any]) -> Settings | None:
    """Settings from the `effective` part of an `alert_settings` record; None if they no longer
    match the rules of this version (then nothing is locked)."""
    try:
        rules = {
            name: {"template": r["template"], **r["params"]}
            for name, r in effective.get("rules", {}).items()
        }
        data = {"outcome": effective.get("outcome", {}), "rules": rules}
        if "telegram" in effective:  # records before stage 8 have none: nothing to lock there
            data["telegram"] = effective["telegram"]
        return parse(data, "locked")
    except (SettingsError, KeyError, TypeError, AttributeError):
        return None


def last_lock(records: Iterable[dict]) -> dict[str, Any] | None:
    """The last `alert_settings` record of a log, or None."""
    found = None
    for rec in records:
        frame = rec.get("frame")
        if rec.get("src") == "meta" and isinstance(frame, dict) and frame.get("type") == LOCK_META:
            found = frame
    return found


def _mark_lock(log_path: Path) -> Settings | None:
    """The settings in force the day before the day of `log_path`, if they mark that day."""
    m = re.fullmatch(r"events_(\d{4}-\d\d-\d\d)", log_path.name.split(".")[0])
    if m is None:
        return None
    day = date.fromisoformat(m.group(1)).isoformat()
    try:
        with open(alerts_before(log_path.parent, day), encoding="utf-8") as fh:
            config = json.loads(fh.readline())  # the config line: what the alerts were made with
    except (OSError, ValueError):
        return None
    before = settings_from_record(config) if isinstance(config, dict) else None
    if before is None:
        return None
    rule = next((s.settings for s in before.rules if s.name == MARK_RULE), None)
    if not rule or not rule["enabled"]:
        return None
    return before if mark(log_path.parent, day, rule["violations"]) else None


def in_force(
    new: Settings, previous: dict[str, Any] | None, log_path: Path
) -> tuple[Settings, list[dict[str, Any]], bool]:
    """`new` under the lock: against `previous`, the day's last `alert_settings` record, or, at the
    day's first start, against the day before on a marked day. Returns the settings in force, the
    changes, and whether nothing was locked."""
    locked = settings_from_record(previous["effective"]) if previous else None
    if locked is None:
        before = _mark_lock(log_path)
        if before is None:
            return new, [], True
        # only what the mark rests on is held; every other setting is free at a day's first start
        held = next(s for s in before.rules if s.name == MARK_RULE)
        telegram = dict(new.telegram)
        if held.settings["action"] == "message":
            telegram["second_recipient"] = before.telegram["second_recipient"]
        rules = [held if s.name == MARK_RULE else s for s in new.rules]
        locked = Settings(new.outcome, rules, new.source, new.sound, telegram)
        effective, changes = apply_lock(locked, new)
        return effective, changes, not changes
    return (*apply_lock(locked, new), False)


def lock_for_day(new: Settings, log_path: Path) -> tuple[Settings, dict[str, Any]]:
    """Lock `new` against the day's log. Returns the settings in force and the `alert_settings`
    record to write (without its `type`)."""
    previous = last_lock(read_log(log_path)) if log_path.is_file() else None
    effective, changes, first = in_force(new, previous, log_path)
    record = effective.config_record()
    del record["type"]
    return effective, {"effective": record, "first": first, "changes": changes}


def settings_for_new_day(new: Settings, log_path: Path) -> tuple[Settings, dict[str, Any]]:
    """`new` as at the first start of the day of `log_path`, for a recorder that ran through
    midnight (D63): nothing of the day before is held, except on a marked day (D57)."""
    effective, changes, first = in_force(new, None, log_path)
    record = effective.config_record()
    del record["type"]
    return effective, {"effective": record, "first": first, "changes": changes}


def describe_change(c: dict[str, Any]) -> str:
    """One line for the console and the report."""
    what = c["rule"] or c.get("section") or "outcome"
    if c["param"]:
        what += f".{c['param']}"
    if c["param"] is None and c["rule"]:
        text = f"{what} {c['new']}"
    else:
        text = f"{what} {_value(c['old'])} -> {_value(c['new'])}"
    when = "now" if c["applied"] else "from the next trading day"
    return f"{text} ({c['direction']}): {when}"


def _value(v: Any) -> str:
    if isinstance(v, list):
        return "[" + ", ".join(str(x) for x in v) + "]"
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, float):
        return f"{v:g}"
    return str(v)
