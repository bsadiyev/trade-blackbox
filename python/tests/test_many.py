"""One entry on many accounts (D149): the lines that stand for one line per account."""

from __future__ import annotations

import pytest
from test_session import S, T, alert, position, trade, view_of

from blackbox.accounts import AccountNo
from blackbox.many import Result, common_text, day_counts, folded, one_text, timeless
from blackbox.session import (
    account_tiles,
    accounts_text,
    alert_rows,
    day_results,
    day_summary,
    fmt_r,
    fmt_times,
    fmt_usd,
    position_rows,
    signal,
    trade_rows,
)


def res(no: int, usd: float | None, r: float | None = None, note: str = "", **kw) -> Result:
    text = "—" if usd is None else fmt_usd(usd, plus=True)
    return Result(f"··{no}", usd, text, fmt_r(r) if r is not None else note, r=r, **kw)


def said(*results: Result) -> list[tuple]:
    return [
        (x["who"], x["usd"] + " each" * x["each"], x["note"], x["more"])
        for x in folded(list(results), fmt_times)
    ]


def test_up_to_three_accounts_keep_their_lines():
    assert said(*(res(n, -40.0 - n, -1.0) for n in range(3))) == []


def test_equal_results_share_a_line_that_says_each():
    half = [res(n, -41.66, -0.99) for n in range(5)]
    twice = [res(n, -83.34, -0.99) for n in range(5, 12)]
    alone = [res(4821, -111.0, -1.32, more="risk grew ×1.3", grew=1.3), res(2046, 7.84, 0.19)]
    assert said(*half, *twice, *alone) == [
        ("7 accounts", "−$83.34 each", "−0.99 R", ""),
        ("5 accounts", "−$41.66 each", "−0.99 R", ""),
        ("··4821", "−$111", "−1.32 R", "risk grew ×1.3"),
        ("··2046", "+$7.84", "+0.19 R", ""),
    ]
    assert said(*half[:4], res(8, 5.0), res(9, 5.0))[1][:2] == ("··8, ··9", "+$5.00 each")


def test_many_different_results_are_a_range_for_profit_loss_and_a_grown_risk():
    down = [res(n, -40.0 - n, -0.9 - n / 100) for n in range(6)]
    up = [res(n, 10.0 + n, 0.2) for n in range(10, 13)]
    grew = [res(n, -60.0 - n, -1.1, more="x", grew=1 + n / 10) for n in range(3, 7)]
    assert said(*down, *up, *grew) == [
        ("6 accounts", "−$45.00 to −$40.00", "−0.95 to −0.90 R", ""),
        ("3 accounts", "+$20.00 to +$22.00", "+0.20 R", ""),
        ("4 accounts", "−$66.00 to −$63.00", "−1.10 R", "risk grew ×1.3 to ×1.6"),
    ]
    # one or two that went their own way keep their names
    assert said(*down, *up[:2])[1:] == [
        ("··10", "+$20.00", "+0.20 R", ""),
        ("··11", "+$21.00", "+0.20 R", ""),
    ]


def test_a_range_names_the_accounts_each_reason_is_about():
    plain = [res(n, -40.0 - n, -0.9) for n in range(5)]
    bare = [res(7755, -90.0, note="no stop at entry")]
    unseen = [res(n, -50.0 - n, note="entry not recorded") for n in range(20, 23)]
    past = [res(n, -70.0 - n, -1.2, past_stop=True) for n in (1, 2)]
    [line] = said(*plain, *bare, *unseen, *past)
    assert line == (
        "11 accounts", "−$90.00 to −$40.00", "−1.20 to −0.90 R",
        "no stop at entry: ··7755 · entry not recorded: 3 accounts · past the stop: ··1, ··2",
    )  # fmt: skip


def test_one_number_of_a_range_says_each_too():
    """Equal dollars with a different R each: without the word it reads as the sum of them."""
    [line] = said(*(res(n, 20.0, 0.1 + n / 100) for n in range(6)))
    assert line == ("6 accounts", "+$20.00 each", "+0.10 to +0.15 R", "")


def test_an_account_without_a_price_is_no_zero():
    some = [res(n, 10.0 + n, note="after $1.00 fees", fees=True) for n in range(6)]
    assert said(*some, res(7, None), res(8, None), res(9, None)) == [
        ("6 accounts", "+$10.00 to +$15.00", "after fees", ""),
        ("3 accounts", "—", "no price yet", ""),
    ]


