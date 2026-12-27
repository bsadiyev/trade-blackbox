"""The first step of a new trader (D187) and "Quick setup" (D140). First how firmly the rules hold,
two equal cards; then four numbers and a few things to be warned about, each of which may stay
empty. The page (`web/rules.js`) makes the settings of them and saves them like any other edit,
under the same settings lock. Until the answer no rule is on: a folder nobody has used yet gets a
rules file that says so (`prepare`), so that neither a restart nor an older version turns the
defaults on.

`first_rules.json` beside `alerts.toml`: `offered_ms`, since when the question waits; `chosen_ms`,
the answer; `answers`, those of "Quick setup" with whether the trader pressed them. A folder without
the file is one from before the question, and nothing changes there. The rules file is no sign of a
choice, the card "Sounds" writes it too.
"""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import date
from pathlib import Path
from typing import Any

from ..breaks import rules_on
from ..days import trading_day
from ..files import is_file, read_text, write_whole
from .engine import TEMPLATES
from .params import SettingsError
from .settings import DEFAULT_FILE, LOCK_PARAMS, Settings, parse

FILE = "first_rules.json"
CHOSEN = "Your first rules are chosen already, in another tab or on another device."
# rule, setting, label, a few words under the field, what an empty field means
NUMBERS = (
    ("size_vs_base", "base_usd", "Usual risk per trade", "at your stop", "not set"),
    ("max_loss_usd", "max", "Max loss per day", "below the firm's limit", "no limit"),
    ("max_trades", "max", "Max trades per day", "", "no limit"),
    ("session_deadline", "minutes", "Session length", "from your first trade", "no limit"),
)
# "Also warn me when I...": what the trader ticks and the rules it turns on; the words under it say
# what the defaults of these rules do, `test_first_rules.py` holds them to it
WARN = (
    ("hold a position without a stop", "after 1 min", ("no_stop",)),
    (
        "enter again soon after a loss",
        "within 1 min; after 2 losses in a row, a 2 min pause",
        ("fast_reentry", "loss_streak"),
    ),
    ("add to a losing trade", "every add at a worse price", ("no_add_to_loser",)),
    (
        "move a stop further away",
        "once per trade, by more than 5% of its distance",
        ("stop_widened",),
    ),
    (
        "give back a good start",
        "half of the day's best result, once it was 2 R: twice the risk of a trade",
        ("peak_giveback",),
    ),
)
RARELY, HAPPENS = "rarely", "happens"
ANSWERS = ((RARELY, "Rarely"), (HAPPENS, "It happens"))
# id, the question, the rules it sets: a quiet note for "Rarely", else the level of the rule
QUESTIONS = (
    (
        "after_loss",
        "After a loss, do you enter again sooner than you meant to?",
        ("fast_reentry", "loss_streak"),
    ),
    (
        "losing_trade",
        "Do you add to a losing trade or move its stop away without planning to?",
        ("no_add_to_loser", "stop_widened"),
    ),
    ("good_start", "After a good start, do you give much of it back?", ("peak_giveback",)),
)


def described() -> dict[str, Any]:
    """What the page draws."""
    return {
        "numbers": [
            dict(zip(("rule", "param", "label", "note", "empty"), n, strict=True)) for n in NUMBERS
        ],
        "warn": [dict(zip(("text", "note", "rules"), w, strict=True)) for w in WARN],
        "questions": [{"id": i, "text": text, "rules": rules} for i, text, rules in QUESTIONS],
        "answers": ANSWERS,
    }


def check(answers: Any) -> dict[str, dict[str, Any]]:
    """The answers the page posts: {question: {"answer", "chosen"}}, some of them or none."""
    known, words = {q[0] for q in QUESTIONS}, {a[0] for a in ANSWERS}
    ok = isinstance(answers, dict) and all(
        q in known
        and isinstance(a, dict)
        and a.keys() == {"answer", "chosen"}
        and isinstance(a["answer"], str)
        and a["answer"] in words
        and isinstance(a["chosen"], bool)
        for q, a in answers.items()
    )
    if not ok:
        raise SettingsError("first rules: not the answers of the page")
    return answers


def read(folder: Path) -> dict[str, Any]:
    """What the file says; {} without one."""
    try:
        saved = json.loads(read_text(Path(folder) / FILE))
    except (OSError, ValueError):
        return {}
    return saved if isinstance(saved, dict) else {}


def save(folder: Path, answers: dict[str, dict[str, Any]], recv_ms: int) -> None:
    """The trader has chosen; answers given now replace the earlier ones."""
    before = read(folder)
    kept = before.get("answers")
    row = {
        **({"offered_ms": before["offered_ms"]} if "offered_ms" in before else {}),
        "chosen_ms": before.get("chosen_ms") or recv_ms,
        "answers": {**(kept if isinstance(kept, dict) else {}), **answers},
    }
    _write(folder, row)


def _write(folder: Path, row: dict[str, Any]) -> None:
    path = Path(folder) / FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    write_whole(path, json.dumps(row))


def none(saved: Settings) -> Settings:
    """`saved` with no rule on and nothing held: what a trader records with before the answer, and
    the answer "Just record". Sounds and messages stay."""
    off = [
        replace(r, settings={**r.settings, "enabled": TEMPLATES[r.template].always})
        for r in saved.rules
    ]
    lock = {**{p.name: p.default for p in LOCK_PARAMS}, "enabled": False}
    return replace(saved, rules=off, lock=lock)


def offered(folder: Path) -> bool:
    """Whether the question still waits for its answer in this folder."""
    said = read(folder)
    return "offered_ms" in said and "chosen_ms" not in said


def fresh(folder: Path, logs: Path | None = None) -> bool:
    """A folder nobody has used yet: no rules, no answer and nothing recorded. logs: where the days
    are, when not in the same folder (the program on the PC)."""
    folder = Path(folder)
    if is_file(folder / DEFAULT_FILE) or "chosen_ms" in read(folder):
        return False
    return offered(folder) or next(Path(logs or folder).glob("events_*"), None) is None


def prepare(folder: Path, recv_ms: int, logs: Path | None = None) -> bool:
    """Before the first recording in a folder nobody has used: the question waits from now on, and
    the rules file says that no rule is on. The mark comes first, so that a stop between the two is
    made good the next time. False: nothing was to do."""
    from .editor import write

    if not fresh(folder, logs):
        return False
    if not offered(folder):
        _write(folder, {"offered_ms": recv_ms})
    write(none(parse({}, "defaults")), Path(folder) / DEFAULT_FILE, date.today().isoformat())
    return True


def current(path: Path, logs: Path | None = None) -> tuple[Settings, str | None]:
    """`editor.current`, with no rule on in a folder nobody has used yet."""
    from .editor import current as read_file

    if fresh(Path(path).parent, logs):
        return none(parse({}, "defaults")), None
    return read_file(path)


def due(folder: Path, saved: Settings, logs: Path | None = None) -> bool:
    """Whether the question waits: not answered yet, and no rule on by another way, so that it
    never takes the place of the trader's own rules."""
    if not (offered(folder) or fresh(folder, logs)):
        return False
    return not rules_on((r.template, r.settings) for r in saved.rules)


def chosen_on(folder: Path, day: date) -> bool:
    """Whether the question was answered on this trading day: its numbers are of today then, and the
    day plan does not ask for them again."""
    at = read(folder).get("chosen_ms")
    return isinstance(at, int) and trading_day(at) == day
