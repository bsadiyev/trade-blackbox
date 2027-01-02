"""A stop on a part of the position, and a position no alert speaks of (D209): the session screen
is never calmer than the record."""

from __future__ import annotations

import json

import pytest
from test_after_session import DAY
from test_live_alerts import arrived
from test_midnight import DAY2, NIGHT, write
from test_rebuild import T0, fill, heartbeat, stop_order
from test_session import position, view_of
from test_sessions import CARRIED, M, beats, screen, timeline, trades

from blackbox.accounts import AccountNo
from blackbox.alerts import parse, replay, write_alerts
from blackbox.alerts.live import LiveAlerts
from blackbox.dashboard import LiveView
from blackbox.logfiles import log_file
from blackbox.resting import Resting
from blackbox.session import _with_orders, account_tiles, position_rows, signal
from blackbox.view import day_view

S = 1000
WITHIN = {"stop_within_sec": None, "no_stop_alert_sec": 60}
OFF = {"stop_within_sec": None, "no_stop_alert_sec": None}
PARTLY = "The stop is on 1 of 2 only."


def entry(side: str = "buy", size: float = 2.0, at: float = 0, account: str = "acc_1") -> dict:
    after = "long" if side == "buy" else "short"
    return of(account, fill(1, at, "e" + account, side, size, 100.0, after, size, fee=0.0))


def stop(price: float, size: float, at: float = 0, account: str = "acc_1", **kw) -> dict:
    side = kw.pop("side", "sell")
    return of(account, stop_order(2, at, "s" + account, side, size, price, **kw))


def of(account: str, rec: dict) -> dict:
    frame = rec["frame"]
    frame["account_id"] = account
    for part in ("fill", "order"):
        if part in frame:
            frame[part]["account_id"] = account
    return rec


def seen(*records: dict, at: float, rules: dict = WITHIN, closed: float | None = None) -> dict:
    """The view `at` ms after the first fill, while the day is recorded."""
    presses = None if closed is None else [press(closed)]
    start = {"src": "meta", "recv_ms": T0, "frame": {"type": "start"}}
    return day_view(
        [start, *(arrived(r, 0) for r in (*records, heartbeat(at)))], DAY, pc_now_ms=T0 + at,
        alerts=rules | {"feed": [], "on": 1, "trade_limit": None}, presses=presses,
    )  # fmt: skip


def press(at: float) -> dict:
    return {"kind": "close", "recv_ms": T0 + at, "server_ms": float(T0 + at)}


def large(view: dict) -> tuple[str, str]:
    sig = view["session"]["signal"]
    return sig["level"], sig["phrase"]


def risk_of_day(view: dict) -> str:
    return next(
        f["value"] for f in view["session"]["today"]["facts"] if f["label"] == "Open risk at stop"
    )


# --------------------------------------------------------------------------- the position


@pytest.mark.parametrize(
    ("side", "price"), [("buy", 105.0), ("buy", 95.0), ("sell", 95.0), ("sell", 105.0)]
)
def test_a_stop_on_a_part_bounds_no_risk_and_locks_nothing(side, price):
    """Above and below the entry, long and short: the row, the day and the account say the same."""
    out = "sell" if side == "buy" else "buy"
    view = seen(entry(side), stop(price, 1.0, side=out), at=30 * S)
    [row] = view["session"]["positions"]
    assert f"stop {price:.4f} on 1 of 2" in row["line"].split(" · ")
    assert (row["risk"], row["locked"]) == ("risk not bounded", False)
    assert risk_of_day(view) == "not bounded"
    [tile] = view["session"]["accounts"]
    assert tile["lines"][1] == "risk not bounded"
    assert view["session"]["signal"]["sub"][0] == (
        "No alert is active. The open position has a stop on 1 of 2."
    )


def test_a_full_stop_looks_as_before():
    view = seen(entry(), stop(95.0, 2.0), at=300 * S)
    [row] = view["session"]["positions"]
    assert "stop 95.0000" in row["line"].split(" · ") and row["risk"] == "$10.00 at stop"
    assert risk_of_day(view) == "$10.00" and large(view) == ("ok", "In order")
    assert view["session"]["accounts"][0]["lines"][1] == "$10.00 at stop"
    assert view["positions"][0]["uncovered_now_sec"] is None
    locked = seen(entry(), stop(105.0, 2.0), at=300 * S)["session"]["positions"][0]
    assert locked["risk"] == "+$10.00 locked at stop after fees"


