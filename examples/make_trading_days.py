"""Write the ten sample days of the demo: `python/src/blackbox/web/site/trading-days.zip`.

The days, the prices and the account are invented. What is counted from them is counted by the
program: every day becomes a raw log in a temporary folder, `alerts --replay` and `rebuild` read it,
and their tables go into the archive with the rules (`trading-days/rules.toml`), a description of
the columns (`trading-days/columns.md`) and the prompt of the page (`web/site/ask-prompt.txt`).

The files of the archive do not say that the days are invented, so that an AI reviews them like any
others; the page beside the download does.

    python examples/make_trading_days.py

Six days begin well and go wrong in six ways. After two days without a trade come four that begin
like earlier ones: a loss after a win, a good start, and twice two losses in a row. The first ends
small, the second is kept, the third breaks the pause and stops at the limit, the last holds it.
"""

from __future__ import annotations

import csv
import io
import json
import math
import os
import random
import subprocess
import sys
import tempfile
import zipfile
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import make_sample as sample  # noqa: E402

SOURCE = HERE.parent / "python" / "src"
SITE = SOURCE / "blackbox" / "web" / "site"
TARGET = SITE / "trading-days.zip"
TEXTS = HERE / "trading-days"
NEW_YORK = ZoneInfo("America/New_York")


def trade(at, lasts, side, size, stop, points, **more):
    """Seconds after the start, length in s, side, size, distance of the stop, result in points.
    `target`: its distance; `late`: s until the stop is placed; `add`: (after s, size);
    `move`: (after s, the new distance of the stop)."""
    keys = ("at", "lasts", "side", "size", "stop", "points")
    return dict(zip(keys, (at, lasts, side, size, stop, points), strict=True)) | more


# the hour of New York at which the day starts, and its trades
DAYS = {
    "2026-12-07": (9.5, [  # calm
        trade(420, 840, "L", 2, 25, 45, target=45),
        trade(2100, 600, "S", 2, 25, -25),
        trade(3600, 1100, "S", 2, 25, 38),
        trade(5700, 500, "L", 2, 25, -8, late=22),
    ]),
    "2026-12-08": (9.5, [  # too much size
        trade(600, 700, "L", 2, 25, 40),
        trade(1700, 400, "L", 2, 25, -25),
        trade(2900, 500, "L", 5, 25, 20),
        trade(4200, 620, "S", 8, 22, -22, add=(260, 4)),
        trade(5060, 330, "S", 6, 20, -20, late=75),
    ]),
    "2026-12-09": (9.5, [  # a loss with every rule kept
        trade(900, 900, "L", 2, 25, -25),
        trade(2700, 600, "S", 2, 25, 15),
        trade(4500, 700, "L", 2, 25, -25),
    ]),
    "2026-12-10": (9.5, [  # a good start given back
        trade(300, 900, "L", 2, 25, 60, target=60),
        trade(1800, 800, "L", 2, 25, 45),
        trade(3300, 500, "S", 2, 25, -25),
        trade(4000, 420, "L", 3, 24, -24),
        trade(4560, 600, "L", 3, 24, -24),
        trade(5400, 900, "S", 2, 25, -25),
    ]),
    "2026-12-11": (9.5, [  # two losses in a row, and on
        trade(180, 240, "L", 2, 25, -25),
        trade(510, 180, "L", 2, 25, -25),
        trade(780, 150, "L", 4, 20, -20),
        trade(990, 420, "S", 4, 20, -35, move=(200, 35)),
        trade(1480, 260, "S", 4, 20, 12),
        trade(1800, 300, "L", 6, 20, -20),
        trade(2190, 380, "L", 6, 20, -16),
    ]),
    "2026-12-12": (18, [  # an evening with the usual size and no end
        trade(600, 500, "S", 2, 25, 20),
        trade(1900, 300, "L", 2, 25, -25),
        trade(2500, 240, "S", 2, 25, -9),
        trade(3100, 260, "L", 2, 25, 10),
        trade(3900, 420, "S", 2, 25, -25),
        trade(4500, 300, "S", 2, 25, -10),
        trade(5110, 350, "L", 2, 25, -11),
        trade(5700, 200, "S", 2, 25, 8),
        trade(6600, 500, "L", 2, 25, -25),
        trade(7900, 300, "S", 2, 25, -12),
        trade(8400, 400, "L", 2, 25, 14),
        trade(9200, 500, "S", 2, 25, -25),
        trade(9900, 240, "L", 2, 25, -7),
    ]),
    "2026-12-15": (9.5, [  # begins like the 8th and stays small
        trade(750, 820, "S", 2, 25, 43),
        trade(2140, 350, "S", 2, 25, -25),
        trade(3580, 730, "L", 2, 25, -9),
    ]),
    "2026-12-16": (9.5, [  # begins like the 10th and is kept
        trade(480, 1040, "S", 2, 25, 52),
        trade(2260, 690, "L", 2, 25, 47),
        trade(3710, 430, "L", 2, 25, -25),
    ]),
    "2026-12-17": (9.5, [  # begins like the 11th, breaks the pause, stops at the limit
        trade(250, 310, "S", 2, 25, -25),
        trade(740, 220, "S", 2, 25, -25),
        trade(1110, 280, "S", 4, 20, -20),
    ]),
    "2026-12-18": (9.5, [  # begins like the 11th and holds the pause
        trade(210, 200, "S", 2, 25, -25),
        trade(505, 235, "L", 2, 25, -25),
        trade(1560, 870, "L", 2, 25, 36),
        trade(3420, 560, "S", 2, 25, 11),
    ]),
}  # fmt: skip

