"""A trade the firm closed as a Trader Lockout began (D165).

The times between the frames are those of the two closes recorded on the sandbox on 2026-12-26
(docs/api-notes.md, "Seen in sandbox — Trader Lockout"); prices, sizes and ids are made up.
"""

from __future__ import annotations

import pytest
from test_rebuild import T0, closed, fill, rec, stop_order, tick

from blackbox.days import trading_day
from blackbox.rebuild import _Builder, loss_parts, rebuild, trade_row
from blackbox.view import _Status, day_view, view_of


def on(account, record):
    """The same record on another account."""
    frame = record["frame"]
    inner = {k: v | {"account_id": account} for k, v in frame.items() if isinstance(v, dict)}
    return record | {"frame": frame | inner | {"account_id": account}}


def order(t, oid, kind, event="created", reason=None, reduce_only=True, at=None):
    """`at`: the order's own time, a little before the frame's."""
    o = {
        "account_id": "acc_1", "id": oid, "market_id": "p|X", "reduce_only": reduce_only,
        "side": "sell", "size": 1.0, "status": "resting" if event == "created" else event,
        "type": kind, "cancel_reason": reason, "requested_at": float(T0),
    }  # fmt: skip
    if kind == "stop_market":
        o["trigger_price"] = 95.0
    if event == "canceled":
        o["canceled_at"] = float(T0 + (t if at is None else at))
    frame = {"account_id": "acc_1", "event": event, "order": o, "time": T0 + t, "type": "order"}
    return rec("account", frame)


def canceled(t, oid, kind, reason="user", at=None, reduce_only=True):
    return order(t, oid, kind, "canceled", reason, reduce_only, at)


def lockout(t, on_=True, changes=("locked_out", "trader_lockout", "trader_lockout_until")):
    ends = {"expires_at": float(T0 + t + 890_000)}
    account = {"id": "acc_1", "locked_out": on_, "trader_lockout": ends if on_ else None}
    frame = {
        "account_id": "acc_1", "account": account, "changes": list(changes), "event": "updated",
        "time": T0 + t, "type": "account",
    }  # fmt: skip
    return rec("account", frame)


def entry(stop=True, take=True):
    out = [fill(1, 0, "in", "buy", 1.0, 100.0, "long", 1.0)]
    if stop:
        out.append(order(0, "stop", "stop_market"))
    if take:
        out.append(order(0, "take", "take_profit"))
    return out + [tick(10, 100.0)]


def out(t, pnl=-1.0, reason="user", order_type="market"):
    price = 100.0 + pnl
    return [
        fill(9, t, "out", "sell", 1.0, price, "flat", 0.0, pnl=pnl, order_type=order_type),
        closed(9, t, reason, pnl),
    ]


def flat(records):
    for r in records:
        yield from flat(r) if isinstance(r, list) else [r]


def rows(*records):
    return [trade_row(t) for t in rebuild(flat(records)).trades]


def exit_of(*records):
    (row,) = rows(*records)
    return row["exit_reason"], float(row["no_stop_sec"]), float(row["max_uncovered_size"])


# --------------------------------------------------------------------------- closed by the firm

M = 60_000  # a minute into the trade
FIRST_TRIAL = [
    canceled(M + 168, "take", "take_profit", at=M),
    canceled(M + 288, "stop", "stop_market", at=M + 134),
    *out(M + 373),
    lockout(M + 760),
]


def test_a_stop_and_a_take_profit_canceled_by_the_firm():
    (row,) = rows(entry(), FIRST_TRIAL)
    assert (row["exit_reason"], row["close_reason"]) == ("LOCKOUT", "user")
    assert float(row["no_stop_sec"]) == 0 and float(row["max_uncovered_size"]) == 0
    # the numbers of the trade are what they were without the lockout
    (plain,) = rows(entry(), FIRST_TRIAL[:-1])
    assert (plain["exit_reason"], float(plain["no_stop_sec"])) == (
        "MANUAL_NO_STOP",
        pytest.approx(0.239),
    )
    judged = {"exit_reason", "no_stop_sec", "max_uncovered_size"}
    assert {k: v for k, v in row.items() if k not in judged} == {
        k: v for k, v in plain.items() if k not in judged
    }