def test_two_stops_that_cover_it_together_are_a_full_stop():
    second = stop_order(3, 0, "s2", "sell", 1.0, 97.0)
    view = seen(entry(), stop(95.0, 1.0), second, at=300 * S)
    assert large(view) == ("ok", "In order") and risk_of_day(view) == "$8.00"


def test_the_size_a_risk_grew_by_is_of_the_whole_position():
    """Size 1 with a stop, 3 added without one: the risk of the part alone hides the growth."""
    bar = {"unit": 10.0, "now": 0.0, "stop": -1.2, "low": -0.1, "high": 0.1, "cuts": []}
    p = position(1, size=4.0, uncovered_size=3.0, risk_usd=12.0, initial_risk_usd=10.0, price_r=bar)
    [row] = position_rows([p], [], set(), T0)
    assert row["warn"] == "stop moved away 1.20× · size ×4.0"


# --------------------------------------------------------------------------- the signal


def test_the_signal_comes_after_the_time_of_the_rule_for_a_missing_stop():
    records = (entry(), stop(95.0, 1.0))
    assert large(seen(*records, at=59 * S)) == ("ok", "In order")
    view = seen(*records, at=60 * S)
    sig = view["session"]["signal"]
    assert large(view) == ("pause", PARTLY) and "timer_sec" not in sig
    assert sig["sub"] == [
        "X long · Account 1",
        "The risk of the rest is not bounded. Not a rule break.",
    ]
    [tile] = view["session"]["accounts"]
    assert (tile["level"], tile["state"]) == ("pause", "Stop on a part")
    assert view["session"]["attention"] == 1
    late = seen(*records, at=40 * S, rules={"stop_within_sec": 30, "no_stop_alert_sec": None})
    assert large(late) == ("pause", PARTLY)


def test_with_the_rule_off_there_is_no_signal_and_the_row_says_it():
    view = seen(entry(), stop(95.0, 1.0), at=3600 * S, rules=OFF)
    assert large(view)[0] != "pause" and view["session"]["attention"] == 0
    assert "on 1 of 2" in view["session"]["positions"][0]["line"]
    assert risk_of_day(view) == "not bounded"


def test_an_add_has_the_time_of_the_rule_for_its_stop():
    add = fill(3, 300 * S, "a", "buy", 1.0, 101.0, "long", 2.0, fee=0.0)
    before = (entry(size=1.0), stop(95.0, 1.0), add)
    view = seen(*before, at=330 * S)
    assert view["positions"][0]["uncovered_now_sec"] == 30 and large(view) == ("ok", "In order")
    assert large(seen(*before, at=361 * S)) == ("pause", PARTLY)
    for at in (303, 400):  # the stop catches up before the time, and after it
        caught = stop(95.0, 2.0, at=at * S, event="edited")
        view = seen(*before, caught, at=500 * S)
        assert view["positions"][0]["uncovered_now_sec"] is None
        assert large(view) == ("ok", "In order") and "on 1 of" not in str(view["session"])


def test_a_part_closed_by_hand_can_leave_the_rest_covered():
    cut = fill(3, 100 * S, "x", "sell", 1.0, 101.0, "long", 1.0, pnl=1.0, fee=0.0)
    assert large(seen(entry(), stop(95.0, 1.0), cut, at=200 * S)) == ("ok", "In order")


def test_the_time_without_any_stop_before_it_counts():
    """The rest has been without a stop since the entry, not since the other part got one."""
    view = seen(entry(), stop(95.0, 1.0, at=50 * S), at=61 * S)
    assert view["positions"][0]["uncovered_now_sec"] == 61 and large(view) == ("pause", PARTLY)


def test_it_is_no_alert_and_no_rule_break():
    records = [entry(), stop(95.0, 1.0), heartbeat(300 * S)]
    assert [a.code for a in replay(records, parse({})) if "stop" in a.code] == []
    view = seen(entry(), stop(95.0, 1.0), at=300 * S)
    assert view["session"]["today"]["breaks"] == [] and view["session"]["alerts"] == []


