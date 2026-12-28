"""What the scripts of the pages do when an answer is late, refused or missing. They run in node
with `fake_browser.js` around them."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

import blackbox
from blackbox.alerts import parse
from blackbox.alerts.editor import form_data, page_state
from blackbox.alerts.first import none as no_rules
from blackbox.breaks import works

WEB = Path(blackbox.__file__).parent / "web"
BROWSER = Path(__file__).with_name("fake_browser.js").read_text("utf-8")


def ran(test: str, *scripts: str):
    """What `test`, the body of an async function, gives back with the scripts loaded before it."""
    node = shutil.which("node")
    if node is None:
        pytest.skip("no node to run the script with")
    end = ".then((x) => process.stdout.write(JSON.stringify(x), () => process.exit(0)));"
    text = "\n".join([BROWSER, *scripts, f"(async () => {{\n{test}\n}})(){end}"])
    done = subprocess.run(
        [node, "-"], input=text, capture_output=True, encoding="utf-8", timeout=30
    )
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


# ---- the session screen


def function(head: str) -> str:
    """One function of the session screen's script."""
    text = (WEB / "session.html").read_text("utf-8")
    start = text.index(f"\n{head}")
    return text[start : text.index("\n}\n", start) + 3]


def piece(name: str, start: str, end: str) -> str:
    """The lines of a page's script from `start` up to `end`."""
    text = (WEB / name).read_text("utf-8")
    at = text.index(start)
    return text[at : text.index(end, at)]


WIRE = (WEB / "wire.js").read_text("utf-8")
BEHIND = piece("session.html", 'let lost = "";', "// ---- casing: REC") + piece(
    "session.html", "const put =", "const block ="
)

SESSION = """
const $ = document.getElementById, ASSETS = "/a/", embedded = null;
const day = {day: "2026-12-02", sound: {page: true}};
let view = null, received = 0, sounds = null, soundsAsked = false, answer = null, timers = [];
const setTimeout = (work, ms) => timers.push([work, ms]);
const keepMute = () => {}, offerPlan = () => false, soundBar = () => {}, busy = () => {};
const label = () => $("rec").querySelector(".rec-label");
const render = () => { label().textContent = "REC"; };
const fetch = async () => answer;
"""


def test_the_session_screen_never_shows_old_numbers_as_live():
    """An answer that is no view: a refusal, or an error of the server in front of the website."""
    test = """
    const out = [], good = [200, day];
    for (const [status, body] of [good, [502, "<html>"], good, [404, {}], good, [500, {}]]) {
      answer = answered(status, body); timers = [];
      await poll();
      out.push([status, label().textContent, timers.length]);
    }
    answer = answered(200, day); await poll();
    answer = answered(401, {error: "Sign in first."}); timers = [];
    await poll();
    return [out, location.went, timers.length];
    """
    seen, went, more = ran(
        SESSION + "const elapsed = () => 0, clockAt = String, signal = () => {};\n" + BEHIND
        + function("function sound(") + function("async function poll(") + test
    )  # fmt: skip
    lost = "NO LINK"
    assert seen == [
        *([200, "REC", 1], [502, lost, 1], [200, "REC", 1]),
        *([404, lost, 1], [200, "REC", 1], [500, lost, 1]),
    ]
    assert (went, more) == (
        "/signin",
        0,
    )  # the session has ended: as on a reload, and no more questions


def test_old_figures_say_how_old_they_are_and_never_in_order():
    """The recorder writes nothing new, does not run, or the page gets no answer (D170)."""
    test = """
    const calm = {level: "ok", label: "Process mode · calm", phrase: "In order",
      sub: ["No alert is active."]};
    const naked = {level: "violation", label: "Rule break · no stop",
      phrase: "No stop. Set it now.", sub: []};
    const out = [];
    const seen = () => {
      const rec = $("rec"), strip = $("strip"), text = strip.hidden ? "" : strip.innerHTML;
      out.push([label().textContent, rec.classList.contains("is-gap"),
        rec.classList.contains("is-off"),
        /<b>([^<]*)/.exec(text)?.[1] ?? "", unsure(view.session.signal).phrase]);
    };
    for (const [status, body, age] of [[503, {recording: true}, 0], [503, {recording: false}, 0],
      [502, "<html>", 0], [502, "<html>", 11]]) {
      answer = answered(200, {...day, now_ms: 0, session: {signal: calm, process_mode: true}});
        await poll();
      received -= age * 1000;
      answer = answered(status, body); await poll();
      seen();
    }
    view.session.signal = naked; seen();
    view.session.signal = {...calm, day_closed: true, phrase: "Day ended"}; seen();
    answer = answered(200, {...day, now_ms: 0, session: {signal: calm}}); await poll();
    out.push(unsure(view.session.signal).phrase);
    return out;
    """
    start = 'location.pathname = "/my/dashboard/";\n'
    start += 'const clockAt = () => "14:32:10", signal = () => {};\n'
    # the strip keeps its markup, which the shared stand-in throws away
    start += 'Object.defineProperty($("strip"), "innerHTML", {writable: true, value: ""});\n'
    parts = function("function sound(") + function("async function poll(")
    elapsed = "const elapsed = () => (Date.now() - received) / 1000;\n"
    got = ran(
        SESSION.replace("const fetch", elapsed + "const fetch") + start + BEHIND + parts + test
    )
    since, so_far = " · the figures are from ", "Your day so far"
    assert got == [
        ["REC", True, False, "The screen is behind" + since, so_far],
        ["OFF", False, True, "Not recording" + since, so_far],
        ["NO LINK", False, True, "", "In order"],  # one missed answer: the lamp only
        ["NO LINK", False, True, "No connection" + since, so_far],
        ["NO LINK", False, True, "No connection" + since, "No stop. Set it now."],
        ["NO LINK", False, True, "No connection" + since, "Day ended"],
        "In order",
    ]


NO_SESSION = piece("session.html", "const toStart", "// ---- casing: REC") + piece(
    "session.html", "const lateAdvice", "function trades()"
)


def test_the_advice_names_the_button_the_plan_page_has():
    """TB-55, D166, D187: while no session was started that button is "Start session", also after
    an entry without a plan; with the session on or the day ended there is none."""
    test = """
    const day = {on: false, closed: false, planned: false, entered: false, markets: []};
    const p = (x) => ({...day, ...x});
    const off = [p(), p({entered: true}), p({entered: true, planned: true})];
    const none = [p({on: true, markets: ["a:A"]}), p({on: true}), p({closed: true}), null];
    return [...off.map((x) => [noSession(x), lateAdvice(x)]), ...none.map((x) => [lateAdvice(x)])];
    """
    rows = ran(NO_SESSION + test)
    for texts in rows[:3]:
        assert all(">Start session</a>" in x and "Save the plan" not in x for x in texts)
        assert "No session started" in texts[0]
    assert "Start session</a> turns the prices of your markets on." in rows[1][0]
    assert [x for (x,) in rows[3:]] == [
        " The session is on now: the prices of its markets are recorded.",
        *[""] * 3,
    ]


PLAN_BAR = """
const esc = (x) => x, LIMIT = "", failed = "", at = "numbers", busy = false, sure = "";
const symbol = (m) => m, some = (n) => `${n} numbers`, wrongRow = () => null, demo = () => false;
let site = true, draft = {markets: []}, plan = null, rows = [];
const own = () => site, program = () => !site, closed = () => false, locked = () => true;
const planned = () => plan.saved_ms != null, entered = () => plan.entered, none = () => false;
const live = () => plan.recording || (own() && entered() && !planned());
const numbers = () => rows, short = () => own() && !rows.length, whose = () => "your rules";
const changes = () => 0, count = () => 0, ending = () => [], endKey = () => "";
const bar = (more) => { plan = {saved_ms: null, entered: false, recording: false, ...more};
  return barText(); };
const pressed = (html) => [...html.matchAll(/data-do="(\\w+)"[^>]*>([^<]+)/g)].map((m) => m[2]);
""" + piece("plan.html", "const starts =", "// ---- drawing. While the trader types")


