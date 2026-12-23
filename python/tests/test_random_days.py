"""Random days against a second calculation (`random_days`): the tables, the alerts of the rules
that count, the session screen, two accounts at once, and a break in the recording (D120)."""

from __future__ import annotations

from collections import Counter

import pytest
from random_days import Firm, Real, State, whole_day
from test_after_session import screen, write_day
from test_missed_events import IN_BETWEEN, broken
from test_rebuild import T0

from blackbox.alerts import parse, replay
from blackbox.rebuild import rebuild, trade_row

S = 1000


def near(x):
    return None if x is None else pytest.approx(x, rel=1e-6, abs=1e-6)


# --------------------------------------------------------------------------- the second calculation


def at_stop(side: int, state: State) -> tuple[float | None, float]:
    """The loss at the stops, the farthest one first, and the size they cover."""
    left, loss, covered = state.size, 0.0, 0.0
    for price, size in sorted(state.stops, key=lambda stop: stop[0] * side):
        part = min(size, left)
        loss += part * (state.avg - price) * side
        covered += part
        left -= part
    return (loss if state.stops else None), covered


def naked(trade: Real, end: int) -> list[tuple[int, int]]:
    """The stretches without a stop."""
    out: list[tuple[int, int]] = []
    since = None
    for state in trade.states:
        if not state.stops and since is None:
            since = state.t
        elif state.stops and since is not None:
            out.append((since, state.t))
            since = None
    return out + ([(since, end)] if since is not None else [])


def result(trade: Real) -> tuple[float, float | None]:
    """Net, in USD and in R."""
    net, risk = trade.gross - trade.fees, at_stop(trade.side, trade.states[0])[0]
    return net, (net / risk if risk and risk > 1e-9 else None)


def outcome(trade: Real) -> str:
    """Win, loss or scratch: within 0.1 R, or without a stop within the fees."""
    net, r = result(trade)
    value, band = (trade.gross, trade.fees) if r is None else (r, 0.1)
    return "scratch" if abs(value) <= band + 1e-9 else "win" if value > 0 else "loss"


def expected_row(trade: Real) -> dict[str, float | None]:
    risks = [at_stop(trade.side, s) for s in trade.states]
    known = [risk for risk, _ in risks if risk is not None]
    net, r = result(trade)
    out = sum(size for _, size in trade.exits)
    return {
        "result_usd_gross": trade.gross,
        "firm_realized_pnl": trade.gross,
        "fees_usd": trade.fees,
        "result_usd_net": net,
        "result_r": r,
        "initial_risk_usd": risks[0][0],
        "risk_usd_max": max(known) if known else None,
        "max_uncovered_size": max(
            s.size - c for s, (_, c) in zip(trade.states, risks, strict=True)
        ),
        "no_stop_sec": sum(b - a for a, b in naked(trade, trade.closed)) / S,
        "duration_sec": (trade.closed - trade.opened) / S,
        "max_size": max(s.size for s in trade.states),
        "adds": len(trade.adds),
        "partial_exits": len(trade.exits) - 1,
        "avg_exit": sum(price * size for price, size in trade.exits) / out,
        "mae_usd": max(0.0, -min(trade.results)),
        "mfe_usd": max(0.0, max(trade.results)),
    }


LIMITS = {"trades": 6, "losses": 3, "loss_usd": 25.0, "loss_r": 2.0}
RULES = {k: {"template": "daily_limit", "count": k, "max": v} for k, v in LIMITS.items()} | {
    "stop_within": {"template": "stop_within", "seconds": 20},
    "no_add": {"template": "no_add_to_loser"},
    "fast_reentry": {"min_sec": 0, "window_sec": 30},
    "loss_streak": {"losses": 2, "countdown_sec": 120},
    "no_stop": {"quiet_sec": 15, "alert_sec": 60},
    "session_deadline": {"minutes": 10},
}


