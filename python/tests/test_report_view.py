"""D150: the day report of several accounts: each by itself, and of all of them nothing summed."""

from __future__ import annotations

import json
import re

import pytest
from test_env_accounts import DAY, NUMBERS, entry, live, rules, sandbox, start, trade, write_day

from blackbox.dashboard import report_html, write_report
from blackbox.rebuild import read_runs, rebuild_file

M, S = 60_000, 1000
DATA = re.compile(r'<script id="data" type="application/json">(.*?)</script>', re.S)
LOSS = (
    '[rules.lim]\ntemplate = "daily_limit"\nenabled = true\ncount = "loss_usd"\nmax = 15\n'
    '[rules.brk]\ntemplate = "daily_limit"\nenabled = {on}\ncount = "breaks"\nmax = 3\n'
)
BOTH = ("lv_1", "lv_2")


def copied(at, name, *pnl):
    """One entry on both accounts, half a second apart."""
    return [
        r
        for n, (account, usd) in enumerate(zip(BOTH, pnl, strict=True))
        for r in trade(account, at + n * 500, name, usd)
    ]


def day(*parts):
    records = sorted((r for p in parts for r in p), key=lambda r: r["recv_ms"])
    return live(0, *records, accounts=BOTH)


def report(folder, records, settings=None):
    write_day(folder, records, settings or rules(LOSS.format(on="false")))
    html = write_report(folder / f"events_{DAY}.jsonl", folder, DAY).read_text("utf-8")
    return html, json.loads(DATA.search(html)[1])


TWO = day(copied(1 * M, "a", -20.0, 4.0), copied(30 * M, "b", 6.0, 5.0))


def test_every_account_has_its_own_day_and_no_sum_is_in_the_page(tmp_path):
    html, v = report(tmp_path, TWO)
    one, two = v["accounts"]
    assert [a["chronology"]["result"] for a in (one, two)] == [-14.0, 9.0]
    assert [a["summary"]["net_usd"] for a in (one, two)] == [-14.0, 9.0]
    assert one["chronology"]["limit"]["result_after"] == 6.0 and two["chronology"]["limit"] is None
    assert v["chronology"]["trades"] == 2 and "result" not in v["chronology"]
    assert [[d["result"] for d in a["days"]] for a in (one, two)] == [[-14.0], [9.0]]
    assert [d["category"] for a in (one, two) for d in a["days"]] == ["after", "plus"]
    assert "-5.0" not in DATA.search(html)[1]  # −14 and 9
    # what an account's page and the list of alerts say of the rule breaks is one number
    for a in (one, two):
        mine = [x for x in v["alerts"] if x["account"] == a["no"] and x["word"] == "Rule break"]
        assert a["breaks"] == len(mine)


def test_neither_the_id_nor_the_number_of_an_account_is_in_the_page(tmp_path):
    html, v = report(tmp_path, TWO)
    assert [a["short"] for a in v["accounts"]] == ["··4821", "··1234"]
    assert not [x for a in BOTH for x in (a, NUMBERS[a]) if x in html]


def test_one_account_has_no_day_of_all_accounts(tmp_path):
    _, v = report(tmp_path, live(0, *trade("lv_1", 1 * M, "a", 5.0)))
    assert v["chronology"] is None and v["day_summary"] is None and "flags" not in v
    assert v["accounts"][0]["chronology"]["result"] == 5.0


def test_the_report_of_an_account_is_the_one_it_would_have_alone(tmp_path):
    (tmp_path / "x").mkdir()
    own = [r for r in TWO if "lv_2" not in json.dumps(r)]
    _, both = report(tmp_path, TWO)
    _, alone = report(tmp_path / "x", own)
    a, b = both["accounts"][0], alone["accounts"][0]
    assert a["summary"] == b["summary"] and a["days"] == b["days"] and a["breaks"] == b["breaks"]
    kept = {"kept": None}  # "Trades within your rules" is said of all accounts
    assert a["chronology"] | kept == b["chronology"] | kept