def test_a_trade_that_broke_a_rule_says_what_its_stop_covers():
    feed = [{"time_ms": T0, "account": 1, "trade_no": 1, "code": "size_increase", "data": {},
             "severity": "violation", "message": "Size raised"}]  # fmt: skip
    p = position(1, size=2.0, uncovered_size=1.0, uncovered_now_sec=90.0)
    other = position(1, trade_no=2, symbol="ABC", size=2.0, uncovered_size=1.0,
                     uncovered_now_sec=90.0)  # fmt: skip
    now = T0 + 10 * 24 * 3600 * S
    sig = signal(view_of([p], feed) | {"rules": WITHIN}, [], set(), now)
    assert sig["phrase"] == "This trade broke your rules."
    assert sig["sub"][1:] == [
        "The stop is on 1 of 2: the risk is not bounded.", "This stays until the trade is closed.",
    ]  # fmt: skip
    sig = signal(view_of([p, other], feed) | {"rules": WITHIN}, [], set(), now)
    assert "Also: stop on a part of 1 position." in sig["sub"]


# --------------------------------------------------------------------------- several accounts


def test_of_two_accounts_the_one_partly_covered_is_named():
    records = [
        x for a, size in (("acc_1", 2.0), ("acc_2", 1.0))
        for x in (entry(account=a), stop(95.0, size, account=a))
    ]  # fmt: skip
    view = seen(*records, at=90 * S)
    [row] = view["session"]["positions"]
    assert "stop on 1 of 2 on account 2" in row["line"] and row["risk"] == "risk not bounded"
    assert large(view) == ("pause", PARTLY) and risk_of_day(view) == "not bounded"
    assert view["session"]["signal"]["sub"][0] == "X long · Account 2"
    tiles = {t["no"]: (t["state"], t["lines"][1]) for t in view["session"]["accounts"]}
    assert tiles == {
        1: ("Trading", "$10.00 at stop"),
        2: ("Stop on a part", "risk not bounded"),
    }
    parts = {p["no"]: p["open"] for p in view["session"]["by_account"]["accounts"]}
    assert (parts[1]["partly"], parts[1]["risk"]) == (0, "$10.00")
    assert (parts[2]["partly"], parts[2]["risk"]) == (1, None)


def test_copies_partly_covered_alike_share_the_words():
    records = [x for a in ("acc_1", "acc_2")
               for x in (entry(account=a), stop(95.0, 1.0, account=a))]  # fmt: skip
    view = seen(*records, at=90 * S)
    assert "stop 95.0000 on 1 of 2 each" in view["session"]["positions"][0]["line"]
    assert large(view) == ("pause", PARTLY)  # one entry, on two accounts


def test_the_table_of_many_accounts_says_it():
    held = [position(n, size=2.0) for n in (1, 2, 3)]
    held.append(position(4, size=2.0, uncovered_size=1.0, uncovered_now_sec=90.0))
    view = view_of(held, accounts=(1, 2, 3, 4)) | {"rules": WITHIN}
    sig = signal(view, [], set(), T0)
    first, *others = account_tiles(view, sig, set(), T0)
    assert (first["no"], first["state"]) == (4, "Stop on a part")
    assert "risk not bounded" in first["row"]["more"]
    assert [t["row"]["risk"] for t in others] == ["$100"] * 3
    calm = account_tiles(view, {"level": "ok"}, set(), T0)  # within its time
    assert [t["row"]["risk"] for t in calm] == ["$100"] * 3 + ["not bounded"]


# --------------------------------------------------------------------------- the day ended


