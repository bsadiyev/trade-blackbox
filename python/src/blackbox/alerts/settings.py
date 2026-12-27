"""Load `alerts.toml`: outcome bands and rule instances, checked against each rule's schema.

Layout:

    [outcome]               # loss / scratch / win (D30, D33)
    r_band = 0.1

    [rules.fast_reentry]    # a behavior pattern: the table name is the template
    window_sec = 90

    [rules.five_trades]     # an own rule: any name, `template` says which
    template = "daily_limit"
    count = "trades"
    max = 5

    [sound]                 # D134: how each kind of alert sounds; no part of any rule
    volume = 80
    no_stop_mode = "repeat"
    pause = "C:/sounds/pause.wav"    # your own file for one of the six sounds

    [telegram]              # stage 8 (D42); the token and chat ids live in .env
    summary = true
    second_recipient = false

    [lock]                  # the settings lock (D38, D105): one switch for every rule
    enabled = true

Without the file every behavior pattern runs with its defaults and there are no own rules.
"""

from __future__ import annotations

import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..files import NotPlain, is_file, open_file
from . import rules as _rules  # noqa: F401  (registers the templates)
from .engine import OUTCOME_PARAMS, TEMPLATES, RuleSpec, params_id
from .params import Param, SettingsError, validate
from .signals import KINDS, OFF, ONCE, REPEAT, SOUNDS

DEFAULT_FILE = "alerts.toml"
SECTIONS = ("outcome", "rules", "sound", "telegram", "lock")

_OWN_SOUND = {
    "pause": "a pause, a position without a stop",
    "violation": "a broken rule, a stop moved away",
    "after_limit": "an entry or an add after the limit",
    "no_plan": "an entry without a day plan",
    "limit": "a limit reached",
    "info": "an info alert",
}
SOUND_PARAMS = (
    Param("on", "bool", True, "All sounds. Turned off, the choices below are kept."),
    Param("volume", "int", 100, "Volume of every sound, in percent.", 10, 100),
    *(
        Param(
            f"{k.name}_mode",
            "choice",
            k.mode,
            k.help + (f' "repeat" goes on until {k.until}.' if k.until else ""),
            choices=(OFF, ONCE, REPEAT) if k.until else (OFF, ONCE),
        )
        for k in KINDS
    ),
    *(Param(s, "wav", "", f"Your own .wav file for {_OWN_SOUND[s]}.") for s in SOUNDS),
)

# Stage 8 (D42). `summary` is the trader's own message and always applies, like the sounds;
# `second_recipient` is under the settings lock (D38): on at once, off from the next trading day.
TELEGRAM_PARAMS = (
    Param(
        "summary",
        "bool",
        True,
        "Send yourself the day summary when recording stops.",
    ),
    Param(
        "second_recipient",
        "bool",
        False,
        "Send limit alerts and the day summary to a second person you chose. "
        "Turning it off takes effect tomorrow.",
        tighter="higher",
    ),
)

LOCK_PARAMS = (
    Param(
        "enabled",
        "bool",
        True,
        "Steady: a change that loosens a rule waits until tomorrow. Off is Flexible: it applies at "
        "once. Turning it off takes effect tomorrow; turning it on, at once.",
        tighter="higher",
    ),
)


@dataclass
class Settings:
    outcome: dict[str, Any]
    rules: list[RuleSpec] = field(default_factory=list)
    source: str = "defaults"
    sound: dict[str, Any] = field(default_factory=lambda: {p.name: p.default for p in SOUND_PARAMS})
    telegram: dict[str, Any] = field(
        default_factory=lambda: {p.name: p.default for p in TELEGRAM_PARAMS}
    )
    lock: dict[str, Any] = field(default_factory=lambda: {p.name: p.default for p in LOCK_PARAMS})

    @property
    def locked(self) -> bool:
        """Whether a looser setting waits for the next trading day (D105)."""
        return bool(self.lock["enabled"])

    def config_record(self) -> dict[str, Any]:
        """First line of `alerts_<day>.jsonl`: the effective settings the alerts were made with."""
        return {
            "type": "config",
            "source": self.source,
            "outcome": self.outcome,
            "rules": {
                s.name: {"template": s.template, "params_id": s.params_id, "params": s.settings}
                for s in self.rules
            },
            "telegram": dict(self.telegram),
            "lock": dict(self.lock),
        }


