"""One word for one thing (D158): the words given up do not come back to what a trader reads. Read
are the pages and their scripts, every text in the program's code (alerts, emails, Telegram, the
console), the README and the guide. History keeps its words: the changelog, the decisions, the
recorded days."""

from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

import blackbox

ROOT = Path(__file__).resolve().parents[2]
PACKAGE = Path(blackbox.__file__).parent
OLD = {
    "your usual risk": r"\bbase risk\b|\b(above|times|of) (the |your )?base\b|\byour base\b",
    "end the day, day ended": r"\bclos(e|es|ed|ing) the day\b|\bday (was |is )?closed\b"
    r"|\bclosed day\b|\bafter close\b|\bclosed by (you|your)\b|\b(?-i:Closed at)\b",
    "trades within your rules": r"\bclean (trades?|ones)\b|\btrades by your rules\b",
    "too many alerts": r"\bstate counter\b|\bwarnings that count\b|\b(many|a|the|\d+) warnings?\b",
    "good-day mark": r"\btypical good day\b",
    # the mode has a name (D179); the note after the update quotes the old switch once
    "your mode, Steady or Flexible": r"(?<!“)\bsettings lock\b|\bthe lock\b"
    r"|\block (is )?(on|off)\b",
    # the short names may stand in brackets beside the words
    "went against you, went your way": r"(?<!\()(?<!\(MAE / )\b(?-i:M[AF]E)\b",
}
# no words to a trader about a trade or the day: the files of a finished day, a mistake in the code
OTHER = ("day closed, raw log compressed", "built without price ticks: no MAE/MFE")


def texts_of_code(path: Path) -> list[str]:
    """The texts in a Python file without the docstrings. What an f-string puts in is a dot."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    parts: set[int] = set()
    out = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant):
            parts.add(id(node.value))  # a docstring
        elif isinstance(node, ast.JoinedStr):
            parts |= {id(v) for v in node.values}
            out.append(
                "".join(v.value if isinstance(v, ast.Constant) else "·" for v in node.values)
            )
    return out + [
        node.value
        for node in ast.walk(tree)
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in parts
    ]


def page_text(path: Path) -> str:
    """A page or a script without its comments."""
    text = re.sub(r"<!--.*?-->|/\*.*?\*/", " ", path.read_text(encoding="utf-8"), flags=re.S)
    return re.sub(r"(?m)(^|\s)//.*$", " ", text)


def sources() -> dict[str, list[str]]:
    pages = [
        p for p in PACKAGE.rglob("*") if p.suffix in (".html", ".js") and "vendor" not in p.parts
    ]
    out = {p.relative_to(PACKAGE).as_posix(): [page_text(p)] for p in pages}
    out |= {p.relative_to(PACKAGE).as_posix(): texts_of_code(p) for p in PACKAGE.rglob("*.py")}
    for name in ("README.md", "docs/guide.md"):
        out[name] = [(ROOT / name).read_text(encoding="utf-8")]
    return out


def old_words(text: str) -> list[str]:
    said = " ".join(text.split())
    return [
        f"{m[0]!r} in {said[max(0, m.start() - 40) : m.end() + 40]!r}: now {now!r}"
        for now, old in OLD.items()
        for m in re.finditer(old, said, re.IGNORECASE)
    ]


def test_no_text_for_a_trader_has_an_old_word():
    read = sources()
    assert {"web/session.html", "web/rules.js", "alerts/rules.py", "site/mail.py"} <= set(read)
    found = [
        f"{name}: {what}"
        for name, texts in read.items()
        for text in texts
        if not any(other in text for other in OTHER)
        for what in old_words(text)
    ]
    assert found == []


@pytest.mark.parametrize(
    "text",
    [
        "Base risk (USD)", "Risk $450, 3.0x your base of $150", "Close the day now?",
        "Day closed at 14:05", "Closed by you at 14:05", "Entry after close", "Clean trades",
        "Too many warnings", "20 warnings", "State counter reached 20",
        "Past your typical good day ($300)", "worst MAE  73.20 USD", "no MAE and MFE",
        "Session: Closed at 14:05",
    ],
)  # fmt: skip
def test_the_words_given_up_are_known(text):
    assert old_words(text)


@pytest.mark.parametrize(
    "text",
    [
        "Risk $450, 3.0x your usual $150", "End the day now?", "Day ended · 2 rule breaks",
        "Trades within your rules", "Too many alerts: 20", "Good-day mark reached",
        "Went against you (MAE)", "Went your way <small>(MFE)</small>",
        "Process mode · calm", "against you (MAE / MFE) in USD",
        "4 hours after your last trade closed at 14:05",
    ],
)  # fmt: skip
def test_the_words_in_use_are_free(text):
    assert not old_words(text)
