"""The alert settings form of the app page (stage 9b, D45): the schema out, `alerts.toml` in.

The page posts the settings in the structure of `alerts.toml` (`outcome`, `rules`, `sound`,
`telegram`); `parse` checks them exactly as it checks the file. The file is written back with only
the values that differ from the defaults, so new defaults of later versions still reach the trader.
Before the settings are saved the page shows what the settings lock (D38, D41) will do with them.
"""

from __future__ import annotations

import json
import math
import re
import tomllib
from dataclasses import replace
from pathlib import Path
from typing import Any

from ..breaks import rules_on, speaking, works
from ..files import write_whole
from . import first, modes
from .engine import OUTCOME_PARAMS, TEMPLATES
from .layout import BANDS, LINES, Line, fields, line_for, page, shown
from .lock import in_force, last_lock, lock_records, traded
from .params import Param, SettingsError, validate
from .settings import LOCK_PARAMS, SOUND_PARAMS, TELEGRAM_PARAMS, Settings, load, parse
from .signals import KINDS, kind_of
from .words import change_text, choice_title, param_title, rule_title, setting_text

HEADER = "# Written by the Trade Blackbox app"
_BARE_KEY = re.compile(r"^[A-Za-z0-9_-]+$")
RULE_NAME = re.compile(r"^[a-z][a-z0-9_]{0,39}$")

# The trader's own rules on the page (D46): one fixed instance per kind, shown next to the behavior
# patterns with a switch and its numbers, off until switched on. `fixed` settings are not shown.
# A rule in the file with another name, or with other fixed settings, is listed as it is.
SLOTS = tuple(line for line in LINES.values() if line.template)


def _param(p: Param) -> dict[str, Any]:
    return {
        "name": p.name,
        "title": param_title(p.name),
        "kind": p.kind,
        "default": p.default,
        "help": p.help,
        "allowed": p.describe(),
        "min": p.min,
        "max": p.max,
        "choices": list(p.choices),
        "choice_titles": [choice_title(c) for c in p.choices],
        "tighter": p.tighter,
    }


def form_schema() -> dict[str, Any]:
    """What the page draws: the rules (D139) and, in Settings, the messages."""
    return {
        **page(rule_title, choice_title),
        "quick": first.described(),
        "telegram": [_param(p) for p in TELEGRAM_PARAMS],
    }


def settings_data(s: Settings) -> dict[str, Any]:
    """Settings in the structure of `alerts.toml`, every value spelled out."""
    return {
        "outcome": dict(s.outcome),
        "rules": {r.name: {"template": r.template, **r.settings} for r in s.rules},
        "sound": dict(s.sound),
        "telegram": dict(s.telegram),
        "lock": dict(s.lock),
    }


def _start(line: Line) -> dict[str, Any]:
    """An own rule of the page before the trader touched it."""
    values = {p.name: p.default for p in TEMPLATES[line.kind].schema()}
    return {"template": line.kind, **values, **line.fixed, **line.start, "enabled": False}


def form_data(s: Settings) -> dict[str, Any]:
    """`settings_data` with a line for every own rule of the page, off while the file has none."""
    data = settings_data(s)
    for line in SLOTS:
        data["rules"].setdefault(line.name, _start(line))
    return data


def _differs(params: tuple[Param, ...], values: dict[str, Any]) -> dict[str, Any]:
    return {p.name: values[p.name] for p in params if values.get(p.name, p.default) != p.default}


def minimal(s: Settings) -> dict[str, Any]:
    """Only what differs from the defaults. A behavior pattern left as it is gets no table; an
    own rule always keeps its table, its `template` and its own settings."""
    rules: dict[str, dict[str, Any]] = {}
    for r in s.rules:
        cls = TEMPLATES[r.template]
        diff = _differs(cls.schema(), r.settings)
        if cls.builtin and r.name == r.template:
            if diff:
                rules[r.name] = diff
        else:  # an own rule reads better with its own settings spelled out
            own = {p.name: r.settings[p.name] for p in cls.params}
            rules[r.name] = {"template": r.template, **diff, **own}
    return {
        "outcome": _differs(OUTCOME_PARAMS, s.outcome),
        "rules": rules,
        "sound": _differs(SOUND_PARAMS, s.sound),
        "telegram": _differs(TELEGRAM_PARAMS, s.telegram),
        "lock": _differs(LOCK_PARAMS, s.lock),
    }


