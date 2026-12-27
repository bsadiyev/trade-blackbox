"""The settings of `alerts.toml` in plain words, for the pages and the report. The file and the
console keep the names of the file, since that is where they are typed."""

from __future__ import annotations

from typing import Any

from ..breaks import LEVEL_WORDS
from .engine import OUTCOME_PARAMS, TEMPLATES
from .layout import BANDS, LINES, Field, field_of, line_for, number, value_text
from .params import FREE
from .settings import SOUND_PARAMS, TELEGRAM_PARAMS

LIMIT_TITLES = {  # a daily limit by what it counts; other rules by their template's title
    "trades": "Max trades per day",
    "losses": "Max losing trades per day",
    "loss_usd": "Max loss per day, USD",
    "loss_r": "Max loss per day, R",
    "breaks": "Max rule breaks per day",
}
# The trader's own limits on the page (D46) with the names they have in the file
OWN_RULES = {
    "max_trades": LIMIT_TITLES["trades"],
    "max_losses": LIMIT_TITLES["losses"],
    "max_loss_usd": LIMIT_TITLES["loss_usd"],
    "max_loss_r": LIMIT_TITLES["loss_r"],
    "max_rule_breaks": LIMIT_TITLES["breaks"],
}
PARAM_TITLES = {
    "enabled": "On",
    "severity": "Level",
    "channels": "Where it goes",
    "action": "What happens",
    "after_min": "Starts after (min)",
    "alert_sec": "Alert after (s)",
    "base_usd": "Usual risk (USD)",
    "count": "What is counted",
    "countdown_sec": "Countdown (s)",
    "counts": "Alerts that count",
    "end": "End",
    "entries": "Entries",
    "entry_window_sec": "Entry window (s)",
    "fee_multiple": "Scratch band, times the fees",
    "giveback_pct": "Given back (%)",
    "info": "Quiet notes",
    "k": "Multiple of usual risk",
    "limit": "Limit",
    "loss_r": "Loss (R)",
    "losses": "Losses in a row",
    "max": "Limit",
    "min_peak": "Smallest peak",
    "min_sec": "Not faster than (s)",
    "minutes": "Length (min)",
    "mode": "Session starts with",
    "pause": "Other amber alerts",
    "pause_sec": "Pause after it (s)",
    "quiet_sec": "Ignored up to (s)",
    "r_band": "Scratch band (R)",
    "reentries": "Worse re-entries",
    "scratch_mode": "Scratch without a stop by",
    "second_recipient": "Second recipient",
    "seconds": "Time for the stop (s)",
    "start": "Start",
    "summary": "Day summary",
    "threshold": "Threshold",
    "timezone": "Time zone",
    "tolerance_pct": "Ignored up to (%)",
    "unit": "Counted in",
    "usd_band": "Scratch band (USD)",
    "violation": "Other red alerts",
    "violations": "Rule breaks in a day",
    "window_min": "Window (min)",
    "window_sec": "Window (s)",
}
CHOICE_TITLES = {level: word.lower() for level, word in LEVEL_WORDS.items()} | {
    "loss_usd": "loss in USD",
    "loss_r": "loss in R",
    "breaks": "rule breaks",
    "losses": "losing trades",
    "first_fill": "first fill",
    "time": "a fixed time",
    "usd": "USD",
    "r": "R",
    "console": "console window",
    "dashboard": "screen",
    "telegram": "Telegram",
    "no_stop": "no stop",
    "no_stop_short": "short time without a stop",
    "size_increase": "adding after the entry",
    "size_vs_base": "above your usual risk",
    "stop_widened": "stop moved away",
    "fast_reentry": "fast re-entry",
    "entry_in_countdown": "entry during a pause",
    "tilt_burst": "too much at once",
    "add_to_loser": "adding to a loser",
    "entry_over_limit": "entry over a daily limit",
    "entry_after_deadline": "entry after the session",
    "outside_hours": "outside trading hours",
    "cross_account": "entry on another account",
    "peak_giveback": "giving back a good day",
    "same_side_chain": "same side again",
    "stop_late": "late stop",
    "warmup": "warm-up",
    "add_over_limit": "add over a daily limit",
    "add_after_deadline": "add after the session",
}


def param_title(name: str) -> str:
    return PARAM_TITLES.get(name) or name.replace("_", " ").capitalize()


def choice_title(value: str) -> str:
    return CHOICE_TITLES.get(value) or value.replace("_", " ")