TRADES = """trade_no trading_day symbol side entry_time_new_york exit_time_new_york duration_sec
sec_since_last_exit entry_size max_size adds avg_entry avg_exit result_usd_gross fees_usd
result_usd_net mae_usd mfe_usd stop_at_entry initial_risk_usd result_r mae_r mfe_r risk_usd_max
max_uncovered_size no_stop_sec exit_reason incomplete""".split()
ALERTS = "trading_day time_new_york trade_no rule code level message".split()
TOTALS = "trading_day weekday trades_closed won lost net_usd fees_usd alerts".split()
# rules of the program that say nothing about these days, and settings that are not the trader's
NO_RULES = {"no_plan", "firm_limit", "resting_order", "day_closed", "cross_account"}
NO_SETTINGS = {"enabled", "channels", "severity", "mode", "start", "timezone"}


class TouchedError(ValueError):
    """The price touches a stop or a target before the trade is to end."""


def way_of(trades: list[dict], start: float, rnd: random.Random) -> list[tuple[float, float]]:
    """The points the price goes through; sets the entry price `p` and the sign `d` of a trade."""
    way = [(0.0, start)]
    for t in trades:
        d = t["d"] = 1 if t["side"] == "L" else -1
        gap = t["at"] - way[-1][0]
        p = way[-1][1] + rnd.uniform(-1, 1) * min(18, gap / 25)
        t["p"] = round(p, 2)
        way.append((t["at"], t["p"]))

        def after(part, t=t):
            return t["at"] + t["lasts"] * part

        stop, points = t["stop"], t["points"]
        if points > 0:
            way.append((after(0.3), p - d * stop * rnd.uniform(0.2, 0.5)))
            way.append((after(0.7), p + d * points * rnd.uniform(0.5, 0.75)))
        elif "add" in t:
            way += [(after(0.2), p + d * 5), (t["at"] + t["add"][0], p - d * 10)]
            way.append((after(0.7), p - d * 6))
        elif "move" in t:
            way += [(after(0.2), p + d * 6), (t["at"] + t["move"][0], p - d * 15)]
            way.append((after(0.7), p - d * 12))
        else:
            way.append((after(0.35), p + d * stop * rnd.uniform(0.1, 0.45)))
            way.append((after(0.7), p + d * points * rnd.uniform(0.3, 0.6)))
        way.append((after(1), round(p + d * points, 2)))
    way.append((int(way[-1][0]) + 120, way[-1][1] + 4))
    return way


def price_on(way: list[tuple[float, float]], sec: float) -> float:
    """The price at a second: a wobble that is zero at every point of the way."""
    for (a, p), (b, q) in zip(way, way[1:], strict=False):
        if a <= sec <= b:
            x = (sec - a) / (b - a)
            wobble = 1.7 * math.sin(sec / 7) + 1.2 * math.sin(sec / 23)
            return round(p + (q - p) * x + math.sin(math.pi * x) * wobble, 2)
    return round(way[-1][1], 2)


def raw_log(day: str, start: float) -> str:
    """The raw log of a day, on the first price way on which no trade ends too early."""
    for n in range(200):
        try:
            return _raw_log(day, start, random.Random(f"{day}/{n}"))
        except TouchedError:
            continue
    raise TouchedError(day)