def test_the_plan_page_has_one_name_for_the_start_of_the_session():
    """D187: "Start session" starts it, before the first entry and after one without a plan."""
    test = """
    rows = [1];
    const site1 = [bar({}), bar({entered: true}), bar({entered: true, recording: true})];
    rows = []; const empty = [bar({}), bar({entered: true})];
    site = false; rows = [1]; const pc = [bar({}), bar({recording: true})];
    return [site1.map(pressed), empty, empty.map(pressed), pc.map(pressed)];
    """
    site, none, buttons, pc = ran(PLAN_BAR + test)
    assert site == [["No session today", "Start session"], ["Start session"], ["Save the plan"]]
    assert buttons == [["No session today", "Start session"], ["Start session"]]
    says = "Start session turns on the prices of the markets you choose."
    assert all("Your account is recorded already" in x and says in x for x in none)
    assert pc == [["No session today", "Start recording"], ["Save the plan"]]


def test_the_plan_says_from_which_risk_the_alert_comes():
    """TB-56, D171: the sum first, beside the number typed, and only where there is one."""
    status = piece("plan.html", "const whose =", "// ---- the clock") + piece(
        "plan.html", "const isOff", "const unit ="
    )
    status += piece("plan.html", "const against", "const startAt") + piece(
        "plan.html", "function status(row)", "const wrongRow"
    )
    test = """
    const {number, duration, badNumber, riskAlert} = TbRules, startAt = () => null;
    let lock = true, ended = false, entered = false;
    const locked = () => lock, closed = () => ended;
    const who = () => entered ? "today's plan" : "your rule";
    const draft = {v: {}};
    const said = (v, more = {}, rule = 100) => {
      draft.v.b = v;
      const input = {id: "b", off: 0, prefix: "$", unit: "", tighter: "lower", min: 0, max: null,
        ceiling: rule, setting: rule};
      return status({key: "base", k: 1.5, quiet: false, inputs: [input], ...more}).text;
    };
    const out = [said(100), said(80), said(80, {quiet: true}), said(120), said("x"),
      said(0, {}, 0), said(40, {}, 0), said(1000, {}, 1000), said(33.4, {}, 33.4)];
    lock = false; out.push(said(120));
    lock = true; entered = true; out.push(said(80));
    ended = true; out.push(said(120));
    return out;
    """
    got = ran(status + test, (WEB / "rules.js").read_text("utf-8"))
    assert [x.replace("\u00a0", " ") for x in got] == [
        "Alert above $150 · as in your rules",
        "Alert above $120 · stricter than your rule, $100",
        "Note above $120 · stricter than your rule, $100",
        "Looser than your rule, $100.",  # refused: no alert would come from it
        got[4],  # what is wrong with the number, in the words of the Rules page
        "No number in your rules: you can set one for today",
        "Alert above $60 · for today only: your rules have no number here",
        "Alert above $1 500 · as in your rules",
        "Alert above $50.1 · as in your rules",
        "Alert above $180 · looser than your rule, $100. The day report will say so.",
        "Alert above $120 · stricter than today's plan, $100",
        "Alert above $180 · looser than today's plan, $100.",
    ]
    assert "above $" not in got[4]


def test_yesterdays_plan_is_said_to_have_ended():
    """D166: a plan saved in the trader's evening is for the day that ends in their morning."""
    test = """
    const at = Date.UTC(2026, 11, 26, 5);
    const p = (before, planned) => noSession({planned, entered: false, before, day_start_ms: at});
    return [new Date(at).toLocaleTimeString("en-GB", {hour: "2-digit", minute: "2-digit"}),
      p({plan: true, session: true}, false), p({plan: true, session: false}, false),
      p({plan: true, session: true}, true), p({plan: false, session: false}, false)];
    """
    at, both, plan, planned, none = ran(NO_SESSION + test)
    assert f'began at <span class="m">{at}</span> your time' in both
    assert "Yesterday's plan and session ended with the old one." in both
    assert "Yesterday's plan ended with the old one." in plan
    assert "No session started" in planned and "No session started" in none


def test_the_plan_page_says_until_when_a_plan_holds():
    test = """
    const NEW_YORK = "America/New_York";
    const clock = (ms, timeZone) => new Date(ms).toLocaleTimeString("en-GB",
      {hour: "2-digit", minute: "2-digit", timeZone});
    const ny = (ms) => `${clock(ms, NEW_YORK)} NY`, mine = (ms) => clock(ms, "Asia/Tashkent");
    const t = (h, m) => Date.UTC(2026, 11, 25, h + 5, m);
    let plan = null, said = "", ended = false;
    const live = () => true, over = () => false, none = () => false, demo = () => false;
    const closed = () => ended, planned = () => plan.saved_ms != null, entered = () => plan.entered;
    let small = false; const short = () => small;
    const say = (first, last, entry) => {
      plan = {first_saved_ms: first, saved_ms: last, entered: entry != null, first_entry_ms: entry,
        next_start_ms: Date.UTC(2026, 11, 26, 5), rows: []};
      return phrase() + until() + toScreen();
    };
    const out = [say(null, null, null), say(t(13, 41), t(13, 41), null),
      say(t(2, 50), t(2, 50), t(2, 47)), say(t(9, 0), t(11, 0), t(10, 0)),
      say(null, null, t(10, 0))];
    small = true; out.push(say(null, null, null), say(null, null, t(10, 0))); small = false;
    ended = true;
    return [...out, until()];
    """
    body = piece("plan.html", "const savedAt", "// ---- the bar at the lower edge")
    free, saved, late, changed, without, small, traded, ended = ran(body + test)
    assert "<b>No plan yet today.</b>" in free and "A plan saved now ends with" in free
    assert "to-screen" not in free + without + ended and saved.endswith("screen</a></span>")
    assert "<b>Plan saved at 13:41 NY.</b>" in saved
    assert "This plan ends with the trading day," in saved and "at 10:00 your time." in saved
    assert '<span class="m">2026-12-26</span> at 10:00' in saved  # dates look alike everywhere
    # no rule has a number for the plan: there is nothing to confirm (D187)
    assert "so there are no numbers to confirm" in small and "No plan yet" not in small
    assert "so there are no numbers to confirm" in traded and "without a plan" not in traded
    assert "A position held past it" in free and "A position held past it" not in small
    assert "<b>First entry at 02:47 NY, plan saved at 02:50 NY.</b>" in late
    assert "Plan saved at 09:00 NY, first entry at 10:00 NY, last changed at 11:00 NY" in changed
    assert "First entry at 10:00 NY, without a plan." in without
    assert ended == ""


def test_the_sounds_are_asked_for_again_when_they_did_not_come():
    test = """
    view = day;
    const asked = () => document.head.children.length;
    sound(); sound();
    const first = asked(), script = document.head.children[0];
    script.onerror();
    sound();
    const soon = asked();
    for (const [work] of timers) work();
    sound();
    return [first, script.removed, soon, asked()];
    """
    assert ran(SESSION + function("function sound(") + test) == [1, True, 1, 2]


STORE = """
const kept = {}, sessionStorage = {getItem: (k) => kept[k] ?? null,
  setItem: (k, v) => { kept[k] = String(v); }, removeItem: (k) => { delete kept[k]; }};
"""


def test_a_plan_that_does_not_load_does_not_hold_the_session_screen():
    """It sent the trader to the plan page at every look, for as long as the plan did not load."""
    test = """
    const out = [], first = (d) => answered(200, {...day, day: d, own: true, plan_first: true});
    for (const d of ["2026-12-02", "2026-12-02", "2026-12-03"]) {
      answer = first(d); location.went = null; await poll();
      out.push(location.went);
    }
    return out;
    """
    start = SESSION.replace(", offerPlan = () => false", "")
    start += "const clockAt = String, signal = () => {};\n" + STORE
    body = BEHIND + function("function sound(") + function("function offerPlan(")
    seen = ran(start + body + function("async function poll(") + test)
    assert seen == ["../plan/", None, "../plan/"]


