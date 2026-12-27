"""Acceptance (D149): one entry copied to many accounts. The few lines that stand for all of them
are checked against the line of each account (D147) on random days."""

from __future__ import annotations

import re
from collections import Counter

from random_days import Firm, whole_day
from test_after_session import screen
from test_alerts import S
from test_live_alerts import arrived
from test_one_account import OWN_RULES, parts, written
from test_rebuild import T0
from test_result_per_account import copied

from blackbox.alerts import replay
from blackbox.breaks import COPY_MS
from blackbox.checkout import facts
from blackbox.session import GRAVE, TILE_TEXT, fmt_usd, say

SEEN = ("rows", "ranges", "each", "tags", "days")


def people(who: str) -> int:
    """How many accounts are named: "9 accounts", "··4821, ··0377", "accounts 1–3, 5"."""
    if m := re.fullmatch(r"(\d+) accounts?", who):
        return int(m[1])
    names = re.sub(r"\b[Aa]ccounts? ", "", who).split(", ")
    return sum(int(b) - int(a) + 1 if b else 1 for a, _, b in (n.partition("–") for n in names))


def random_day(seed: int):
    """A day copied to 4 to 11 accounts, with sizes of their own on some, and one that trades by
    itself."""
    firm = Firm(3000 + seed, actions=16)
    rnd, records = firm.rnd, list(firm.records)
    sizes = [1, 1, 2, 3] if seed % 2 else [1, 2, 3, 5, 7, 8, 9]
    for n in range(2, rnd.randrange(5, 12)):
        records += copied(firm.records, f"acc_{n}", rnd.choice(sizes), 60 * n)
    records += whole_day(Firm(4000 + seed, actions=8, account="acc_12"))
    end = rnd.randrange(120 * S, firm.end, S) + 900
    return sorted((r for r in records if r["recv_ms"] <= T0 + end), key=lambda r: r["recv_ms"]), end


def check_lines(row: dict, seen: Counter) -> None:
    each, lines = row["each"], row["folded"]
    assert len(each) == len(row["accounts"]) == sum(people(x["who"]) for x in lines)
    assert not row["result"] and len(lines) <= 8
    mine = Counter(x["usd"] for x in each)
    for x in lines:
        n, ends = people(x["who"]), x["usd"].split(" to ")
        assert all(mine[usd] for usd in ends), x  # a number of an account, never a sum of some
        assert x["each"] == (n > 1 and len(ends) == 1 and x["usd"] != "—"), x
        if len(ends) == 1:
            assert mine[x["usd"]] >= n, x
        seen["each"] += x["each"]
        seen["ranges"] += len(ends) == 2
    said = " ".join(f"{x['note']} {x['more']}" for x in lines)
    for why in ("no stop at entry", "entry not recorded", "risk grew", "past the stop"):
        assert (why in said) == any(why in f"{x['note']} {x['more']}" for x in each), (why, lines)


def same_rule(tag: str, code: str, messages: list[str]) -> bool:
    """Whether the tag, without its accounts, is about this rule."""
    plain = re.sub(r"\d+(–\d+)? s\b", "# s", tag)
    said = [re.sub(r"\d+ s\b", "# s", say(m)) for m in messages]
    adds = {"size_increase": "adds", "add_to_loser": "adds to a losing position"}.get(code)
    return (
        any(m == plain or m.split(": ")[0] == plain for m in said)
        or plain == TILE_TEXT.get(code)
        or bool(adds and re.match(rf"\d+ {adds}($|[:,])", plain))
        or plain.rpartition(" ×")[0] in said
    )