def _raw_log(day: str, start: float, rnd: random.Random) -> str:
    hour, trades = DAYS[day]
    way = way_of(trades, start, rnd)
    end = int(way[-1][0])
    sample.price_at = lambda sec: price_on(way, sec)
    midnight = datetime.fromisoformat(day).replace(tzinfo=NEW_YORK)
    sample.BASE_MS = int(midnight.timestamp() * 1000 + hour * 3600_000)
    sim, ms = sample.Sim(), sample.ms

    market = sample.MARKET.replace("|", ":")
    sim.meta(-5, type="start", version="sample", env="sandbox", markets=[market], channel="ticks")
    sim.meta(-4, type="connect", stream="market", resume=False)
    sim.meta(-4, type="connect", stream="account", resume=False)
    hello = {"environment": "test", "heartbeat_interval_ms": 15000, "resumed": False}
    hello |= {"server_time": ms(-4), "stream_id": "str_demo", "type": "hello"}
    sim.put(ms(-3.9), "account", hello)
    sim.account(ms(-3.8), {"orders": [], "positions": [], "type": "snapshot"})
    sim.seq += 1
    ready = {"seq": sim.seq, "accounts": 1, "time": ms(-3.7), "type": "snapshot_end"}
    sim.put(ms(-3.6), "account", ready)
    subscribed = {"op": "sub_ok", "id": 1, "sub": sample.SUB, "snapshotBoundary": True}
    sim.put(ms(-3.5), "market", subscribed)
    for sec in range(11, end, 15):
        beat = {"time": ms(sec), "type": "heartbeat", "upstream_connected": True}
        sim.put(ms(sec) + 150, "account", beat)
    for sec in range(0, end, 2):
        t = ms(sec)
        seen = datetime.fromtimestamp(t / 1000, UTC).isoformat(timespec="milliseconds")
        tick = {"type": "tick", "provider": sample.PROVIDER, "symbol": sample.SYMBOL}
        tick |= {"kind": "mark", "price": f"{sample.price_at(sec):.3f}", "time": t}
        tick |= {"receivedAt": seen.replace("+00:00", "Z")}
        sim.put(t + 120, "market", {"op": "events", "sub": sample.SUB, "events": [tick]})
    for t in trades:
        _play(sim, t, rnd)
    sim.meta(end + 5, type="stop", reason="interrupted")
    lines = sorted(sim.lines, key=lambda x: (x[0], x[1]))
    return "".join(json.dumps(r, separators=(",", ":")) + "\n" for _, _, r in lines)


def _play(sim, t: dict, rnd: random.Random) -> None:
    """The orders and the fills of one trade."""
    at, d, p, out = t["at"], t["d"], t["p"], t["at"] + t["lasts"]
    enter, leave = ("buy", "sell") if d > 0 else ("sell", "buy")
    far = t.get("target", 3 * t["stop"])
    stop, target = round(p - d * t["stop"], 2), round(p + d * far, 2)
    if "late" in t:
        sim.fill(at, enter, float(t["size"]))
        sim.resting_order(at + t["late"], "stop_market", stop)
    else:
        sim.fill(at, enter, float(t["size"]), bracket=(stop, target))
    if "add" in t:
        sim.fill(at + t["add"][0], enter, float(t["add"][1]))
    kinds = {v["type"]: oid for oid, v in sim.resting.items()}
    limit, moved = t["stop"], out
    if "move" in t:
        moved, limit = at + t["move"][0], t["move"][1]
        stop = round(p - d * limit, 2)
        order = sim.resting[kinds["stop_market"]]
        order.update(trigger_price=stop, expected_price=stop)
        edited = {"event": "edited", "order": dict(order), "time": sample.ms(moved)}
        sim.account(sample.ms(moved), edited | {"type": "order"})
    for sec in range(at, out - 4, 2):
        reached = (sample.price_at(sec) - p) * d
        if not -(t["stop"] if sec < moved else limit) < reached < far:
            raise TouchedError(f"{sec} s: {reached}")
    size = abs(sim.size)
    if t["points"] <= -limit:
        price = round(stop - d * rnd.choice((0, 0.25, 0.5, 1)), 2)
        sim.fill(out, leave, size, price=price, oid=kinds["stop_market"], close_reason="stop_loss")
    elif t.get("target") == t["points"]:
        oid = kinds["take_profit"]
        sim.fill(out, leave, size, price=target, oid=oid, close_reason="take_profit")
    else:
        sim.fill(out, leave, size)


def moment(utc: str) -> datetime:
    return datetime.fromisoformat(utc.replace("Z", "+00:00")).astimezone(NEW_YORK)


def clock(utc: str) -> str:
    return moment(utc).strftime("%Y-%m-%d %H:%M:%S")


