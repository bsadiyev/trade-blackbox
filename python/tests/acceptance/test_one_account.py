"""Acceptance (TB-46, D143): one account alone on the session screen. The parts come from the real
rules and screens; what a part must say is taken from the same account recorded by itself."""

from __future__ import annotations

import dataclasses
import json

from random_days import Firm, whole_day
from test_after_session import DAY, screen
from test_alerts import S, long_trade
from test_alerts_beyond_loss import on_account
from test_counters_after_day_over import IN_PAUSE, LOSSES, day
from test_live_alerts import arrived
from test_midnight import DAY2, NIGHT, write
from test_rebuild import T0, fill, stop_order
from test_rule_break_limit import limit
from test_sessions import QUIET, M, beats, timeline, trades

from blackbox.alerts import parse, replay, write_alerts
from blackbox.alerts.live import LiveAlerts
from blackbox.dashboard import LiveView
from blackbox.logfiles import log_file
from blackbox.presses import record_press

# without the pause after losses: it holds on every account, so one alone would not have it
OWN_RULES = parse({"rules": {"loss_streak": {"enabled": False}}})


def parts(view) -> dict[int, dict]:
    return {p["no"]: p for p in view["session"]["by_account"]["accounts"]}


def figures(rows) -> dict[str, str | None]:
    return {f["label"]: f.get("value") for f in rows}


def written(folder, records, alerts) -> None:
    folder.mkdir(parents=True)
    text = "".join(json.dumps(arrived(r, 0)) + "\n" for r in records)
    (folder / f"events_{DAY}.jsonl").write_text(text, encoding="utf-8")
    write_alerts(folder / f"alerts_{DAY}.jsonl", OWN_RULES, alerts)


def held(oid: str, account: str, at: int, size: float = 1.0, stop: float | None = 99.0):
    out = [fill(1, at, f"{oid}e", "buy", size, 100.0, "long", size)]
    if stop is not None:
        out.append(stop_order(0, at - 1, f"{oid}s", "sell", size, stop))
    return on_account(out, account)


# --------------------------------------------------------------------------- the figures of a part


def test_a_part_says_what_the_screen_of_that_account_alone_would(tmp_path):
    """Random days on two accounts, at any moment: the same rows, figures and texts as a day that
    has only this account's records and alerts."""
    seen = {"positions": 0, "alerts": 0}
    for seed in range(16):
        firms = [Firm(seed, actions=20), Firm(500 + seed, actions=20, account="acc_2")]
        now = firms[0].rnd.randrange(30 * S, min(f.end for f in firms), S) + 700
        both = [r for r in whole_day(*firms) if r["recv_ms"] <= T0 + now]
        alerts = replay([arrived(r, 0) for r in both], OWN_RULES)
        written(tmp_path / f"{seed}", both, alerts)
        view = screen(tmp_path / f"{seed}", T0 + now)
        if len(view["accounts"]) < 2:
            continue
        ids = list(dict.fromkeys(
            r["frame"]["account_id"] for r in sorted(both, key=lambda r: r["recv_ms"])
            if r["frame"].get("type") == "fill"
        ))  # fmt: skip
        for no, part in parts(view).items():
            own = [t["trade_no"] for t in view["trades"] if t["account"] == no]
            place = {old: i for i, old in enumerate(sorted(own), 1)}
            mine = [
                dataclasses.replace(a, account=1, trade_no=place.get(a.trade_no, a.trade_no))
                for a in alerts if int(a.account) == no
            ]  # fmt: skip
            folder = tmp_path / f"{seed}-{no}"
            only = [r for r in both if r["frame"].get("account_id") in (None, ids[no - 1])]
            written(folder, only, mine)
            alone = screen(folder, T0 + now)["session"]
            assert alone["by_account"] is None
            same = json.dumps([part[k] for k in ("positions", "trades", "alerts")])
            same = same.replace(f"ccount {no}", "ccount 1").replace(f"[{no}]", "[1]")
            want = json.dumps([alone[k] for k in ("positions", "trades", "alerts")])
            assert json.loads(same) == json.loads(want), (seed, no)
            facts = figures(f for f in alone["today"]["facts"] if "since_ms" not in f)
            facts["Rule breaks here"] = facts.pop("Rule breaks today")
            assert figures(part["facts"]) == facts, (seed, no)
            own_kept = [k for k in alone["today"]["kept"] if k["key"] in ("stop", "size")]
            assert part["kept"] == own_kept, (seed, no)
            assert part["day"] == alone["signal"]["day"].replace(" on account 1", ""), (seed, no)
            seen["positions"] += len(part["positions"])
            seen["alerts"] += len(part["alerts"])
    assert all(n > 10 for n in seen.values()), seen