def test_other_orders_canceled_too_and_the_take_profit_gone_long_before():
    """The second trial: the trader canceled the take profit 85 s before, and the position is
    without a stop for 0.59 s while the firm cancels an order for a part of it and an entry."""
    records = [
        *entry(),
        order(5_000, "part", "limit"),
        order(6_000, "more", "limit", reduce_only=False),
        canceled(10_000, "take", "take_profit"),
        canceled(95_143, "stop", "stop_market", at=95_000),
        canceled(95_321, "part", "limit", at=95_156),
        canceled(95_484, "more", "limit", at=95_305, reduce_only=False),
        *out(95_591),
        lockout(95_980),
    ]
    assert exit_of(records) == ("LOCKOUT", 0, 0)
    assert exit_of(records[:-1]) == ("MANUAL_NO_STOP", pytest.approx(0.591), 1)


def test_many_orders_take_the_firm_longer():
    n = 40
    working = [order(1_000 + i, f"e{i}", "limit", reduce_only=False) for i in range(n)]
    steps = [canceled(M, "stop", "stop_market")] + [
        canceled(M + 200 * (i + 1), f"e{i}", "limit", reduce_only=False) for i in range(n)
    ]
    end = M + 200 * n + 300
    assert exit_of(entry(), working, steps, out(end), lockout(end + 390)) == ("LOCKOUT", 0, 0)


def test_the_traders_own_time_without_a_stop_stays():
    # the trader canceled the stop 30 s before the firm closed; the take profit was still there
    own = canceled(30_000, "stop", "stop_market")
    late = [canceled(M, "take", "take_profit"), out(M + 240), lockout(M + 630)]
    assert exit_of(entry(), own, *late) == ("LOCKOUT", pytest.approx(30.24), 1)
    # never a stop, nothing to cancel
    never = [entry(stop=False, take=False), out(M), lockout(M + 390)]
    assert exit_of(*never) == ("LOCKOUT", pytest.approx(60), 1)
    # a stop set again before the firm came: only the stretch the trader left
    again = stop_order(3, 40_000, "s2", "sell", 1.0, 95.0)
    firm = [canceled(M, "s2", "stop_market"), out(M + 240), lockout(M + 630)]
    assert exit_of(entry(take=False), own, again, *firm) == ("LOCKOUT", pytest.approx(10), 1)


def test_the_firm_closes_in_parts():
    part = fill(8, M + 240, "o1", "sell", 0.4, 99.0, "long", 0.6, pnl=-0.4)
    rest = fill(9, M + 700, "o2", "sell", 0.6, 99.0, "flat", 0.0, pnl=-0.6)
    records = [canceled(M, "stop", "stop_market"), part, rest, closed(9, M + 700, "user", -1.0)]
    assert exit_of(entry(take=False), records, lockout(M + 1_090)) == ("LOCKOUT", 0, 0)


def test_accounts_are_locked_when_every_one_of_them_is_flat():
    """As the firm documents it (docs/api-notes.md): the first account closed waits for the last."""
    names = ("acc_1", "acc_2", "acc_3")
    opened = [on(a, r) for a in names for r in entry(take=False)]
    steps, t = [], M
    for a in names:
        steps += [on(a, r) for r in [canceled(t, "stop", "stop_market"), *out(t + 1_000)]]
        t += 1_500
    # fills are known by id: one for each account
    for i, r in enumerate(opened + steps):
        if r["frame"].get("type") == "fill":
            r["frame"]["fill"] = r["frame"]["fill"] | {"id": f"f{i}"}
    locks = [on(a, lockout(t + 400 * i)) for i, a in enumerate(names)]
    assert [r["exit_reason"] for r in rows(opened, steps, locks)] == ["LOCKOUT"] * 3
    # an account that is not locked keeps the reason it had
    kept = [r["exit_reason"] for r in rows(opened, steps, locks[1:])]
    assert kept == ["MANUAL_NO_STOP", "LOCKOUT", "LOCKOUT"]


# --------------------------------------------------------------------------- closed by hand


