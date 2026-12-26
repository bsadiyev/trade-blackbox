"""The trader's own rule beside the time since the last loss (D160): it stands while a new entry
would be reported as a fast re-entry, names the accounts, and leaves the screen by itself."""

from __future__ import annotations

import json
import random

import pytest
from random_days import Firm, whole_day
from test_alerts import S, long_trade, loss, win
from test_alerts_beyond_loss import on_account
from test_day_plan import timed
from test_lock_option import OFF
from test_page_scripts import function, ran
from test_rebuild import T0, fill, heartbeat

from blackbox.alerts import parse, replay, write_alerts
from blackbox.alerts.live import read_alert_file
from blackbox.days import trading_day
from blackbox.session import _after_loss
from blackbox.view import day_view

DAY = trading_day(T0).isoformat()
LOSS = "Since the last loss"
START = {"recv_ms": T0 - S, "src": "meta", "frame": {"type": "start", "markets": []}}
STOP = {"src": "meta", "frame": {"type": "stop"}}
# without the pause after two losses and the rules on a missing stop, which these trades have not
QUIET = {"loss_streak": {"enabled": False}, "no_stop": {"enabled": False},
         "tilt_burst": {"enabled": False}}  # fmt: skip
ALL = "your rule: no new entry for"


def rules(**own):
    return parse({**OFF, "rules": {**QUIET, **own}})


def on(account, *trades):
    return on_account([r for t in trades for r in t], f"acc_{account}")


def screen(folder, records, at, settings=None, presses=None, versions=()):
    """The view at `at` of the records up to then, with the alerts of these rules."""
    settings = settings or rules()
    records = [START, *records, *(heartbeat(t) for t in range(0, at, 15 * S))]
    records = [r if r["src"] == "meta" else {**r, "recv_ms": _time(r)} for r in records]
    records = sorted((r for r in records if r["recv_ms"] <= T0 + at), key=lambda r: r["recv_ms"])
    rows: list = []
    replay(records, settings, versions=versions, rows=rows)
    path = folder / f"alerts_{DAY}.jsonl"
    write_alerts(path, settings, rows)
    alerts = read_alert_file(path)
    return day_view(records, DAY, pc_now_ms=T0 + at, alerts=alerts, presses=presses)


def _time(r):
    return int(r["frame"].get("time") or r["frame"].get("server_time") or r["recv_ms"])


def shown(view):
    """The figure with what stands beside it: None without the figure, "" without the rule."""
    facts = [f for f in view["session"]["today"]["facts"] if f["label"] == LOSS]
    if not facts:
        return None
    rule = facts[0].get("rule")
    return "" if rule is None else f"{rule['text']} {rule['value']}"


# --------------------------------------------------------------------------- while the window runs


def test_the_rule_stands_until_its_window_is_over(tmp_path):
    view = screen(tmp_path, loss(0, "a"), 29 * S)  # the loss closed at 5 s
    (f,) = [f for f in view["session"]["today"]["facts"] if f["label"] == LOSS]
    assert f == {"label": LOSS, "since_ms": T0 + 5 * S,
                 "rule": {"until_ms": T0 + 65 * S, "text": ALL, "value": "1 min"}}  # fmt: skip
    assert shown(screen(tmp_path, loss(0, "a"), 65 * S - 1)) == f"{ALL} 1 min"
    assert shown(screen(tmp_path, loss(0, "a"), 65 * S)) == ""  # the time goes on alone


@pytest.mark.parametrize("then", [
    win(8 * S, "b"),  # the rule looks at the last closed trade, the time at the last loss
    long_trade(8 * S, "b", 5 * S, exit_price=100.0),  # a tie
    long_trade(20 * S, "b", 300 * S),  # entered: the large signal tells of it
    long_trade(7 * S, "b", 300 * S),  # too fast to be reported
])  # fmt: skip
def test_a_trade_after_the_loss_takes_the_rule_away(tmp_path, then):
    assert shown(screen(tmp_path, [*loss(0, "a"), *then], 30 * S)) == ""