def _key(name: str) -> str:
    return name if _BARE_KEY.match(name) else json.dumps(name)


def _value(v: Any) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, int):
        return str(v)
    if isinstance(v, float):
        if not math.isfinite(v):
            raise SettingsError(f"{v!r} cannot be written to alerts.toml")
        return repr(v)
    if isinstance(v, str):
        return json.dumps(v)  # a TOML basic string: JSON escapes are valid TOML escapes
    if isinstance(v, list):
        return "[" + ", ".join(_value(x) for x in v) + "]"
    raise SettingsError(f"{v!r} cannot be written to alerts.toml")


def _table(lines: list[str], header: str, values: dict[str, Any]) -> None:
    lines.append("")
    lines.append(f"[{header}]")
    for k, v in values.items():
        lines.append(f"{_key(k)} = {_value(v)}")


def dumps(s: Settings, written: str) -> str:
    """`alerts.toml` text for `s`: a header, then only the non-default values."""
    data = minimal(s)
    lines = [
        f"{HEADER} on {written}.",
        "# Only settings that differ from the defaults: alerts.example.toml lists them all.",
    ]
    if s.locked:
        lines.append("# Mode Steady: a change that loosens a rule waits until tomorrow.")
    if data["lock"]:
        _table(lines, "lock", data["lock"])
    if data["outcome"]:
        _table(lines, "outcome", data["outcome"])
    for name, values in data["rules"].items():
        _table(lines, f"rules.{_key(name)}", values)
    for section in ("sound", "telegram"):
        if data[section]:
            _table(lines, section, data[section])
    return "\n".join(lines) + "\n"


def from_form(
    data: Any,
    existing: set[str] | frozenset[str] = frozenset(),
    sound: dict[str, Any] | None = None,
) -> Settings:
    """Check the posted form like the file. A new own-rule name must be a plain lowercase word;
    names already in the file are kept as they are. The sounds have a card of their own that saves
    at once (D134), so those of the form, which may be older, are not read: `sound` stays."""
    if not isinstance(data, dict):
        raise SettingsError("settings: expected an object")
    data = {k: v for k, v in data.items() if k != "sound"}
    rules = data.get("rules", {})
    if isinstance(rules, dict):
        for name in rules:
            if name not in existing and not RULE_NAME.match(str(name)):
                raise SettingsError(
                    f"rules.{name}: a rule name is 1-40 lowercase letters, digits or _, "
                    "starting with a letter"
                )
    s = parse(data, "the app page")
    return s if sound is None else replace(s, sound=dict(sound))


def with_zone(s: Settings, zone: Any) -> Settings:
    """`s` for the website: "local" is the clock of the computer that runs the rules, there the
    server's, so a rule that goes by the clock gets `zone`, the time zone of the trader's browser
    (D137). The other rules keep "local": a change nobody sees would make the whole rule wait for
    the next trading day (D41)."""
    clock = [
        r.name for r in s.rules if r.settings.get("timezone") == "local" and _by_clock(r.settings)
    ]
    if not clock:
        return s
    if zone != "local":
        data = settings_data(s)
        for name in clock:
            data["rules"][name]["timezone"] = zone
        try:
            return parse(data, "the app page")
        except SettingsError:
            pass  # no such zone
    on = [r.name for r in s.rules if r.name in clock and r.settings["enabled"]]
    if on:
        raise SettingsError(
            f"{rule_title(on[0])}: no time zone. Reload the page and save again, or type a name "
            'such as "America/New_York".'
        )
    return s