def parse(data: dict, source: str = "alerts.toml", recorded: bool = False) -> Settings:
    errors: list[str] = []
    for key in data:
        if key not in SECTIONS:
            errors.append(f"{key}: unknown section (known: {', '.join(SECTIONS)})")
    outcome_table = data.get("outcome", {})
    if not isinstance(outcome_table, dict):
        errors.append("outcome: expected a table")
        outcome_table = {}
    outcome = validate(OUTCOME_PARAMS, outcome_table, "outcome", errors)
    sound_table = data.get("sound", {})
    if not isinstance(sound_table, dict):
        errors.append("sound: expected a table")
        sound_table = {}
    sound = validate(SOUND_PARAMS, sound_table, "sound", errors)
    telegram_table = data.get("telegram", {})
    if not isinstance(telegram_table, dict):
        errors.append("telegram: expected a table")
        telegram_table = {}
    telegram = validate(TELEGRAM_PARAMS, telegram_table, "telegram", errors)
    lock_table = data.get("lock", {})
    if not isinstance(lock_table, dict):
        errors.append("lock: expected a table")
        lock_table = {}
    lock = validate(LOCK_PARAMS, lock_table, "lock", errors)

    rules_table = data.get("rules", {})
    if not isinstance(rules_table, dict):
        errors.append("rules: expected a table of [rules.<name>] tables")
        rules_table = {}
    tables: dict[str, dict] = {
        cls.template: {} for cls in TEMPLATES.values() if cls.builtin
    }  # behavior patterns run by default
    for name, table in rules_table.items():
        if not isinstance(table, dict):
            errors.append(f"rules.{name}: expected a table")
            continue
        tables[name] = table

    specs = []
    for name, table in tables.items():
        where = f"rules.{name}"
        table = dict(table)
        template = table.pop("template", name)
        cls = TEMPLATES.get(template)
        if cls is None:
            known = ", ".join(sorted(TEMPLATES))
            errors.append(f"{where}: unknown template {template!r} (known: {known})")
            continue
        if cls.builtin and name != template:
            errors.append(f"{where}: {template} is a behavior pattern; use [rules.{template}]")
            continue
        settings = validate(cls.schema(), cls.read(table), where, errors)
        if recorded:
            settings |= cls.recorded(table)
        specs.append(RuleSpec(name, template, settings, params_id(template, settings)))
    if errors:
        raise SettingsError(f"{source}:\n  " + "\n  ".join(errors))
    return Settings(outcome, specs, source, sound, telegram, lock)


def load(path: Path | None) -> Settings:
    """`path` None or missing file = defaults. A broken file is an error, never ignored."""
    if path is None or not is_file(path):
        return parse({}, "defaults")
    try:
        with open_file(path) as fh:
            data = tomllib.load(fh)
    except NotPlain:  # counts as missing (D175)
        return parse({}, "defaults")
    except tomllib.TOMLDecodeError as exc:
        raise SettingsError(f"{path}: not valid TOML: {exc}") from exc
    return parse(data, str(path))


def describe() -> list[dict[str, Any]]:
    """Every template with its settings: the source for docs and the stage 9 settings form."""
    out = []
    for cls in TEMPLATES.values():
        out.append(
            {
                "template": cls.template,
                "title": cls.title,
                "description": cls.description,
                "behavior_pattern": cls.builtin,
                "codes": list(cls.codes),
                "params": [
                    {
                        "name": p.name,
                        "kind": p.kind,
                        "default": p.default,
                        "allowed": p.describe(),
                        "help": p.help,
                    }
                    for p in cls.schema()
                ],
            }
        )
    return out
