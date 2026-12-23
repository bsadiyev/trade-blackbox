"""Which sound an alert has, how urgent it is, and whether it may repeat (D134).

The sound follows from what happened, not from the alert's level alone: a position without a stop
and an entry after the limit are both violations, but the trader has to tell them apart by ear. The
rows of `KINDS` are the lines of the card "Sounds", in the order of urgency: of several alerts at
once the first one here is heard, and of several causes that repeat, the first one repeats.

A row with `gap_sec` can be fixed while the position is open, so its sound may repeat until it is
(`Engine.causes`). The others have happened: one signal is enough.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

OFF, ONCE, REPEAT = "off", "once", "repeat"


@dataclass(frozen=True)
class Kind:
    name: str  # its mode in `[sound]` is `<name>_mode`
    sound: str  # web/sounds/<sound>.wav, or the trader's own file under this name in `[sound]`
    help: str
    mode: str = ONCE
    gap_sec: float | None = None  # the silence between two repeats; None = it never repeats
    until: str = ""  # what ends the repeat, for the screen


KINDS = (
    Kind("no_stop", "pause", "A position without a stop.", gap_sec=0.15, until="a stop is set"),
    Kind(
        "after_limit",
        "after_limit",
        "An entry, or an add, after the day was over.",
        gap_sec=5,
        until="the position is closed",
    ),
    Kind("stop_moved", "violation", "The stop moved away.", gap_sec=5, until="the stop is back"),
    Kind("no_plan", "no_plan", "An entry without a day plan.", gap_sec=15, until="the plan is set"),
    Kind("limit", "limit", "A limit of the day is reached."),
    Kind("violation", "violation", "Any other violation."),
    Kind("pause", "pause", "Any other alert of the level pause."),
    Kind("info", "info", "Alerts of the level info.", mode=OFF),
)
BY_NAME = {k.name: k for k in KINDS}
RANK = {k.name: i for i, k in enumerate(KINDS)}
SOUNDS = tuple(dict.fromkeys(k.sound for k in KINDS))  # the six files

# an entry or an add once the day was over, whichever limit or press ended it
AFTER_CODES = (
    "entry_over_limit", "add_over_limit", "entry_after_deadline", "add_after_deadline",
    "entry_after_state_limit", "add_after_state_limit", "entry_after_close", "add_after_close",
)  # fmt: skip
_BY_CODE = {
    "no_stop": "no_stop",
    "stop_late": "no_stop",
    "stop_widened": "stop_moved",
    "no_plan": "no_plan",
    **dict.fromkeys(AFTER_CODES, "after_limit"),
}


def kind_of(code: str, severity: str, data: dict[str, Any] | None = None) -> str | None:
    """The row of an alert, or None for one that is always silent."""
    if code == "risk_zone":  # a good day: nothing may sound like a reward
        return None
    if code == "cross_account" and (data or {}).get("state") == "limit":
        return "after_limit"
    return _BY_CODE.get(code) or severity


def repeats(kind: str | None) -> bool:
    return kind is not None and BY_NAME[kind].gap_sec is not None