@pytest.mark.parametrize(
    ("usd", "counts", "ends"),
    [
        (
            [5.0, -3.0, 0.0, None, 9.0],
            "2 accounts up · 1 down · 1 at zero · 1 with no closed trades",
            "lowest ··1 −$3.00 · highest ··4 +$9.00",
        ),
        (
            [-3.0, 2.0, -4.0, -5.0],
            "1 account up · 3 down",
            "lowest ··3 −$5.00 · highest ··1 +$2.00",
        ),
        ([-3.0, -2.0, -4.0], "", ""),  # three accounts: each has its line
        ([-3.0, -2.0, -4.0, -5.0], "4 accounts down", "lowest ··3 −$5.00 · highest ··1 −$2.00"),
        ([20.18] * 10, "10 accounts up", "all 10 at +$20.18"),
        ([None, None, -7.0, None], "1 account down · 3 with no closed trades", "··2 −$7.00"),
    ],
)
def test_the_day_in_one_line(usd, counts, ends):
    out = day_counts([res(i, x) for i, x in enumerate(usd)]) or {"counts": [], "ends": []}
    assert " · ".join(f"{x['n']} {x['text']}" for x in out["counts"]) == counts
    assert " · ".join(f"{x['text']} {x['usd']}" for x in out["ends"]) == ends


def test_no_line_for_the_day_of_few_accounts_or_without_a_closed_trade():
    assert day_counts([res(n, 5.0) for n in range(3)]) is None
    assert day_counts([res(n, None) for n in range(9)]) is None


def test_messages_that_differ_in_their_seconds_are_one():
    texts = [f"Size raised {n} s after entry: 6 → 8" for n in (87, 84, 85)]
    assert one_text(texts) == "Size raised 84–87 s after entry: 6 → 8"
    assert (
        one_text(["3 adds: 6 → 9, 80–82 s", "3 adds: 6 → 9, 81–95 s"]) == "3 adds: 6 → 9, 80–95 s"
    )
    sizes = ["Size raised 85 s after entry: 6 → 8", "Size raised 84 s after entry: 3 → 4"]
    assert common_text(sizes, "Size raised") == "Size raised 84–85 s after entry"
    assert common_text(["2 adds: 3 → 5", "3 adds: 3 → 6"], "Size raised") == "Size raised"


@pytest.mark.parametrize(
    "times, one",
    [
        (("1 min 27 s", "1 min 24 s", "1 min 25 s"), "1 min 24–27 s"),
        (("1 min", "1 min 2 s"), "1 min 0–2 s"),
        (("1 min 1 s", "59 s"), "59 s to 1 min 1 s"),
        (("6 min 59 s", "7 min"), "6 min 59 s to 7 min"),
        (("59 min 58 s", "1 h 0 min"), "59 min 58 s to 1 h 0 min"),
        (("1 h 5 min", "1 h 5 min"), "1 h 5 min"),
        (("41 s", "43 s"), "41–43 s"),
        (("119 s", "121 s"), "119–121 s"),  # a day recorded before D181
    ],
)
def test_copies_apart_in_minutes_and_seconds_are_one(times, one):
    texts = [f"Size raised {x} after entry: 6 → 8" for x in times]
    assert len({timeless(t) for t in texts}) == 1
    assert one_text(texts) == f"Size raised {one} after entry: 6 → 8"
    assert tags(len(texts), dict(enumerate(texts, 1))) == [one_text(texts)]


def test_the_adds_of_copies_are_one_span():
    texts = [
        "3 adds: 6 → 9, 37 s to 4 min 6 s after entry",
        "3 adds: 6 → 9, 38 s to 4 min 7 s after entry",
    ]
    assert one_text(texts) == "3 adds: 6 → 9, 37 s to 4 min 7 s after entry"
    close = ["3 adds: 6 → 9, 1 min 4–8 s after entry", "3 adds: 6 → 9, 1 min 5–9 s after entry"]
    assert one_text(close) == "3 adds: 6 → 9, 1 min 4–9 s after entry"


