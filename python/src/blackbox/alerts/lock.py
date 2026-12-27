"""Settings lock (D38): a change that loosens a rule waits for the next trading day, a change that
tightens it takes effect at once.

`record` writes the settings in force into the raw log as a `meta` record (`alert_settings`) at
every start, with the changes against the settings in force before. The next start on the same
trading day locks against the last of them, so the lock survives a restart and can be read back
from the log. A start with `--no-alerts` writes `alerts_off`.

A rule moves as a whole: if every changed setting of it is stricter, the new rule applies now;
if any one loosens, the rule keeps the locked settings until the next trading day. A rule turned
on, or added, is stricter; turned off, or removed, is looser. Outcome bands have no order: any
change waits. Sounds are not rules and always apply, a rule's own mark "Sound" too (D134). In
`[telegram]` (stage 8, D42) the second recipient is locked like a rule setting; the trader's own
summary always applies.

The trader may turn the lock off (`[lock]`, D105): from the next trading day on; turned on, it
holds at once. Without it a looser rule applies at once too. Every change counts from the moment it
was saved, the stricter ones as well (D156): `day_versions` gives the settings the day ran with and
since when, so what was broken before stays broken, and what was no break does not become one.
Three things wait for the next trading day either way: the second recipient turned off,
`after_violations` made looser, and the outcome bands, so that one day is measured with one measure.

It starts with the first trade ever recorded in the trader's folder (`traded`, D140): until then
no rule has judged anything, so every change applies at once and none is on the day's record.

On a marked day (D57) `after_violations` is also held at the first start: the settings in force
the day before apply if they mark the day and the new ones are looser.
"""

from __future__ import annotations

import contextlib
import json
import re
from collections.abc import Iterable
from datetime import date
from functools import lru_cache
from pathlib import Path
from typing import Any

from ..files import is_file, lines_of, open_file, open_text, stat_file
from ..logfiles import open_log
from ..marked import RULE as MARK_RULE
from ..marked import alerts_before, mark
from ..rebuild import _Builder, read_log
from .engine import OUTCOME_PARAMS, TEMPLATES, RuleSpec, params_id
from .params import FREE, Param, SettingsError, compare
from .settings import LOCK_PARAMS, TELEGRAM_PARAMS, Settings, parse

LOCK_META = "alert_settings"
_SECTIONS = ("outcome", "telegram", "lock")  # of `effective`, beside the rules
OFF_META = "alerts_off"
_DAY_FILE = re.compile(r"(?:events_(\d{4}-\d\d-\d\d)\.jsonl(?:\.gz)?|fills_(\d{4}-\d\d-\d\d)\.csv)")


@lru_cache(maxsize=1024)
def _has_fill(path: Path, size: int, mtime_ns: int) -> bool:
    """size, mtime_ns: a log that did not grow is not read again."""
    builder = _Builder()
    for rec in read_log(path, market=False):
        builder.feed(rec)
        if builder.fills:
            return True
    builder.flush()
    return bool(builder.fills)


def traded(log_path: Path) -> bool:
    """Whether the folder of `log_path` has a trade up to that day: from the first one on, the
    settings lock holds (D140). A closed day is told by its table of fills, without its log."""
    logs, tables = {}, {}
    last = _DAY_FILE.fullmatch(log_path.name)
    try:
        for path in log_path.parent.iterdir():
            m = _DAY_FILE.fullmatch(path.name)
            if m and not (last and (m[1] or m[2]) > last[1]):
                (logs if m[1] else tables)[m[1] or m[2]] = path
    except OSError:
        return False
    for _, table in sorted(tables.items(), reverse=True):
        try:
            with open_file(table) as fh:
                if fh.readline() and fh.readline():
                    return True
        except OSError:
            continue  # being written again
    for day, log in sorted(logs.items(), reverse=True):
        # a log is compressed after its tables were written, so an empty table is the answer
        if day in tables and log.suffix == ".gz":
            continue
        try:
            seen = stat_file(log)
            if _has_fill(log, seen.st_size, seen.st_mtime_ns):
                return True
        except (OSError, EOFError):
            continue  # compressed or removed meanwhile, or damaged
    return False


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
        change["section"] = section  # "telegram" (stage 8) or "lock" (D105)
    return change


