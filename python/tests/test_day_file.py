"""D198: one finished day as a file for the trader's own AI, from the report of that day."""

from __future__ import annotations

import csv
import io
import json
import re
import zipfile
from html import unescape
from pathlib import Path

import pytest
from test_env_accounts import DAY, NUMBERS, live, rules, sandbox
from test_own import own, recording, site_env  # noqa: F401
from test_page_scripts import ran
from test_report_view import BOTH, LOSS, TWO, M, copied, day, report

import blackbox
from blackbox.dashboard import page, report_html
from blackbox.day_file import DATA, _cell, day_zip, parts, report_views, site_text
from blackbox.rebuild import read_runs
from blackbox.site.web import DEMO, one_script, screen

NAMES = {"trades.csv", "days.csv", "alerts.csv", "rules.csv", "columns.md"}
NAME = f"report_{DAY}.html"


def rows_of(folder: Path) -> list[dict]:
    text = (folder / f"alerts_{DAY}.jsonl").read_text("utf-8")
    return [json.loads(line) for line in text.splitlines()]


def opened(data: bytes) -> dict[str, str]:
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        return {n: archive.read(n).decode("utf-8") for n in archive.namelist()}


def table(text: str) -> list[dict[str, str]]:
    return list(csv.DictReader(io.StringIO(text)))


def made(folder: Path, html: str, account: int | None, env: str = "Live"):
    name, data = day_zip(report_views(html), env, account, rows_of(folder))
    texts = opened(data)
    assert set(texts) == NAMES
    return name, texts


def test_the_file_has_the_numbers_of_the_report(tmp_path):
    html, v = report(tmp_path, TWO)
    name, texts = made(tmp_path, html, None)
    assert name == f"trading-day-{DAY}.zip"
    trades = table(texts["trades.csv"])
    assert [float(t["result_usd_net"]) for t in trades] == [
        t["result_usd_net"] for t in v["trades"]
    ]
    names = {a["no"]: a["name"] for a in v["accounts"]}
    assert [t["account"] for t in trades] == [names[t["account"]] for t in v["trades"]]
    totals = table(texts["days.csv"])
    assert [float(d["net_usd"]) for d in totals] == [a["summary"]["net_usd"] for a in v["accounts"]]
    assert [d["rule_breaks"] for d in totals] == [str(a["breaks"]) for a in v["accounts"]]
    assert totals[0]["daily_limit_reached"] and not totals[1]["daily_limit_reached"]
    alerts = table(texts["alerts.csv"])
    assert len(alerts) == len(v["alerts"]) > 0
    [text] = [p["text"] for p in parts(report_views(html), True) if p["account"] is None]
    assert text.startswith(f"4 trades on 2 accounts, {len(alerts)} alert")


def test_a_trade_closed_near_zero_is_neither_won_nor_lost(tmp_path):
    near = '[outcome]\nscratch_mode = "usd"\nusd_band = 1.0\n' + LOSS.format(on="false")
    records = day(copied(1 * M, "a", 0.5, -20.0), copied(30 * M, "b", 9.0, -0.5))
    html, v = report(tmp_path, records, rules(near))
    _, texts = made(tmp_path, html, None)
    totals = table(texts["days.csv"])
    kinds = [a["summary"]["outcomes"] for a in v["accounts"]]
    assert [k["scratch"] for k in kinds] == [1, 1]
    for d, k in zip(totals, kinds, strict=True):
        assert [int(d[c]) for c in ("won", "lost", "scratch")] == [k["win"], k["loss"], 1]
        assert int(d["trades_closed"]) == k["win"] + k["loss"] + k["scratch"]
    assert [t["outcome"] for t in table(texts["trades.csv"])] == [t["outcome"] for t in v["trades"]]


def test_no_file_has_the_number_or_the_id_of_an_account(tmp_path):
    html, v = report(tmp_path, TWO)
    for no in (None, *(a["no"] for a in v["accounts"])):
        name, texts = made(tmp_path, html, no)
        everything = name + "".join(texts.values())
        for secret in (*NUMBERS, *NUMBERS.values(), "lv_1", "lv_2"):
            assert str(secret) not in everything


def test_one_account_by_itself(tmp_path):
    html, v = report(tmp_path, TWO)
    one, two = v["accounts"]
    name, texts = made(tmp_path, html, two["no"])
    assert name == f"trading-day-{DAY}-{two['name'].split('··')[1]}.zip"
    assert {t["account"] for t in table(texts["trades.csv"])} == {two["name"]}
    assert [d["account"] for d in table(texts["days.csv"])] == [two["name"]]
    assert one["name"] not in texts["trades.csv"] + texts["days.csv"]
    for p in parts(report_views(html), True):  # the page says what is in the file
        if p["account"] is not None:
            _, own_texts = made(tmp_path, html, p["account"])
            n = len(table(own_texts["alerts.csv"]))
            assert f"{n or 'no'} alert" in p["text"] and p["text"].startswith("Only Live ··")


