"""Acceptance (D147): profit and loss are shown for each account by itself, on the session screen
and in the check-out. What a line must say is taken from the view of that account alone (D143)."""

from __future__ import annotations

import json
import re
from collections import Counter

from random_days import Firm, whole_day
from test_after_session import DAY, screen
from test_alerts import S, long_trade
from test_alerts_beyond_loss import on_account, stopped
from test_live_alerts import arrived
from test_one_account import parts
from test_rebuild import T0, tick

from blackbox.checkout import facts

SIZES = {"size", "fee", "notional", "realized_pnl", "position_size_after"}
TIMES = {"time", "requested_at", "settled_at", "recv_ms"}


def copied(records, account: str, times: float, later: int):
    """The same orders on another account: `times` the size, `later` ms after."""

    def change(x, key=""):
        if isinstance(x, dict):
            return {k: change(v, k) for k, v in x.items()}
        if key in SIZES and isinstance(x, (int, float)):
            return x * times
        return x + later if key in TIMES and isinstance(x, (int, float)) else x

    own = [r for r in records if r["frame"].get("account_id")]
    text = json.dumps([change(r) for r in own])
    return json.loads(text.replace("acc_1", account))  # the ids of orders and fills too


def written(folder, records):
    folder.mkdir(parents=True, exist_ok=True)
    text = "".join(json.dumps(arrived(r, 0)) + "\n" for r in records)
    (folder / f"events_{DAY}.jsonl").write_text(text, encoding="utf-8")


def lines(rows, no: int, *words: str) -> Counter:
    """The results of the account on the whole screen, one per row it is in."""
    out: Counter = Counter()
    for r in rows:
        if no not in r["accounts"] or r.get("outcome") == "open":
            continue
        if len(r["accounts"]) == 1:
            out[" · ".join(r[w] for w in words if r[w])] += 1
        elif r["each"]:
            assert not any(r[w] for w in words)  # nothing beside the lines that sums them
            x = r["each"][r["accounts"].index(no)]
            out[" · ".join(v for v in (x["usd"], x["note"], x["more"]) if v)] += 1
    return out


def test_every_line_is_what_the_account_alone_says(tmp_path):
    """Random days, copied to a second account at three times the size, with a third account that
    trades by itself."""
    seen: Counter = Counter()
    for seed in range(12):
        firm = Firm(seed, actions=20)
        other = Firm(700 + seed, actions=12, account="acc_3")
        now = firm.rnd.randrange(60 * S, firm.end, S) + 700
        records = whole_day(firm, other) + copied(firm.records, "acc_2", 3, 150)
        records = sorted((r for r in records if r["recv_ms"] <= T0 + now),
                         key=lambda r: r["recv_ms"])  # fmt: skip
        written(tmp_path / f"{seed}", records)
        view = screen(tmp_path / f"{seed}", T0 + now)
        whole = view["session"]
        assert len(view["accounts"]) > 1, seed
        results = whole["signal"]["results"]
        for i, (no, part) in enumerate(parts(view).items()):
            for name, words in (("positions", ("result", "fees", "split")),
                                ("trades", ("result", "result_r"))):  # fmt: skip
                mine = lines(whole[name], no, *words)
                assert not mine - lines(part[name], no, *words), (seed, no, name)
                seen[name] += sum(mine.values())
            if results:
                closed = view["accounts"][i]["summary"]["closed"]
                assert results[i]["name"] == part["name"]
                assert (results[i]["usd"] in part["day"]) if closed else results[i]["usd"] == "—"
                seen["days"] += 1
        seen["copied"] += sum(len(r["each"]) > 1 for r in whole["positions"] + whole["trades"])
        assert facts(view, None)["results"] == results
    assert all(seen[k] >= 10 for k in ("positions", "trades", "days", "copied")), seen


def test_a_profit_and_a_loss_are_never_one_number(tmp_path):
    """+$100 on one account and −$40 on another: the +$60 of both is nowhere."""
    records = []
    for account, price in (("acc_1", 110.0), ("acc_2", 96.0)):
        trade = long_trade(0, account, 60 * S, exit_price=price, size=10.0, fee=0.0)
        records += on_account(stopped(trade, 0, account, size=10.0), account)
    written(tmp_path, [*records, tick(61 * S, 100)])
    view = screen(tmp_path, T0 + 90 * S)
    session, out = view["session"], facts(view, None)
    want = [("Account 1", "+$100", "+10.00 R"), ("Account 2", "−$40.00", "−4.00 R")]
    for rows in (session["signal"]["results"], session["trades"][0]["each"], out["results"]):
        assert [(x["name"], x["usd"], x["note"]) for x in rows] == want
    said = json.dumps([session, out], ensure_ascii=False)
    assert not re.search(r"\+\$60\b|\+6\.00 R", said)
