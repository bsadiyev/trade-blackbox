"""The first rules of a new trader and "Quick setup" (D140): four numbers, three questions and a few
rules everybody starts with. The page (`web/rules.js`) makes the settings of them and saves them
like any other edit, under the same settings lock.

`first_rules.json` beside `alerts.toml` says that the trader has chosen, and keeps the answers with
whether the trader pressed them: an answer left as it was offered says nothing about the trader. The
rules file is no sign of a choice, the card "Sounds" writes it too.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from .params import SettingsError
from .settings import Settings

FILE = "first_rules.json"
# rule, setting, label, a few words under the field, what an empty field means
NUMBERS = (
    ("size_vs_base", "base_usd", "Usual risk per trade", "at your stop", "not set"),
    ("max_loss_usd", "max", "Max loss per day", "below the firm's limit", "no limit"),
    ("max_trades", "max", "Max trades per day", "", "no limit"),
    ("session_deadline", "minutes", "Session length", "from your first trade", "no limit"),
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
# not `day_closed`: it is on in every setting (D161)
BASELINE = ("no_stop", "no_plan", "cross_account")


def described() -> dict[str, Any]:
    """What the page draws."""
    return {
        "numbers": [
            dict(zip(("rule", "param", "label", "note", "empty"), n, strict=True)) for n in NUMBERS
        ],
        "questions": [{"id": i, "text": text, "rules": rules} for i, text, rules in QUESTIONS],
        "answers": ANSWERS,
        "baseline": BASELINE,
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
    """{"chosen_ms", "answers"}; {} while the trader has not chosen."""
    try:
        saved = json.loads((Path(folder) / FILE).read_text("utf-8"))
    except (OSError, ValueError):
        return {}
    return saved if isinstance(saved, dict) else {}


def save(folder: Path, answers: dict[str, dict[str, Any]], recv_ms: int) -> None:
    """The trader has chosen; answers given now replace the earlier ones."""
    before = read(folder)
    kept = before.get("answers")
    row = {
        "chosen_ms": before.get("chosen_ms") or recv_ms,
        "answers": {**(kept if isinstance(kept, dict) else {}), **answers},
    }
    path = Path(folder) / FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(row), encoding="utf-8")
    os.replace(tmp, path)


def due(folder: Path, saved: Settings) -> bool:
    """Whether the page offers the first rules: nothing chosen yet and no rule set by hand, so that
    they never take the place of the trader's own ones."""
    from .editor import minimal

    changed = minimal(saved)
    return not (read(folder) or changed["rules"] or changed["outcome"] or changed["lock"])
