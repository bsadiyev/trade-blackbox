"""One entry on many accounts (D149): what the session screen and the check-out say in place of one
line per account.

The results of two accounts are never summed (D147), and that holds here too: accounts with the same
result share a line that says "each", accounts with different ones a range from the lowest to the
highest. What a single line had to say is said in the range as well, with the accounts it is about.
Up to `FEW` accounts nothing here is used. Everything is counted from the numbers of the accounts,
not from the texts, except the times inside an alert's message (`one_text`).
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable
from typing import Any, NamedTuple

from .days import in_words

FEW = 3  # up to this many accounts each has a line and a name of its own
LINES = 4  # more different results than this become ranges
CENT = 0.005  # less than this is written as $0.00


class Result(NamedTuple):
    """The result of one account, in an entry or over the day: the numbers and the words of them."""

    name: str
    usd: float | None  # None: no price yet, or no closed trade
    text: str
    note: str = ""  # the R, the fees of an open position, or why there is no R
    more: str = ""  # what explains the R
    r: float | None = None
    fees: bool = False  # `note` is the fees
    grew: float | None = None  # the risk grew so many times after the entry
    past_stop: bool = False  # filled past the stop


def count_text(n: int) -> str:
    return f"{n} account{'' if n == 1 else 's'}"


def line(x: Result) -> dict[str, str]:
    """The line of one account (D147)."""
    return {"name": x.name, "usd": x.text, "note": x.note, "more": x.more}


def lowest_first(results: Iterable[Result]) -> list[Result]:
    """The account to look after on top; one without a number last."""
    return sorted(results, key=lambda x: (x.usd is None, x.usd or 0.0))


def _groups(items: Iterable, key: Callable) -> list[list]:
    out: dict[Any, list] = {}
    for x in items:
        out.setdefault(key(x), []).append(x)
    return list(out.values())


def _who(group: list[Result]) -> str:
    return ", ".join(x.name for x in group) if len(group) <= 2 else count_text(len(group))


def _shared(group: list[Result]) -> dict[str, Any]:
    """Accounts with one and the same result."""
    x = group[0]
    return {
        "who": _who(group),
        "usd": x.text,
        "each": len(group) > 1 and x.usd is not None,
        "note": x.note if x.usd is not None else "no price yet",
        "more": x.more,
    }


def _range(group: list[Result], times: Callable[[float], str]) -> dict[str, Any]:
    """Accounts with different results, from the lowest to the highest."""
    by_usd = sorted(group, key=lambda x: x.usd)
    low, high = by_usd[0].text, by_usd[-1].text
    by_r = sorted((x for x in group if x.r is not None), key=lambda x: x.r)
    if by_r:
        a, b = by_r[0].note, by_r[-1].note
        note = a if a == b else f"{a.removesuffix(' R')} to {b}"
    else:
        note = "after fees" if any(x.fees for x in group) else ""
    more = []
    grew = sorted(x.grew for x in group if x.grew)
    if grew:
        a, b = times(grew[0]), times(grew[-1])
        more.append(f"risk grew {a}" + (f" to {b}" if a != b else ""))
    unexplained = [x for x in group if x.r is None and x.note and not x.fees]
    more += [f"{g[0].note}: {_who(g)}" for g in _groups(unexplained, lambda x: x.note)]
    if past := [x for x in group if x.past_stop]:
        more.append(f"past the stop: {_who(past)}")
    return {
        "who": _who(group),
        "usd": low if low == high else f"{low} to {high}",
        "each": low == high,  # one number for many accounts is never read as their sum
        "note": note,
        "more": " · ".join(more),
    }


def folded(results: list[Result], times: Callable[[float], str]) -> list[dict[str, Any]]:
    """The few lines of an entry on more than `FEW` accounts, empty for fewer. Equal results share a
    line. With too many different ones there is a range for the accounts in profit, in loss and with
    a grown risk; one or two that went their own way keep their names. `times`: "×1.5"."""

    def same(x: Result) -> tuple:
        return x.text, x.note, x.more

    if len(results) <= FEW:
        return []
    equal = _groups(results, same)
    if len(equal) <= LINES:
        return [_shared(g) for g in sorted(equal, key=len, reverse=True)]
    priced = [x for x in results if x.usd is not None]
    plain = [x for x in priced if not x.grew]
    up, down = [x for x in plain if x.usd >= 0], [x for x in plain if x.usd < 0]
    out = []
    for g in (*sorted((up, down), key=len, reverse=True), [x for x in priced if x.grew]):
        out += [_range(g, times)] if len(g) > 2 else [_shared(x) for x in _groups(g, same)]
    if waiting := [x for x in results if x.usd is None]:
        out.append(_shared(waiting))
    return out


def day_counts(results: list[Result]) -> dict[str, list[dict[str, Any]]] | None:
    """The day of more than `FEW` accounts in one line: how many are up and down, the lowest and the
    highest. None for fewer, and before the first closed trade."""
    done = lowest_first(x for x in results if x.usd is not None)
    if len(results) <= FEW or not done:
        return None
    up, down = sum(x.usd >= CENT for x in done), sum(x.usd <= -CENT for x in done)
    counts = [
        (up, "up"),
        (down, "down"),
        (len(done) - up - down, "at zero"),
        (len(results) - len(done), "with no closed trades"),
    ]
    counts = [(n, text) for n, text in counts if n]
    first, word = counts[0]
    counts[0] = (first, f"account{'' if first == 1 else 's'} {word}")
    low, high = done[0], done[-1]
    if len(done) == 1:
        ends = [(low.name, low.text)]
    elif low.text == high.text:
        ends = [(f"all {len(done)} at", low.text)]
    else:
        ends = [(f"lowest {low.name}", low.text), (f"highest {high.name}", high.text)]
    return {
        "counts": [{"n": n, "text": text} for n, text in counts],
        "ends": [{"text": text, "usd": usd} for text, usd in ends],
    }


# --------------------------------------------------------------------------- the tags of a trade

# A time as `days.in_words` writes it, or two of them as `one_time` does. The minutes of a session
# ("8 min after the session deadline") are rounded by their rule: they are words like the others.
_LENGTH = r"(?:\d+ h \d+ min|\d+ min \d+ s|\d+ min|\d+ s)"
TIME = re.compile(
    rf"(?<![\d.])(?:(?:\d+ min )?\d+–\d+ s|{_LENGTH}(?: to {_LENGTH})?)\b"
    r"(?! (?:after|into) the session)"
)
_PARTS = re.compile(r"(?:(\d+) h ?)?(?:(\d+) min ?)?(?:(\d+)(?:–(\d+))? s)?")


def _ends(time: str) -> list[int]:
    """The seconds of a time in a message; of "1 min 24–27 s" both."""
    out = []
    for part in time.split(" to "):
        h, m, a, b = _PARTS.fullmatch(part).groups()
        whole = int(h or 0) * 3600 + int(m or 0) * 60
        out += [whole + int(s) for s in (a or 0, b) if s is not None]
    return out


def one_time(times: list[str]) -> str:
    """Times as one, from the shortest to the longest: "1 min 24–27 s", "58 s to 1 min 2 s". The
    alerts of an older day have them in seconds only (D181), and there it stays "84–87 s"."""
    if len(set(times)) == 1:
        return times[0]
    ends = [sec for time in times for sec in _ends(time)]
    low, high = min(ends), max(ends)
    if not any("min" in time for time in times):
        return f"{low}–{high} s"
    if low // 60 == high // 60 < 60:
        return f"{low // 60} min {low % 60}–{high % 60} s"
    first, last = in_words(low), in_words(high)
    return first if first == last else f"{first} to {last}"


def timeless(text: str) -> str:
    """The message without its times: copies of one entry are a second or two apart."""
    return TIME.sub("#", text)


def one_text(texts: list[str]) -> str:
    """Messages with the same words (`timeless`) as one: "Size raised 1 min 24–27 s after entry"."""
    times = iter([one_time(list(x)) for x in zip(*map(TIME.findall, texts), strict=True)])
    return TIME.sub(lambda _: next(times), texts[0])


def common_text(texts: list[str], short: str | None) -> str | None:
    """One rule that says something else on every account, as the part they share: "Size raised 45 s
    after entry" of "...: 6 -> 8" and "...: 3 -> 4". Else the rule in a few words (`short`)."""
    heads = [t.split(": ")[0] for t in texts]
    if all(": " in t for t in texts) and len({timeless(h) for h in heads}) == 1:
        return one_text(heads)
    return short