def expected_alerts(trades: list[Real]) -> Counter:
    """(rule, code, trade, time) of every alert the rules above should give."""
    out: Counter = Counter()
    totals = dict.fromkeys(LIMITS, 0.0)
    reached: set[str] = set()
    streak, pause, last_loss = 0, 0, None

    def count(no: int, t: int, **add: float) -> None:
        for name, value in add.items():
            totals[name] += value
            if name not in reached and totals[name] >= LIMITS[name] - 1e-9:
                reached.add(name)
                out[name, "daily_limit", no, t] += 1

    deadline = trades[0].opened + 600 * S if trades else 0
    if trades and trades[-1].closed >= deadline:
        out["session_deadline", "session_deadline", None, deadline] += 1
    events = [(t.opened, 1, no, t) for no, t in enumerate(trades, 1)]
    events += [(t.closed, 0, no, t) for no, t in enumerate(trades, 1)]
    events += [(at, 2, no, t) for no, t in enumerate(trades, 1) for at, _, _ in t.adds]
    for t, kind_of, no, trade in sorted(events, key=lambda e: e[:3]):
        if kind_of and t >= deadline:
            what = "entry" if kind_of == 1 else "add"
            out["session_deadline", f"{what}_after_deadline", no, t] += 1
        if kind_of == 2:  # an add: reported, except to the last trade the limit on trades allows
            for name in reached:
                if (name, no) != ("trades", LIMITS["trades"]):
                    out[name, "add_over_limit", no, t] += 1
            continue
        if kind_of == 1:
            for name in reached:
                out[name, "entry_over_limit", no, t] += 1
            if last_loss is not None and 0 < t - last_loss < 30 * S:  # 0: a reversal
                out["fast_reentry", "fast_reentry", no, t] += 1
            if t < pause:
                out["loss_streak", "entry_in_countdown", no, t] += 1
            count(no, t, trades=1)
            continue
        (net, r), kind = result(trade), outcome(trade)
        last_loss = t if kind == "loss" else None
        streak = streak + 1 if kind == "loss" else 0 if kind == "win" else streak
        if kind == "loss" and streak >= 2:
            pause = t + 120 * S
            out["loss_streak", "loss_streak", no, t] += 1
        count(no, t, losses=kind == "loss", loss_usd=-net, loss_r=-(r or 0.0))
    for no, trade in enumerate(trades, 1):
        for t, price, avg in trade.adds:
            if (price - avg) * trade.side < 0:
                out["no_add", "add_to_loser", no, t] += 1
        for since, end in naked(trade, trade.closed):
            if since == trade.opened and end - since >= 20 * S:
                out["stop_within", "stop_late", no, since + 20 * S] += 1
            if end - since >= 60 * S:
                out["no_stop", "no_stop", no, since + 60 * S] += 1
            elif end - since >= 15 * S:
                out["no_stop", "no_stop_short", no, end] += 1
    return out


# --------------------------------------------------------------------------- the program against it


def rows(records) -> list[dict[str, str]]:
    return [trade_row(t) for t in rebuild(records).trades]


@pytest.mark.parametrize("seed", range(30))
def test_the_tables(seed):
    firm = Firm(seed)
    got = rows(whole_day(firm))
    assert len(got) == len(firm.trades)
    for row, trade in zip(got, firm.trades, strict=True):
        assert (row["incomplete"], row["sanity"]) == ("", "ok")
        for name, value in expected_row(trade).items():
            assert (float(row[name]) if row[name] else None) == near(value), (row["trade_no"], name)


def test_the_alerts():
    settings, codes = parse({"rules": RULES}), Counter()
    for seed in range(60):
        firm = Firm(seed)
        alerts = replay(whole_day(firm, prices=False), settings)
        got = Counter(
            (a.rule, a.code, a.trade_no, round(a.time - T0)) for a in alerts if a.rule in RULES
        )
        want = expected_alerts(firm.trades)
        assert got == want, (seed, got - want, want - got)
        codes.update((rule, code) for rule, code, _, _ in got)
    for name in LIMITS:
        assert {(name, c) for c in ("daily_limit", "add_over_limit")} <= codes.keys(), codes
    assert ("session_deadline", "add_after_deadline") in codes, codes


