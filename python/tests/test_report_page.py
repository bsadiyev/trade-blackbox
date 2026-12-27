"""D155: the script of the day report, run without a browser: the lines of the chart, their list."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from collections import Counter

import pytest
import test_env_accounts
from test_env_accounts import DAY, entry, live, rules, trade
from test_rebuild import fill, stop_order
from test_report_view import BOTH, LOSS, M, copied, report

from blackbox.dashboard import page
from blackbox.view import day_view

# what the script asks of a browser; an element keeps what is written into it
BROWSER = """
const made = {}, listeners = {}, none = () => {};
const el = id => made[id] ??= {
  id, dataset: {}, style: {setProperty: none}, innerHTML: "", textContent: "", clientWidth: WIDTH,
  offsetHeight: 40, focus: none, setAttribute: none, removeAttribute: none, addEventListener: none,
  classList: {toggle: none, add: none, remove: none, contains: () => false},
  querySelector: () => null, querySelectorAll: () => [], closest: () => null,
  getBoundingClientRect: () => ({left: 0, right: 0, top: 0, bottom: 0, width: 0, height: 0})};
const document = {
  getElementById: id => id === "choices" ? null : el(id),
  querySelector: s => /data-|pick/.test(s) ? null : el(s), querySelectorAll: () => [],
  documentElement: el("html"), body: el("body"), activeElement: null, hidden: false,
  addEventListener: (type, f) => (listeners[type] ??= []).push(f)};
const location = {hash: HASH, protocol: "file:", replace: none};
const history = {replaceState: none, pushState: none};
const localStorage = {getItem: () => null, setItem: none}, innerWidth = WIDTH;
const addEventListener = none, matchMedia = () => ({matches: false, addEventListener: none});
const scrollTo = none, getComputedStyle = () => ({position: "static"});
el("data").textContent = DATA;
// a press on the button of an account over the chart, or on "Add an account"
const press = what => {
  const is = what === "add" ? "[data-add]" : "[data-line]";
  const target = {closest: s => s === is ? target : null, dataset: {line: what}};
  listeners.click.forEach(f => f({target, preventDefault: none}));
};
"""


def script(html, out, width=1200, hash=""):
    """What `out`, a line for the page's own script, gives once the page has drawn itself."""
    node = shutil.which("node")
    if node is None:
        pytest.skip("no node to run the script with")
    data = re.search(r'<script id="data" type="application/json">(.*?)</script>', html, re.S)[1]
    own = re.findall(r"<script>(.*?)</script>", html, re.S)[-1]
    names = {"WIDTH": width, "HASH": hash, "DATA": data}
    text = "\n".join(f"const {k} = {json.dumps(v)};" for k, v in names.items()) + BROWSER + own
    text += f"\n{out}\nconsole.log(JSON.stringify(out));"
    done = subprocess.run(
        [node, "-"], input=text, capture_output=True, encoding="utf-8", timeout=30
    )
    assert done.returncode == 0, done.stderr
    parts = json.loads(done.stdout)
    assert not [x for x in parts if re.search(r"NaN|undefined|Infinity", x)]
    return parts


def run(html, *presses, width=1200, hash=""):
    """The card of the chart as the page writes it: at first and after each press."""
    out = "const out = [el('day').innerHTML];\n"
    out += f"for (const p of {json.dumps(presses)}) {{ press(p); out.push(el('day').innerHTML); }}"
    cards = [x.split("<h2>Kept</h2>")[0] for x in script(html, out, width, hash)]
    return cards if presses else cards[0]


def words(html, *ids, hash=""):
    """The text of these parts of the page, a tag as a line."""
    found = script(html, f"const out = {json.dumps(ids)}.map((x) => el(x).innerHTML);", hash=hash)
    return [[x for t in re.split(r"<[^>]+>", part) if (x := t.strip())] for part in found]


def named(card):
    """The accounts with a name at the end of their line, from the top down."""
    return re.findall(r'<text x="[\d.]+" y="[\d.]+" class="nm">([^<]+?) ?<', card)


def buttons(card):
    return re.findall(r'class="acc-chip is-on".*?<b>([^<]+)</b>(?:<small>([^<]+)</small>)?', card)


def listed(card):
    [box] = re.findall(r'<div class="choices" id="choices">(.*?)</div>', card, re.S)
    return re.findall(r"<b>([^<]+)</b><small>([^<]*)</small>", box)