@pytest.mark.parametrize("ahead", [-90, 0, 90])
def test_a_plan_page_left_open_goes_on_to_the_new_day(ahead):
    """`ahead`: the seconds this device's clock is ahead of the server's. The page asked once, a
    moment too early, and stayed on the day before."""
    test = """
    const $ = document.getElementById;
    const END = Date.UTC(2026, 11, 26, 5), NEW_YORK = "America/New_York";
    let server = END - 3000, busy = false, said = "", failed = "", skew = 0, plan = null;
    let base = null, asked = 0, down = true, steps = 0;
    Date.now = () => server + AHEAD * 1000;
    Object.defineProperty(globalThis, "performance", {value: {now: () => steps}});
    const clock = () => "", demo = () => false;
    const load = () => {  // what the page takes from an answer
      asked++;
      if (down && plan) return;
      plan = {now_ms: server, next_start_ms: server < END ? END : END + 86400000};
      took();
    };
    load();
    asked = 0;
    const early = [];
    for (; steps < 20000; steps += 1000, server += 1000) {
      if (steps === 10000) down = false;  // no answer for the first seconds of the new day
      tick();
      if (server < END) early.push(asked);
    }
    return [early, asked, plan.next_start_ms - END];
    """.replace("AHEAD", str(ahead))
    skew = piece("plan.html", "  if (plan.now_ms) skew", "  base = offered();")
    body = f"const took = () => {{\n{skew}\n}};\n"
    body += piece("plan.html", "let turned = ", "setInterval(tick, 1000);")
    assert ran(body + test) == [[0, 0, 0], 3, 86400000]


OVERVIEW = """
const $ = document.getElementById, day = [];
const el = (tag, cls, text) => { const e = new El(tag); e.className = cls;
  if (text) e.append(text); return e; };
const NY_HM = {format: () => "10:00"}, dayTitle = () => {}, drawLevels = () => [];
let count = 14, state = {site: {}};
const rulesPage = {data: () => ({}), count: () => count};
"""


def test_the_overview_says_none_only_of_alerts_that_ran():
    test = """
    const out = [], t = {session: {}, levels: {}, alerts: 0};
    for (const [ran, n] of [[true, 14], [false, 14], [false, 0]]) {
      count = n;
      drawToday({...t, alerts_ran: ran}, false);
      const kids = $("todayList").children, at = kids.findIndex((x) => x.textContent === "Alerts");
      out.push(at < 0 ? null : kids[at + 1].textContent);
    }
    return out;
    """
    body = piece("app.html", "function drawToday(", '$("replayBtn")')
    assert ran(OVERVIEW + body + test) == ["None", "Did not run today", None]


def test_the_overview_says_that_the_rules_are_not_chosen_yet():
    test = """
    const t = {session: {}, levels: {}, alerts: 0}, out = [];
    for (const choose of [true, false]) {
      state = {site: {choose}}; drawToday(t, false);
      const kids = $("todayList").children, at = kids.findIndex((x) => x.textContent === "Rules");
      out.push(at < 0 ? null : [kids[at + 1].textContent, kids[at + 1].children[0].href]);
    }
    return out;
    """
    body = piece("app.html", "function drawToday(", '$("replayBtn")')
    assert ran(OVERVIEW + body + test) == [["Not chosen yet · choose", "#rules"], None]


def test_the_guide_opens_on_the_steps_until_the_first_question_has_its_answer():
    """A trader who traded before the answer is led to the choice, not to the trading day (D196)."""
    test = """
    const out = [];
    for (const [where, key, more] of [
      ["own", true, {traded: false}], ["own", true, {traded: true, first_rules: true}],
      ["own", true, {traded: true}], ["own", false, {traded: true, exists: true}],
      ["pc", true, {traded: true, first_rules: true}], ["pc", true, {traded: true}],
      ["demo", true, {traded: true}],
    ]) {
      document.body = {dataset: {where}};
      state = where === "pc" ? {} : {site: {own: where === "own", key}};
      rules = {first_rules: false, exists: false, ...more};
      out.push(guideOpens());
    }
    rules = null;
    return [out, guideOpens()];
    """
    before = "let state = null, rules = null;\nconst rulesPage = {data: () => rules};\n"
    body = piece("app.html", "function rulesChosen()", "const guideMenu")
    assert ran(test, before, body) == [
        ["start", "start", "day", "day", "start", "day", "start"],
        "start",
    ]


def test_the_guide_tells_the_mode_of_today_from_the_one_of_tomorrow():
    test = """
    const said = (now, saved) => ["flexible", "steady"].map(
      (id) => modeTag({mode: {id: now}, saved_mode: saved}, id));
    return [said("flexible", "flexible"), said("steady", "steady"), said("steady", "flexible")];
    """
    body = piece("app.html", "function rulesChosen()", "const guideMenu")
    assert ran(test, body) == [["Now", ""], ["", "Now"], ["From tomorrow", "Until tomorrow"]]


def test_the_overview_leads_to_the_sign_in_and_keeps_what_was_typed():
    test = """
    globalThis.fetch = async () => answered(401, {error: "Sign in first."});
    const out = [];
    for (const typed of [true, false]) {
      rules = typed; await refresh();
      out.push([location.went ?? null, $("recText").textContent, loaded]);
    }
    return [out, $("recInfo").textContent];
    """
    start = """
    const $ = document.getElementById, TbWire = {LOST: "NO LINK"};
    let rules = false, loaded = false, leaving = false, reportsShown = true;
    const rulesDirty = () => rules, notifyDirty = () => false, runTape = () => {};
    """
    body = piece("app.html", "function noAnswer(", "async function saveBlock(")
    out, said = ran(start + body + test)
    assert out == [[None, "NO LINK", True], ["/signin", "NO LINK", False]]
    assert said.startswith("You are signed out.")


# ---- the website's Settings

SITE = """
document.body.dataset.page = "app";
const me = (...names) => ({email: "t@example.com", second_step: false, deletion_ms: null,
  sessions: names.map((n, i) => ({id: "id" + n, device: n, this: i === 0, seen_ms: 0}))});
const posts = [];
let onPost = null, onMe = async () => answered(200, me("PC", "Phone", "Tablet"));
const fetch = async (path, o) => {
  if (o.method === "POST") { posts.push(path); return onPost(); }
  return path === "/api/me" ? onMe() : answered(200, {allowed: []});
};
const $ = document.getElementById;
$("notice").dataset.notice = "1";
const devices = () => $("devices").children.map((li) => li.children[0].textContent);
const button = (n) => $("devices").children[n].children[2];
"""


KEY = SITE.replace(": answered(200, {allowed: []})", ": onKey()")
KEY += """
const keys = [], onKey = () => { const a = later(); keys.push(a); return a; };
const state = (second) => ({allowed: ["sandbox", "live"], second_step: second, key: null});
"""


def test_signing_a_device_out_says_when_it_did_not_work():
    test = """
    await wait(20);
    const out = [], before = devices();
    for (const no of [answered(502, "<html>", "text/html"), answered(429, {error: "Too many."})]) {
      onPost = async () => no;
      for (const b of [button(1), $("others")]) {
        await b.click();
        out.push([$("devMsg").textContent, !!b.disabled]);
      }
    }
    let answer; onPost = () => answer = later();
    const b = button(1), first = b.click();
    b.click();  // a second click while the first is on its way
    onMe = async () => answered(200, me("PC", "Tablet"));
    await wait(5);
    const sent = posts.length;
    answer.come(answered(200, {ok: true}));
    await first;
    return [before, out, sent, $("devMsg").textContent, devices()];
    """
    before, refused, sent, said, after = ran(test, SITE, (WEB / "site/site.js").read_text("utf-8"))
    assert before == ["PC (this device)", "Phone", "Tablet"]
    lost = "The site does not answer. Check the connection and try again."
    assert refused == [[lost, False]] * 2 + [["Too many.", False]] * 2
    assert sent == 5  # the four refused ones and one more
    assert (said, after) == ("", ["PC (this device)", "Tablet"])