@pytest.mark.parametrize("length", [5, 30, 80])
def test_a_break_in_the_recording(length):
    settings, inside = parse({"rules": RULES}), 0
    for seed in range(20):
        firm = Firm(seed)
        day = whole_day(firm, prices=False)
        whole, alerts = rows(day), replay(day, settings)
        for start in firm.rnd.sample(range(20 * S, firm.end), 3):
            start, end = T0 + start, T0 + start + length * S
            cut = broken(day, start, end)
            moved = any(start < t < end for t in firm.moved)
            for a, b in zip(whole, rows(cut), strict=True):
                differ = {k for k in a if a[k] != b[k]} - {"env"}
                assert differ <= (IN_BETWEEN if moved else set()), (seed, start - T0, a["trade_no"])
            if not moved:
                assert told(replay(cut, settings)) == told(alerts), (seed, start - T0)
            inside += sum(start < T0 + t.opened < end for t in firm.trades)
    assert inside  # trades opened during a break


def told(alerts) -> Counter:
    return Counter((a.code, a.trade_no, round(a.time), a.message) for a in alerts)


def test_the_session_screen_at_any_moment(tmp_path):
    held = 0
    for seed in range(25):
        firm = Firm(seed, actions=20)
        now = firm.rnd.randrange(10 * S, firm.end, S) + 700
        folder = tmp_path / str(seed)
        folder.mkdir()
        write_day(folder, [r for r in whole_day(firm) if r["recv_ms"] <= T0 + now], None)
        view = screen(folder, T0 + now)
        begun = [t for t in firm.trades if t.opened <= now]
        done = [t for t in begun if t.closed is not None and t.closed <= now]
        assert len(view["trades"]) == len(begun), seed
        if done:
            total = view["accounts"][0]["summary"]
            assert total["net_usd"] == near(sum(result(t)[0] for t in done)), seed
            in_r = [r for t in done if (r := result(t)[1]) is not None]
            assert total["net_r"] == (near(sum(in_r)) if in_r else None), seed
        assert len(view["positions"]) == len(begun) - len(done), seed
        for position in view["positions"]:
            trade = begun[-1]
            trade.states = [s for s in trade.states if s.t <= now]
            state = trade.states[-1]
            loss, covered = at_stop(trade.side, state)
            assert (position["size"], position["avg_entry"]) == near((state.size, state.avg)), seed
            assert position["risk_usd"] == (None if loss is None else near(loss)), seed
            assert position["uncovered_size"] == near(state.size - covered), seed
            without = sum(b - a for a, b in naked(trade, now)) / S
            assert position["no_stop_sec"] == near(without), seed
            held += 1
    assert held


def test_two_accounts_do_not_touch_each_other():
    settings = parse({"rules": RULES})
    alone_too = {"stop_late", "no_stop", "no_stop_short", "loss_streak", "fast_reentry",
                 "stop_widened", "size_vs_base", "add_to_loser"}  # fmt: skip
    for seed in range(12):
        firms = [Firm(seed), Firm(1000 + seed, account="acc_2")]
        both = whole_day(*firms, prices=False)
        together, alerts = rebuild(both), replay(both, settings)
        order = list(dict.fromkeys(t.account_id for t in together.trades))
        for firm in firms:
            alone = whole_day(firm, prices=False)
            got = [trade_row(t) | {"trade_no": ""} for t in together.trades
                   if t.account_id == firm.account]  # fmt: skip
            assert got == [r | {"trade_no": ""} for r in rows(alone)], seed
            mine = [a for a in alerts if int(a.account) == order.index(firm.account) + 1]
            assert Counter((a.code, a.time) for a in mine if a.code in alone_too) == Counter(
                (a.code, a.time) for a in replay(alone, settings) if a.code in alone_too
            ), seed