def test_the_rounded_minutes_of_a_session_are_no_such_time():
    """They are said as before: a day recorded earlier has them too."""
    for text in ("Entry {} min after the session deadline", "Entry {} min into the session"):
        assert timeless(text.format(12)) == text.format(12)
        assert len(tags(2, {1: text.format(12), 2: text.format(13)}, "warmup")) == 2
    limits = "a loss of 2.1 R within 2.5 min"
    assert one_text([limits, limits]) == limits


def test_more_than_three_names_are_a_number():
    live = [AccountNo(n, n, "Live", f"{1000 + n}") for n in range(1, 6)]
    assert accounts_text(live[:3]) == "Live ··1001, ··1002, ··1003"
    assert accounts_text(live[:4]) == "4 accounts"
    assert accounts_text([*range(1, 30)]) == "Accounts 1–29"  # a range is short enough
    assert accounts_text([1, 3, 5]) == "Accounts 1, 3, 5"
    assert accounts_text([1, 3, 5, 7, 8]) == "5 accounts"


# --------------------------------------------------------------------------- the tags of a trade


def tags(count: int, messages: dict[int, str | list[str]], code: str = "size_increase"):
    """The tags of one entry on `count` accounts, with these messages on some of them."""
    feed = [
        alert(T + 80 * S, code, account=no, message=m)
        for no, text in messages.items()
        for m in ([text] if isinstance(text, str) else text)
    ]
    [row] = trade_rows([trade(n, 1, T + n * 50) for n in range(1, count + 1)], feed)
    return [t["text"] for t in row["tags"]]


def test_a_second_of_difference_is_no_second_tag():
    """Also on two accounts: each copy of an order is a moment later than the one before."""
    text = {n: f"Size raised {84 + n} s after entry: 6 → 8" for n in (1, 2)}
    assert tags(2, text) == ["Size raised 85–86 s after entry: 6 → 8"]
    assert tags(3, text) == ["Accounts 1–2: Size raised 85–86 s after entry: 6 → 8"]


def test_one_rule_with_other_numbers_on_many_accounts_is_one_tag():
    text = {n: f"Size raised {80 + n} s after entry: {n} → {n + 1}" for n in (1, 2, 3, 5)}
    assert tags(9, text) == ["Accounts 1–3, 5: Size raised 81–85 s after entry"]
    # the accounts are counted, not the texts: two of them on account 1
    twice = text | {1: ["Added at 10, below 11", "Added at 9, below 10"], 7: text[1]}
    assert tags(9, twice) == ["Accounts 1–3, 5, 7: Size raised"]
    # two sizes, each with its own accounts
    two = {n: f"Size raised 85 s after entry: {'6 → 8' if n % 2 else '3 → 4'}" for n in range(1, 9)}
    assert tags(9, two) == [
        "4 accounts: Size raised 85 s after entry: 6 → 8",
        "4 accounts: Size raised 85 s after entry: 3 → 4",
    ]


def test_the_alert_list_does_not_give_the_numbers_of_one_account_to_all():
    def rows(count, text):
        feed = [alert(T + n, "size_increase", account=n, message=text(n)) for n in range(1, count)]
        return [(a["text"], a["accounts"]) for a in alert_rows(feed)]

    assert rows(6, lambda n: "Size raised 85 s after entry: 6 → 8") == [
        ("Size raised 85 s after entry: 6 → 8", "Accounts 1–5")
    ]
    assert rows(6, lambda n: f"Size raised 8{n} s after entry: 6 → 8")[0][0] == (
        "Size raised 81–85 s after entry: 6 → 8"
    )
    assert rows(6, lambda n: f"Size raised 8{n} s after entry: {n} → 9")[0][0] == (
        "Size raised 81–85 s after entry"
    )


def test_entries_on_other_accounts_say_what_they_followed():
    """D150: each message names two accounts, so no one of them can stand for all."""

    def feed(*reasons):
        return {
            n: f"Entry on account {n} {reasons[n % len(reasons)]} on account {n + 10}"
            for n in range(1, 8)
        }

    after, pause = "after a limit", "during a pause"
    for reasons, text in (
        ((after,), "Entry on another account after a limit"),
        ((pause,), "Entry on another account during a pause"),
        ((after, pause), "Entry on another account during a pause or a limit"),
    ):
        said = feed(*reasons)
        assert tags(9, said, "cross_account") == [f"Accounts 1–7: {text}"]
        rows = [alert(T + n, "cross_account", account=n, message=m) for n, m in said.items()]
        assert [a["text"] for a in alert_rows(rows)] == [text]