def with_sound(existing: Settings, values: Any, *, files: bool) -> Settings:
    """`existing` with the values given in the card "Sounds" (D134). `files`: also the trader's own
    .wav files, on the PC only, where a path means something."""
    known = tuple(p for p in SOUND_PARAMS if files or p.kind != "wav")
    if not isinstance(values, dict) or not values:
        raise SettingsError("sound: expected an object")
    errors: list[str] = []
    checked = validate(known, values, "sound", errors)
    if errors:
        raise SettingsError("; ".join(errors))
    return replace(existing, sound={**existing.sound, **{k: checked[k] for k in values}})


def sound_data(s: Settings, *, files: bool) -> dict[str, Any]:
    """What the card "Sounds" shows."""
    return {p.name: s.sound[p.name] for p in SOUND_PARAMS if files or p.kind != "wav"}


ONLY_AFTER = "Only an entry, or an order for one, after you ended the day sounds."


def silent_sounds(saved: Settings, log_path: Path | None) -> dict[str, Any]:
    """What the card "Sounds" says of the rules in force today (D161): `off`, the rows that stay
    silent because no rule of theirs is on, each with the reason; `top`, the sentence above the rows
    when none of them has a rule: its first words and the rest."""
    rules = _hold(saved, log_path)[0].rules
    on = [
        (r.template, r.settings) for r in rules
        if r.settings["enabled"] and not TEMPLATES[r.template].always
    ]  # fmt: skip
    top = None
    if not any(works(name, p) for name, p in on):
        top = ["Usual risk is not set." if on else "No rule is on.", ONLY_AFTER]
    heard: set[str | None] = set()
    limits = False
    for name, p in speaking(on, marked=True):
        level = p["severity"]
        heard.add(kind_of(TEMPLATES[name].codes[0], level))
        limits |= name in ("daily_limit", "session_deadline") or level == "limit"
        # what the rule reports at a level of its own
        if name == "no_stop":
            heard.add("info")  # a short time without a stop
        elif name in ("scheduled_break", "size_vs_base") and level != "info":
            heard.add("pause")  # an entry in the break; the pause after the trade
        elif name == "loss_streak" and level != "info":
            heard.add("violation")  # an entry during the pause
    off = {
        k.name: "Its rule is off." if k.name in ("no_stop", "stop_moved", "no_plan")
        else "None of its rules is on."
        for k in KINDS if k.name not in (*heard, "limit", "after_limit")
    }  # fmt: skip
    if "pause" in off:  # `resting_order` is always on (D186)
        off["pause"] = "None of its rules is on: only an order after you end the day sounds."
    if not limits:
        off["limit"] = "No limit is on."
        off["after_limit"] = "No limit is on: this sounds only after you end the day."
    return {"off": off, "top": top}


def _same(a: Settings, b: Settings) -> bool:
    return settings_data(a) == settings_data(b)


def write(s: Settings, path: Path, written: str) -> str | None:
    """Write `path`; returns the backup's name when the old file was kept as one.

    A file not written by the app (edited by hand, with comments) is copied to
    `alerts.toml.bak` first. The text is read back and must give the same settings.
    """
    text = dumps(s, written)
    if not _same(parse(tomllib.loads(text), "check"), s):
        raise SettingsError("the settings could not be written faithfully")  # a bug, not the user
    backup = None
    if path.is_file():
        old = path.read_bytes()
        if not old.decode("utf-8", "replace").startswith(HEADER):
            bak = path.with_name(path.name + ".bak")
            bak.write_bytes(old)
            backup = bak.name
    path.parent.mkdir(parents=True, exist_ok=True)
    write_whole(path, text)
    return backup


def current(path: Path) -> tuple[Settings, str | None]:
    """The settings in the file (defaults without one), or the defaults and the file's error."""
    try:
        return load(path), None
    except SettingsError as exc:
        return parse({}, "defaults"), str(exc)