def test_a_reversal_in_one_order_is_an_entry(tmp_path):
    turned = fill(2, 5 * S, "r", "sell", 2.0, 99.0, "short", 1.0, pnl=-1.0)
    entry = fill(1, 0, "e", "buy", 1.0, 100.0, "long", 1.0)
    view = screen(tmp_path, [entry, turned], 20 * S)
    assert [t["outcome"] for t in view["trades"]] == ["loss", None]
    assert shown(view) == ""


def test_the_rule_speaks_when_an_entry_now_would_be_reported(tmp_path):
    """Random days on two accounts, at random moments after a loss: the accounts the screen names
    are those where an entry sent now is a fast re-entry, but for one that has entered since."""
    settings = rules()
    seen = {"none": 0, "all": 0, "one": 0, "entered": 0}
    for seed in range(40):
        rnd = random.Random(seed)
        twin = seed if seed % 3 == 0 else 700 + seed  # every third day is copied to the second
        firms = [Firm(seed, 25), Firm(twin, 25, account="acc_2")]
        day = [START, *whole_day(*firms)]
        closes = [t.closed for f in firms for t in f.trades]
        for at in rnd.sample(closes, 4):
            now = at + rnd.randrange(6 * S, 70 * S)
            cut = [r for r in day if r["recv_ms"] <= T0 + now]
            view = screen(tmp_path, cut[1:], now, settings)
            if len(view["accounts"]) < 2:
                continue
            waiting = set()
            for f in firms:
                entry = on_account([fill(0, now, "new", "buy", 1.0, 50.0, "long", 1.0)], f.account)
                entry = json.loads(json.dumps(entry).replace("p|X", "p|Y"))
                found = replay([*cut, *entry], settings)
                fires = any(a.code == "fast_reentry" and a.time == T0 + now for a in found)
                mine = [t for t in f.trades if t.opened <= now]
                last = max((t.closed for t in mine if t.closed and t.closed <= now), default=0)
                if fires and any(t.opened >= last for t in mine):
                    seen["entered"] += 1
                elif fires:
                    waiting.add(number(cut, f.account))
            events = [x for f in firms for t in f.trades for x in (t.opened, t.closed) if x <= now]
            want = ALL if waiting else ""
            if len(waiting) == 1:
                want = f"your rule: no new entry on account {min(waiting)} for"
                want = "" if now - max(events) < 5 * S else want
            assert (shown(view) or "").removesuffix(" 1 min") == want, (seed, now)
            seen[("none", "one", "all")[len(waiting)]] += 1
    assert all(n > 5 for n in seen.values()), seen


def number(records, account):
    """The number of an account on the screen: by its first trade."""
    order = [r["frame"]["account_id"] for r in records if r["frame"].get("type") == "fill"]
    return list(dict.fromkeys(order)).index(account) + 1


# --------------------------------------------------------------------------- several accounts


def test_copies_of_one_loss_need_no_names(tmp_path):
    records = [*on(1, loss(0, "a")), *on(2, loss(S, "b")), *on(3, loss(2 * S, "c"))]
    view = screen(tmp_path, records, 30 * S)
    assert shown(view) == f"{ALL} 1 min"
    common = view["session"]["by_account"]["common"]["facts"]  # one account alone: the same line
    assert [f["rule"]["until_ms"] for f in common if f["label"] == LOSS] == [T0 + 67 * S]
    parts = view["session"]["by_account"]["accounts"]
    assert not [f for p in parts for f in p["facts"] if "rule" in f]


def test_the_accounts_are_named_once_the_copies_are_through(tmp_path):
    records = [*on(1, loss(0, "a")), *on(2, long_trade(S, "b", 8 * S, exit_price=99.0))]
    assert shown(screen(tmp_path, records, 7 * S)) == ""  # the copy is still open
    assert shown(screen(tmp_path, records, 9 * S)) == f"{ALL} 1 min"
    one = [*on(1, loss(0, "a")), *on(2, win(0, "b"))]
    assert shown(screen(tmp_path, one, 9 * S)) == ""
    text = "your rule: no new entry on account 1 for 1 min"
    assert shown(screen(tmp_path, one, 10 * S)) == text


