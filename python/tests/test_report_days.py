"""What the list of the reports says about each day (D173)."""

from __future__ import annotations

import csv
import json
from pathlib import Path

import pytest
from test_page_scripts import piece, ran

from blackbox import report_days as rd
from blackbox.checkout import facts, save
from blackbox.report_days import day_marks, idle, report_days

DAY = "2026-12-02"
NO_STOP = {"template": "no_stop", "params": {"severity": "violation", "channels": ["dashboard"]}}
STREAK = {"template": "loss_streak", "params": {"severity": "info", "channels": ["dashboard"]}}
RISK = {"template": "size_vs_base", "params": {"severity": "pause", "channels": ["dashboard"]}}
FOLLOWS = {"template": "cross_account", "params": {"severity": "pause", "channels": ["dashboard"]}}


def alert(code="no_stop", severity="violation", trade=1, env="sandbox", at="14:00:00", **more):
    row = {"type": "alert", "rule": "a", "code": code, "severity": severity, "trade_no": trade}
    return {**row, "account": env, "env": env, "time_utc": f"{DAY}T{at}Z", **more}


def write(folder: Path, *alerts, rules=(NO_STOP,), trades=("sandbox",), day=DAY, steps=()):
    if rules is not None:
        config = {"type": "config", "rules": dict(zip("abc", rules, strict=False))}
        lines = [json.dumps(r) for r in (config, *steps, *alerts)]
        (folder / f"alerts_{day}.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")
    if trades is not None:
        with open(folder / f"trades_{day}.csv", "w", encoding="utf-8", newline="") as fh:
            out = csv.writer(fh)
            out.writerows([["trade_no", "env"], *([i, env] for i, env in enumerate(trades))])


def env(folder: Path) -> dict:
    (only,) = day_marks(folder, DAY)["envs"]
    return only


def test_the_count_is_the_one_of_the_check_out(tmp_path):
    write(
        tmp_path,
        alert(),
        alert(at="14:01:00"),  # the same rule in the same trade again: one break
        alert(code="fast_reentry", severity="pause", trade=2, at="14:05:00"),
        alert(code="loss_streak", severity="pause", trade=3),  # a sign of the day, no break (D90)
        alert(code="daily_limit", severity="limit", trade=None),
    )
    assert env(tmp_path) == {
        "env": "Sandbox", "trades": 1, "alerts": True, "rules": "day",
        "breaks": 2, "level": "violation",
    }  # fmt: skip


def test_the_recorded_day_has_the_count_of_its_check_out():
    from blackbox.alerts.live import read_alert_file
    from blackbox.rebuild import read_log
    from blackbox.view import day_views

    sample, day = Path(__file__).parents[2] / "examples/sample", "2026-11-16"
    log = read_log(sample / f"events_{day}.jsonl", market=False)
    (view,) = day_views(log, day, read_alert_file(sample / f"alerts_{day}.jsonl"), [])
    said = facts(view, [])
    (mark,) = day_marks(sample, day)["envs"]
    assert mark["breaks"] == said["broken"]["count"] > 0
    assert mark["trades"] == said["trades"] == 4 and mark["env"] == view["env"]


@pytest.mark.parametrize(
    ("rules", "kind"),
    [
        ((NO_STOP,), "day"),
        ((), "none"),
        ((STREAK,), "notes"),
        ((RISK,), "unset"),
        ((FOLLOWS,), "waits"),
    ],
)
def test_why_a_day_has_no_rule_breaks(tmp_path, rules, kind):
    write(tmp_path, rules=rules)
    assert env(tmp_path)["rules"] == kind and env(tmp_path)["breaks"] == 0


def test_rules_turned_on_during_the_day_are_a_part_of_it(tmp_path):
    step = {"type": "settings", "recv_ms": 1796220000000, "rules": {"a": NO_STOP}}
    write(tmp_path, rules=(), steps=(step,))
    assert env(tmp_path)["rules"] == "part"


def test_a_day_without_alerts_or_trades_does_not_claim_anything(tmp_path):
    write(tmp_path, rules=None, trades=None)
    assert env(tmp_path)["alerts"] is False and env(tmp_path)["trades"] is None
    assert not idle(day_marks(tmp_path, DAY))  # not known is not "none"
    (tmp_path / f"alerts_{DAY}.jsonl").write_text("", encoding="utf-8")
    assert env(tmp_path)["alerts"] is False
    write(tmp_path, trades=())
    assert env(tmp_path)["trades"] == 0 and idle(day_marks(tmp_path, DAY))