def test_the_ended_day_is_not_calm_over_a_stop_on_a_part():
    records = (entry(), stop(95.0, 1.0))
    early = seen(*records, at=30 * S, closed=20 * S)
    assert large(early) == ("ok", "Day ended · 1 position open")
    assert "The open position has a stop on 1 of 2." in early["session"]["signal"]["sub"]
    view = seen(*records, at=90 * S, closed=20 * S)
    assert large(view) == ("pause", "Day ended · stop on a part of 1 position")
    assert view["session"]["signal"]["day_closed"]
    assert view["session"]["signal"]["sub"][0].startswith("Ended by you at ")
    off = seen(*records, at=90 * S, closed=20 * S, rules=OFF)
    assert large(off) == ("ok", "Day ended · 1 position open")
    full = seen(entry(), stop(95.0, 2.0), at=90 * S, closed=20 * S)
    assert large(full) == ("ok", "Day ended · 1 position open")
    assert not any("stop" in x for x in full["session"]["signal"]["sub"])


def test_the_ended_day_is_not_calm_over_a_position_held_without_a_stop():
    bare = position(1, has_stop=False, unwatched=True)
    now = T0 + 600 * S

    def ended(rules, *positions, **kw):
        view = view_of(positions) | {"rules": rules} | kw
        sig = signal(view, [], set(), now, closed_ms=T0)
        return sig["level"], sig["phrase"], sig["sub"]

    level, phrase, sub = ended(WITHIN, bare)
    assert (level, phrase) == ("pause", "Day ended · no stop on 1 position")
    assert sub[-1].endswith("no rule watches it: no alert will come.")
    level, phrase, sub = ended(OFF, bare)
    assert (level, phrase) == ("ok", "Day ended · 1 position open")
    assert sub[-1] == "1 of 1 open positions have no stop yet."
    # a stop removed while only the rule for the time after the entry is on: no alert comes either
    removed = position(1, has_stop=False, uncovered_now_sec=45.0)
    level, phrase, sub = ended({"stop_within_sec": 30, "no_stop_alert_sec": None}, removed)
    assert (level, phrase) == ("pause", "Day ended · no stop on 1 position")
    assert not any("earlier day" in x for x in sub)
    lost = [{"account": 1, "symbol": "X"}]
    level, phrase, sub = ended(WITHIN, unfollowed=lost)
    assert (level, phrase) == ("pause", "Day ended · 1 position not followed")
    assert any("No alert will come for it." in x for x in sub)


def test_orders_that_wait_do_not_hide_a_position_that_is_not_followed():
    view = view_of() | {"rules": WITHIN, "unfollowed": [{"account": 1, "symbol": "X"}]}
    sig = signal(view, [], set(), T0 + 600 * S, closed_ms=T0)
    order = Resting("acc_1", "o", "X", "buy", "limit", 99.0, None, None)
    sig, _ = _with_orders(view, sig, [(AccountNo(1, 1, "", ""), order)], T0, "you")
    assert sig["waiting"] and sig["phrase"] == "Day ended · 1 position not followed"


def test_ready_for_a_new_session_is_not_said_over_an_unguarded_position(tmp_path):
    assert screen(tmp_path, 325, CARRIED)["signal"]["phrase"] == "Ready for a new session"
    view = LiveView(tmp_path, clock=lambda: T0 + NIGHT + 325 * M).current()

    def now(*positions, **kw):
        v = view | {"positions": list(positions), "rules": view["rules"] | WITHIN} | kw
        sig = signal(v, [], set(), view["now_ms"])
        assert sig["sub"][-1].startswith("A new session can start. Your next entry starts it")
        return sig["level"], sig["phrase"]

    partly = position(2, size=2.0, uncovered_size=1.0, uncovered_now_sec=90.0)
    assert now(partly) == ("pause", PARTLY)
    assert now(position(2, has_stop=False, uncovered_now_sec=90.0)) == (
        "pause", "No stop on 1 position.",
    )  # fmt: skip
    assert now(unfollowed=[{"account": 2, "symbol": "X"}]) == (
        "pause", "A position from an earlier day is not followed.",
    )  # fmt: skip


# ------------------------------------------------------------------- the stop removed, real alerts