def test_an_entry_on_one_account_leaves_the_rule_on_the_others(tmp_path):
    records = [*on(1, loss(0, "a"), long_trade(20 * S, "d", 300 * S)),
               *on(2, loss(0, "b")), *on(3, loss(0, "c"))]  # fmt: skip
    text = "your rule: no new entry on accounts 2–3 for 1 min"
    assert shown(screen(tmp_path, records, 30 * S)) == text


def test_a_loss_at_another_time_has_its_own_window(tmp_path):
    records = [*on(1, loss(0, "a")), *on(2, loss(35 * S, "b")), *on(3, win(36 * S, "c"))]
    both, last = (
        f"your rule: no new entry on {x} for 1 min" for x in ("accounts 1–2", "account 2")
    )
    assert shown(screen(tmp_path, records, 64 * S)) == both
    view = screen(tmp_path, records, 66 * S)
    assert shown(view) == last
    facts = view["session"]["today"]["facts"]
    assert [f["rule"]["until_ms"] for f in facts if f["label"] == LOSS] == [T0 + 100 * S]
    assert shown(screen(tmp_path, records, 100 * S)) == ""


def test_many_accounts_are_a_number(tmp_path):
    records = [r for n in range(1, 16) for r in on(n, loss(0, f"l{n}"))]
    for n in (2, 5, 8, 11):  # numbers apart, so that they make no range
        records += on(n, long_trade(20 * S, f"n{n}", 300 * S))
    text = "your rule: no new entry on 11 accounts for 1 min"
    assert shown(screen(tmp_path, records, 40 * S)) == text


# --------------------------------------------------------------------------- the rule in force


def test_without_the_rule_only_the_time_stands(tmp_path):
    for own in ({"enabled": False}, {"channels": ["sound"]}):  # off, or not on this screen
        assert shown(screen(tmp_path, loss(0, "a"), 30 * S, rules(fast_reentry=own))) == ""
    view = day_view([START, *loss(0, "a")], DAY, pc_now_ms=T0 + 30 * S)  # alerts did not run
    assert shown(view) == ""


def test_the_length_is_the_traders_own(tmp_path):
    settings = rules(fast_reentry={"window_sec": 90})
    assert shown(screen(tmp_path, loss(0, "a"), 80 * S, settings)) == f"{ALL} 90 s"


def test_a_change_during_the_day_counts_from_its_save(tmp_path):
    """As the rule itself does (D156): the loss before the save is still the last closed trade."""
    off, new = rules(fast_reentry={"enabled": False}), rules(fast_reentry={"window_sec": 120})
    versions = [(T0 + 20 * S, new)]
    records = [*loss(0, "a"), heartbeat(21 * S)]
    assert shown(screen(tmp_path, records, 19 * S, off)) == ""
    assert shown(screen(tmp_path, records, 100 * S, off, versions=versions)) == f"{ALL} 2 min"
    entry = timed([*records, *long_trade(100 * S, "b", S)])
    assert "fast_reentry" in [a.code for a in replay(entry, off, versions=versions)]


# --------------------------------------------------------------------------- something stronger


def test_a_pause_speaks_alone(tmp_path):
    two = [*loss(0, "a"), *loss(20 * S, "b")]  # the second loss closed at 25 s
    streak = {"loss_streak": {"losses": 2, "countdown_sec": 30}}
    view = screen(tmp_path, two, 40 * S, rules(**streak), presses=[])
    assert view["session"]["signal"]["level"] == "pause" and shown(view) == ""
    waits = screen(tmp_path, two, 60 * S, rules(**streak), presses=[])  # until "I'm back"
    assert waits["session"]["signal"]["level"] == "pause" and shown(waits) == ""
    back = [{"kind": "back", "recv_ms": T0 + 57 * S, "server_ms": T0 + 57 * S}]
    view = screen(tmp_path, two, 60 * S, rules(**streak), presses=back)
    assert shown(view) == f"{ALL} 1 min"  # the window is longer than the pause


