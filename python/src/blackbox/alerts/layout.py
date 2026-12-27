"""The Rules page (D139): its sections, the rules in them and the words of every field.

One description serves the page of the website, of the demo and of the program, the list of changes
before saving and the changes in the day report. What a rule does and which values it takes is
declared with the rule itself (`rules.py`, `params.py`); here is only how the page shows it. A
title is the rule's own one.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from ..breaks import LEVEL_WORDS
from .engine import OUTCOME_PARAMS, TEMPLATES
from .params import NO_MAX, Param

FIRST_TRADE, FIXED_TIME = "first_fill", "time"


def duration(sec: float) -> str:
    """A length of time the trader sets: whole minutes as "2 min", anything else as "90 s". A clock
    that runs keeps m:ss."""
    return f"{sec / 60:g} min" if sec >= 60 and sec % 60 == 0 else f"{sec:g} s"


@dataclass(frozen=True)
class Field:
    """One setting on the page.

    least, whole: narrower than the rule itself allows, where a value would make no sense: 2.5
    trades, or a limit of 0 (the switch turns a rule off). `above`: more than 0, not 0 itself.
    when: the field is shown while the setting named first has one of these values.
    units: the setting that says what is counted, with the unit of each of its values.
    """

    param: str
    label: str
    unit: str = ""
    prefix: str = ""
    seconds: bool = False  # typed in seconds or minutes
    note: str = ""  # a few words under the field
    zero: str = ""  # what 0 means, where it turns the setting off
    fine: bool = False  # under "Fine tuning"
    least: float | None = None
    above: bool = False
    whole: bool = False
    choices: dict[str, str] = field(default_factory=dict)
    levels: bool = False  # the choices are levels: each with its shape
    when: tuple[str, tuple[str, ...]] | None = None
    units: tuple[str, dict[str, str]] | None = None
    program: bool = False  # only in the program: the website has one place for alerts
    program_choices: tuple[str, ...] = ()  # choices that need the program


@dataclass(frozen=True)
class Line:
    """One rule on the page. name: in the file; fixed: settings that make it this rule."""

    name: str
    fields: tuple[Field, ...] = ()
    text: str | tuple[str, dict[str, str]] = ""  # or by the value of a setting
    template: str = ""
    fixed: dict[str, Any] = field(default_factory=dict)
    start: dict[str, Any] = field(default_factory=dict)  # not the defaults of the rule
    level: bool = True  # the trader chooses the level
    level_when: tuple[str, tuple[str, ...]] | None = None

    @property
    def kind(self) -> str:
        return self.template or self.name


LEVEL = {level: LEVEL_WORDS[level] for level in ("violation", "pause", "info")}
WHERE = {
    "console": "console window",
    "sound": "sound",
    "dashboard": "screen",
    "telegram": "Telegram",
}
RISK_TEXT = (
    "Your usual risk at the stop. A trade that risks more than your “Alert above” threshold "
    "gives an alert, and a pause when it closes."
)
BREAK_TEXT = "A pause with a countdown. An entry during it is a rule break."
STREAK_TEXT = (
    "Losses in a row start a pause; an entry inside it is a rule break. A win ends the streak."
)
BY_THE_CLOCK = ("mode", (FIXED_TIME,))
COUNTED_FROM = (
    Field("mode", "Counted from", choices={FIRST_TRADE: "first trade", FIXED_TIME: "a fixed time"}),
    Field("start", "Start", when=BY_THE_CLOCK),
    Field("timezone", "Time zone", when=BY_THE_CLOCK),
)


def _limit(name: str, count: str, text: str = "", start: float | None = None, **more) -> Line:
    return Line(
        name,
        (Field("max", "Limit", **more),),
        text,
        template="daily_limit",
        fixed={"count": count},
        start={} if start is None else {"max": start},
        level=False,
    )


# (id, title, a line under it, the rules by their subheading)
SECTIONS: tuple[tuple[str, str, str, tuple[tuple[str, tuple[Line, ...]], ...]], ...] = (
    (
        "limits",
        "Daily limits",
        "Reaching a limit ends the day: every entry after it is a rule break. Counted per account.",
        (
            (
                "",
                (
                    _limit("max_trades", "trades", start=10, unit="trades", least=1, whole=True),
                    _limit("max_losses", "losses", unit="losses", least=1, whole=True),
                    _limit(
                        "max_loss_usd",
                        "loss_usd",
                        "Closed trades, after fees.",
                        start=300,
                        prefix="$",
                        above=True,
                    ),
                    _limit(
                        "max_loss_r",
                        "loss_r",
                        "1 R is the risk of a trade at its first stop.",
                        start=3,
                        unit="R",
                        above=True,
                    ),
                    _limit(
                        "max_rule_breaks",
                        "breaks",
                        "Counted over all your accounts together, as on the session screen.",
                        start=3,
                        unit="breaks",
                        least=1,
                        whole=True,
                    ),
                    Line(
                        "session_deadline",
                        (Field("minutes", "Ends after", "min"), *COUNTED_FROM),
                        (
                            "mode",
                            {
                                FIRST_TRADE: "One session a day, counted from your first "
                                "trade. The next one starts after midnight in New York, at least "
                                "4 hours after your last trade closes.",
                                FIXED_TIME: "Counted from this time every day.",
                            },
                        ),
                        level=False,
                    ),
                    Line(
                        "state_counter",
                        (
                            Field("counts", "Alerts that count"),
                            Field("threshold", "Limit", "alerts"),
                            Field(
                                "severity",
                                "Then",
                                choices={"limit": "End the day", "info": LEVEL_WORDS["info"]},
                                levels=True,
                            ),
                        ),
                        "Adds up the alerts below over the day.",
                        level=False,
                    ),
                ),
            ),
            (
                "When the day is over",
                (
                    Line(
                        "day_closed",
                        text="Every new trade and every add after you pressed End the day. "
                        "Closing a position is not one. This rule has no switch: the press is your "
                        "word for the day.",
                        level=False,
                    ),
                    Line(
                        "cross_account",
                        text="During a pause or after a limit on the first one.",
                    ),
                    Line(
                        "after_violations",
                        (
                            Field(
                                "violations",
                                "After",
                                "breaks",
                                note="or one entry after a daily limit",
                            ),
                            Field(
                                "action",
                                "What happens",
                                choices={
                                    "reminder": "a reminder",
                                    "alert": "every entry is reported",
                                    "message": "the same, and a message to the second recipient",
                                },
                                program_choices=("message",),
                            ),
                        ),
                        (
                            "action",
                            {
                                "reminder": "The day plan of the next trading day says so and "
                                "offers “No session today” first. No alert.",
                                "alert": "Every entry on the next trading day is reported, on any "
                                "account.",
                                "message": "Every entry on the next trading day is reported, on "
                                "any account. The second recipient gets one message at the first.",
                            },
                        ),
                        level_when=("action", ("alert", "message")),
                    ),
                ),
            ),
        ),
    ),
    (
        "risk",
        "Risk & stops",
        "What one trade may do.",
        (
            (
                "",
                (
                    Line(
                        "size_vs_base",
                        (
                            Field("base_usd", "Usual risk", prefix="$", zero="not set"),
                            Field("k", "Alert above", "×"),
                            Field("pause_sec", "Pause", seconds=True, zero="no pause"),
                        ),
                        (
                            "severity",
                            {
                                "info": "Your usual risk at the stop. A trade that risks more than "
                                "your “Alert above” threshold gives a quiet note, without a pause.",
                                "pause": RISK_TEXT,
                                "violation": RISK_TEXT,
                                "limit": RISK_TEXT,
                            },
                        ),
                    ),
                    Line(
                        "stop_within",
                        (Field("seconds", "Within", seconds=True),),
                        "The stop has to cover the whole position.",
                        template="stop_within",
                    ),
                    Line(
                        "no_stop",
                        (
                            Field("alert_sec", "Alert after", seconds=True),
                            Field(
                                "quiet_sec",
                                "Ignore up to",
                                seconds=True,
                                note="a stop being replaced",
                                fine=True,
                            ),
                        ),
                        "At any moment of the trade, also when you took the stop off.",
                    ),
                    Line(
                        "stop_widened",
                        (
                            Field(
                                "window_sec",
                                "First stop set within",
                                seconds=True,
                                note="moves before that are not counted",
                                fine=True,
                            ),
                            Field(
                                "tolerance_pct",
                                "Ignore moves up to",
                                "%",
                                note="of the distance to the stop",
                                fine=True,
                            ),
                        ),
                        "Compared with the first stop of the trade.",
                    ),
                    Line(
                        "no_add_to_loser",
                        text="An add at a worse price than your average entry.",
                        template="no_add_to_loser",
                    ),
                    Line(
                        "size_increase",
                        (Field("entry_window_sec", "The entry lasts", seconds=True),),
                        "Fills in the first seconds are still the entry.",
                    ),
                ),
            ),
        ),
    ),
    (
        "time",
        "Hours & plan",
        "When you trade.",
        (
            (
                "",
                (
                    Line(
                        "trading_hours",
                        (
                            Field("start", "From"),
                            Field("end", "To"),
                            Field("timezone", "Time zone"),
                        ),
                        "An entry outside your hours is reported. An end before the start runs "
                        "past midnight.",
                        template="trading_hours",
                    ),
                    Line(
                        "warmup",
                        (Field("minutes", "Length", "min"), *COUNTED_FROM),
                        (
                            "mode",
                            {
                                FIRST_TRADE: "An entry soon after the first trade of the day. The "
                                "first one is not reported.",
                                FIXED_TIME: "An entry in the first minutes after this time.",
                            },
                        ),
                    ),
                    Line(
                        "scheduled_break",
                        (
                            Field("after_min", "Starts after", "min"),
                            Field("minutes", "Length", "min"),
                            *COUNTED_FROM,
                        ),
                        (
                            "severity",
                            {
                                "info": "A line in the list, without a countdown. An entry during "
                                "it is a quiet note too.",
                                "pause": BREAK_TEXT,
                                "violation": BREAK_TEXT,
                                "limit": BREAK_TEXT,
                            },
                        ),
                    ),
                    Line(
                        "no_plan",
                        text="Once a day. A reminder, not counted as a rule break.",
                    ),
                    Line(
                        "resting_order",
                        text="A limit or stop order placed after the day is over or during a "
                        "pause can still open a trade. One alert for the orders placed together. "
                        "Not counted as a rule break.",
                        level=False,
                    ),
                    Line(
                        "firm_limit",
                        text="The firm counts its daily loss limit anew at midnight in New York. A "
                        "note says how much room there is and what is left at your stop. Not "
                        "counted as a rule break.",
                        level=False,
                    ),
                ),
            ),
        ),
    ),
    (
        "tilt",
        "Tilt",
        "What comes after a loss, or after a good hour.",
        (
            (
                "",
                (
                    Line(
                        "fast_reentry",
                        (
                            Field("window_sec", "Within", seconds=True),
                            Field(
                                "min_sec",
                                "Ignore faster than",
                                seconds=True,
                                note="a reversal or a split order",
                                fine=True,
                            ),
                        ),
                    ),
                    Line(
                        "loss_streak",
                        (
                            Field("losses", "Losses in a row"),
                            Field("countdown_sec", "Pause", seconds=True),
                        ),
                        (
                            "severity",
                            {
                                "info": "Losses in a row are a line in the list, without a "
                                "countdown. An entry inside the pause is a quiet note too. A win "
                                "ends the streak.",
                                "pause": STREAK_TEXT,
                                "violation": STREAK_TEXT,
                                "limit": STREAK_TEXT,
                            },
                        ),
                    ),
                    Line(
                        "same_side_chain",
                        (
                            Field("reentries", "Report from", "re-entries"),
                            Field(
                                "window_min",
                                "Longest gap",
                                "min",
                                note="after the exit before it",
                                fine=True,
                            ),
                        ),
                        "After a loss, on the same market and side.",
                    ),
                    Line(
                        "tilt_burst",
                        (
                            Field("entries", "Entries", note="0: not counted", zero="not counted"),
                            Field(
                                "loss_r",
                                "or a loss of",
                                "R",
                                note="0: not counted",
                                zero="not counted",
                            ),
                            Field("window_min", "Within", "min"),
                        ),
                        "Either of the two is enough.",
                    ),
                    Line(
                        "peak_giveback",
                        (
                            Field(
                                "min_peak",
                                "Once the day reached",
                                above=True,
                                units=("unit", {"r": "R", "usd": "USD"}),
                            ),
                            Field("giveback_pct", "Alert when given back", "%"),
                        ),
                        "The day's closed result fell this far from its peak. Once a day.",
                    ),
                    Line(
                        "risk_zone",
                        (Field("threshold", "A good day", prefix="$"),),
                        "From here a day is more often given back than built on.",
                    ),
                ),
            ),
        ),
    ),
)
BANDS = (
    "bands",
    "Result bands",
    "How a result is counted. It gives no alerts.",
    "A result this close to zero is a scratch: neither a win nor a loss.",
    (
        Field("r_band", "With a stop", "R", "±"),
        Field("scratch_mode", "Without a stop", choices={"fees": "by fees", "usd": "by USD"}),
        Field("fee_multiple", "Up to", "× fees", "±", when=("scratch_mode", ("fees",))),
        Field("usd_band", "Up to", "", "± $", when=("scratch_mode", ("usd",))),
    ),
)

LINES = {
    line.name: line for *_, groups in SECTIONS for _, lines in groups for line in lines
}  # by the name in the file


def line_for(name: str, template: str, settings: dict[str, Any]) -> Line | None:
    """How the page shows a rule: by its name, or, for one the trader named, as its kind."""
    lines = [LINES[name]] if name in LINES else []
    for line in (*lines, *LINES.values()):
        if line.kind == template and all(settings.get(k) == v for k, v in line.fixed.items()):
            return line
    return None


def fields(line: Line) -> tuple[Field, ...]:
    """The fields of a rule with those every rule has: its level and, in the program, where its
    alerts go."""
    level = Field("severity", "Level", choices=LEVEL, levels=True, when=line.level_when)
    where = Field("channels", "Where it goes", choices=WHERE, program=True)
    main = tuple(f for f in line.fields if not f.fine)
    return (
        *main,
        *((level,) if line.level else ()),
        *(f for f in line.fields if f.fine),
        where,
    )


def field_of(rule: str | None, param: str) -> Field | None:
    """The field of a change by the names of the file; None: a rule the trader named."""
    if rule is None:
        found = BANDS[-1]
    elif rule in LINES:
        found = fields(LINES[rule])
    else:
        return None
    for f in found:
        if f.param == param:
            return f
        if f.units and f.units[0] == param:
            return Field(param, "Counted in", choices=f.units[1])
    return None


def number(x: float) -> str:
    """12, 2.5 or 10 000."""
    return f"{x:,.0f}".replace(",", " ") if float(x).is_integer() else f"{x:g}"


def value_text(f: Field, value: Any, values: dict[str, Any] | None = None) -> str:
    """One value as the page shows it: "2 min", "$300", "±0.1 R", "a fixed time". values: the
    settings beside it, which may say what is counted."""
    if isinstance(value, bool) or not isinstance(value, int | float):
        return zone_text(value) if f.param == "timezone" else f.choices.get(str(value), str(value))
    if value == 0 and f.zero:
        return f.zero
    if f.seconds:
        return duration(value)
    unit, prefix = f.unit, f.prefix
    if f.units and values and values.get(f.units[0]) in f.units[1]:
        unit = f.units[1][values[f.units[0]]]
        if unit == "USD":
            unit, prefix = "", "$"
    return prefix + number(value) + (unit if unit in ("", "%", "×") else f" {unit}")


def shown(f: Field, values: dict[str, Any]) -> bool:
    return f.when is None or values.get(f.when[0]) in f.when[1]


def zone_text(zone: str) -> str:
    """A time zone as a trader says it: the city; "local" is the clock of the computer."""
    return "local time" if zone == "local" else zone.rsplit("/", 1)[-1].replace("_", " ")


def _param(p: Param, f: Field, choice: Callable[[str], str]) -> dict[str, Any]:
    """choices: value, words, whether it is offered. One the page does not offer is in the list only
    while the file has it."""
    offer = f.choices or dict.fromkeys(p.choices)
    if p.kind == "choice":  # a rule may allow fewer levels than the page has words for
        offer = {c: text for c, text in offer.items() if c in p.choices}
    choices = [[c, text or choice(c), c not in f.program_choices] for c, text in offer.items()]
    choices += [[c, LEVEL_WORDS.get(c) or choice(c), False] for c in p.choices if c not in offer]
    top = None if p.max is None or p.max >= NO_MAX else p.max
    return {
        "param": f.param,
        "label": f.label,
        "kind": p.kind,
        "unit": f.unit,
        "prefix": f.prefix,
        "seconds": f.seconds,
        "note": f.note,
        "fine": f.fine,
        "min": p.min if f.least is None else f.least,
        "max": top,
        "above": f.above,
        "whole": f.whole or p.kind == "int",
        "choices": choices,
        "levels": f.levels,
        "when": f.when,
        "units": f.units,
        "program": f.program,
    }


def page(title: Callable[[str], str], choice: Callable[[str], str]) -> dict[str, Any]:
    """The description as the page gets it. title: of a rule by its name; choice: the words of a
    value that no field names."""

    def described(params: tuple[Param, ...], own: tuple[Field, ...]) -> list[dict[str, Any]]:
        by_name = {p.name: p for p in params}
        return [_param(by_name[f.param], f, choice) for f in own]

    sections = []
    for key, name, text, groups in SECTIONS:
        rules = []
        for heading, lines in groups:
            for line in lines:
                rules.append(
                    {
                        "name": line.name,
                        "template": line.kind,
                        "fixed": line.fixed,
                        "always": TEMPLATES[line.kind].always,
                        "title": title(line.name),
                        "heading": heading,
                        "text": line.text,
                        "fields": described(TEMPLATES[line.kind].schema(), fields(line)),
                    }
                )
        sections.append({"id": key, "title": name, "text": text, "rules": rules})
    key, name, text, about, own = BANDS
    bands = {"id": key, "title": name, "text": text, "about": about}
    bands["fields"] = described(OUTCOME_PARAMS, own)
    return {"sections": sections, "bands": bands}