def check_tags(view: dict, row: dict, seen: Counter) -> None:
    """The accounts of a tag are those the rule fired on, in the alerts themselves."""
    trades = {(t["account"], t["trade_no"]) for t in view["trades"]
              if t["account"] in row["accounts"]
              and row["title"].startswith(f"{t['symbol']} · {t['side'].capitalize()} · ")
              and 0 <= t["entry_ms"] - row["entry_ms"] <= COPY_MS}  # fmt: skip
    fired: dict[str, list[dict]] = {}
    for a in view["alerts"]:
        if (a["account"], a["trade_no"]) in trades and a["severity"] in GRAVE:
            fired.setdefault(a["code"], []).append(a)
    tags = [t["text"] for t in row["tags"] if t["level"] != "data" and "pause" not in t["text"]]
    for code, alerts in fired.items():
        on = {a["account"] for a in alerts}
        named = []
        for text in tags:
            who, _, rest = text.partition(": ")
            whole = not re.fullmatch(r"\d+ accounts?|[Aa]ccounts? [\d–, ]+", who)
            if same_rule(text if whole else rest, code, [a["message"] for a in alerts]):
                named.append(len(row["accounts"]) if whole else people(who))
        assert named and max(named) <= len(on) <= sum(named), (code, on, named, tags)
        if len(on) > 3:
            assert len(named) <= 2, tags
            seen["tags"] += 1


def test_the_few_lines_hold_for_every_account(tmp_path):
    seen: Counter = Counter()
    for seed in range(14):
        records, end = random_day(seed)
        written(tmp_path / f"{seed}", records, replay([arrived(r, 0) for r in records], OWN_RULES))
        view = screen(tmp_path / f"{seed}", T0 + end)
        session, count = view["session"], len(view["accounts"])
        assert count > 3, seed
        for name in ("positions", "trades"):
            for row in session[name]:
                if len(row["accounts"]) > 3 and row["each"]:
                    check_lines(row, seen)
                    seen["rows"] += 1
                else:
                    assert row["folded"] == [], seed
        for row in session["trades"]:
            check_tags(view, row, seen)
        # every account stands alone with the same result as in the opened list (D143, D147)
        alone = parts(view)
        for row in session["trades"]:
            if row["folded"]:
                for x in row["each"]:
                    part = alone[int(x["name"].removeprefix("Account "))]
                    assert any(t["result"] == x["usd"] for t in part["trades"]), (seed, x)
        # the table: every account once, those that need attention on top, then the lowest day
        tiles, summary = session["accounts"], session["signal"]["summary"]
        assert sorted(t["no"] for t in tiles) == sorted(a["no"] for a in view["accounts"])
        level = [{"violation": 0, "limit": 1, "pause": 2}.get(t["level"], 3) for t in tiles]
        assert level == sorted(level) and session["attention"] == sum(x < 3 for x in level)
        day = {a["no"]: a["summary"] for a in view["accounts"]}
        usd = [day[t["no"]]["net_usd"] if day[t["no"]]["closed"] else 1e9 for t in tiles]
        assert all(a <= b for i, (a, b) in enumerate(zip(usd, usd[1:], strict=False))
                   if level[i] == level[i + 1])  # fmt: skip
        results = {x["name"]: x["usd"] for x in session["signal"]["results"]}
        if results:
            seen["days"] += 1
            assert {t["name"]: t["row"]["usd"] for t in tiles} == results
            assert sum(x["n"] for x in summary["counts"]) == count
            ends = [x["usd"] for x in summary["ends"]]
            closed = [s["net_usd"] for s in day.values() if s["closed"]]
            assert ends[0] == fmt_usd(min(closed), plus=True)
            assert ends[-1] == fmt_usd(max(closed), plus=True)
        out = facts(view, None)
        assert out["summary"] == summary
        assert sorted(x["name"] for x in out["results"]) == sorted(results)
    assert all(seen[k] >= 5 for k in SEEN), seen


def test_a_row_keeps_its_key(tmp_path):
    """From one answer to the next: the page holds an opened list by it."""
    records, end = random_day(1)
    written(tmp_path / "day", records, [])
    first, second = (
        [r["key"] for r in screen(tmp_path / "day", T0 + end + ms)["session"]["trades"]]
        for ms in (0, 5 * S)
    )
    assert first == second and len(set(first)) == len(first) > 1