def recorded(folder, records, at: float, within: int | None = 60, no_stop: int | None = None):
    """The live screen `at` ms after the entry, with the alerts the rules really gave."""
    rules = {"no_stop": {"alert_sec": no_stop} if no_stop else {"enabled": False}}
    if within:
        rules["within"] = {"template": "stop_within", "seconds": within}
    beats = [heartbeat(t) for t in range(0, int(at) + 1, 5 * S)]
    rows = [arrived(r, 0) for r in [*records, *beats] if when(r) <= T0 + at]
    rows.sort(key=lambda r: r["recv_ms"])
    rows.insert(0, {"src": "meta", "recv_ms": T0, "frame": {"type": "start"}})
    folder.mkdir(exist_ok=True)
    text = "".join(json.dumps(r) + "\n" for r in rows)
    (folder / f"events_{DAY}.jsonl").write_text(text, encoding="utf-8")
    settings = parse({"rules": rules})
    alerts = replay(rows, settings)
    write_alerts(folder / f"alerts_{DAY}.jsonl", settings, alerts)
    view = LiveView(folder, clock=lambda: T0 + at).current()
    return view, [a.code for a in alerts]


def when(rec: dict) -> float:
    return rec["frame"]["time"]


def removed(at: float = 100 * S, account: str = "acc_1") -> list[dict]:
    """A long with a full stop that is canceled."""
    cancel = stop(95.0, 2.0, at=at, account=account, event="canceled", status="canceled")
    return [entry(account=account), stop(95.0, 2.0, account=account), cancel]


NO_STOP = ("pause", "No stop on 1 position.")


def test_a_removed_stop_is_said_when_only_the_time_after_the_entry_has_a_rule(tmp_path):
    view, codes = recorded(tmp_path / "a", removed(), 155 * S)
    assert large(view) == ("ok", "In order") and codes == []
    view, codes = recorded(tmp_path / "b", removed(), 160 * S)
    assert large(view) == NO_STOP and codes == []  # no alert, so no sound and no message
    assert view["session"]["signal"]["sub"] == [
        "X long · Account 1",
        "The risk is not bounded. Not a rule break.",
    ]
    assert "timer_sec" not in view["session"]["signal"]
    assert view["session"]["today"]["breaks"] == [] and view["session"]["alerts"] == []
    [tile] = view["session"]["accounts"]
    assert (tile["level"], tile["state"], tile["lines"][1]) == ("pause", "No stop", "")


def test_a_stop_put_back_or_replaced_starts_the_time_again(tmp_path):
    back = stop_order(5, 130 * S, "s2", "sell", 2.0, 96.0)
    view, _ = recorded(tmp_path / "back", [*removed(), back], 400 * S)
    assert large(view) == ("ok", "In order") and risk_of_day(view) == "$8.00"
    # moved by cancel and replace, and the new one removed later: the time counts from there
    moved = stop_order(5, 101 * S, "s2", "sell", 2.0, 96.0)
    gone = stop_order(6, 300 * S, "s2", "sell", 2.0, 96.0, event="canceled", status="canceled")
    view, _ = recorded(tmp_path / "moved", [*removed(), moved, gone], 355 * S)
    assert large(view) == ("ok", "In order")
    view, _ = recorded(tmp_path / "gone", [*removed(), moved, gone], 360 * S)
    assert large(view) == NO_STOP


@pytest.mark.parametrize("within", [None, 60])
def test_with_the_rule_for_a_missing_stop_its_alert_speaks(tmp_path, within):
    view, codes = recorded(tmp_path / "early", removed(), 175 * S, within, no_stop=90)
    assert large(view) == ("ok", "In order") and codes == []
    view, codes = recorded(tmp_path / "late", removed(), 195 * S, within, no_stop=90)
    assert large(view) == ("violation", "No stop. Set it now.") and codes == ["no_stop"]


def test_with_both_rules_off_a_removed_stop_gives_no_signal(tmp_path):
    view, codes = recorded(tmp_path, removed(), 400 * S, within=None)
    assert large(view)[0] in ("ok", "rec") and codes == []
    assert "no stop" in view["session"]["positions"][0]["line"]
    assert view["session"]["accounts"][0]["lines"][1] == "no stop"


def test_a_position_that_never_had_a_stop_keeps_its_alert(tmp_path):
    for at in (55, 60, 65, 300):
        view, codes = recorded(tmp_path / str(at), [entry()], at * S)
        assert codes == ["stop_late"] * (at >= 60)
        red = ("violation", "No stop. Set it now.")
        assert large(view) == (red if at >= 60 else ("ok", "In order"))
    # the moment before the alert is read has no signal of its own
    bare = position(1, has_stop=False, uncovered_now_sec=62.0)
    rules = {"stop_within_sec": 60, "no_stop_alert_sec": None}
    assert signal(view_of([bare]) | {"rules": rules}, [], set(), T0)["level"] == "ok"