def _diffs(params: Iterable[Param], old: dict, new: dict) -> list[tuple[Param, Any, Any]]:
    return [
        (p, old.get(p.name), new.get(p.name)) for p in params if old.get(p.name) != new.get(p.name)
    ]


def apply_lock(locked: Settings, new: Settings) -> tuple[Settings, list[dict[str, Any]]]:
    """Settings in force after a restart with `new` on a day locked at `locked`, and the changes."""
    changes: list[dict[str, Any]] = []
    free = not locked.locked and not new.locked  # no lock before this change and none after it

    lock = dict(new.lock)
    for p, old, value in _diffs(LOCK_PARAMS, locked.lock, new.lock):
        direction = compare(p, old, value)
        if direction != "tighter":
            lock[p.name] = old
        changes.append(
            _change(None, p.name, old, value, direction, direction == "tighter", section="lock")
        )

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
        loose = free and name != MARK_RULE  # a looser rule applies now
        if spec is None:
            if old_on:
                if not loose:
                    rules.append(old)
                changes.append(_change(name, None, "present", "removed", "looser", loose))
            continue
        if not old_on:
            rules.append(spec)  # from off to anything: nothing in force was loosened
            if spec.settings["enabled"]:
                changes.append(_change(name, "enabled", False, True, "tighter", True))
            continue
        if old.template != spec.template:
            rules.append(spec if loose else old)
            changes.append(_change(name, "template", old.template, spec.template, "looser", loose))
            continue
        diffs = _diffs(TEMPLATES[spec.template].schema(), old.settings, spec.settings)
        directions = [compare(p, a, b) for p, a, b in diffs]
        applied = loose or all(d in ("tighter", FREE) for d in directions)
        if not applied and FREE in directions:  # its sound does not wait with the rest
            kept = {**old.settings, "channels": spec.settings["channels"]}
            old = RuleSpec(name, old.template, kept, params_id(old.template, kept))
        rules.append(spec if applied else old)
        for (p, a, b), d in zip(diffs, directions, strict=True):
            changes.append(_change(name, p.name, a, b, d, applied or d == FREE))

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

    effective = Settings(outcome, rules, new.source, new.sound, telegram, lock)
    return effective, changes


def settings_from_record(effective: dict[str, Any]) -> Settings | None:
    """Settings from the `effective` part of an `alert_settings` record; None if they no longer
    match the rules of this version."""
    try:
        rules = {
            name: {"template": r["template"], **r["params"]}
            for name, r in effective.get("rules", {}).items()
        }
        data = {"outcome": effective.get("outcome", {}), "rules": rules}
        if "telegram" in effective:  # records before stage 8 have none: nothing to lock there
            data["telegram"] = effective["telegram"]
        if "lock" in effective:  # records before D105 have none: the lock was always on
            data["lock"] = effective["lock"]
        found = parse(data, "locked", recorded=True)
        unread = effective.get("unread") or ()  # not the defaults in their place (`_mended`)
        found.rules = [s for s in found.rules if s.name not in unread]
        return found
    except (SettingsError, KeyError, TypeError, AttributeError):
        return None


def last_lock(records: Iterable[dict]) -> dict[str, Any] | None:
    """The last `alert_settings` record of a log, or None. One that this version cannot read whole
    comes with what can be read of the day (`_mended`)."""
    frames = [f for _, f in _lock_frames(records)]
    if not frames:
        return None
    return frames[-1] | {"effective": _mended([f.get("effective") for f in frames])}