def test_a_limit_of_all_accounts_is_in_the_file_of_each(tmp_path):
    records = day(*(copied((1 + n) * M, f"t{n}", -20.0, 4.0) for n in range(4)))
    html, v = report(tmp_path, records, rules(LOSS.format(on="true").replace("max = 3", "max = 1")))
    shared = [a for a in v["alerts"] if (a["data"] or {}).get("count") == "breaks"]
    assert shared
    for a in v["accounts"]:
        _, texts = made(tmp_path, html, a["no"])
        said = [x for x in table(texts["alerts.csv"]) if x["account"] == "all accounts"]
        assert len(said) == len(shared)


def test_alerts_that_did_not_run_are_not_no_alerts(tmp_path):
    report(tmp_path, TWO)
    html = report_html(read_runs(tmp_path / f"events_{DAY}.jsonl"), tmp_path, DAY, None, None)
    views = report_views(html)
    _, data = day_zip(views, "Live", None, None)
    texts = opened(data)
    assert "did not run" in texts["alerts.csv"] and "not known" in texts["rules.csv"]
    assert {d["rule_breaks"] for d in table(texts["days.csv"])} == {"unknown"}
    said = parts(views, False)[0]["text"]
    assert "alerts unknown" in said and "your rules" not in said and "no alerts" not in said


def test_the_rules_are_those_of_the_day_with_their_changes():
    def rule(on, **params):
        both = {"enabled": on, "severity": "limit", "channels": ["sound"], **params}
        return {"template": "daily_limit", "params": both}

    lines = [
        {
            "type": "config",
            "rules": {
                "max_trades": rule(True, count="trades", max=6.0),
                "size_vs_base": {  # no usual risk is set: nothing to judge by
                    "template": "size_vs_base",
                    "params": {"enabled": True, "base_usd": 0.0, "k": 1.5},
                },
            },
        },
        {"type": "plan", "recv_ms": 1798055609000, "rules": {"max_trades": {"max": 4}}},
        {"type": "settings", "recv_ms": 1798059209000, "rules": {"max_trades": rule(False)}},
    ]
    view = {"day": DAY, "env": "Live", "alerts": [], "accounts": [{"no": 1}],
            "trades": [{"account": 1, "trade_no": 1}]}  # fmt: skip
    _, data = day_zip([view], "Live", 1, lines)
    first, planned, off = table(opened(data)["rules.csv"])
    assert first["what"] == "Daily limit" and first["settings"].endswith("Limit: 6")
    assert first["from_new_york"] == "" and "sound" not in str(first)
    assert "4" in planned["settings"] and planned["from_new_york"] == "2026-12-23 14:53:29"
    assert off["settings"] == "turned off" and off["from_new_york"] == "2026-12-23 15:53:29"


def test_a_cell_is_never_a_formula():
    assert _cell("=1+1") == "'=1+1" and _cell("@x") == "'@x" and _cell("-x") == "'-x"
    assert _cell(-20.5) == -20.5 and _cell("short") == "short" and _cell(3.0) == 3


def test_two_environments_are_two_files(tmp_path):
    records = [*sandbox(), *live(60 * M, accounts=BOTH)]
    last = records[-1]["recv_ms"]
    records += [r for r in day(copied(70 * M, "a", 5.0, 6.0)) if r["recv_ms"] > last]
    html, v = report(tmp_path, records)
    views = report_views(html)
    assert {x["env"] for x in views} == {"Sandbox", "Live"}
    names = [p["name"] for p in parts(views, True)]
    assert len(set(names)) == len(names) and f"trading-day-{DAY}-live.zip" in names
    _, texts = made(tmp_path, html, None, "Live")
    assert "Sandbox" not in texts["trades.csv"] + texts["days.csv"] + texts["alerts.csv"]


def test_what_the_report_does_not_have_gives_no_file(tmp_path):
    html, _ = report(tmp_path, TWO)
    views = report_views(html)
    assert day_zip(views, "Live", 99, []) is None and day_zip(views, "Sandbox", None, []) is None
    assert report_views("<p></p>") == [] == report_views(page({"day": DAY, "trades": []}))


# ---- the website


def test_the_report_of_a_trader_has_the_strip_and_the_file(own):  # noqa: F811
    a, folder = recording(own, "a@example.com")
    b, _ = recording(own, "b@example.com")
    html, v = report(folder, TWO)
    assert "askDay" not in html  # the website adds it, the file on the disk stays as it was
    r = a.get(f"/my/reports/{NAME}")
    shown = r.text
    assert shown.count('id="askDay"') == 1 and shown.count("/day.js") == 1
    assert shown.index('id="fact"') < shown.index('id="askDay"') < shown.index('id="accounts"')
    assert one_script(shown) in r.headers["content-security-policy"] and "__DAY" not in shown
    said = json.loads(re.search(r'id="askFiles" type="application/json">(.*?)</script>', shown)[1])
    assert [f["account"] for f in said] == [None, *(x["no"] for x in v["accounts"])]
    prompt = re.search(r'<pre id="askPrompt" hidden>(.*?)</pre>', shown, flags=re.S)[1]
    assert unescape(prompt) == site_text("day-prompt.txt")
    for f in said:
        where = {"env": f["env"], "account": "" if f["account"] is None else f["account"]}
        got = a.get(f"/my/reports/{NAME}/day.zip", params=where)
        assert got.status_code == 200 and got.headers["content-type"] == "application/zip"
        assert got.headers["cache-control"] == "no-store"
        assert f'filename="{f["name"]}"' in got.headers["content-disposition"]
        assert set(opened(got.content)) == NAMES  # data only, the prompt is on the page (D205)
        assert b.get(f"/my/reports/{NAME}/day.zip", params=where).status_code == 404
        a_guest = type(a)(own["app"], base_url=str(a.base_url))
        assert a_guest.get(f"/my/reports/{NAME}/day.zip", params=where).status_code == 404
    for bad in ("account=99", "account=x", "account=-1", "env=../", "account=1&env=Sandbox"):
        assert a.get(f"/my/reports/{NAME}/day.zip?{bad}").status_code == 404
    for name in ("alerts.toml", "..%2Falerts.toml", "report_2026-01-01.html"):
        assert a.get(f"/my/reports/{name}/day.zip?env=Live").status_code == 404