def test_live_and_sandbox_are_counted_apart(tmp_path):
    write(tmp_path, alert(), trades=("live", "live", "sandbox"))
    live, sandbox = day_marks(tmp_path, DAY)["envs"]
    assert (live["env"], live["trades"], live["breaks"], live["level"]) == ("Live", 2, 0, None)
    assert (sandbox["env"], sandbox["trades"], sandbox["breaks"]) == ("Sandbox", 1, 1)
    write(tmp_path, alert(), trades=("", ""))  # a table from before it named the environment
    assert env(tmp_path)["trades"] == 2 and env(tmp_path)["breaks"] == 1


def test_a_day_is_read_again_only_when_a_file_changed(tmp_path, monkeypatch):
    write(tmp_path, alert())
    reads, read = [], rd._read
    monkeypatch.setattr(rd, "_read", lambda *files: reads.append(1) or read(*files))
    assert day_marks(tmp_path, DAY) == day_marks(tmp_path, DAY) and len(reads) == 1
    save(tmp_path, DAY, {"irritation": None, "note": "Wait"}, 1)
    assert day_marks(tmp_path, DAY)["checkout"] is True and len(reads) == 2


def test_today_is_not_over(tmp_path):
    """The trades table of today is of the last stop, and its check-out comes in the evening."""
    write(tmp_path, trades=())
    name = f"report_{DAY}.html"
    marks = report_days(tmp_path, [name], DAY)[name]
    assert marks["today"] and marks["checkout"] is None and marks["envs"][0]["trades"] is None
    save(tmp_path, DAY, {"irritation": 2, "note": None}, 1)
    assert day_marks(tmp_path, DAY, DAY)["checkout"] is True


# ---- the words of the row

ROW = piece("app.html", "const DAY_LEVEL =", "function drawReports(")
ROW_DOM = """
const text = (e) => typeof e === "string" ? e : (e.text ?? "") + e.kids.map(text).join("");
const el = (tag, cls = "", said = "") => ({cls, text: said, kids: [], attrs: {},
  append(...k) { this.kids.push(...k); }, setAttribute(k, v) { this.attrs[k] = v; },
  removeAttribute() {}, classList: {on: [], toggle(c, yes) { if (yes) this.on.push(c); }}});
document.querySelector = (s) => ({cloneNode: () => el("svg", s)});
const one = (x) => ({trades: 4, alerts: true, rules: "day", breaks: 0, level: null, env: "", ...x});
"""


def test_the_words_of_a_day():
    said = ran(
        """
        const row = (x, more) => text(dayMarks({envs: [one(x)], ...more}));
        return [row({breaks: 1, level: "pause"}), row({breaks: 2}, {today: true}), row({}),
          row({rules: "part"}), row({trades: 0}), row({alerts: false, rules: null}),
          row({rules: "none"}), row({trades: null}, {today: true}), text(dayMarks(undefined))];
        """,
        ROW_DOM,
        ROW,
    )
    assert [s.replace("\u00a0", " ") for s in said] == [
        "1 rule break",
        "2 rule breaks so far",
        "No rule breaks",
        "No rule breaks · rules on part of the day",
        "No trades",
        "Alerts did not run",
        "No rule was on",
        "No rule breaks so far",
        "",
    ]


def test_the_check_out_of_a_day_without_trades_is_not_asked_for():
    said = ran(
        """
        const link = (x, checkout) => {
          const a = checkoutLink("2026-12-02", {envs: [one(x)], checkout});
          return [text(a), a.attrs["aria-label"], a.classList.on.join()];
        };
        return [link({}, false), link({}, true), link({trades: 0}, false), link({trades: 0}, true)];
        """,
        ROW_DOM,
        ROW,
    )
    assert said == [
        ["Check-outNot filled in", "Check-out of 2026-12-02, not filled in", "is-empty"],
        ["Check-out✓ Saved", "Check-out of 2026-12-02, saved", ""],
        ["Check-out", "Check-out of 2026-12-02", "is-bare"],
        ["Check-out✓ Saved", "Check-out of 2026-12-02, saved", ""],
    ]