def _lock_frames(records: Iterable[dict]) -> list[tuple[Any, dict[str, Any]]]:
    return [
        (rec.get("recv_ms"), rec["frame"]) for rec in records
        if rec.get("src") == "meta" and isinstance(rec.get("frame"), dict)
        and rec["frame"].get("type") == LOCK_META
    ]  # fmt: skip


def _mended(effective: list[Any]) -> dict[str, Any]:
    """The last of the day's settings in force, as this version can read them (D169): a rule or a
    section it cannot read is taken from the newest record before it where it can. A rule read in
    none is named in `unread`, and nothing holds it; every other one stays locked."""
    records = [e for e in effective if isinstance(e, dict)]
    if not records:
        return {}
    last = records[-1]
    if settings_from_record(last) is not None:
        return last
    out = {k: v for k, v in last.items() if k not in ("rules", *_SECTIONS)}
    for section in _SECTIONS:
        for e in reversed(records):
            if section in e and settings_from_record({section: e[section]}) is not None:
                out[section] = e[section]
                break
    rules, unread = {}, []
    for name in last["rules"] if isinstance(last.get("rules"), dict) else ():
        for e in reversed(records):
            table = e.get("rules")
            rule = table.get(name) if isinstance(table, dict) else None
            if rule is not None and settings_from_record({"rules": {name: rule}}) is not None:
                rules[name] = rule
                break
        else:
            unread.append(name)
    return out | {"rules": rules, "unread": unread}