def _hold(s: Settings, log_path: Path | None) -> tuple[Settings, list[dict[str, Any]], bool]:
    """`in_force` for the day of `log_path`; without one, in the demo, nothing is held."""
    if log_path is None:
        return s, [], True
    return in_force(s, last_lock(lock_records(log_path)), log_path)


def moment(log_path: Path | None, first: bool, site: bool, demo: bool) -> modes.Moment:
    """When and where the rules are changed; first: nothing is held yet today."""
    recorded = log_path is not None and last_lock(lock_records(log_path)) is not None
    return modes.Moment(
        site=site,
        demo=demo,
        traded=log_path is not None and traded(log_path),
        recorded=recorded or not first,
    )


def lock_preview(s: Settings, log_path: Path | None) -> dict[str, Any]:
    """What the settings lock does with `s` at the next start today: the same `apply_lock` that
    `record` runs through `lock_for_day`. `first`: nothing is held, because nothing was recorded
    with alerts today or before the first trade ever, which `traded` tells apart (D140).
    `locked`: whether the lock holds in the settings in force then (D105)."""
    effective, changes, free = _hold(s, log_path)
    return {
        "first": free,
        "traded": log_path is not None and traded(log_path),
        "locked": effective.locked,
        "changes": [{**c, "text": change_text(c)} for c in changes],
    }


def _by_clock(settings: dict[str, Any]) -> bool:
    return "timezone" in settings and settings.get("mode", "time") == "time"


def mode_now(
    saved: Settings, log_path: Path | None, *, site: bool = False, demo: bool = False
) -> dict[str, Any]:
    """The sign of the mode in force (`modes.sign`)."""
    effective, _, free = _hold(saved, log_path)
    on = rules_on((r.template, r.settings) for r in effective.rules)
    return modes.sign(effective.locked, saved, moment(log_path, free, site, demo), on)


def page_state(
    saved: Settings,
    error: str | None,
    log_path: Path | None,
    folder: Path | None = None,
    *,
    site: bool = False,
    day: modes.Today | None = None,
    logs: Path | None = None,
) -> dict[str, Any]:
    """What the page gets of the rules: the form, the saved settings and those in force today, which
    differ while a saved change waits for the next trading day. `folder`: of the rules file, for
    the first rules (D187); None in the demo and without a key, where there are none to choose;
    `logs`: of the days, where they are kept apart from it.
    `site`: saved rules apply at once, on the PC at the next start; `day`: what the day has so far,
    None while nothing is recorded."""
    effective, changes, free = _hold(saved, log_path)
    waiting = [c for c in changes if not c["applied"]] if error is None else []
    at = moment(log_path, free, site, demo=log_path is None)
    on = rules_on((r.template, r.settings) for r in effective.rules)
    return {
        "schema": form_schema(),
        "current": form_data(saved),
        "in_force": form_data(effective),
        "pending": [{**c, "text": change_text(c)} for c in waiting],
        "first": free,
        "traded": at.traded,
        "locked": effective.locked,
        "saved_mode": modes.mode_of(saved),
        "default_mode": modes.mode_of(parse({}, "defaults")),
        "mode": modes.sign(effective.locked, saved, at, on),
        "modes": modes.cards(at),
        "same": modes.SAME,
        "both": modes.every_mode(at),
        "waits": modes.waiting(waiting, effective, at, day),
        "renamed": modes.renamed(effective.locked, saved) if at.traded else None,
        "first_rules": folder is not None and error is None and first.due(folder, saved, logs),
    }