def test_what_nobody_watched_is_unknown(tmp_path):
    write_day(tmp_path, TWO)
    log = tmp_path / f"events_{DAY}.jsonl"
    v = json.loads(DATA.search(report_html(read_runs(log), tmp_path, DAY, None, None))[1])
    assert v["limit_set"] is None and [a["breaks"] for a in v["accounts"]] == [None, None]
    assert report(tmp_path, TWO)[1]["limit_set"] is True
    assert report(tmp_path, TWO, rules(""))[1]["limit_set"] is False


def test_a_limit_of_all_accounts_is_reached_on_each(tmp_path):
    """Three trades without a stop: the limit on rule breaks is one for all accounts (D99)."""
    records = day(
        trade("lv_1", 1 * M, "a", 1.0), trade("lv_2", 20 * M, "b", 1.0),
        trade("lv_1", 40 * M, "c", 1.0), trade("lv_2", 60 * M, "d", 1.0),
    )  # fmt: skip
    _, v = report(tmp_path, records, rules(LOSS.format(on="true")))
    limits = [a["chronology"]["limit"] for a in v["accounts"]]
    assert all(x["shared"] for x in limits) and limits[0]["time_ms"] == limits[1]["time_ms"]
    assert [x["entries_after"] for x in limits] == [0, 1]
    assert [e["on"] for e in v["chronology"]["events"] if e["kind"] == "limit"] == [""]


@pytest.mark.parametrize("second", ["b", "other"])
def test_an_entry_that_is_out_on_one_account_and_open_on_the_other(tmp_path, second):
    """The server pairs the copies: the page is told which are closed and what is still open."""
    late = 500 if second == "b" else 8000  # 8 s later it is another entry
    records = day(trade("lv_1", 1 * M, "b", -9.0), [entry("lv_2", 777, 1 * M + late, second)])
    _, v = report(tmp_path, records)
    rows = v["session"]["trades"]
    if second == "other":
        assert [r["partly"] for r in rows] == [None, None]
        return
    [row] = rows
    assert row["partly"]["text"] == "open on 1 of 2 accounts"
    assert [(x["who"], x["each"]) for x in row["partly"]["lines"]] == [("··4821", False)]
    assert row["partly"]["lines"][0]["usd"] == "−$9.00"


def test_the_days_before_are_found_whatever_their_order(tmp_path):
    """On the day before the other account traded first, so its numbers are the other way round."""
    before = "2026-01-02"
    write_day(tmp_path, day(trade("lv_2", 1 * M, "a", 3.0), trade("lv_1", 9 * M, "b", -7.0)))
    rebuild_file(tmp_path / f"events_{DAY}.jsonl", tmp_path, DAY)
    (tmp_path / f"trades_{DAY}.csv").rename(tmp_path / f"trades_{before}.csv")
    _, v = report(tmp_path, TWO)
    assert [[d["result"] for d in a["days"]] for a in v["accounts"]] == [[-7.0, -14.0], [3.0, 9.0]]


def test_the_flags_of_the_day_name_their_accounts(tmp_path):
    again = [start(1 * M + 30 * S, "live")]  # the program was started again within both trades
    records = [*day(copied(1 * M, "a", -9.0, -8.0)), *again]
    records.sort(key=lambda r: r["recv_ms"])
    _, v = report(tmp_path, records)
    flagged = [t for t in v["trades"] if t["incomplete"]]
    assert len(flagged) == 2
    assert {f["flag"] for f in v["flags"]} == set(flagged[0]["incomplete"])
    assert {f["on"] for f in v["flags"]} == {"1 trade on ··4821, ··1234"}


def test_two_environments_have_their_own_accounts(tmp_path):
    records = [*sandbox(), *(r for r in live(60 * M, accounts=BOTH))]
    records += [
        r for r in day(copied(70 * M, "a", 5.0, 6.0)) if r["recv_ms"] > records[-1]["recv_ms"]
    ]
    _, v = report(tmp_path, records)
    [other] = v["others"]
    assert v["chronology"] is not None and other["chronology"] is None
    nos = [a["no"] for x in (v, other) for a in x["accounts"]]
    assert len(set(nos)) == 3  # the address of the page names an account of the whole day