def test_of_two_accounts_the_one_whose_stop_was_removed_is_named(tmp_path):
    full = [entry(account="acc_1"), stop(95.0, 2.0, account="acc_1")]
    view, codes = recorded(tmp_path / "a", [*full, *removed(account="acc_2")], 200 * S)
    assert large(view) == NO_STOP and codes == []
    assert view["session"]["signal"]["sub"][0] == "X long · Account 2"
    states = {t["no"]: (t["level"], t["state"]) for t in view["session"]["accounts"]}
    assert states == {1: ("ok", "Trading"), 2: ("pause", "No stop")}
    # the other one never had a stop: its alert is the signal, and the only one
    view, codes = recorded(tmp_path / "b", [entry(), *removed(account="acc_2")], 200 * S)
    assert large(view) == ("violation", "No stop. Set it now.") and codes == ["stop_late"]
    assert "Account 1" in view["session"]["signal"]["sub"][0]


# ----------------------------------------------- before a new session, a broken trade elsewhere


def resting_and_open(folder, minute: float, *, add: bool, close: float | None = None, **rules):
    """Real alerts: account 1 may start a new session from minute 320 on, account 2 holds a trade
    opened at 322 with a full stop, and added to it at 323 with `add`."""
    size = 2.0 if add else 1.0
    other = [
        fill(1, NIGHT + 322 * M, "b1", "buy", 1.0, 100.0, "long", 1.0),
        stop_order(2, NIGHT + 322 * M, "bs", "sell", size, 95.0),
    ]
    if add:
        other.append(fill(3, NIGHT + 323 * M, "b2", "buy", 1.0, 100.0, "long", 2.0))
    if close is not None:
        other.append(fill(4, NIGHT + close * M, "b3", "sell", size, 101.0, "flat", 0.0, pnl=size))
    now = T0 + NIGHT + minute * M
    rows = timeline(trades(*CARRIED), [of("acc_2", r) for r in other], beats(minute))
    folder.mkdir(exist_ok=True)
    write(folder, *(r for r in rows if when(r) <= now))
    settings = parse({"rules": {"no_stop": {"enabled": False}} | rules})
    live = LiveAlerts(settings, folder, status=print, clock=lambda: now)
    live.catch_up(log_file(folder, DAY2), DAY2.isoformat())
    live.close()
    return LiveView(folder, clock=lambda: now).current()


def test_ready_for_a_new_session_does_not_hide_a_trade_that_broke_a_rule(tmp_path):
    def states(view):
        return {t["no"]: (t["level"], t["state"]) for t in view["session"]["accounts"]}

    view = resting_and_open(tmp_path / "broken", 325, add=True)
    assert large(view) == ("pause", "This trade broke your rules.")
    sub = view["session"]["signal"]["sub"]
    assert sub[-2] == "This stays until the trade is closed."
    assert sub[-1].startswith("A new session can start. Your next entry starts it")
    assert states(view) == {1: ("flat", "Flat"), 2: ("pause", "Rule break")}
    # closed, or no rule broken: the new session is what the screen has to say
    for name, kw in (("closed", {"add": True, "close": 324}), ("clean", {"add": False})):
        view = resting_and_open(tmp_path / name, 325, **kw)
        assert large(view) == ("ok", "Ready for a new session")
        assert "Rule break" not in {state for _, state in states(view).values()}


def test_before_a_new_session_a_broken_trade_and_an_unguarded_position_are_both_said(tmp_path):
    view = resting_and_open(tmp_path / "a", 325, add=True)
    bare = position(1, symbol="Y", trade_no=9, has_stop=False, uncovered_now_sec=90.0)
    v = view | {"positions": [*view["positions"], bare], "rules": view["rules"] | WITHIN}
    sig = signal(v, [], set(), view["now_ms"])
    assert sig["phrase"] == "This trade broke your rules."
    assert "Also: no stop on 1 position." in sig["sub"]