def counted(folder: Path, day: str) -> tuple[list[dict], list[dict]]:
    """The trades and the alert file of a day, as the program writes them."""
    log = str(folder / f"events_{day}.jsonl")
    empty = folder / "empty"  # no alerts.toml and no .env of this PC
    env = {**os.environ, "PYTHONPATH": str(SOURCE), "PYTHONIOENCODING": "utf-8"}
    env |= {"FP_ENV": "sandbox", "FP_DATA_DIR": str(folder), "BLACKBOX_HOME": str(empty)}
    replay = ["alerts", "--replay", "--config", str(TEXTS / "rules.toml")]
    for command in (replay, ["rebuild"]):
        call = [sys.executable, "-m", "blackbox", *command, "--file", log, "--out", str(folder)]
        subprocess.run(call, cwd=empty, env=env, check=True, capture_output=True)
    with (folder / f"trades_{day}.csv").open(encoding="utf-8", newline="") as fh:
        trades = list(csv.DictReader(fh))
    lines = (folder / f"alerts_{day}.jsonl").read_text("utf-8").splitlines()
    return trades, [json.loads(line) for line in lines]


def table(columns: list[str], rows: list[dict]) -> str:
    out = io.StringIO()
    writer = csv.DictWriter(out, columns, extrasaction="ignore", lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return out.getvalue()


def day_total(day: str, trades: list[dict], alerts: int) -> dict:
    results = [float(t["result_usd_net"]) for t in trades]
    return {
        "trading_day": day,
        "weekday": datetime.fromisoformat(day).strftime("%A"),
        "trades_closed": len(trades),
        "won": sum(r > 0 for r in results),
        "lost": sum(r < 0 for r in results),
        "net_usd": f"{sum(results):.2f}",
        "fees_usd": f"{sum(float(t['fees_usd']) for t in trades):.2f}",
        "alerts": alerts,
    }


def rules_in_force(alert_rows: list[dict]) -> list[dict]:
    config = next(a for a in alert_rows if a["type"] == "config")
    out = []
    for name, rule in config["rules"].items():
        params = rule["params"]
        if params.get("enabled") and name not in NO_RULES:
            shown = [f"{k}={v}" for k, v in params.items() if k not in NO_SETTINGS]
            out.append({"rule": name, "settings": "; ".join(shown), "level": params["severity"]})
    return out


def files() -> dict[str, str]:
    """The texts of the archive by name."""
    with tempfile.TemporaryDirectory(prefix="tb-days-") as tmp:
        folder = Path(tmp)
        (folder / "empty").mkdir()
        price = 26800.0
        for day in DAYS:
            log = folder / f"events_{day}.jsonl"
            log.write_text(raw_log(day, price), "utf-8", newline="\n")
            price += random.Random(day).uniform(-120, 120)
        with ThreadPoolExecutor(4) as pool:
            done = dict(zip(DAYS, pool.map(lambda day: counted(folder, day), DAYS), strict=True))
    trades, alerts, totals = [], [], []
    for day, (rows, alert_rows) in done.items():
        if len(rows) != len(DAYS[day][1]) or any(t["incomplete"] for t in rows):
            raise ValueError(f"{day}: the program did not count the trades that were invented")
        last = None
        for t in rows:
            t["entry_time_new_york"] = clock(t["entry_time_utc"])
            t["exit_time_new_york"] = clock(t["exit_time_utc"])
            if last:
                wait = moment(t["entry_time_utc"]) - moment(last["exit_time_utc"])
                t["sec_since_last_exit"] = round(wait.total_seconds())
            last = t
        given = [a for a in alert_rows if a["type"] == "alert"]
        for a in given:
            row = {"trading_day": day, "time_new_york": clock(a["time_utc"])}
            row |= {"trade_no": a.get("trade_no") or "", "level": a["severity"]}
            alerts.append(row | {k: a[k] for k in ("rule", "code", "message")})
        trades += rows
        totals.append(day_total(day, rows, len(given)))
    rules = rules_in_force(next(iter(done.values()))[1])
    return {
        "alerts.csv": table(ALERTS, alerts),
        "columns.md": (TEXTS / "columns.md").read_text("utf-8"),
        "days.csv": table(TOTALS, totals),
        "prompt.txt": (SITE / "ask-prompt.txt").read_text("utf-8"),
        "rules.csv": table(["rule", "settings", "level"], rules),
        "trades.csv": table(TRADES, trades),
    }


def write(path: Path) -> None:
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, text in files().items():
            info = zipfile.ZipInfo(name, (2026, 12, 28, 0, 0, 0))  # the same bytes every time
            info.compress_type = zipfile.ZIP_DEFLATED
            archive.writestr(info, text)


if __name__ == "__main__":
    write(TARGET)
    print(f"{TARGET.name}: {TARGET.stat().st_size} bytes")