def test_what_cannot_be_taken_back_can_be_cancelled():
    test = """
    await wait(20);
    const out = [];
    for (const [ask, sure, no, said] of [["keyDrop", "keyDropSure", "keyDropNo", "dropMsg"],
                                         ["delAsk", "delSure", "delNo", "delMsg"]]) {
      $(sure).hidden = $(no).hidden = true;  // as in the page
      await $(ask).click();
      out.push([$(ask).hidden, $(sure).hidden, $(no).hidden, !!$(said).textContent]);
      await $(no).click();
      out.push([$(ask).hidden, $(sure).hidden, $(no).hidden, !!$(said).textContent]);
    }
    return [out, posts.length];
    """
    out, sent = ran(test, SITE, (WEB / "site/site.js").read_text("utf-8"))
    assert out == [[True, False, False, True], [False, True, True, False]] * 2
    assert sent == 0


def test_an_old_list_of_devices_does_not_replace_a_newer_one():
    test = """
    await wait(20);
    const asked = [];
    onPost = async () => answered(200, {ok: true});
    onMe = () => { const a = later(); asked.push(a); return a; };
    const phone = button(1).click(), tablet = button(2).click();
    await wait(5);
    asked[1].come(answered(200, me("PC")));
    await wait(5);
    asked[0].come(answered(200, me("PC", "Tablet")));
    await Promise.all([phone, tablet, wait(5)]);
    return devices();
    """
    got = ran(test, SITE, (WEB / "site/site.js").read_text("utf-8"))
    assert got == ["PC (this device)"]


def test_an_old_state_of_the_key_does_not_replace_a_newer_one():
    """The second step was turned on while the page still asked: a live key can be connected."""
    test = """
    await wait(20);
    $("keyEnv2").value = "live";
    onPost = async () => answered(200, {ok: true, recovery: []});
    $("secondEnable").disabled = false;
    await $("secondEnable").click();
    await wait(5);
    keys[1].come(answered(200, state(true)));
    await wait(5);
    const now = $("liveNeeds").hidden;
    keys[0].come(answered(200, state(false)));
    await wait(5);
    const late = $("liveNeeds").hidden;
    for (const n of [2, 3]) { $("secondEnable").disabled = false; await $("secondEnable").click(); }
    keys[3].come(answered(502, "<html>", "text/html"));  // no answer to the later question
    await wait(5);
    keys[2].come(answered(200, state(false)));
    await wait(5);
    return [keys.length, now, late, $("liveNeeds").hidden];
    """
    assert ran(test, KEY, (WEB / "site/site.js").read_text("utf-8")) == [4, True, True, False]


def test_the_lamp_of_the_settings_stays_true():
    """It was read once: REC stood there for hours after the recording had stopped (D170)."""
    test = """
    const key = (rec) => answered(200, {...state(true), key: {env: "live", masked: "x",
      added_ms: 0, recording: rec}});
    const seen = () => [$("rec").querySelector(".rec-label").textContent,
      $("keyRec").textContent.slice(0, 24)];
    keys[0].come(answered(502, "<html>", "text/html")); await wait(20);
    const out = [[$("keyFail").hidden, ...seen()]];
    for (const a of [key({state: "running"}), key({state: "failed"}), answered(502, "<html>",
      "text/html"), key(null)]) {
      every(); await wait(5); keys.at(-1).come(a); await wait(20);
      out.push([$("keyFail").hidden, ...seen()]);
    }
    return out;
    """
    clock = (
        "let every = null; const setInterval = (work, ms) => { if (ms === 10000) every = work; };\n"
    )
    sounds = '$("soundCard");\ndocument.querySelector = () => ({src: "/site.js"});\n'
    got = ran(test, clock + KEY + sounds, (WEB / "site/site.js").read_text("utf-8"))
    assert got == [
        [False, "NO LINK", "Recording: no connection"],
        [True, "REC", "Recording: on, around th"],
        [True, "OFF", "Recording stopped: the k"],
        [True, "NO LINK", "Recording: no connection"],
        [True, "OFF", "Recording: its state is "],
    ]


def test_the_settings_ask_again_while_the_key_is_not_known():
    """The first answer did not come: the page asks by itself, and not in a hidden tab."""
    test = """
    keys[0].come(answered(502, "<html>", "text/html")); await wait(20);
    const out = [keys.length];
    document.hidden = true; every(); await wait(5); out.push(keys.length);
    document.hidden = false; every(); await wait(5); out.push(keys.length);
    keys.at(-1).come(state(false).key === null ? answered(200, state(false)) : null);
    await wait(20);
    every(); await wait(5);
    return [...out, keys.length, $("keyFail").hidden, $("keyForm").hidden];
    """
    clock = (
        "let every = null; const setInterval = (work, ms) => { if (ms === 10000) every = work; };\n"
    )
    got = ran(test, clock + KEY, (WEB / "site/site.js").read_text("utf-8"))
    assert got == [1, 1, 2, 2, True, False]  # without a key there is nothing more to ask


# ---- what the pages ask their server (D170)


def test_a_save_that_failed_always_has_words():
    test = """
    const out = [];
    for (const a of [answered(200, {ok: true, at_ms: 5}), answered(200, {ok: false,
      message: "Refused."}),
      answered(400, {ok: false, message: "Too loose.", key_refused: true}), answered(503,
        {error: "Busy."}),
      answered(401, {error: "Sign in first."}), answered(502, "<html>"), null]) {
      globalThis.fetch = async () => { if (!a) throw new Error("gone"); return a; };
      out.push(await TbWire.post("x", {}));
    }
    return out;
    """
    got = ran(test, 'location.pathname = "/my/plan/";', WIRE)
    lost = {"ok": False, "message": "The website does not answer. Try again."}
    assert got[0] == {"ok": True, "at_ms": 5}
    assert got[1]["message"] == "Refused." and not got[1]["ok"]
    assert got[2] == {"ok": False, "message": "Too loose.", "key_refused": True}
    assert got[3]["message"] == "Busy." and "signed out" in got[4]["message"]
    assert got[5:] == [lost, lost]
    assert "window still open" in ran("return TbWire.NO_ANSWER;", WIRE)


def test_the_lamp_of_a_page_is_asked_again():
    test = """
    const rec = new El(), seen = () => [rec.querySelector(".rec-label").textContent,
      rec.classList.contains("is-off")];
    const out = [];
    globalThis.fetch = async () => answered(502, "<html>");
    TbWire.lamp(rec, "../api/state"); await wait(5);
    out.push(seen());  // at once: the page itself may not have loaded
    for (const a of [answered(200, {recording: {state: "recording"}}), answered(200,
      {recording: {state: "idle"}}),
      answered(401, {error: "x"}), null]) {
      globalThis.fetch = async () => { if (!a) throw new Error("gone"); return a; };
      const work = timers.pop(); work(); await wait(5);
      out.push(seen());
    }
    return out;
    """
    clock = "const timers = []; const clearTimeout = () => {};\n"
    script = WIRE.replace("setTimeout(ask, 10000)", "timers.push(ask)")
    assert ran(test, clock, script) == [
        ["NO LINK", True],
        ["REC", False],
        ["OFF", True],
        ["NO LINK", True],
        ["NO LINK", True],
    ]
    demo = """const rec = new El(); TbWire.light(rec, "lost");
    return rec.querySelector(".rec-label").textContent;"""
    assert ran(demo, 'location.pathname = "/demo/plan/";', WIRE) == "DEMO"


# ---- the card "Sounds"

SOUNDS = """
// `steps`: volumes chosen before any answer; `order`: how the server takes them; `ok`: saved or no.
// Gives what the card shows, what the file has, how many requests went at once and how many in all
async function chosen(steps, order, ok) {
  const file = {on: true, volume: 40}, sent = [], root = new El();
  await TbSounds.card(root, {
    load: async () => ({values: {...file}, available: true}),
    save: (changes) => {
      const answer = later(), n = sent.push({changes, answer}) - 1;
      if (n >= steps.length) { Object.assign(file, changes); answer.come({ok: true}); }
      return answer;
    },
    listen: async () => ({ok: true}),
  });
  const range = root.all().find((x) => x.id === "soundVolume");
  const done = steps.map((x) => { range.value = x; return range.onchange(); });
  const at_once = sent.length;
  for (const n of order) {
    if (ok[n]) Object.assign(file, sent[n].changes);
    sent[n].answer.come({ok: ok[n]});
    await wait(1);
  }
  await Promise.all(done);
  return [Number(range.value), file.volume, at_once, sent.length];
}
"""