def test_a_day_that_is_over_has_no_rule_for_the_next_entry(tmp_path):
    reached = rules(most={"template": "daily_limit", "count": "losses", "max": 1})
    view = screen(tmp_path, loss(0, "a"), 30 * S, reached)
    assert view["session"]["signal"]["phrase"] == "Day over." and shown(view) is None
    # a missing stop stands above the limit, and the time goes on beside it
    most = {"template": "daily_limit", "count": "breaks", "max": 1}
    bare = {"no_stop": {"alert_sec": 5}, "most": most}
    records = [*on(1, loss(0, "a")), *on(2, long_trade(0, "b", 300 * S))]
    view = screen(tmp_path, records, 30 * S, rules(**bare))
    assert view["session"]["signal"]["phrase"] == "No stop. Set it now."
    assert any(a["severity"] == "limit" for a in view["alerts"]) and shown(view) == ""
    close = [{"kind": "close", "recv_ms": T0 + 20 * S, "server_ms": T0 + 20 * S}]
    assert shown(screen(tmp_path, loss(0, "a"), 30 * S, presses=close)) is None


def test_a_recording_that_stopped_promises_nothing(tmp_path):
    stopped = [*loss(0, "a"), {**STOP, "recv_ms": T0 + 20 * S}]
    assert shown(screen(tmp_path, stopped, 19 * S)) == f"{ALL} 1 min"
    assert shown(screen(tmp_path, stopped, 30 * S)) == ""


def test_a_marked_day_and_a_session_that_is_over_have_their_own_words(tmp_path):
    view = screen(tmp_path, loss(0, "a"), 30 * S)
    assert _after_loss(view, []) is not None
    marked = view["rules"] | {"marked": {"weekday": "Tue", "violations": 4}}
    assert _after_loss(view | {"rules": marked}, []) is None
    # begun the evening before, over since a minute, and its rest has only begun (D93)
    row = {"account": 1, "start_ms": T0 - 120 * 60 * S, "last_exit_ms": T0 - 60 * S}
    over = view["rules"] | {"session_minutes": 119, "sessions": [row]}
    assert _after_loss(view | {"rules": over}, []) is None


# --------------------------------------------------------------------------- the page

PAGE = """
const embedded = null, $ = document.getElementById, clock = () => {}, clockAt = String;
const elapsed = () => 0, NOW = 1_000_000;
let at = NOW, view = {session: {signal: {level: "ok"}}};
const nowMs = () => at;
const esc = s => String(s ?? "");
const words = text => esc(text).replace(/(\\d) (s|min|h)\\b/g, "$1\\u00a0$2");
const dur = sec => `${Math.floor(sec / 60)}:${String(Math.floor(sec) % 60).padStart(2, "0")}`;
"""


def test_the_page_draws_the_rule_and_takes_it_away_by_itself():
    rule = {"until_ms": 1_036_000, "text": ALL, "value": "1 min"}
    fact = {"label": LOSS, "since_ms": 976_000}
    test = f"""
    const old = {json.dumps(fact)}, ruled = {{...old, rule: {json.dumps(rule)}}};
    const drawn = (f, time) => {{ at = time; return figures({{facts: [f], kept: []}}); }};
    const texts = [drawn(ruled, NOW), drawn(ruled, NOW + 36000), drawn(old, NOW)];
    const time = new El("span"), note = new El("small");
    time.dataset.since = "976000"; note.dataset.gone = "1036000";
    const found = {{"[data-since]": [time], "[data-gone]": [note]}};
    document.querySelectorAll = what => found[what] || [];
    const seen = [];
    for (const ms of [0, 35999, 36000, 90000]) {{
      at = NOW + ms; tick(); seen.push([time.textContent, note.hidden]);
    }}
    return [texts, seen];
    """
    scripts = [
        PAGE + 'const lost = "";\n',
        function("// ---- today (D102)"),
        function("function tick("),
    ]
    (now, late, old), seen = ran(test, *scripts)
    assert f'<span data-since="976000">0:24</span> <small data-gone="1036000">{ALL}' in now
    assert "1\u00a0min" in now and 'data-gone="1036000" hidden>' in late
    # a worker of an older version sends no rule: the figure as it was
    assert "<small" not in old and '<b class="fact" data-since="976000">0:24</b>' in old
    assert seen == [["0:24", False], ["0:59", False], ["1:00", True], ["1:54", True]]