def _mark_lock(log_path: Path) -> Settings | None:
    """The settings in force the day before the day of `log_path`, if they mark that day."""
    m = re.fullmatch(r"events_(\d{4}-\d\d-\d\d)", log_path.name.split(".")[0])
    if m is None:
        return None
    day = date.fromisoformat(m.group(1)).isoformat()
    rows = []
    try:
        with open_text(alerts_before(log_path.parent, day), errors="replace") as fh:
            for line in fh:
                if '"rules"' in line:
                    with contextlib.suppress(ValueError):  # a line cut by a crash
                        rows.append(json.loads(line))
    except OSError:
        return None
    rows = [r for r in rows if isinstance(r, dict)]
    # what the alerts were made with: the config line, or the last change during the day (D105)
    config = next((r for r in reversed(rows) if r.get("type") in ("settings", "config")), None)
    before = settings_from_record(config) if config else None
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
    changes, and whether nothing was locked, as before the first trade ever (D140)."""
    held = previous is not None and traded(log_path)
    locked = settings_from_record(previous["effective"]) if held else None
    if locked is None:
        before = _mark_lock(log_path)
        if before is None:
            return new, [], True
        # only what the mark rests on is held; every other setting is free at a day's first start
        rule = next(s for s in before.rules if s.name == MARK_RULE)
        telegram = dict(new.telegram)
        if rule.settings["action"] == "message":
            telegram["second_recipient"] = before.telegram["second_recipient"]
        rules = [rule if s.name == MARK_RULE else s for s in new.rules]
        locked = Settings(new.outcome, rules, new.source, new.sound, telegram, new.lock)
        effective, changes = apply_lock(locked, new)
        return effective, changes, not changes
    return (*apply_lock(locked, new), False)


def lock_for_day(new: Settings, log_path: Path) -> tuple[Settings, dict[str, Any]]:
    """Lock `new` against the day's log. Returns the settings in force and the `alert_settings`
    record to write (without its `type`). Read before the recording starts, so without prices."""
    previous = last_lock(read_log(log_path, market=False)) if is_file(log_path) else None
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
    return effective, {"effective": record, "first": first, "new_day": True, "changes": changes}


def day_versions(records: Iterable[dict]) -> list[tuple[int, Settings]]:
    """The settings a day ran with, oldest first, each with the PC time it applies from (D105).

    A change during the day begins a version, whichever way it goes: a rule judges while it is on
    (D156). The settings of a new day, a change before the first trade ever (D140) and one that no
    rule judges by, as where its alerts go, replace the version before them. A record that this
    version cannot read whole counts with what it can read; a rule it cannot is judged by its next
    settings that can be read, so that its alerts of the morning stay (D169)."""
    out: list[tuple[int, Settings]] = []
    seen: list[Any] = []
    unread: dict[str, list[Settings]] = {}  # rule -> the versions that wait for it
    for recv, frame in _lock_frames(records):
        if not isinstance(frame.get("effective"), dict) or not isinstance(recv, int):
            continue
        seen.append(frame["effective"])
        effective = _mended(seen)
        settings = settings_from_record(effective)
        if settings is None:
            continue
        for spec in settings.rules:
            for waiting in unread.pop(spec.name, ()):
                waiting.rules.append(spec)
        for name in effective.get("unread") or ():
            unread.setdefault(name, []).append(settings)
        settings.source = str(effective.get("source") or settings.source)
        begins = any(
            c.get("applied") and c["direction"] != FREE and c.get("section") != "telegram"
            for c in frame.get("changes") or []
        )
        if out and (not begins or frame.get("first") or frame.get("new_day")):
            out[-1] = (out[-1][0], settings)
        else:
            out.append((recv, settings))
    return out


def loosened(before: Iterable[RuleSpec], after: Iterable[RuleSpec]) -> list[dict[str, Any]]:
    """What became looser between two sets of rules in force: the marks of the day (D105)."""
    now = {s.name: s for s in after if s.settings["enabled"]}
    out = []
    for old in before:
        if not old.settings["enabled"]:
            continue
        who = {"rule": old.name, "template": old.template, "count": old.settings.get("count")}
        new = now.get(old.name)
        if new is None or new.template != old.template:
            out.append({**who, "param": None, "old": True, "new": False})
            continue
        for p, a, b in _diffs(TEMPLATES[old.template].schema(), old.settings, new.settings):
            if compare(p, a, b) == "looser":
                out.append({**who, "param": p.name, "old": a, "new": b})
    return out


def settings_row(
    settings: Settings, recv_ms: int, day: str, rules: Iterable[RuleSpec], marks: list[dict]
) -> dict[str, Any]:
    """The line `alerts_<day>.jsonl` gets when settings take effect during the day (D105). `rules`:
    as they apply that day, with a limit already reached as it was."""
    row = {**settings.config_record(), "type": "settings", "recv_ms": recv_ms, "trading_day": day}
    for s in rules:
        row["rules"][s.name] = {
            "template": s.template,
            "params_id": s.params_id,
            "params": s.settings,
        }
    return {**row, "loosened": marks}


def lock_records(log_path: Path):
    """Only the `alert_settings` lines of a day log: a full day of ticks is large, and the page asks
    for a preview at every click."""
    if not is_file(log_path):
        return
    with open_log(log_path) as fh:
        for line in lines_of(fh, log_path):
            if b'"alert_settings"' not in line:
                continue
            try:
                rec = json.loads(line)
            except ValueError:
                continue
            if isinstance(rec, dict):
                yield rec


def describe_change(c: dict[str, Any]) -> str:
    """One line for the console, with the names of the file; the pages take `words.change_text`."""
    what = c["rule"] or c.get("section") or "outcome"
    if what == "lock":
        when = "now" if c["applied"] else "from the next trading day"
        return f"mode {'Flexible -> Steady' if c['new'] else 'Steady -> Flexible'}: {when}"
    if c["param"]:
        what += f".{c['param']}"
    if c["param"] is None and c["rule"]:
        text = f"{what} {c['new']}"
    else:
        text = f"{what} {_value(c['old'])} -> {_value(c['new'])}"
    when = "now" if c["applied"] else "from the next trading day"
    return f"{text}: {when}" if c["direction"] == FREE else f"{text} ({c['direction']}): {when}"


def _value(v: Any) -> str:
    if isinstance(v, list):
        return "[" + ", ".join(str(x) for x in v) + "]"
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, float):
        return f"{v:g}"
    return str(v)