@pytest.mark.parametrize(
    ("steps", "order", "ok", "volume", "sent"),
    [
        ([60], [0], [True], 60, 1),
        ([60, 70], [0, 1], [True, True], 70, 3),
        ([60, 70], [1, 0], [True, True], 70, 3),  # taken in the other order
        ([60, 70, 80], [2, 0, 1], [True, True, True], 80, 4),
        ([60, 70], [1, 0], [True, False], 60, 2),  # the later one was refused first
        ([60, 70], [0, 1], [False, False], 40, 2),
    ],
)
def test_the_card_of_the_sounds_shows_what_was_saved(steps, order, ok, volume, sent):
    """Whatever order the server takes the choices in; none waits here for another one."""
    test = f"return chosen({json.dumps(steps)}, {json.dumps(order)}, {json.dumps(ok)});"
    here = 'document.currentScript = {src: "/sounds.js"};'
    script = (WEB / "sounds.js").read_text("utf-8")
    assert ran(test, here, script, SOUNDS) == [volume, volume, len(steps), sent]


def test_the_card_of_the_sounds_stops_a_sound_and_says_a_broken_file():
    """A second press on "Listen" cuts the sound, a press on another one goes on with that; with a
    settings file that cannot be read nothing can be chosen, and the reason stays."""
    test = """
    const heard = []; let cut = 0, error = "";
    const open = async () => {
      const root = new El();
      await TbSounds.card(root, {
        load: async () => ({values: {on: true, volume: 40}, available: true, error}),
        save: async () => ({ok: true}), hush: () => cut++,
        listen: (kind) => { const a = later(); heard.push([kind, a]); return a; },
      });
      return root;
    };
    const root = await open(), ears = root.all().filter((x) => x.className === "tb-sounds-ear");
    const lit = () => ears.map((x) => x.classList.contains("on")).indexOf(true);
    const out = [];
    ears[0].onclick(); out.push(lit());
    ears[1].onclick(); out.push(lit());
    heard[0][1].come({ok: true}); await wait(1); out.push(lit());  // the end of the first
    ears[1].onclick(); out.push(lit(), cut, heard.length);
    error = "line 3";
    const broken = await open(), all = (cls) => broken.all().filter((x) => x.className === cls);
    await all("tb-sounds-ear")[0].onclick();
    return [out, all("tb-sounds-msg is-fault")[0].textContent,
      all("tb-sounds-modes").every((x) => x.disabled)];
    """
    here = 'document.currentScript = {src: "/sounds.js"};'
    script = (WEB / "sounds.js").read_text("utf-8")
    test = test.replace("await all(", "all(")  # that sound does not end here
    out, said, closed = ran(test, here, script)
    assert out == [0, 1, 1, -1, 1, 2]
    assert said.endswith("nothing can be saved: line 3") and closed


PLAYER = """
document.currentScript = {src: "/sounds.js"};
let started = 0;
const file = {ok: true, arrayBuffer: async () => 1};
globalThis.addEventListener = () => {};
Object.defineProperty(globalThis, "navigator", {value: {}, configurable: true});
globalThis.AudioContext = class {
  constructor() { this.state = "running"; }
  async resume() {}
  async decodeAudioData() { return {duration: 0.001}; }
  createBufferSource() { return {connect: (x) => x, start() { started++; }, stop() {}}; }
  createGain() { return {gain: {}, connect() {}}; }
};
"""


def test_a_repeat_keeps_its_gap_without_a_worker_and_mute_holds_while_a_file_loads():
    sounds = (WEB / "sounds.js").read_text("utf-8")
    test = """
    let worker; globalThis.Worker = class { constructor() { worker = this; } postMessage() {} };
    const out = [];
    TbSounds.after(150, () => out.push("150")); TbSounds.after(5000, () => out.push("5000"));
    worker.onerror();
    await wait(80); const early = out.length;
    await wait(1200);
    return [early, out];
    """
    assert ran(test, PLAYER, sounds) == [0, ["150"]]
    test = """
    const load = later(); globalThis.fetch = () => load;
    const p = TbSounds.player(() => {}), told = (id) => [{id, rank: 0, sound: "pause"}];
    const now = {on: true, volume: 50}, r = {id: "a", sound: "pause", gap_sec: 60, muted: false};
    await p.update({...now, told: []});
    const going = p.update({...now, told: told(1), repeat: r}); await wait(5);
    r.muted = true; p.mute(true); load.come(file); await going; await wait(5);
    return started;
    """
    assert ran(test, PLAYER, sounds) == 0


def test_a_sound_plays_again_after_another_was_stopped():
    test = """
    const out = [], load = later();
    globalThis.fetch = () => load;
    const cut = TbSounds.listen("pause", 50); TbSounds.hush(); load.come(file); await cut;
    out.push(started);
    globalThis.fetch = async () => file;
    await TbSounds.listen("pause", 50); out.push(started);
    TbSounds.hush(); await TbSounds.listen("info", 50); out.push(started);
    return out;
    """
    assert ran(test, PLAYER, (WEB / "sounds.js").read_text("utf-8")) == [0, 1, 2]


def test_an_alert_sounds_after_the_recorders_clock_was_set_back():
    test = """
    globalThis.fetch = async () => file;
    const p = TbSounds.player(() => {}), T = 1.8e12, out = [];
    const tell = async (...ids) => {
      await p.update({on: true, volume: 50, told: ids.map((id) =>
        ({id, rank: 0, sound: "pause"}))});
      out.push(started);
    };
    await tell(); await tell(T); await tell(T); await tell(T - 5000);  // an answer that came late
    await tell(T - 3600000); await tell(T - 3600000); await tell(T - 3600000, T - 3590000);
    return out;
    """
    got = ran(test, PLAYER, (WEB / "sounds.js").read_text("utf-8"))
    assert got == [0, 1, 1, 1, 2, 2, 3]


# ---- the rules

RULES = """
const root = new El();
let next = later(), saving = later(), previews = [];
const page = () => TbRules.page(root, {
  load: () => next, save: () => saving,
  preview: () => { const a = later(); previews.push(a); return a; },
  changed() {}, loaded() {}, started() {},
});
const TbMode = {icon: () => "", sign: (m) => m.name};
const sign = () => root.all().find((x) => x.className === "card sign");
const bar = () => root.all().find((x) => x.className === "bar");
const turn = async (id) => {
  const s = root.all().find((x) => x.name === "tb-mode-choice" && x.value === id);
  s.checked = true;
  await s.fire("change");
  await wait(200);  // the page asks the server a moment after the last change
};
const turnRule = async (on) => {  // the first rule of the section on the screen
  const s = root.all().find((x) => x.tag === "wa-switch");
  s.checked = on;
  await s.fire("change");
  await wait(200);
};
const SAVED = "Saved, but the page could not be read again.";
"""


def rules_state(tmp_path, lock: bool = True, first: bool = False) -> str:
    saved = no_rules(parse({})) if first else parse({"lock": {"enabled": lock}})
    folder = tmp_path if first else None
    state = page_state(saved, None, tmp_path / "events_2026-12-02.jsonl", folder)
    assert state["first_rules"] is first
    more = {"defaults": form_data(parse({})), "own": True, "error": None, "next_start_ms": 4e12}
    return json.dumps(state | more)


