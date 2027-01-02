"""One account alone on the session screen (D143): what the screen shows once its block is pressed.

Every figure comes from the functions that draw the whole day, run on the rows of that account; the
page chooses between the parts and counts nothing. A copied entry is there with this account's own
size, stop and result. What the rules count over all accounts stays apart, in `common`: the rule
breaks and their limit, the pauses, the time since the last loss.
"""

from __future__ import annotations

from typing import Any

from .kept import kept
from .session import (
    BREAKS_TODAY,
    _bounded,
    _day_facts,
    _day_result,
    _partly,
    _stop_sum,
    alert_rows,
    break_list,
    carried_sessions,
    position_rows,
    trade_rows,
    unnamed,
)

OWN_KEPT = ("stop", "size")  # kept or missed trade by trade; the rest is of the whole day


def by_account(
    view: dict[str, Any],
    naked_alerted: set,
    presses: list[dict] | None,
    offset: float,
    today: dict[str, Any],
    close: dict[str, Any] | None,
) -> dict[str, Any] | None:
    """The parts of the accounts, None with fewer than two. `today` and `close`: the figures and the
    line of the closed day as the whole screen shows them."""
    if len(view["accounts"]) < 2:
        return None
    sessions = carried_sessions(view) if view["now_ms"] is not None else []
    return {
        "common": {
            "facts": [f for f in today["facts"] if "since_ms" in f or f["label"] == BREAKS_TODAY],
            "kept": [k for k in today["kept"] if k["key"] not in OWN_KEPT],
        },
        "accounts": [
            _part(
                view, acc, [s for s in sessions if acc["no"] in s["accounts"]],
                naked_alerted, presses, offset, close,
            )
            for acc in view["accounts"]
        ],
    }  # fmt: skip


def _part(
    view: dict[str, Any],
    acc: dict[str, Any],
    sessions: list[dict[str, Any]],
    naked_alerted: set,
    presses: list[dict] | None,
    offset: float,
    close: dict[str, Any] | None,
) -> dict[str, Any]:
    now = view["now_ms"]
    feed = view["alerts"]
    mine = view | {
        "accounts": [acc],
        "trades": [t for t in view["trades"] if t["account"] == acc["no"]],
        "positions": [p for p in view["positions"] if p["account"] == acc["no"]],
        "alerts": None
        if feed is None
        else [
            a
            for a in feed
            if a["account"] == acc["no"]
            or acc["no"] in ((a.get("data") or {}).get("accounts") or ())
        ],
        # the limit on rule breaks is of all accounts together (D99): no "3 of 7" here
        "rules": view["rules"] | {"break_limit": None},
    }
    # the time since the last loss is left out: the pause after it is of all accounts
    facts = [
        f | {"label": "Rule breaks here"} if f["label"] == BREAKS_TODAY else f
        for f in _day_facts(mine, now, sessions, over=True)
    ]
    alerts, trades = alert_rows(mine["alerts"]), trade_rows(mine["trades"], mine["alerts"])
    unnamed(acc["no"], alerts, trades)
    if close is not None:
        alerts.insert(0, close)
        alerts.sort(key=lambda a: -a["time_ms"])
    day = kept(mine, mine["alerts"], presses, offset, now)
    return {
        "no": acc["no"],
        "name": acc["name"],
        "open": _open(mine["positions"], naked_alerted),
        "day": _day_result([acc], named=False),
        "facts": facts,
        "kept": [k for k in day if k["key"] in OWN_KEPT],
        "breaks": break_list(mine),
        "positions": position_rows(mine["positions"], mine["trades"], naked_alerted, now),
        "trades": trades,
        "alerts": alerts,
    }


def _open(positions: list[dict], naked_alerted: set) -> dict[str, Any]:
    """What is open on an account while another one is shown. `alerted`: the positions whose missing
    stop was reported already; the screen is red only for those."""
    bare = [p for p in positions if not p["has_stop"]]
    risks = [p["risk_usd"] for p in positions if _bounded(p) and p["risk_usd"] is not None]
    known = bool(positions) and len(risks) == len(positions)
    return {
        "count": len(positions),
        "no_stop": len(bare),
        "partly": sum(1 for p in positions if _partly(p)),  # a stop on a part of the size (D209)
        "alerted": sum(
            1 for p in bare
            if (p["account"], p["trade_no"]) in naked_alerted and p["no_stop_now_sec"] is not None
        ),
        "risk": _stop_sum(positions)[0] if known else None,
    }  # fmt: skip
