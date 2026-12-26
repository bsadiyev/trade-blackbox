"""Parameter schema for alert rules: one declaration serves validation, defaults and (stage 9)
the settings form. Standard library only."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

SEVERITIES = ("info", "pause", "violation", "limit")  # D35
CHANNELS = ("console", "sound", "dashboard", "telegram")
FREE = "free"  # a change the settings lock has nothing to say about
NO_MAX = 1e9  # a top that only keeps a typing error out: not a limit to name
_HHMM = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


class SettingsError(ValueError):
    """`alerts.toml` does not match the schema. The message lists every problem found."""


@dataclass(frozen=True)
class Param:
    """One setting of a rule.

    kind: "int", "float", "bool", "choice" (one of `choices`), "choices" (a list of `choices`),
    "time" ("HH:MM"), "timezone" ("local" or an IANA name such as "America/New_York") or
    "wav" (path to an existing .wav file, or "" for none).
    """

    name: str
    kind: str
    default: Any
    help: str
    min: float | None = None
    max: float | None = None
    choices: tuple[str, ...] = ()
    # Settings lock (D38): which change makes the rule stricter. "lower" or "higher" (for a
    # "choice", the later choice is higher; for a bool, true), "more" (a list that keeps every old
    # item), None = no order: any change counts as loosening. `off`: the value that switches the
    # setting off, the loosest of all.
    tighter: str | None = None
    off: Any = None

    def check(self, value: Any, where: str) -> Any:
        """Return the value in its canonical type, or raise SettingsError with a short reason."""
        bad = f"{where}.{self.name}: expected {self.describe()}, got {value!r}"
        if self.kind in ("int", "float"):
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise SettingsError(bad)
            try:
                finite = math.isfinite(value)
            except OverflowError:  # a whole number too large for a float
                finite = False
            if not finite:  # NaN is neither below the least value nor above the largest
                raise SettingsError(bad)
            if self.kind == "int" and not float(value).is_integer():
                raise SettingsError(bad)
            if (self.min is not None and value < self.min) or (
                self.max is not None and value > self.max
            ):
                raise SettingsError(bad)
            return int(value) if self.kind == "int" else float(value)
        if self.kind == "bool":
            if not isinstance(value, bool):
                raise SettingsError(bad)
            return value
        if self.kind == "choice":
            if value not in self.choices:
                raise SettingsError(bad)
            return value
        if self.kind == "choices":
            if not isinstance(value, list) or any(v not in self.choices for v in value):
                raise SettingsError(bad)
            return list(dict.fromkeys(value))
        if self.kind == "time":
            if not isinstance(value, str) or not _HHMM.match(value):
                raise SettingsError(bad)
            return value
        if self.kind == "wav":
            if not isinstance(value, str):
                raise SettingsError(bad)
            try:
                found = not value or (value.lower().endswith(".wav") and Path(value).is_file())
            except (OSError, ValueError):  # no path at all, or far too long
                found = False
            if not found:
                raise SettingsError(f"{bad}: not an existing .wav file")
            return value
        if self.kind == "timezone":
            if value == "local":
                return value
            try:
                ZoneInfo(str(value))
            except (ZoneInfoNotFoundError, ValueError, OSError) as exc:  # OSError: far too long
                raise SettingsError(bad) from exc
            return value
        raise AssertionError(f"unknown parameter kind {self.kind}")

    def describe(self) -> str:
        if self.kind in ("int", "float"):
            word = "a whole number" if self.kind == "int" else "a number"
            lo = "" if self.min is None else f"{self.min:g}"
            hi = "" if self.max is None else f"{self.max:g}"
            if lo and self.max is not None and self.max >= NO_MAX:
                return f"{word}, {lo} or more"
            return f"{word} {lo}–{hi}" if lo or hi else word
        if self.kind == "bool":
            return "true or false"
        if self.kind == "choice":
            return "one of " + ", ".join(f'"{c}"' for c in self.choices)
        if self.kind == "choices":
            return "a list of " + ", ".join(f'"{c}"' for c in self.choices)
        if self.kind == "time":
            return 'a time "HH:MM"'
        if self.kind == "wav":
            return 'a path to a .wav file, or "" for the program\'s own sound'
        return '"local" or a time zone name such as "America/New_York"'


def common_params(severity: str, enabled: bool) -> tuple[Param, ...]:
    """Settings every rule has, whatever its template."""
    return (
        Param("enabled", "bool", enabled, "Turn the rule on or off.", tighter="higher"),
        Param(
            "severity",
            "choice",
            severity,
            "How loud the main alert is.",
            choices=SEVERITIES,
            tighter="higher",
        ),
        Param(
            "channels",
            "choices",
            list(CHANNELS),
            "Where its alerts go.",
            choices=CHANNELS,
            tighter="more",
        ),
    )


def compare(p: Param, old: Any, new: Any) -> str:
    """Direction of a settings change (D38): "same", "tighter" or "looser"; `FREE` for a rule's
    sound turned on or off, which is no part of the rule (D134)."""
    if old == new:
        return "same"
    if p.off is not None and (new == p.off or old == p.off):
        return "looser" if new == p.off else "tighter"
    if p.name == "channels" and set(new) ^ set(old) <= {"sound"}:
        return FREE
    if p.name == "channels":
        old, new = set(old) - {"sound"}, set(new) - {"sound"}
    if p.tighter == "more":
        return "tighter" if set(new) >= set(old) else "looser"
    if p.tighter in ("lower", "higher"):
        if p.kind == "choice":
            old, new = p.choices.index(old), p.choices.index(new)
        up = new > old
        return "tighter" if up == (p.tighter == "higher") else "looser"
    return "looser"


def validate(params: tuple[Param, ...], table: dict, where: str, errors: list[str]) -> dict:
    """Defaults overlaid with `table`; every problem is appended to `errors`."""
    known = {p.name for p in params}
    for key in table:
        if key not in known:
            errors.append(f"{where}.{key}: unknown setting (known: {', '.join(sorted(known))})")
    out = {}
    for p in params:
        if p.name in table:
            try:
                out[p.name] = p.check(table[p.name], where)
            except SettingsError as exc:
                errors.append(str(exc))
                out[p.name] = p.default
        else:
            out[p.name] = list(p.default) if isinstance(p.default, list) else p.default
    return out