def rule_title(name: str) -> str:
    """A rule by its name in the file; one the trader named keeps that name."""
    if name in OWN_RULES:
        return OWN_RULES[name]
    return TEMPLATES[name].title if name in TEMPLATES else name.replace("_", " ")


def _value(v: Any, words: bool) -> str:
    if isinstance(v, bool):
        return "on" if v else "off"
    if isinstance(v, list):
        return ", ".join(choice_title(str(x)) for x in v) or "none"
    if isinstance(v, int | float):
        return f"{v:g}"
    return choice_title(str(v)) if words else str(v)


def _param(section: str | None, rule: str | None, name: str):
    if section == "telegram":
        params = TELEGRAM_PARAMS
    elif section == "sound":
        params = SOUND_PARAMS
    elif rule is None:
        params = OUTCOME_PARAMS
    else:
        return None  # the rule's template is not in the record: a choice reads as one anyway
    return next((p for p in params if p.name == name), None)


def values(name: str, old: Any, new: Any, kind: str | None = None) -> str:
    """ "3 → 4"; a time, a time zone or a file stays as it was typed."""
    words = kind == "choice" if kind else name not in ("start", "end", "timezone")
    return f"{_value(old, words)} → {_value(new, words)}"


def change_text(c: dict[str, Any]) -> str:
    """A change of the settings against those in force, as the pages and the report show it."""
    when = "now" if c["applied"] else "from the next trading day"
    plain = c["direction"] == FREE or c.get("section") == "lock"
    return change_what(c) + (f": {when}" if plain else f" ({c['direction']}): {when}")


def change_what(c: dict[str, Any]) -> str:
    """The same without its direction and from when it counts: "Max trades per day: 2 → 5"."""
    section, rule, name = c.get("section"), c["rule"], c["param"]
    if section == "lock":
        return "Flexible → Steady" if c["new"] else "Steady → Flexible"
    title = rule_title(rule) if rule else "Telegram" if section == "telegram" else BANDS[1]
    if name is None:
        return f"{title}: {c['new']}"
    if name == "template":
        return f"{title}: another kind of rule"
    if section is None:
        return f"{title}{setting_text(rule, name, c['old'], c['new'])}"
    p = _param(section, rule, name)
    what = f", {_lower(param_title(name))}"
    return f"{title}{what}: {values(name, c['old'], c['new'], p.kind if p else None)}"


def setting_text(
    rule: str | None, name: str, old: Any, new: Any, beside: dict[str, Any] | None = None
) -> str:
    """What follows the title of a rule in a list of changes: ", pause: 2 → 4 min", or ": 3 → 4"
    where the title says what the one number is. beside: the other settings of the new version."""
    f = field_of(rule, name)
    if f is None:  # on or off, or a rule the trader named
        what = "" if rule and name in ("max", "enabled") else f", {_lower(param_title(name))}"
        return f"{what}: {values(name, old, new)}"
    line = LINES.get(rule or "")
    if line and line.fixed and name == "max":
        return f": {number(old)} → {number(new)}"
    alone = line is not None and [x.param for x in line.fields] == [name]
    return ("" if alone else f", {_lower(f.label)}") + ": " + field_change(f, old, new, beside)


def field_change(f: Field, old: Any, new: Any, beside: dict[str, Any] | None = None) -> str:
    """ "3 → 4 trades": a unit both values share is said once; of a list, what comes and goes."""
    if isinstance(old, list) and isinstance(new, list):
        words = f.choices.get
        gone = [f"− {words(x) or choice_title(x)}" for x in old if x not in new]
        come = [f"+ {words(x) or choice_title(x)}" for x in new if x not in old]
        return ", ".join(come + gone) or "the order"
    a, b = value_text(f, old, beside), value_text(f, new, beside)
    unit = b.rpartition(" ")[2]
    if a.endswith(f" {unit}") and a[:1].isdigit() and b[:1].isdigit():
        a = a[: -len(unit) - 1]
    return f"{a} → {b}"


def loosened_text(c: dict[str, Any]) -> str:
    """A mark of `lock.loosened` in words: "Max trades per day: 2 → 5"."""
    cls = TEMPLATES.get(c.get("template"))
    title = LIMIT_TITLES.get(c.get("count")) or (cls.title if cls else str(c.get("rule")))
    if c.get("param") is None:
        return f"{title}: on → off"
    name = str(c.get("rule"))
    line = line_for(name, str(c.get("template")), {"count": c.get("count")})
    return title + setting_text(line.name if line else name, c["param"], c["old"], c["new"])


def _lower(text: str) -> str:
    return text[:1].lower() + text[1:]
