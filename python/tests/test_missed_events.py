"""Events missed during a restart or an outage and replayed by the firm (D120). The answer of the
firm follows the sandbox recording of 2026-12-22 (docs/api-notes.md): snapshots of the state now,
then the fills, the filled and canceled orders and the closed positions of the break, all with the
time and `seq` of the replay, and no created or edited order."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest
from fakes import FakeRest, FakeWs, wait_for
from test_live_alerts import Clock, file_alerts, make, run_live
from test_rebuild import T0, fill, heartbeat, hello_rec, rec, stop_order
from test_record import handshake, idle, metas, rest_ok, run_record, stop
from test_record import read_log as lines_of

from blackbox import rawlog
from blackbox.account_stream import SINCE_MARGIN_MS
from blackbox.alerts import parse, replay
from blackbox.alerts.engine import Alert
from blackbox.days import trading_day, trading_day_start_ms
from blackbox.rawlog import HEARD_MAX_MS, RawLog, last_heard, now_ms
from blackbox.rebuild import read_log, rebuild, trade_row

FIXTURES = Path(__file__).parent / "fixtures"
S = 1000
DAY = trading_day(T0).isoformat()
REPLAYED = {("fill", None), ("order", "filled"), ("order", "canceled"), ("position", "closed")}


def broken(records, start, end, *, complete=True):
    """`records` as a recorder has them that was off between server times `start` and `end`."""
    state: dict[tuple, dict] = {}  # working orders and open positions
    accounts, out, sent, heard, now, off = [], [], [], None, None, False
    for r in records:
        f = r["frame"]
        kind, t = f.get("type"), f.get("time")
        now = t if isinstance(t, int) else now
        if now is not None and now >= end and off is not None and (off or now > start):
            recv, since = r["recv_ms"], heard - SINCE_MARGIN_MS

            def add(src, _recv=recv, **frame):
                out.append({"recv_ms": _recv, "src": src, "frame": frame})

            add("meta", type="start", env="sandbox")
            add("meta", type="resume", stream="account", since=since)
            add("account", type="hello", server_time=end)
            for a in accounts:
                mine = [(k[0], x) for k, x in state.items() if x["account_id"] == a]
                orders = [x for kind_, x in mine if kind_ == "order"]
                held = [x for kind_, x in mine if kind_ == "position"]
                add("account", type="snapshot", account_id=a, orders=orders, positions=held)
            for x in sent if complete else ():
                if x["time"] >= since and (x["type"], x.get("event")) in REPLAYED:
                    add("account", **x | {"time": end, "replay": True})
            told = {
                "complete": complete,
                "incomplete_accounts": [],
                "window_exceeded": not complete,
            }
            add("account", type="snapshot_end", time=end, replay=told)
            off = None
        if kind == "snapshot":
            accounts += [f["account_id"]] if f["account_id"] not in accounts else []
            for k in [k for k, x in state.items() if x["account_id"] == f["account_id"]]:
                del state[k]  # closed or canceled in a break of the recording itself
            state |= {("order", x["id"]): x for x in f["orders"]}
            state |= {("position", x["id"]): x for x in f["positions"]}
        elif kind in ("order", "position"):
            x = f[kind]
            state.pop((kind, x["id"]), None)
            if f["event"] != "closed" and x["status"] in ("resting", "open"):
                state[kind, x["id"]] = x
        if off is not None and kind in ("fill", "order", "position"):
            sent.append(f)
        if off is None or now is None or now <= start:
            out.append(r)
            heard = t if isinstance(t, int) else heard
        else:
            off = True
    assert off is None, "the recorder never came back"
    return out


def day_of(name):
    return [r for r in read_log(FIXTURES / f"{name}.jsonl.gz") if r["src"] == "account"]


RULES = {
    "stop_in": {"template": "stop_within", "seconds": 20, "enabled": True},
    "size_vs_base": {"base_usd": 20},
}


def told(records, rules=None):
    settings = parse({"rules": RULES if rules is None else rules})
    return [(a.code, a.trade_no, (a.time - T0) / S, a.message) for a in replay(records, settings)]


def table(records):
    return [
        {k: v for k, v in trade_row(t).items() if k not in ("env", "account_env")}
        for t in rebuild(records).trades
    ]


# --------------------------------------------------------------------------- the recorded days


# a stop moved in the break: how large the risk was in between is not told
IN_BETWEEN = {"risk_usd_max", "size_at_max_risk", "max_uncovered_size"}
KINDS = {
    "scenario_2026-12-02": {"ENTRY", "ADD", "REDUCE", "EXIT"},
    "scenario_2026-12-05": {"ENTRY", "REVERSE"},
}


@pytest.mark.parametrize("length", [5, 30, 80])
@pytest.mark.parametrize("name", ["scenario_2026-12-02", "scenario_2026-12-05"])
def test_a_break_changes_no_trade_and_no_alert(name, length):
    """A recorded day with one break at a time, around each of its fills. The path of a stop moved
    during the break is not told: the firm says where the stop is now."""
    day = day_of(name)
    arrived = {r["frame"]["fill"]["id"]: r["frame"]["time"] for r in day if "fill" in r["frame"]}
    kinds = {f.fill_id: f.kind for f in rebuild(day).fills}
    edits = [r["frame"]["time"] for r in day if r["frame"].get("event") == "edited"]
    trades, alerts = table(day), told(day)
    missed = set()
    for start in (t - before for t in arrived.values() for before in (300, 9 * S)):
        end = start + length * S
        if end >= max(arrived.values()):
            continue  # the recording ends before the break does
        cut = broken(day, start, end)
        missed |= {kinds[k] for k, t in arrived.items() if start < t < end}
        moved = any(start < e < end for e in edits)
        apart = IN_BETWEEN if moved else set()
        for x, y in zip(trades, table(cut), strict=True):
            assert {k for k in x if x[k] != y[k]} <= apart, (start, length)
        assert moved or told(cut) == alerts, (start, length)
    assert missed == KINDS[name]


# --------------------------------------------------------------------------- one trade


def entry(t, oid="o1", stop_id="sl", stop_at=90.0):
    """The frames of an entry that was sent with its stop."""
    order = {
        "id": oid, "account_id": "acc_1", "market_id": "p|X", "side": "buy", "size": 1.0,
        "status": "filled", "type": "market", "reduce_only": False, "settled_at": float(T0 + t),
        "attached_stop_loss_price": stop_at, "stop_loss_order_id": stop_id,
    }  # fmt: skip
    filled = {"type": "order", "event": "filled", "seq": 2, "time": T0 + t, "order": order}
    position = {
        "id": "pos_1", "account_id": "acc_1", "market_id": "p|X", "provider": "p", "symbol": "X",
        "side": "long", "size": 1.0, "status": "open", "opened_at": float(T0 + t),
        "entry_price": 100.0, "fees": 0.1, "realized_pnl": 0.0,
    }  # fmt: skip
    opened = {"type": "position", "event": "opened", "seq": 4, "time": T0 + t, "position": position}
    return [
        fill(1, t, oid, "buy", 1.0, 100.0, "long", 1.0),
        rec("account", filled, t),
        stop_order(3, t, stop_id, "sell", 1.0, stop_at),
        rec("account", opened, t),
    ]


def leave(t, stop_too=True):
    """The frames of its exit by hand; `stop_too`: the stop that was working goes with it."""
    closed = {"id": "pos_1", "account_id": "acc_1", "market_id": "p|X", "status": "closed",
              "close_reason": "user", "closed_at": float(T0 + t), "realized_pnl": 4.0}  # fmt: skip
    frame = {"type": "position", "event": "closed", "seq": 9, "time": T0 + t, "position": closed}
    out = [fill(8, t, "o2", "sell", 1.0, 104.0, "flat", 0.0, pnl=4.0), rec("account", frame, t)]
    gone = stop_order(8, t, "sl", "sell", 1.0, 90.0, event="canceled", status="canceled")
    return [out[0], gone, out[1]] if stop_too else out


def begin():
    frame = {"type": "snapshot", "account_id": "acc_1", "orders": [], "positions": []}
    end = {"type": "snapshot_end", "time": T0}
    return [hello_rec(0), rec("account", frame, 0), rec("account", end, 0), heartbeat(S)]


def test_a_missed_entry_has_its_stop_and_its_r():
    moved = stop_order(9, 50 * S, "sl", "sell", 1.0, 95.0, event="edited")
    day = [*begin(), *entry(40 * S), moved, heartbeat(60 * S), *leave(90 * S)]
    (row,) = table(broken(day, T0 + 30 * S, T0 + 60 * S))
    # the entry order keeps the price its stop was sent with, though the stop is at 95 by now
    assert (row["stop_at_entry"], row["initial_risk_usd"]) == ("90", "10")
    assert row["incomplete"] == "no_ticks" and row["result_r"] == "0.38"
    assert row["entry_time_utc"] == "2026-12-02T22:20:40.000Z"


def held(t, event, pid, **fields):
    base = {"id": pid, "account_id": "acc_1", "market_id": "p|X", "provider": "p", "symbol": "X"}
    frame = {
        "type": "position",
        "event": event,
        "seq": 9,
        "time": T0 + t,
        "position": base | fields,
    }
    return rec("account", frame, t)


def test_the_stop_of_a_missed_reversal_covers_the_new_position_only():
    """Long 1, then sold 3 with a stop and 1 more without: the stop is for 2 of the 3."""
    at = 40 * S
    turn = {"id": "o2", "account_id": "acc_1", "market_id": "p|X", "side": "sell", "size": 3.0,
            "position_size_after": 2.0, "status": "filled", "type": "market",
            "settled_at": float(T0 + at), "attached_stop_loss_price": 105.0,
            "stop_loss_order_id": "sl_2"}  # fmt: skip
    short = {"side": "short", "status": "open", "opened_at": float(T0 + at), "entry_price": 100.0}
    day = [
        *begin(),
        *entry(20 * S, stop_id=""),
        fill(5, at, "o2", "sell", 3.0, 100.0, "short", 2.0),
        rec(
            "account",
            {"type": "order", "event": "filled", "seq": 6, "time": T0 + at, "order": turn},
        ),
        held(at, "closed", "pos_1", status="closed", closed_at=float(T0 + at), realized_pnl=0.0),
        stop_order(7, at, "sl_2", "buy", 2.0, 105.0),
        held(at, "opened", "pos_2", size=2.0, **short),
        fill(8, 45 * S, "o3", "sell", 1.0, 100.0, "short", 3.0),
        held(45 * S, "changed", "pos_2", size=3.0, **short),
        heartbeat(60 * S),
        heartbeat(90 * S),
    ]
    whole, cut = table(day)[1], table(broken(day, T0 + 30 * S, T0 + 60 * S))[1]
    assert cut == whole
    assert (cut["risk_usd_max"], cut["max_uncovered_size"]) == ("10", "1")


def test_a_stop_placed_in_the_break_counts_from_then():
    rules = {"s": {"template": "stop_within", "seconds": 10, "enabled": True}}
    late = [fill(1, 40 * S, "o1", "buy", 1.0, 100.0, "long", 1.0)]
    late += [stop_order(3, 45 * S, "sl", "sell", 1.0, 90.0), entry(40 * S)[3]]
    day = [*begin(), *late, heartbeat(70 * S), heartbeat(90 * S)]
    cut = broken(day, T0 + 30 * S, T0 + 70 * S)
    assert told(cut, rules) == told(day, rules) == []
    (row,) = table(cut)
    assert row["no_stop_sec"] == "5" and row["stop_at_entry"] == ""


@pytest.mark.parametrize("entered, codes", [(20, ["stop_widened"]), (40, [])])
def test_a_stop_moved_in_the_break_is_a_violation_only_for_sure(entered, codes):
    """When the entry is in the break as well, the stop may have been set in its first seconds."""
    moved = stop_order(9, 50 * S, "sl", "sell", 1.0, 80.0, event="edited")
    day = [*begin(), *entry(entered * S), heartbeat(28 * S), moved, heartbeat(60 * S)]
    day.sort(key=lambda r: r["frame"].get("time") or 0)
    cut = broken([*day, heartbeat(75 * S)], T0 + 30 * S, T0 + 60 * S)
    assert [a[0] for a in told(cut, {})] == codes
    assert table(cut)[0]["risk_usd_max"] == "20"


def test_an_open_trade_is_whole_again_after_a_complete_replay():
    day = [*begin(), *entry(20 * S), *leave(50 * S), heartbeat(60 * S)]
    (row,) = table(broken(day, T0 + 30 * S, T0 + 60 * S))
    assert row["incomplete"] == "no_ticks" and row["result_usd_net"] == "3.8"
    # not everything was sent: the trade stays flagged, and here its exit is not known
    (row,) = table(broken(day, T0 + 30 * S, T0 + 60 * S, complete=False))
    assert row["incomplete"] == "gap,no_ticks,restart" and row["exit_time_utc"] == ""
    # the question began later than the last time heard: something in between may be missing
    cut = broken(day, T0 + 30 * S, T0 + 60 * S)
    for r in cut:
        if r["frame"].get("type") == "resume":
            r["frame"]["since"] = T0 + 40 * S
    assert "restart" in table(cut)[0]["incomplete"]


def test_a_timer_waits_for_the_missed_events():
    """No stop, closed 20 s into the break: "no stop for 60 s" must not come at the restart."""
    opened = [entry(20 * S)[0], entry(20 * S)[3]]
    day = [*begin(), *opened, heartbeat(25 * S), *leave(50 * S, stop_too=False)]
    day += [heartbeat(100 * S), heartbeat(115 * S)]
    cut = broken(day, T0 + 30 * S, T0 + 100 * S)
    assert "no_stop" not in [a[0] for a in told(cut, {})]
    assert told(cut, {}) == told(day, {})


# --------------------------------------------------------------------------- live


class Player:
    def __init__(self):
        self.played = []

    def play(self, kind):
        self.played.append(kind)

    def stand(self, causes):
        pass

    def close(self):
        pass


def on_time(records):
    """Received when sent: the clock of the PC and the server agree."""
    out, now = [], T0
    for r in records:
        f = r["frame"]
        now = max(now, f.get("time") or f.get("server_time") or now)
        out.append(r | {"recv_ms": now})
    return out


def two_runs(tmp_path, rules, day, start, end, heard, between=lambda text: text):
    """A recorder stopped at `start` and started again at `end`: the sounds of each run. `between`:
    what the second run finds in the alert file of the first."""
    cut = on_time(broken(day, start, end))
    at = next(i for i, r in enumerate(cut) if r["frame"].get("type") == "start")
    for r in cut[at:]:
        r["recv_ms"] = max(r["recv_ms"], end)
    log, sounds, clock = tmp_path / f"events_{DAY}.jsonl", [], Clock(T0)
    for records, known in ((cut[:at], None), (cut[at:], heard)):
        clock.t = max(clock.t, records[0]["recv_ms"])
        live, _ = make(tmp_path, rules, clock=clock, sound=Player())
        live.catch_up(log, DAY, known)
        run_live(live, clock, records)
        assert not live.failed
        sounds.append(live.sound.played)
        live.close()
        with open(log, "a", encoding="utf-8") as fh:
            fh.writelines(json.dumps(r) + "\n" for r in records)
        if known is None:
            told = tmp_path / f"alerts_{DAY}.jsonl"
            told.write_text(between(told.read_text(encoding="utf-8")), encoding="utf-8")
    return sounds, [(r["code"], r["trade_no"]) for r in file_alerts(tmp_path)]


def test_live_a_missed_entry_is_told_at_the_restart(tmp_path):
    hours = {"h": {"template": "trading_hours", "start": "01:00", "end": "01:01",
                   "timezone": "UTC", "enabled": True, "channels": ["sound"]}}  # fmt: skip
    day = [*begin(), *entry(20 * S), *leave(25 * S), heartbeat(28 * S)]
    day += [*entry(40 * S, "o3", "sl_3"), heartbeat(80 * S), heartbeat(95 * S)]
    sounds, rows = two_runs(tmp_path, hours, day, T0 + 30 * S, T0 + 80 * S, T0 + 28 * S)
    assert sounds == [["violation"], ["violation"]]  # the first entry before, the second after
    assert rows == [("outside_hours", 1), ("outside_hours", 2)]


def test_live_an_alert_after_the_last_frame_is_not_told_again(tmp_path):
    rules = {"s": {"template": "stop_within", "seconds": 10, "enabled": True,
                   "channels": ["sound"]}, "no_stop": {"enabled": False}}  # fmt: skip
    opened = [entry(19 * S)[0], entry(19 * S)[3]]
    day = [*begin(), *opened, heartbeat(28 * S), heartbeat(60 * S), heartbeat(75 * S)]
    # due at 29 s: the first run told it by its own clock, after the last frame it got
    sounds, rows = two_runs(tmp_path, rules, day, T0 + 30 * S, T0 + 60 * S, T0 + 28 * S)
    assert [len(x) for x in sounds] == [1, 0] and rows == [("stop_late", 1)]


def test_live_an_alert_with_other_words_is_not_told_again(tmp_path):
    """An update in the middle of the day: the version before worded the alert otherwise (D158)."""
    rules = {"s": {"template": "stop_within", "seconds": 10, "enabled": True,
                   "channels": ["sound"]}, "no_stop": {"enabled": False}}  # fmt: skip
    opened = [entry(19 * S)[0], entry(19 * S)[3]]
    day = [*begin(), *opened, heartbeat(28 * S), heartbeat(60 * S), heartbeat(75 * S)]

    def reworded(text):
        rows = [json.loads(line) for line in text.splitlines()]
        (alert,) = (r for r in rows if r["type"] == "alert")
        alert["message"] = "the words of the version before"
        return "".join(json.dumps(r) + "\n" for r in rows)

    times = T0 + 30 * S, T0 + 60 * S, T0 + 28 * S
    sounds, rows = two_runs(tmp_path, rules, day, *times, reworded)
    assert [len(x) for x in sounds] == [1, 0] and rows == [("stop_late", 1)]


def test_live_two_alerts_of_one_moment_are_two(tmp_path):
    """The run before told the first of them and stopped: the second one is still news."""
    live, said = make(tmp_path, {}, clock=Clock(T0))
    first, second = (
        Alert(T0 + S, 1, *["size_increase"] * 3, "pause", text, "p", trade_no=1)
        for text in ("Size raised: 1 -> 2", "Size raised: 2 -> 3")
    )
    file = tmp_path / f"alerts_{DAY}.jsonl"
    file.write_text(json.dumps(first.as_dict()) + "\n", encoding="utf-8")
    live.catch_up(tmp_path / "none.jsonl", DAY, heard=T0)
    said.clear()
    for alert in (first, second):
        live._sink(alert)
    live.close()
    assert len(said) == 1 and "2 -> 3" in said[0]


def test_live_a_long_outage_loses_no_alert(tmp_path):
    """After `HOLD_MS` the clock runs on, and the missed events are older than it."""
    rules = {"s": {"template": "stop_within", "seconds": 10, "enabled": True}}
    opened = [entry(40 * S)[0], entry(40 * S)[3]]
    day = [*begin(), *opened, *leave(60 * S, stop_too=False), heartbeat(90 * S), heartbeat(99 * S)]
    cut = on_time(broken(day, T0 + 30 * S, T0 + 90 * S))
    at = next(i for i, r in enumerate(cut) if r["frame"].get("type") == "start")
    down = {"type": "disconnect", "stream": "account"}
    cut[at] = {"recv_ms": T0 + 20 * S, "src": "meta", "frame": down}
    live, _ = make(tmp_path, rules, clock=Clock(T0))
    live.catch_up(tmp_path / "none.jsonl", DAY)
    run_live(live, live.clock, cut)
    live.close()
    assert not live.failed
    assert ("stop_late", 1) in [(r["code"], r["trade_no"]) for r in file_alerts(tmp_path)]


@pytest.mark.parametrize(
    "frame", [{"type": "disconnect", "stream": "account"}, {"type": "start", "env": "sandbox"}]
)
def test_a_timer_waits_while_the_connection_is_down(tmp_path, frame):
    """The 25 s without a stop run out while nothing is received; the position was closed by then,
    which the firm tells only after the break."""
    rules = {"s": {"template": "stop_within", "seconds": 25, "enabled": True}}
    bought, _, _, opened = entry(20 * S)
    day = [*begin(), bought, opened, heartbeat(28 * S), *leave(40 * S, stop_too=False)]
    cut = on_time(broken([*day, heartbeat(55 * S), heartbeat(70 * S)], T0 + 30 * S, T0 + 55 * S))
    at = next(i for i, r in enumerate(cut) if r["frame"].get("type") == "start")
    cut[at] = {"recv_ms": T0 + 31 * S, "src": "meta", "frame": frame}
    live, _ = make(tmp_path, rules, clock=Clock(T0))
    live.catch_up(tmp_path / "none.jsonl", DAY)
    run_live(live, live.clock, cut)
    live.close()
    assert not live.failed
    assert [r for r in file_alerts(tmp_path) if r["code"] == "stop_late"] == []


# --------------------------------------------------------------------------- the question


def test_the_last_time_heard(tmp_path, monkeypatch):
    monkeypatch.setattr(rawlog, "BLOCK", 50)  # lines longer and shorter than a block
    clock = [T0]
    log = RawLog(tmp_path, clock=lambda: clock[0])
    assert last_heard(tmp_path, T0, "sandbox") is None
    log.meta("start", env="sandbox")
    log.write_obj("account", {"type": "fill", "seq": 3, "time": T0 + 5})
    log.write_obj("account", {"type": "heartbeat", "time": T0 + 9})
    log.write_obj("market", {"op": "events", "events": []})
    log.write_obj("account", {"type": "order", "time": T0 + 20, "replay": True})
    log.meta("stop")
    assert last_heard(tmp_path, T0 + S, "sandbox") == T0 + 9
    assert last_heard(tmp_path, T0 + S, "production") is None  # a key of the other environment
    assert last_heard(tmp_path, T0 + HEARD_MAX_MS + 1, "sandbox") is None  # too long ago
    # a run that ended before it heard anything changes nothing, nor does a line cut by a crash
    log.meta("start", env="sandbox")
    log.write_obj("account", {"type": "hello", "server_time": T0 + 30})
    log.close()
    with open(tmp_path / f"events_{DAY}.jsonl", "a", encoding="utf-8") as fh:
        fh.write('{"recv_ms":17960000')
    assert last_heard(tmp_path, T0 + S, "sandbox") == T0 + 9


def test_the_last_time_heard_across_midnight(tmp_path):
    midnight = trading_day_start_ms(trading_day(T0 + 24 * 3600 * S))
    clock = [midnight - S]
    log = RawLog(tmp_path, clock=lambda: clock[0])
    log.meta("start", env="sandbox")
    log.write_obj("account", {"type": "heartbeat", "time": midnight - S})
    assert last_heard(tmp_path, midnight + S, "sandbox") == midnight - S
    clock[0] = midnight + S
    log.write_obj("account", {"type": "heartbeat", "time": midnight + S})
    log.close()
    assert last_heard(tmp_path, midnight + 2 * S, "sandbox") == midnight + S


def test_a_restarted_recorder_asks_for_what_it_missed(tmp_path):
    heard = []

    async def account_script(ws, n):
        await handshake(ws)
        heard.append(now_ms())
        await ws.send(json.dumps({"type": "heartbeat", "time": heard[-1]}))
        await idle(ws)

    async def main():
        with FakeRest(rest_ok()) as rest:
            async with FakeWs(account_script) as account:
                for n in (1, 2):
                    task = asyncio.create_task(
                        run_record(tmp_path, account.url, "ws://unused", rest.url)
                    )
                    await wait_for(
                        lambda n=n: (
                            sum(r["frame"].get("type") == "heartbeat" for r in lines_of(tmp_path))
                            == n
                        )
                    )
                    await stop(task)
                return account

    account = asyncio.run(main())
    first, second = (parse_qs(urlsplit(r["path"]).query) for r in account.requests)
    since = heard[0] - SINCE_MARGIN_MS
    assert first == {} and second == {"since": [str(since)]}
    lines = lines_of(tmp_path)
    assert metas(lines, "resume") == [{"type": "resume", "stream": "account", "since": since}]