def test_a_late_answer_about_an_older_draft_is_not_shown(tmp_path):
    """Changed again while the save was on its way: what the server says of that change comes after
    the page has shown the saved rules, and is about a draft that is gone."""
    test = f"""
    const open = {rules_state(tmp_path)}, saved = {rules_state(tmp_path, lock=False)};
    const waits = {{changes: [], first: false, traded: true,
      notes: [{{head: "", text: "Until {{tomorrow}} it holds."}}],
      edits: [{{text: "Steady → Flexible", section: "lock", when: "tomorrow", waits: true}}]}};
    const said = () => bar().textContent.includes(" your time it holds.");
    const p = page(); next.come(open); await p.load(); p.open("mode");
    await turn("flexible");
    previews[0].come({{ok: true, preview: waits}}); await wait(5);
    const told = said(), done = bar().named("Save").click();  // the mode alone needs no review
    await turn("steady"); await turn("flexible");  // while the save is on its way
    next = Promise.resolve(saved); saving.come({{ok: true, message: "Saved"}}); await done;
    const now = said();
    previews[1].come({{ok: true, preview: waits}}); await wait(5);
    return [previews.length, told, now, said()];
    """
    got = ran(test, (WEB / "rules.js").read_text("utf-8"), RULES)
    assert got == [2, True, False, False]


def test_saved_rules_that_cannot_be_read_again_say_so(tmp_path):
    test = f"""
    const p = page(); next.come({rules_state(tmp_path)}); await p.load(); p.open("mode");
    await turn("flexible");
    const same = {{changes: [], edits: [], notes: [], first: true, traded: false}};
    previews[0].come({{ok: true, preview: same}}); await wait(5);
    const go = bar().named("Save");
    next = null; saving.come({{ok: true, message: "Saved"}}); await go.click();
    return [bar().hidden, bar().textContent.includes(SAVED), !!go.disabled];
    """
    assert ran(test, (WEB / "rules.js").read_text("utf-8"), RULES) == [False, True, False]


FIRST = """
let started = null, sent = [], here = true;
const ways = () => root.all().filter((x) => x.className === "way");
const field = (n) => root.all().filter((x) => x.tag === "input" && x.inputMode)[n];
const note = () => root.all().find((x) => x.className === "note good" && !x.hidden
  && x.textContent);
const tell = () => root.all().filter((x) => /^tell/.test(x.className))
  .map((x) => x.textContent);
const type = async (n, text) => { field(n).value = text; await field(n).fire("input"); };
const ticks = () => root.all().filter((x) => x.type === "checkbox"
  && x.parent.className === "tick");
const under = () => root.all().filter((x) => /^under/.test(x.className)).at(-1);
const go = () => root.all().find((x) => x.className === "b go" && x.parent?.className === "acts");
const on = (body) => Object.entries(body.settings.rules).filter(([, v]) => v.enabled)
  .map(([name]) => name).filter((x) => !["day_closed", "firm_limit", "resting_order"].includes(x));
const p = TbRules.page(root, {
  load: () => next, save: (x) => { sent.push(x); return saving; },
  preview: (x) => { const a = later(); a.body = x; previews.push(a); return a; },
  changed() {}, loaded() {}, started: (x) => { started = x; },
});
"""


def first_step(tmp_path, test: str, **more):
    """`test` on the first step of the website, or of the program with own=False."""
    state = json.dumps(json.loads(rules_state(tmp_path, first=True)) | more)
    site = """location.pathname = "/my/";\n""" if more.get("own", True) else ""
    script = site + (WEB / "rules.js").read_text("utf-8")
    return ran(f"next.come({state}); await p.load();\n{test}", script, RULES + FIRST)


def test_the_first_step_has_two_equal_cards_and_turns_nothing_on(tmp_path):
    out = first_step(
        tmp_path,
        """
        const words = ways().map((x) => x.textContent), title = root.children[0].textContent;
        await root.named("Just record for now").click();
        saving.come({ok: true}); await wait(5);
        const said = sent.map((x) => [x.first, x.mode, on(x)]);
        return [title, words, ways().map((x) => x.className), said, p.dirty()];
        """,
    )
    title, (flexible, steady), looks, sent, dirty = out
    assert title == "Two ways to start" and looks == ["way", "way"] and dirty is False
    assert flexible.startswith("Show me how I trade") and flexible.endswith("Choose Flexible")
    assert steady.startswith("Hold me to what I set") and steady.endswith("Choose Steady")
    assert "even at your worst moment" in flexible and "you can still place any trade" in steady
    assert sent == [[True, "flexible", []]]


def test_only_what_was_typed_or_ticked_is_sent(tmp_path):
    """Any of the four numbers may stay empty; the mode on the screen is saved also with none."""
    out = first_step(
        tmp_path,
        """
        await ways()[1].click();
        const empty = [go().textContent, under().textContent];
        await type(0, "100"); await type(1, "300");
        const words = root.all().filter((x) => x.tag === "small").map((x) => x.textContent);
        ticks()[1].checked = true; await ticks()[1].fire("change");
        const text = go().textContent;
        saving.come({ok: true, applied: true});
        go().click(); await wait(5);
        const [body] = sent;
        return [empty, words, text, body.mode, on(body), body.settings.rules.size_vs_base.base_usd,
          body.settings.rules.max_loss_usd.max, started];
        """,
    )
    empty, words, text, mode, on, risk, loss, started = out
    assert empty[0] == "Just record"
    assert empty[1].endswith("Steady is kept for the rules you add later.")
    assert "at your stop, alert above $150" in words
    assert "3\u00a0losing trades of $100" in words
    assert text == "Start with these rules" and mode == "steady" and (risk, loss) == (100, 300)
    assert set(on) == {"size_vs_base", "max_loss_usd", "fast_reentry", "loss_streak"}
    assert started == {"count": 4, "numbers": True, "applied": True}


def test_the_hints_beside_the_first_numbers(tmp_path):
    words = first_step(
        tmp_path,
        """
        await ways()[0].click();
        const out = [], small = (n) => root.all().filter((x) => x.tag === "small")[n].textContent;
        out.push(small(0));
        for (const [risk, loss] of [["70", "300"], ["200", "100"], ["", "300"]]) {
          await type(0, risk); await type(1, loss); out.push(small(1));
        }
        await type(1, "-5"); out.push(!!go().disabled);
        return out;
        """,
    )
    assert [x.replace("\u00a0", " ") if isinstance(x, str) else x for x in words] == [
        "Without it nothing tells you when a trade is bigger than usual",
        "4.3 losing trades of $70",
        "less than one losing trade of $200",
        "below the firm's limit",
        True,
    ]


def test_a_first_save_that_fails_keeps_the_numbers_and_can_be_pressed_again(tmp_path):
    said = first_step(
        tmp_path,
        """
        await ways()[1].click(); await type(0, "100");
        saving = Promise.resolve({ok: false, message: "The website does not answer. Try again."});
        go().click(); await wait(5);
        return [under().textContent, under().attrs.role, !!go().disabled, field(0).value, started];
        """,
    )
    assert said == ["The website does not answer. Try again.", "alert", False, "100", None]


def test_first_rules_chosen_in_another_tab_are_shown(tmp_path):
    """The answer of the other tab stands; this one reads the rules again and says so."""
    later_state = rules_state(tmp_path, lock=False)
    out = first_step(
        tmp_path,
        f"""
        await ways()[1].click(); await type(0, "100");
        saving = Promise.resolve({{ok: false, chosen: true, message: "Chosen in another tab."}});
        next = Promise.resolve({later_state});
        go().click(); await wait(5);
        return [root.children[0].textContent, note().textContent, started];
        """,
    )
    assert out == ["Rules", "Chosen in another tab.", None]


def test_a_limit_already_passed_is_said_before_the_first_save(tmp_path):
    """Also that the day could not be read: then nobody knows whether a limit is passed."""
    out = first_step(
        tmp_path,
        """
        await ways()[1].click(); await type(2, "3"); await wait(200);
        const answer = (notes) => ({ok: true, preview: {edits: [], notes, traded: true}});
        previews.at(-1).come(answer([{head: "", text: "Not said here.", limit: false},
          {head: "You already have 3 trades today.", text: "Your day is over.", limit: true}]));
        await wait(5);
        const over = [tell(), go().textContent];
        // pressed at once: the answer comes first, and what it says is read before a second press
        await type(2, "4"); const press = go().click();
        previews.at(-1).come(answer([{head: "Not read.", text: "If passed, it is over."}]));
        await press;
        const unread = [tell(), go().textContent, sent.length];
        await type(2, "5"); const again = go().click();
        previews.at(-1).come(answer([])); saving.come({ok: true}); await again;
        return [over, unread, note().textContent, sent.length];
        """,
        traded=True,
    )
    over, unread, top, saves = out
    assert over == [["You already have 3 trades today. Your day is over."], "Save and end the day"]
    assert unread == [["Not read. If passed, it is over."], "Start with these rules", 0]
    assert top.startswith("Your trades are recorded, no rule is on yet.") and saves == 1