def test_a_close_by_hand_right_before_a_lockout_stays_the_traders():
    """A close by hand cancels what is left itself, with `reduce_only`; the firm cancels first."""

    def by_hand(*left, lock=1_000):
        gone = [canceled(M, oid, kind, "reduce_only") for oid, kind in left]
        return [*out(M), *gone, lockout(M + lock)]

    stop, take = ("stop", "stop_market"), ("take", "take_profit")
    assert exit_of(entry(), by_hand(stop, take)) == ("MANUAL", 0, 0)
    assert exit_of(entry(take=False), by_hand(stop)) == ("MANUAL", 0, 0)
    assert exit_of(entry(stop=False), by_hand(take)) == ("MANUAL_NO_STOP", 60, 1)
    # with nothing left to cancel the time decides
    assert exit_of(entry(False, False), by_hand(lock=2_001)) == ("MANUAL_NO_STOP", 60, 1)


def test_stop_canceled_and_position_closed_by_hand_before_a_lockout():
    records = [canceled(M, "stop", "stop_market"), out(M + 1_500)]
    late = exit_of(entry(take=False), records, lockout(M + 10_000))
    assert late == ("MANUAL_NO_STOP", pytest.approx(1.5), 1)


def test_only_a_lockout_that_begins_counts():
    firm = FIRST_TRIAL[:-1]
    plain = ("MANUAL_NO_STOP", pytest.approx(0.239), 1)
    for frame in (
        lockout(M + 760, on_=False, changes=("locked_out", "trader_lockout")),  # it ended
        lockout(M + 760, changes=("available_balance", "balance")),  # locked since long before
        on("acc_2", lockout(M + 760)),
    ):
        assert exit_of(entry(), firm, frame) == plain


def test_a_stop_a_target_and_an_older_trade_keep_their_reason():
    for reason, kind, name in (
        ("stop_loss", "stop_market", "STOP"),
        ("take_profit", "take_profit", "TAKE"),
        ("liquidation", "market", "LIQUIDATION"),
    ):
        done = [out(M, reason=reason, order_type=kind), lockout(M + 390)]
        assert exit_of(entry(), *done)[0] == name
    # a limit order that closes: the firm closes at the market
    target = [canceled(M, "stop", "stop_market"), out(M + 240, order_type="limit")]
    assert exit_of(entry(take=False), target, lockout(M + 630))[0] == "MANUAL_NO_STOP"


# --------------------------------------------------------------------------- what the trader reads


def test_the_live_screen_changes_the_reason_when_the_lockout_comes():
    builder, status = _Builder(), _Status()
    day = trading_day(T0).isoformat()

    def seen():
        view = view_of(builder.snapshot(), status, day, T0 + M + 1_000)
        (trade,), (line,) = view["trades"], view["session"]["trades"]
        return trade["exit_reason"], line["exit_reason"], view["accounts"][0]["summary"]

    for record in entry() + FIRST_TRIAL[:-1]:
        builder.feed(record)
        status.feed(record)
    reason, line, summary = seen()
    assert (reason, line) == ("MANUAL_NO_STOP", "manual, no stop")
    assert summary["no_stop_trades"] == 1
    builder.feed(FIRST_TRIAL[-1])
    status.feed(FIRST_TRIAL[-1])
    for _ in range(2):  # and it stays so while the log goes on
        reason, line, summary = seen()
        assert (reason, line) == ("LOCKOUT", "lockout")
        assert (summary["no_stop_trades"], summary["no_stop_sec"]) == (0, 0)
        builder.feed(lockout(M + 900_000, on_=False, changes=("locked_out", "trader_lockout")))
    # the report of the day reads the whole log at once
    report = day_view(entry() + FIRST_TRIAL, day)
    assert report["trades"][0]["exit_reason"] == "LOCKOUT"


def test_what_a_loss_was_made_of():
    """D118 names it when the stop was there until the firm came, and only then."""

    def parts(*records):
        (trade,) = rebuild(flat(records)).trades
        return loss_parts(trade)

    firm = [canceled(M, "stop", "stop_market"), *out(M + 240, pnl=-6.0), lockout(M + 630)]
    assert parts(entry(take=False), firm)["past_stop_usd"] == pytest.approx(1.0)
    own = [canceled(30_000, "stop", "stop_market"), *out(M, pnl=-6.0), lockout(M + 390)]
    assert parts(entry(take=False), own) is None