def test_the_parts_add_up_to_the_day(tmp_path):
    records = [*LOSSES, *IN_PAUSE, *held("d", "acc_2", 170 * S, stop=None)]
    view = day(tmp_path, records, 300 * S, limit(9))
    whole, part = view["session"], parts(view)
    assert len(part[1]["trades"]) + len(part[2]["trades"]) == len(whole["trades"]) == 4
    here = [int(figures(p["facts"])["Rule breaks here"]) for p in part.values()]
    today = figures(whole["today"]["facts"])["Rule breaks today"]
    assert min(here) > 0 and today == f"{sum(here)} of 9"
    assert len(part[1]["alerts"]) + len(part[2]["alerts"]) == len(whole["alerts"])


def test_what_the_rules_count_over_all_accounts_is_apart(tmp_path):
    view = day(tmp_path, [*LOSSES, *held("c", "acc_2", 100 * S)], 250 * S, limit(9))
    common, part = view["session"]["by_account"]["common"], parts(view)
    assert [f["label"] for f in common["facts"]] == ["Rule breaks today", "Since the last loss"]
    assert "Pause kept" in figures(common["kept"])
    for p in part.values():  # the pause after a loss holds on both, so neither shows it as its own
        assert not {"Since the last loss", "Rule breaks today"} & set(figures(p["facts"]))
        assert "Pause kept" not in figures(p["kept"])
    whole = view["session"]["today"]["kept"]
    assert {k["key"] for k in whole} == {k["key"] for k in common["kept"]} | {
        k["key"] for p in part.values() for k in p["kept"]
    }


# --------------------------------------------------------------------------- copies, a closed day


def test_a_copied_entry_shows_this_accounts_own_part(tmp_path):
    records = [*held("a", "acc_1", 0, size=2.0), *held("b", "acc_2", 1 * S, size=3.0)]
    view = day(tmp_path, records, 90 * S, {})
    (row,) = view["session"]["positions"]
    assert row["accounts"] == [1, 2]
    for no, size, risk in ((1, 2, "$2.00"), (2, 3, "$3.00")):
        (own,) = parts(view)[no]["positions"]
        assert own["accounts"] == [no] and own["line"].startswith(f"size {size} · ")
        assert not own["differs"] and risk in own["risk"]


def test_the_close_of_the_day_is_on_every_account(tmp_path):
    records = [*long_trade(0, "a", 5 * S), *on_account(long_trade(9 * S, "b", 5 * S), "acc_2")]
    view = day(tmp_path, records, 90 * S, {})
    assert view["session"]["closed_ms"] is None
    record_press(tmp_path, "close", T0 + 60 * S, float(T0 + 60 * S))
    view = LiveView(tmp_path, clock=lambda: T0 + 90 * S).current()
    line = view["session"]["alerts"][0]
    assert line["text"] == "You ended the day" and "both accounts" in line["accounts"]
    assert all(p["alerts"][0] == line for p in parts(view).values())


# --------------------------------------------------------------------------- the account not shown


def test_what_is_open_on_an_account_is_told_in_numbers(tmp_path):
    first = [*long_trade(0, "a", 5 * S), *held("b", "acc_2", 10 * S, size=2.0)]
    view = day(tmp_path, first, 30 * S, {})
    assert parts(view)[1]["open"] == {
        "count": 0,
        "no_stop": 0,
        "partly": 0,
        "alerted": 0,
        "risk": None,
    }
    assert parts(view)[2]["open"] == {
        "count": 1,
        "no_stop": 0,
        "partly": 0,
        "alerted": 0,
        "risk": "$2.00",
    }


def test_a_missing_stop_is_said_at_once_and_red_once_it_was_reported(tmp_path):
    records = [*long_trade(0, "a", 5 * S), *held("b", "acc_2", 10 * S, stop=None)]
    for at, alerted in ((30, 0), (90, 1)):  # `no_stop` reports after 60 s
        (tmp_path / str(at)).mkdir()
        view = day(tmp_path / str(at), records, at * S, {})
        found = {"count": 1, "no_stop": 1, "partly": 0, "alerted": alerted, "risk": None}
        assert parts(view)[2]["open"] == found


# --------------------------------------------------------------------------- the session


def test_a_session_from_yesterday_is_only_on_the_account_that_has_it(tmp_path):
    other = json.dumps(trades((40, 45), account="acc_2")).replace('"acc_1"', '"acc_2"')
    now = T0 + NIGHT + 60 * M
    records = timeline(trades((-30, -20), (20, 30)), json.loads(other), beats(60))
    write(tmp_path, *records)
    live = LiveAlerts(parse({"rules": QUIET}), tmp_path, status=print, clock=lambda: now)
    live.catch_up(log_file(tmp_path, DAY2), DAY2.isoformat())
    live.close()
    view = LiveView(tmp_path, clock=lambda: now).current()
    assert figures(view["session"]["today"]["facts"])["Session since 23:30"] == "until 01:30 NY"
    assert figures(parts(view)[1]["facts"])["Session since 23:30"] == "until 01:30 NY"
    assert not any(label.startswith("Session") for label in figures(parts(view)[2]["facts"]))


def test_with_one_account_there_is_nothing_to_choose(tmp_path):
    view = day(tmp_path, long_trade(0, "a", 5 * S), 30 * S, {})
    assert len(view["session"]["accounts"]) == 1 and view["session"]["by_account"] is None