@pytest.fixture
def five(tmp_path, monkeypatch):
    """Five accounts, 1111 to 5555: one entry copied to 3, 2 and 1, then one on 4, and the last one
    copied to 5, 3 and 1."""
    ids = [f"lv_{n}" for n in range(1, 6)]
    for n, i in enumerate(ids, 1):
        monkeypatch.setitem(test_env_accounts.NUMBERS, i, f"LV-9000{n}{n}{n}{n}")
    trades = [
        trade("lv_3", 1 * M, "a", -7.0),
        trade("lv_2", 1 * M + 900, "a", -6.0),
        trade("lv_1", 1 * M + 1800, "a", -5.0),
        trade("lv_4", 20 * M, "m", 9.0),
        trade("lv_5", 40 * M, "z", 3.0),
        trade("lv_3", 40 * M + 900, "z", 3.0),
        trade("lv_1", 40 * M + 1800, "z", 3.0),
    ]
    rows = sorted((r for t in trades for r in t), key=lambda r: r["recv_ms"])
    records = live(0, *rows, accounts=ids)
    html, v = report(tmp_path, records, rules(""))
    number = {a["short"][-1]: str(a["no"]) for a in v["accounts"]}
    return lambda *presses: run(html, *(number.get(p, p) for p in presses))


def test_the_chart_opens_with_the_first_and_the_last_account(five):
    """Of entries at one moment (5 s) the first by name counts, not the first that was filled."""
    card = five()
    assert buttons(card) == [("··1111", "first and last entry")] and named(card) == ["··1111"]
    assert "the other 4" in card


def test_a_line_is_added_and_taken_off(five):
    _, opened, added, less, back = five("add", "4", "1", "add")
    # from the lowest day up
    assert [n for n, _ in listed(opened)] == ["··2222", "··3333", "··5555", "··4444"]
    assert [n for n, _ in buttons(added)] == ["··1111", "··4444"] and "the other 3" in added
    assert 'class="choices"' not in added
    # the line that is left cannot be taken off; where the day began is marked in the list
    assert [n for n, _ in buttons(less)] == ["··4444"] and '<span class="acc-chip is-on">' in less
    assert listed(back)[0] == ("··1111", "first and last entry")


def test_four_lines_are_the_most(five):
    *_, full = five("2", "3", "4")
    assert len(buttons(full)) == 4 and "Up to 4 on the chart" in full and "data-add" not in full
    dashes = re.findall(r'class="path acc-line (l\d) end"', full)
    assert len(set(dashes)) == 4


def test_equal_lines_do_not_hide_each_other(tmp_path):
    records = live(0, *copied(1 * M, "a", -5.0, -5.0), accounts=BOTH)
    html, _ = report(tmp_path, records, rules(""))
    card = run(html)
    lines = re.findall(r'<path d="([^"]+)" class="path acc-line l\d end"><title>([^<]+)', card)
    assert len({d for d, _ in lines}) == 2
    assert [t for _, t in lines] == [
        "··1234: −$5.00, the same as ··4821",
        "··4821: −$5.00, the same as ··1234",
    ]


@pytest.mark.parametrize("width", [360, 1200])
def test_a_limit_before_the_first_entry_of_an_account(tmp_path, width):
    """The limit on rule breaks is of all accounts: here it came before this one was traded."""
    trades = [trade("lv_1", at * M, f"a{at}", 1.0) for at in (1, 20, 40)]
    trades.append(trade("lv_2", 90 * M, "b", 1.0))
    records = live(0, *(r for t in trades for r in t), accounts=BOTH)
    html, v = report(tmp_path, records, rules(LOSS.format(on="true")))
    late = v["accounts"][1]["chronology"]
    assert late["limit"]["time_ms"] < late["start_ms"]
    card = run(html, width=width, hash="#account-2")
    left = float(re.search(r'<line x1="([\d.]+)"', card)[1])
    assert min(float(x) for x in re.findall(r'<rect x="([\d.-]+)" y="[\d.]+" width', card)) >= left
    assert min(float(x) for x in re.findall(r'<circle cx="([\d.-]+)"', card)) > left
    assert re.search(r"min −\d+", card)