def test_the_program_stays_on_the_rules_after_the_first_step(tmp_path):
    """Its Start is on another tab, and the rules apply from there."""
    later_state = rules_state(tmp_path)
    out = first_step(
        tmp_path,
        f"""
        await ways()[0].click(); await type(2, "3");
        const words = under().textContent;
        saving = Promise.resolve({{ok: true}}); next = Promise.resolve({later_state});
        go().click(); await wait(5);
        return [words, note().textContent, started];
        """,
        own=False,
    )
    assert out == [
        "The rules apply at the next start. You can change them in Rules at any moment.",
        "1\u00a0rule is on. It applies at the next start.",
        None,
    ]


def test_a_first_save_that_cannot_be_read_again_says_so(tmp_path):
    out = first_step(
        tmp_path,
        """
        await ways()[0].click(); await type(2, "3");
        saving = Promise.resolve({ok: true}); next = null;
        go().click(); await wait(5);
        return [under().textContent, !!go().disabled];
        """,
        own=False,
    )
    assert out[0].startswith("Saved, but the page could not be read again.") and out[1] is False


CARD = """
const $ = document.getElementById, esc = (x) => x;
let view = {choose: true, positions: []};
"""


def test_the_card_on_the_session_screen_answers_with_one_press():
    test = """
    const card = $("first"), out = [], calls = [], late = () => card.classList.contains("is-late");
    let back = answered(503, {error: "Later."});
    globalThis.fetch = async (path) => { calls.push(path); return back; };
    firstCard(); out.push([card.hidden, late()]);
    view = {choose: true, positions: [{}]}; firstCard(); out.push([card.hidden, late()]);
    await justRecord();
    out.push([$("firstBad").textContent, !!$("firstJust").disabled, !!card.done]);
    back = answered(200, {ok: true});
    const box = new El(); card.append(box);
    await justRecord(); out.push([!!card.done, calls]);
    view = {choose: false, positions: []}; firstCard(); out.push(card.hidden);  // its words stay
    card.done = false; firstCard(); out.push(card.hidden);
    return out;
    """
    body = piece("session.html", "function firstCard()", "function render()")
    assert ran(CARD + body + test) == [
        [False, False],
        [False, True],
        ["Later.", False, False],
        [True, ["../api/rules/none"] * 2],
        False,
        True,
    ]


def test_the_rules_say_when_they_did_not_load_and_come_by_themselves(tmp_path):
    test = f"""
    const p = page(); next = null; const got = await p.load();
    const lost = () => root.all().find((x) =>
      x.className === "note bad" && x.children.length === 2);
    const first = [got, lost().hidden, sign().hidden, bar().hidden];
    next = Promise.resolve({rules_state(tmp_path)}); comeBack(); await wait(5);
    return [first, [lost().hidden, sign().hidden]];
    """
    script = (
        (WEB / "rules.js").read_text("utf-8").replace("setTimeout(load, 5000)", "(comeBack = load)")
    )
    got = ran(test, "let comeBack = null;", script, RULES)
    assert got == [[False, False, True, True], [True, False]]


REVIEW = """
const same = {changes: [], edits: [], first: true, traded: false};
const click = (b, detail) => Promise.all(b.on.click.map((work) => work({detail})));
"""


def test_a_failed_save_is_said_and_can_be_pressed_again(tmp_path):
    """Refused without words, or broken on the way: a reason, and a button that works."""
    test = f"""
    const out = [];
    const p = page(); next.come({rules_state(tmp_path)}); await p.load();
    await turnRule(true); previews[0].come({{ok: true, preview: same}}); await wait(5);
    const go = bar().named("Review & save"); await go.click();
    for (const answer of [Promise.resolve({{ok: false}}), Promise.reject(new Error("x"))]) {{
      saving = answer; await go.click();
      out.push([bar().textContent.includes("It did not work. Try again."), go.textContent,
        !!go.disabled]);
    }}
    return out;
    """
    got = ran(test, (WEB / "rules.js").read_text("utf-8"), RULES + REVIEW)
    assert got == [[True, "Try again", False]] * 2


def test_a_double_click_does_not_save_what_nobody_has_read(tmp_path):
    test = f"""
    let saves = 0;
    const p = TbRules.page(root, {{load: () => next, save: () => {{ saves++; return saving; }},
      preview: async () => ({{ok: true, preview: same}}), changed() {{}}, loaded() {{}}}});
    next.come({rules_state(tmp_path)}); await p.load(); await turnRule(true);
    const go = bar().named("Review & save");
    await click(go, 1); click(go, 2); const twice = [go.textContent, saves];
    click(go, 1); await wait(5);
    return [twice, saves];
    """
    got = ran(test, (WEB / "rules.js").read_text("utf-8"), RULES + REVIEW)
    assert got == [["Save", 0], 1]


def test_numbers_with_a_comma():
    test = """
    return ["1,000", "12,500.50", "1,000,000", "1,5", "0,125", "0,5", "12,34", "1000", "7.25"]
      .map((x) => TbRules.clean(x)).concat([1000, 1234567.125, 0.1234].map(TbRules.number));"""
    got = ran(test, (WEB / "rules.js").read_text("utf-8"))
    assert got[:9] == [
        "1000",
        "12500.50",
        "1000000",
        "1.5",
        "0.125",
        "0.5",
        "12.34",
        "1000",
        "7.25",
    ]
    assert got[9:] == ["1\u00a0000", "1\u00a0234\u00a0567.125", "0.1234"]
    # an older Safari reads no script with a lookbehind in it
    assert all(
        "(?<" not in (WEB / x).read_text("utf-8") for x in ("rules.js", "sounds.js", "wire.js")
    )


def test_the_website_does_not_call_the_servers_clock_yours(tmp_path):
    """And the time to the next trading day goes by the server's clock (D170)."""
    test = f"""
    const state = {rules_state(tmp_path)}; Object.assign(state, EXTRA);
    for (const s of [state.current, state.in_force]) Object.assign(s.rules.trading_hours,
      {{enabled: true, timezone: "local"}});
    state.traded = true; state.first = false; state.mode.timed = true;
      state.now_ms = Date.now() - 3600000;
      state.next_start_ms = state.now_ms + 600000;
    const p = page(); next.come(state); p.load(); await wait(5);
    previews[0]?.come({{ok: true, preview: {{changes: [{{applied: false,
      rule: "trading_hours"}}], first: false, traded: true,
      edits: [{{rule: "trading_hours", when: "tomorrow"}}]}}}});
    await wait(5);
    const nav = root.all().find((x) => x.tag === "nav");
    for (const b of nav.children) {{ await b.click(); if (row("trading_hours")) break; }}
    const value = row("trading_hours").all().find((x) => x.className === "v");
    return [value.textContent, sign().children[2].textContent];
    """
    script = (WEB / "rules.js").read_text("utf-8")
    own, left = ran(test, "const EXTRA = {};", script, RULES + ROWS)
    assert "Your time" in own and "Server time" in own and left.startswith("10\u00a0min")
    pc = "const EXTRA = {own: undefined, site: undefined};"
    program, _ = ran(test, pc, script, RULES + ROWS)
    assert "Your time" in program and "Server time" not in program


def test_an_unknown_level_or_alert_is_no_markup_and_no_crash(tmp_path):
    test = f"""
    const state = {rules_state(tmp_path)};
    for (const s of [state.current, state.in_force]) {{
      s.rules.no_stop.severity = "<img>";
      s.rules.tilt_burst.counts = ["new_code"];
    }}
    const p = page(); next.come(state); await p.load();
    const seen = [];
    for (const b of root.all().find((x) => x.tag === "nav").children) {{
      await b.click();
      for (const x of root.all()) if (x.dataset.level) seen.push(x.dataset.level);
    }}
    return [...new Set(seen)].sort();
    """
    got = ran(test, (WEB / "rules.js").read_text("utf-8"), RULES)
    assert set(got) <= {"info", "pause", "violation", "limit"}


