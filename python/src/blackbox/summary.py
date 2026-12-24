"""Short day summary printed after `rebuild` and when `record` stops.

Built from the same rows that go into `trades_<day>.csv`, so the console and the file agree.
The console never shows account ids: with more than one account, each has its environment and
the last digits of its number, or a number in the order of the first trade of the day (D114).
"""

from __future__ import annotations

from collections.abc import Iterable

from .accounts import Accounts
from .rebuild import risk_grew


def _f(row: dict[str, str], key: str) -> float | None:
    text = row.get(key, "")
    return float(text) if text else None


def _grew(row: dict[str, str]) -> float | None:
    return risk_grew(_f(row, "initial_risk_usd"), _f(row, "risk_usd_max"))


def _usd(x: float) -> str:
    return f"{x:+,.2f} USD"


def _duration(sec: float) -> str:
    sec = round(sec)
    if sec < 60:
        return f"{sec} s"
    minutes, s = divmod(sec, 60)
    if minutes < 60:
        return f"{minutes} min {s} s"
    hours, m = divmod(minutes, 60)
    return f"{hours} h {m} min"


def _plural(n: int, word: str) -> str:
    return f"{n} {word}" if n == 1 else f"{n} {word}s"


def _account_lines(rows: list[dict[str, str]]) -> list[str]:
    closed = [r for r in rows if r["exit_time_utc"]]
    still_open = len(rows) - len(closed)
    head = _plural(len(closed), "trade") + " closed"
    if still_open:
        head += f", {still_open} still open"
    lines = [head]
    if closed:
        nets = [_f(r, "result_usd_net") or 0.0 for r in closed]
        wins = sum(1 for n in nets if n > 0)
        losses = sum(1 for n in nets if n < 0)
        line = f"net        {_usd(sum(nets))}  ({wins} won, {losses} lost"
        with_r = [_f(r, "result_r") for r in closed if r["result_r"]]
        if with_r:
            counted = _plural(len(with_r), "trade")
            line += f"; {sum(with_r):+.2f} R over {counted} with a stop at entry"
            grew = [x for r in closed if r["result_r"] and (x := _grew(r))]
            if grew:  # R is of the entry risk, less than what was at stake (D103)
                line += f", risk grew x{max(grew):.1f}".removesuffix(".0")
        lines.append(line + ")")
    worst = None
    for r in rows:
        mae = _f(r, "mae_usd")
        if mae is not None and mae > 0 and (worst is None or mae > worst[0]):
            worst = (mae, r)
    if worst is not None:
        mae, r = worst
        line = f"worst move against you: {mae:,.2f} USD ("
        if r["mae_r"] and not _grew(r):
            line += f"{_f(r, 'mae_r'):.2f} R, "
        lines.append(line + f"trade {r['trade_no']})")
    no_stop = [(_f(r, "no_stop_sec") or 0.0) for r in rows]
    no_stop = [s for s in no_stop if s > 0]
    if no_stop:
        lines.append(
            f"no stop    {_plural(len(no_stop), 'trade')}, {_duration(sum(no_stop))} in total"
        )
    flagged = [r for r in rows if r["incomplete"]]
    if flagged:
        flags = sorted({f for r in flagged for f in r["incomplete"].split(",")})
        lines.append(
            f"incomplete {_plural(len(flagged), 'trade')} ({', '.join(flags)}): "
            "numbers not fully trusted"
        )
    return lines


def summary_lines(
    day: str,
    trade_rows: Iterable[dict[str, str]],
    known: Accounts | None = None,
    hide: bool = False,
) -> list[str]:
    """Plain text lines for one trading day, from `trades_<day>.csv` rows. `known`: which account is
    which; `hide`: without the digits of their numbers."""
    rows = list(trade_rows)
    if not rows:
        return [f"day {day} (New York): no trades"]
    accounts: dict[str, list[dict[str, str]]] = {}
    for r in rows:
        accounts.setdefault(r["account_id"], []).append(r)
    if len(accounts) == 1:
        body = _account_lines(rows)
        return [f"day {day} (New York): {body[0]}"] + [f"  {line}" for line in body[1:]]
    lines = [f"day {day} (New York): {len(accounts)} accounts"]
    names = (known or Accounts()).names(accounts, hide)
    envs = {no.env_name for no in names.values()}
    for account_id, acc_rows in accounts.items():
        no = names[account_id]
        name = no.text(capital=False)
        if no.label is None and len(envs) > 1:  # sandbox and live on one day
            name = f"{no.env_name.lower()} {name}".strip()
        body = _account_lines(acc_rows)
        lines.append(f"  {name}: {body[0]}")
        lines.extend(f"    {line}" for line in body[1:])
    return lines