def read_page(
    body: dict[str, Any],
    saved: Settings,
    log_path: Path | None,
    *,
    site: bool = False,
    day: modes.Today | None = None,
) -> tuple[Settings, dict[str, Any]]:
    """The settings the page posts and what comes of them: `lock_preview` with `edits`, the changes
    against the saved settings in words, each with its `when`, `notes`, what the trader should know
    before the save, and `saved`, what the page says after it (`modes`). site: rules by the clock go
    by the trader's zone (D137)."""
    held = _hold(saved, log_path)[0]
    posted = body.get("settings")
    if isinstance(posted, dict) and body.get("mode") in modes.NAMES:
        posted = {**posted, "lock": modes.lock_of(body["mode"])}
    new = from_form(posted, {r.name for r in saved.rules}, saved.sound)
    new = _tidy(new, saved, held)
    zone = body.get("timezone") if site else None
    if site:
        new = with_zone(new, zone)
    preview = lock_preview(new, log_path)
    edits = _edits(form_data(saved), form_data(new), preview["changes"], zone)
    at = moment(log_path, preview["first"], site, demo=log_path is None)
    after = _hold(new, log_path)[0]
    notes = modes.answer(edits, held, after, new, preview["first"], at, day)
    return new, {
        **preview,
        "edits": edits,
        "notes": notes,
        "saved": modes.saved_words(edits, new, at),
    }


def _tidy(new: Settings, saved: Settings, held: Settings) -> Settings:
    """`new` without what the trader could not see. A field that is not shown goes as it holds
    today: a change nobody sees would make the whole rule wait for the next trading day (D41). An
    own rule that is off and untouched is not written."""
    data, today = settings_data(new), form_data(held)["rules"]
    known = {r.name for r in saved.rules}
    for line in SLOTS:
        if line.name not in known and data["rules"].get(line.name) == _start(line):
            del data["rules"][line.name]
    for name, values in data["rules"].items():
        line, now = line_for(name, values["template"], values), today.get(name)
        if line and now and now["template"] == values["template"]:
            hidden = [f.param for f in fields(line) if not shown(f, values)]
            values.update({param: now[param] for param in hidden})
    hidden = [f.param for f in BANDS[-1] if not shown(f, data["outcome"])]
    data["outcome"].update({param: held.outcome[param] for param in hidden})
    return parse(data, "the app page")


def _edits(
    before: dict[str, Any], after: dict[str, Any], changes: list[dict[str, Any]], zone: Any
) -> list[dict[str, Any]]:
    """What differs from the saved settings, one row a change: `rule` (None: the bands or the mode),
    `param`, `section`, `text`, and `waits`, whether the lock holds it until the next trading day.
    zone: the browser's, which a rule gets on saving (D137), so there it is no edit of the
    trader."""
    held = {(c.get("section"), c["rule"], c["param"]) for c in changes if not c["applied"]}
    out: list[dict[str, Any]] = []

    def add(rule: str | None, param: str | None, text: str, section: str | None = None) -> None:
        row = {"rule": rule, "param": param, "text": text}
        out.append(row | {"waits": (section, rule, param) in held})
        if section is not None:
            out[-1]["section"] = section

    names = [*LINES, *(n for n in before["rules"] if n not in LINES)]
    for name in names:
        old, new = before["rules"].get(name), after["rules"].get(name)
        if old is None:
            continue
        title = rule_title(name)
        if new is None:
            add(name, None, f"{title}: removed")
        elif old["enabled"] != new["enabled"]:
            add(name, "enabled", f"{title}: {'on' if new['enabled'] else 'off'}")
        else:
            line = line_for(name, new["template"], new)
            for f in fields(line) if line else ():
                was, now = old.get(f.param), new.get(f.param)
                if f.units and old.get(f.units[0]) != new.get(f.units[0]):
                    unit = f.units[0]
                    add(name, unit, title + setting_text(name, unit, old[unit], new[unit]))
                if was == now or not shown(f, new):
                    continue
                clock = old["enabled"] and _by_clock(old)
                if f.param == "timezone" and was == "local" and now == zone and not clock:
                    continue
                add(name, f.param, title + setting_text(name, f.param, was, now, new))
    for f in BANDS[-1]:
        was, now = before["outcome"][f.param], after["outcome"][f.param]
        if was != now and shown(f, after["outcome"]):
            add(None, f.param, BANDS[1] + setting_text(None, f.param, was, now))
    if before["lock"] != after["lock"]:
        add(None, "enabled", modes.MODE_CHANGE[after["lock"]["enabled"]], "lock")
    return out