ROWS = """
const row = (name) => root.all().find((x) => x.dataset.rule === name);
const flip = (name, on) => {
  const s = row(name).children[0].children[1];
  s.checked = on;
  return s.fire("change");
};
const type = async (name, param, text) => {
  const field = row(name).all().find((x) => x.dataset.param === param);
  const input = field.all().find((x) => x.tag === "input");
  input.value = text;
  await input.fire("input");
};
"""


def test_a_wrong_number_is_an_unsaved_change_also_in_a_rule_that_is_off(tmp_path):
    """The page asks before it is left, offers Undo and keeps it from being saved without a word;
    turning the rule off takes the wrong number back."""
    test = f"""
    const p = page(); next.come({rules_state(tmp_path)}); await p.load();
    const out = [];
    for (const [name, param] of [["session_deadline", "minutes"], ["max_trades", "max"]]) {{
      await row(name).children[0].children[0].click();
      await type(name, param, "abc");
      out.push([p.dirty(), !!bar().hidden, !!bar().named("Review & save").disabled]);
      await flip(name, true); await flip(name, false);
      out.push(!!bar().hidden || !bar().named("Review & save").disabled);
      if (!bar().hidden) await bar().named("Undo").click();
    }}
    return [out, p.dirty()];
    """
    held = [True, False, True]
    got = ran(test, (WEB / "rules.js").read_text("utf-8"), RULES, ROWS)
    assert got == [[held, True, held, True], False]


def test_the_changes_shown_before_saving_are_those_of_the_draft(tmp_path):
    """Pressed before the server answered, the button waits for the answer about this draft, and
    says "Try again" when none came."""
    test = f"""
    const p = page(); next.come({rules_state(tmp_path)}); await p.load();
    const edits = (text) => ({{ok: true, preview: {{changes: [], first: true, traded: false,
      edits: [{{text, waits: false}}]}}}});
    const s = root.all().find((x) => x.tag === "wa-switch");
    s.checked = true; await s.fire("change");
    bar().named("Review & save").click(); await wait(5);
    const early = bar().textContent.includes("A rule: on");
    previews[0].come(edits("A rule: on")); await wait(5);
    const shown = [bar().textContent.includes("A rule: on"), !!bar().named("Save"),
      previews.length];
    await turnRule(false); await turnRule(true);
    previews.at(-1).come({{ok: false, message: "No connection."}}); await wait(5);
    const again = !!bar().named("Try again");
    bar().named("Try again")?.click(); await wait(5);
    previews.at(-1).come(edits("A rule: on")); await wait(5);
    return [early, shown, again, !!bar().named("Save")];
    """
    got = ran(test, (WEB / "rules.js").read_text("utf-8"), RULES)
    assert got == [False, [True, True, 1], True, True]


# ---- rules that are off (D161)


def test_the_card_of_the_sounds_names_the_rules_that_are_off():
    """And reads them again when the rules were saved, without a reload."""
    test = """
    const top = ["No rule is on.", "Only an entry after you ended the day sounds."];
    let off = {no_stop: "Its rule is off.", after_limit: "No limit is on."}, above = top;
    const root = new El(), values = {on: true, volume: 40};
    const again = await TbSounds.card(root, {
      load: async () => off && ({values, available: true, off, top: above}),
      save: async () => ({ok: true}), listen: async () => ({ok: true}),
    });
    const all = (cls) => root.all().filter((x) => x.className === cls);
    const seen = () => [
      all("tb-sounds-top")[0].hidden, all("tb-sounds-top")[0].textContent,
      ...all("tb-sounds-l").filter((x) => x.classList.contains("is-idle"))
        .map((x) => x.children[0].children[0].kids[0]),
      ...all("tb-sounds-w").map((x) => x.children[0].textContent).filter(Boolean),
    ];
    const first = seen();
    off = {after_limit: "No limit is on."}; above = null; await again();
    const second = seen();
    off = null; await again();  // no answer: what was read before stays
    return [first, second, seen()];
    """
    here = 'document.currentScript = {src: "/sounds.js"};'
    first, second, third = ran(test, here, (WEB / "sounds.js").read_text("utf-8"))
    said = "No rule is on. Only an entry after you ended the day sounds."
    # an entry after the end of the day still sounds, so its row is not pale
    assert first == [False, said, "No stop", "Its rule is off.", "No limit is on."]
    assert second == third == [True, "", "No limit is on."]


def test_the_rule_without_a_switch_on_the_rules_page(tmp_path):
    """It is not counted, and the first rules leave it on."""
    test = f"""
    const p = page(); next.come({rules_state(tmp_path)}); await p.load();
    const row = root.all().find((x) => x.dataset.rule === "day_closed");
    const always = row.all().filter((x) => x.className === "always").map((x) => x.textContent);
    const others = root.all().filter((x) => x.className === "always").length;
    return [always, others, p.count()];
    """
    always, others, count = ran(test, (WEB / "rules.js").read_text("utf-8"), RULES)
    on = {
        r.name for r in parse({}).rules if r.settings["enabled"] and works(r.template, r.settings)
    }
    assert always == ["Always on"] and others == 1  # the notes are in another section
    assert count == len(on - {"day_closed", "firm_limit", "resting_order"}) == len(on) - 3

    test = f"""
    let sent = null;
    const p = TbRules.page(root, {{
      load: () => next,
      save: (x) => {{ sent = x.settings; return saving; }},
      preview: () => later(), changed() {{}}, loaded() {{}},
    }});
    next.come({rules_state(tmp_path, first=True)}); await p.load();
    root.named("Just record for now").click(); await wait(5);
    return Object.entries(sent.rules).filter(([, v]) => v.enabled).map(([name]) => name);
    """
    assert "day_closed" in ran(test, (WEB / "rules.js").read_text("utf-8"), RULES)


# ---- the check-out

CHECKOUT = (WEB / "checkout.html").read_text("utf-8").rpartition("<script>\n")[2]
CHECKOUT = CHECKOUT.partition("</script>")[0].replace('"use strict";', "")
CHECKOUT = f"const setInterval = () => {{}};\n{WIRE}\n" + CHECKOUT.replace("\nload();\n", "\n")
FACTS = """
const facts0 = {alerts_known: true, watch: null, broken: {count: 0, text: []}, kept: [], trades: 9,
  trades_on: "", pause_entries: [], break_entries: [], urges: [], urges_over: 0, urges_calm: 0,
  loosened: [], no_stop_sec: 0, no_stop_on: "", late_entries: [], results: [], result: "+$1"};
"""


def test_the_check_out_counts_nothing_on_a_day_without_alerts():
    test = """
    const seen = (f) => ["during a pause</dt><dd>0", "during a break</dt><dd>0", "not checked"]
      .map((x) => dayFacts({...facts0, ...f}).includes(x));
    return [seen({}), seen({alerts_known: false})];
    """
    known, unknown = ran(CHECKOUT + FACTS + test)
    assert known == [True, True, False]
    assert unknown == [False, False, True]


def test_the_check_out_says_saved_only_of_what_was_sent():
    """Words written while the answers are saved are not saved; taken back, they are again."""
    test = """
    out = {day: "2026-12-02"}; $("note").value = "One";
    let sent = null;
    globalThis.fetch = async (url, o) => {
      sent = JSON.parse(o.body); $("note").value = "One and more";
      return answered(200, {ok: true, at_ms: Date.now()});
    };
    await save();
    const said = [$("stored").textContent];
    $("stored").textContent = ""; $("note").value = "One"; changed();
    said.push($("stored").textContent !== "Not saved yet." && kept.line.includes("Saved"));
    return [sent.note, said];
    """
    assert ran(CHECKOUT + test) == ["One", ["Not saved yet.", True]]