# --------------------------------------------------------------------------- the rows and the table


def test_the_sizes_of_many_accounts_are_counted():
    many = [position(n, entry=T + n * 40, size=6.0 if n % 2 else 3.0) for n in range(1, 10)]
    [row] = position_rows(many, [], set(), T)
    assert row["differs"] == [] and row["sizes"] == "Size 6 on 5, 3 on 4"
    [row] = position_rows(many[:3], [], set(), T)
    assert row["sizes"] == "" and len(row["differs"]) == 1
    [row] = position_rows([position(n, size=float(n)) for n in range(1, 10)], [], set(), T)
    assert row["sizes"] == "" == "".join(row["differs"])  # nine sizes: the span is in the line


def test_the_signal_says_every_size_it_speaks_of():
    many = [
        position(n, size=6.0 if n % 2 else 3.0, has_stop=False, no_stop_now_sec=60.0 + n)
        for n in range(1, 6)
    ]
    out = signal(view_of(many, accounts=range(1, 6)), [], {(n, 1) for n in range(1, 6)}, T)
    assert out["sub"][0].startswith("XYZ100 long 3 to 6 · Accounts 1–5")


def acc(no: int, usd: float | None, r: float | None = None, with_r: int = 1, **kw) -> dict:
    closed = 0 if usd is None else kw.pop("closed", 1)
    summary = {"closed": closed, "net_usd": usd or 0.0, "net_r": r,
               "trades_with_r": with_r if r is not None else 0, **kw}  # fmt: skip
    return {"no": no, "summary": summary}


def test_the_table_of_accounts_has_the_state_the_day_and_the_risk():
    accounts = [
        acc(1, 20.0, 0.5),
        acc(2, -40.0, -1.0, risk_grew=1.3),
        acc(3, None),
        acc(4, -90.0, -1.0, closed=2),
        acc(5, 5.0),
        acc(6, -10.0, entries_known=False),
    ]
    held = [position(1), position(2), position(5, has_stop=False, no_stop_now_sec=70.0)]
    view = view_of(held, accounts=()) | {"accounts": accounts}
    pause = {"level": "pause", "pause": {"start_ms": T, "end_ms": T + S}}
    tiles = account_tiles(view, pause, {(5, 1)}, T)
    rows = {t["no"]: t["row"] for t in tiles}
    assert tiles[0]["no"] == 5 and tiles[0]["state"] == "No stop"  # a violation before a pause
    assert [t["no"] for t in tiles[1:]] == [4, 2, 6, 1, 3]  # then the lowest day first
    assert rows[5] == {"usd": "+$5.00", "r": "", "risk": "no stop", "more": "no stop at entry"}
    risk = rows[2]["risk"]
    assert risk.startswith("$") and rows[2]["more"] == f"risk grew ×1.3 · {risk} at stop"
    assert rows[4] == {
        "usd": "−$90.00",
        "r": "−1.00 R",
        "risk": "flat",
        "more": "R on 1 of 2 trades",
    }
    assert rows[6]["more"] == "entry not recorded" and rows[3]["usd"] == "—"
    few = account_tiles(view | {"accounts": accounts[:3]}, pause, set(), T)
    assert [t["no"] for t in few] == [1, 2, 3] and not any("row" in t for t in few)


def test_the_check_out_goes_from_the_lowest_up_and_the_view_keeps_its_order():
    accounts = [acc(1, 20.0, 0.5), acc(2, -40.0, -1.0), acc(3, None), acc(4, -90.0, -1.0)]
    names = [x["name"] for x in day_results(accounts, lowest=True)]
    assert names == ["Account 4", "Account 2", "Account 1", "Account 3"]
    assert [x["name"] for x in day_results(accounts)] == [f"Account {n}" for n in (1, 2, 3, 4)]
    assert [x["name"] for x in day_results(accounts[:3], lowest=True)][0] == "Account 1"
    assert day_summary(accounts[:3]) is None
    assert day_summary(accounts)["ends"][0] == {"text": "lowest Account 4", "usd": "−$90.00"}