@pytest.mark.parametrize("width", [360, 1200])
def test_the_numbers_of_close_moments_stand_apart(tmp_path, width):
    _, v = report(
        tmp_path, live(0, *trade("lv_1", 1 * M, "a", -5.0), *trade("lv_1", 60 * M, "b", 2.0))
    )
    c = v["accounts"][0]["chronology"]
    [event] = c["events"][:1]
    c["events"] = [{**event, "time_ms": c["start_ms"] + s * 1000} for s in (0, 5, 20, 40, 3600)]
    card = run(page(v), width=width)
    balls = re.findall(r'<circle cx="([\d.]+)" cy="([\d.]+)" r="11"', card)
    at = [(float(x), float(y)) for x, y in balls]
    assert len(at) == 5
    for i, (x, y) in enumerate(at):
        assert all(abs(x - p) >= 23 or abs(y - q) >= 23 for p, q in at[:i])


def test_nobody_is_out_yet(tmp_path):
    entries = [entry(account, 60 + n, M + n, "a") for n, account in enumerate(BOTH)]
    html, _ = report(tmp_path, live(0, *entries, accounts=BOTH))
    card = run(html)
    assert "no account has a closed trade" in card and 'class="pick"' not in card


def day_result(v, hash=""):
    """The card "Day result": its large figure and its small line, each number beside its word."""
    [cards] = script(page(v), "const out = [el('kpis').innerHTML];", hash=hash)
    found = re.search(
        r'Day result</div><div class="v">(.*?)</div><div class="s">(.*?)</div>', cards
    )
    big, small = (re.sub(r"<[^>]+>", "", part) for part in found.groups())
    assert not re.search(r"\d (won|lost|scratch|trades)|grew ×", small)
    return big, small.replace("\u00a0", " ")


def test_the_day_result_begins_with_the_dollars():
    """In every case, as on the session screen (D184, D185): R stands in the small line."""
    bare = [  # no stop, so no R
        fill(1, 0, "f1", "buy", 1.0, 100.0, "long", 1.0, fee=0.0),
        fill(2, 60_000, "f2", "sell", 1.0, 98.0, "flat", 0.0, pnl=-2.0, fee=0.0),
    ]
    stopped = [
        stop_order(3, 120_000, "s1", "sell", 1.0, 99.0),
        fill(4, 120_000, "f3", "buy", 1.0, 100.0, "long", 1.0, fee=0.0),
    ]
    out = fill(7, 180_000, "f5", "sell", 1.0, 101.5, "flat", 0.0, pnl=1.5, fee=0.0)
    grown = [
        stop_order(5, 140_000, "s2", "sell", 3.0, 99.0),
        fill(6, 140_000, "f4", "buy", 3.0, 100.0, "long", 4.0, fee=0.0),
        fill(7, 180_000, "f5", "sell", 4.0, 101.0, "flat", 0.0, pnl=4.0, fee=0.0),
    ]

    def card(*records):
        return day_result(day_view(list(records), DAY))

    assert card(*bare) == ("−$2.00", "after fees · 0 won · 1 lost")
    assert card(*stopped, out) == ("+$1.50", "+1.50 R · after fees · 1 won · 0 lost")
    assert card(*stopped, *grown) == (
        "+$4.00",
        "+4.00 R of entry risk · risk grew ×4 · after fees · 1 won · 0 lost",
    )
    # a day that lost dollars with a plus in R: the large figure is the one that counts all trades
    assert card(*bare, *stopped, out) == (
        "−$0.50",
        "+1.50 R · after fees · 1 won · 1 lost · R over 1 of 2 trades",
    )


def test_the_day_result_of_one_account_of_several(tmp_path):
    records = live(0, *copied(1 * M, "a", -5.0, 4.0), accounts=BOTH)
    _, v = report(tmp_path, records, rules(""))
    for a, usd in zip(v["accounts"], ("−$5.00", "+$4.00"), strict=True):
        assert day_result(v, f"#account-{a['no']}")[0] == usd


def test_a_class_has_one_rule():
    """A new part of a page took a class in use, and its rule changed the clock in the header."""
    html = page({"day": DAY})
    style = re.sub(r"/\*.*?\*/", "", html.split("<style>")[1].split("</style>")[0], flags=re.S)
    style = re.sub(r"@media[^{]*\{(?:[^{}]*\{[^{}]*\})*[^{}]*\}", "", style)
    rules_of = Counter(
        s.strip() for group in re.findall(r"([^{}]+)\{[^{}]*\}", style) for s in group.split(",")
    )
    twice = {s for s, n in rules_of.items() if n > 1 and re.fullmatch(r"\.[a-z][\w-]*", s)}
    assert twice <= {".acc", ".acc-h", ".card"}  # the blocks of the accounts, written in two steps
