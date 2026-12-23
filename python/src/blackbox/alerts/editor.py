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

from .engine import OUTCOME_PARAMS, TEMPLATES
from .lock import in_force, last_lock, lock_records
from .params import Param, SettingsError, validate
from .settings import LOCK_PARAMS, SOUND_PARAMS, TELEGRAM_PARAMS, Settings, load, parse
from .words import OWN_RULES, change_text, choice_title, param_title, rule_title

HEADER = "# Written by the Trade Blackbox app"
_BARE_KEY = re.compile(r"^[A-Za-z0-9_-]+$")
RULE_NAME = re.compile(r"^[a-z][a-z0-9_]{0,39}$")

# The trader's own rules on the page (D46): one fixed instance per kind, shown next to the behavior
# patterns with a switch and its numbers, off until switched on. `fixed` settings are not shown.
# A rule in the file with another name, or with other fixed settings, is listed as it is.
SLOTS = (
    ("max_trades", "daily_limit", OWN_RULES["max_trades"], {"count": "trades"}),
    ("max_losses", "daily_limit", OWN_RULES["max_losses"], {"count": "losses"}),
    ("max_loss_usd", "daily_limit", OWN_RULES["max_loss_usd"], {"count": "loss_usd"}),
    ("max_loss_r", "daily_limit", OWN_RULES["max_loss_r"], {"count": "loss_r"}),
    ("max_rule_breaks", "daily_limit", OWN_RULES["max_rule_breaks"], {"count": "breaks"}),
    ("stop_within", "stop_within", OWN_RULES["stop_within"], {}),
    ("no_add_to_loser", "no_add_to_loser", "No adding to a losing position", {}),
    ("trading_hours", "trading_hours", "Trading hours", {}),
)
# What a line starts with when it is not the template's default
SLOT_START = {"max_rule_breaks": {"max": 3}}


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
    """Everything the page needs to draw the form; the same declarations as validation uses."""
    return {
        "outcome": [_param(p) for p in OUTCOME_PARAMS],
        "telegram": [_param(p) for p in TELEGRAM_PARAMS],
        "lock": [_param(p) for p in LOCK_PARAMS],
        "slots": [
            {
                "name": name,
                "template": template,
                "title": title,
                "fixed": fixed,
                "start": SLOT_START.get(name, {}),
            }
            for name, template, title, fixed in SLOTS
        ],
        "templates": [
            {
                "template": cls.template,
                "title": cls.title,
                "description": cls.description,
                "behavior_pattern": cls.builtin,
                "params": [_param(p) for p in cls.schema()],
            }
            for cls in TEMPLATES.values()
        ],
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
        lines.append(
            "# The settings lock (D38): a change that loosens a rule waits for the next day."
        )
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
        r.name
        for r in s.rules
        if r.settings.get("timezone") == "local" and r.settings.get("mode", "time") == "time"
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
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8", newline="\n")
    tmp.replace(path)
    return backup


def current(path: Path) -> tuple[Settings, str | None]:
    """The settings in the file (defaults without one), or the defaults and the file's error."""
    try:
        return load(path), None
    except SettingsError as exc:
        return parse({}, "defaults"), str(exc)


def lock_preview(s: Settings, log_path: Path) -> dict[str, Any]:
    """What the settings lock does with `s` at the next start today: the same `apply_lock` that
    `record` runs through `lock_for_day`. `first`: nothing was recorded with alerts today, so
    everything applies. `locked`: whether the lock holds in the settings in force then (D105)."""
    effective, changes, first = in_force(s, last_lock(lock_records(log_path)), log_path)
    return {
        "first": first,
        "locked": effective.locked,
        "changes": [{**c, "text": change_text(c)} for c in changes],
    }