def test_a_day_without_a_trade_and_the_demo_have_no_strip(own):  # noqa: F811
    a, folder = recording(own, "a@example.com")
    (folder / NAME).write_text(page({"day": DAY, "trades": [], "accounts": []}), "utf-8")
    assert "askDay" not in a.get(f"/my/reports/{NAME}").text
    assert "askDay" not in page({"day": DAY}) and 'id="askDay"' not in screen("", DEMO)[0]


# ---- the script of the strip

FILES = [
    {"env": "Live", "account": None, "name": "all.zip", "text": "both"},
    {"env": "Live", "account": 1, "name": "one.zip", "text": "only one"},
]
STRIP = (Path(blackbox.__file__).parent / "web/site/day.js").read_text("utf-8")
START = f"""
let view = {{env: "Live"}}, one = null, env = null, drawn = 0, answer = {{ok: true, blob: async () => "zip"}};
const asked = [], $ = document.getElementById;
const fetch = async (to) => {{ asked.push(to); if (!answer) throw new Error("offline"); return answer; }};
URL.createObjectURL = () => "blob:1"; URL.revokeObjectURL = () => {{}};
let refuse = false, selected = 0;
Object.defineProperty(globalThis, "navigator", {{configurable: true, value: {{clipboard: {{writeText: async () => {{ if (refuse) throw new Error("no"); }}}}}}}});
const getSelection = () => ({{selectAllChildren() {{ selected++; }}}});
window.render = () => {{ drawn++; }};
$("askFiles").textContent = {json.dumps(json.dumps(FILES))};
$("askDay").dataset.from = "r.html/day.zip";
$("askSay").parentElement = new El();
const now = () => [$("askSay").textContent, $("askGet").classList.contains("is-next"), $("askCopy").classList.contains("is-next")];
"""  # noqa: E501


def test_the_steps_go_on_and_a_new_drawing_keeps_them():
    first, after, kept, other = ran(
        "const a = now(); await $('askGet').click(); const b = now(); env = 'Live';"
        "window.render(); const c = now(); one = 1; window.render();"
        "return [a, b, c, [...now(), $('askDayP').textContent]];",
        START,
        STRIP,
    )
    assert first == ["", True, False]
    said = "Downloading all.zip. Next: copy the prompt, or write your own."
    assert after == [said, False, True] == kept
    assert other == ["", True, False, "only one"]


def test_a_prompt_copied_first_still_asks_for_the_file():
    first, then = ran(
        "await $('askCopy').click(); const a = now(); await $('askGet').click();"
        "await $('askCopy').click(); return [a, now()];",
        START,
        STRIP,
    )
    assert first == ["Copied. Next: download this day.", True, False]
    assert then == ["Copied. Paste it into your AI together with the file.", False, False]


@pytest.mark.parametrize("answer", ["null", "{ok: false}"])
def test_a_file_that_does_not_come_is_said(answer):
    said, asked = ran(
        f"answer = {answer}; await $('askGet').click(); return [now(), asked];", START, STRIP
    )
    assert said == ["The file did not come. Reload the page and try again.", True, False]
    assert asked == ["r.html/day.zip?env=Live&account="]


def test_a_refused_copy_opens_the_prompt():
    said, hidden, selected = ran(
        "refuse = true; await $('askCopy').click();"
        "return [now()[0], $('askPrompt').hidden, selected];",
        START,
        STRIP,
    )
    assert "press Ctrl+C" in said and not hidden and selected == 1


def test_the_report_embeds_its_day_where_the_file_looks_for_it():
    assert DATA.search(page({"day": DAY}))


def test_the_prompt_of_a_day_names_only_what_the_file_has():
    """D201, D205: the files it speaks of are there, and it asks for few numbers."""
    prompt = site_text("day-prompt.txt")
    assert set(re.findall(r"\b[a-z]+\.(?:csv|md|txt)\b", prompt)) <= NAMES
    assert "At most two numbers in a paragraph" in prompt and "without its number" in prompt
    assert "do not retell" in prompt and "No trade ideas" in prompt
    assert prompt != site_text("ask-prompt.txt")
