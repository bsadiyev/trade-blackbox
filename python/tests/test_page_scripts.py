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


SESSION = """
const $ = document.getElementById, ASSETS = "/a/", embedded = null;
const day = {day: "2026-12-02", sound: {page: true}};
let view = null, received = 0, sounds = null, soundsAsked = false, answer = null, timers = [];
const setTimeout = (work, ms) => timers.push([work, ms]);
const keepMute = () => {}, planOffered = () => true, soundBar = () => {}, busy = () => {};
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
        SESSION + function("function sound(") + function("async function poll(") + test
    )
    lost = "NO CONNECTION"
    assert seen == [
        *([200, "REC", 1], [502, lost, 1], [200, "REC", 1]),
        *([404, lost, 1], [200, "REC", 1], [500, lost, 1]),
    ]
    assert (went, more) == (
        "/signin",
        0,
    )  # the session has ended: as on a reload, and no more questions


def piece(name: str, start: str, end: str) -> str:
    """The lines of a page's script from `start` up to `end`."""
    text = (WEB / name).read_text("utf-8")
    at = text.index(start)
    return text[at : text.index(end, at)]


NO_SESSION = piece("session.html", "const toStart", "// ---- casing: REC") + piece(
    "session.html", "const lateAdvice", "function trades()"
)


def test_the_advice_names_the_button_the_plan_page_has():
    """TB-55, D166: after an entry without a plan that button is "Save the plan", and with the
    session on or the day ended there is none."""
    test = """
    const day = {on: false, closed: false, planned: false, entered: false, markets: []};
    const p = (x) => ({...day, ...x});
    const off = [p(), p({entered: true}), p({entered: true, planned: true})];
    const none = [p({on: true, markets: ["a:A"]}), p({on: true}), p({closed: true}), null];
    return [...off.map((x) => [noSession(x), lateAdvice(x)]), ...none.map((x) => [lateAdvice(x)])];
    """
    rows = ran(NO_SESSION + test)
    for texts, there, other in (
        (rows[0], "Start session", "Save the plan"),
        (rows[1], "Save the plan", "Start session"),
        (rows[2], "Start session", "Save the plan"),
    ):
        assert all(f">{there}</a>" in x and other not in x for x in texts)
        assert "No session started" in texts[0]
    assert [x for (x,) in rows[3:]] == [
        " The session is on now: the prices of its markets are recorded.",
        *[""] * 3,
    ]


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
    const say = (first, last, entry) => {
      plan = {first_saved_ms: first, saved_ms: last, entered: entry != null, first_entry_ms: entry,
        next_start_ms: Date.UTC(2026, 11, 26, 5), rows: []};
      return phrase() + until() + toScreen();
    };
    const out = [say(null, null, null), say(t(13, 41), t(13, 41), null),
      say(t(2, 50), t(2, 50), t(2, 47)), say(t(9, 0), t(11, 0), t(10, 0)),
      say(null, null, t(10, 0))];
    ended = true;
    return [...out, until()];
    """
    body = piece("plan.html", "const savedAt", "// ---- the bar at the lower edge")
    free, saved, late, changed, without, ended = ran(body + test)
    assert "<b>No plan yet today.</b>" in free and "A plan saved now ends with" in free
    assert "to-screen" not in free + without + ended and saved.endswith("screen</a></span>")
    assert "<b>Plan saved at 13:41 NY.</b>" in saved
    assert "This plan ends with the trading day," in saved and "at 10:00 your time." in saved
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


# ---- the rules

RULES = """
const root = new El();
let next = later(), saving = later(), previews = [];
const page = () => TbRules.page(root, {
  load: () => next, save: () => saving, own: async () => ({ok: true}),
  preview: () => { const a = later(); previews.push(a); return a; },
  changed() {}, loaded() {}, started() {},
});
const lock = () => root.all().find((x) => x.className === "card lock");
const title = () => lock().children[1].children[0].textContent;
const bar = () => root.all().find((x) => x.className === "bar");
const turn = async (on) => {
  const s = lock().children[3];
  s.checked = on;
  await s.fire("change");
  await wait(200);  // the page asks the server a moment after the last change
};
const SAVED = "Saved, but the page could not be read again.";
"""


def rules_state(tmp_path, lock: bool = True, first: bool = False) -> str:
    saved = parse({"lock": {"enabled": lock}})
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
    const waits = {{changes: [{{applied: false, section: "lock"}}], first: false, traded: true,
      edits: [{{text: "Lock: off", waits: true}}]}};
    const p = page(); next.come(open); await p.load();
    await turn(false);
    previews[0].come({{ok: true, preview: waits}}); await wait(5);
    const told = title(), go = bar().named("Review & save");
    await go.click(); const done = go.click();
    await turn(false);  // while the save is on its way
    next = Promise.resolve(saved); saving.come({{ok: true, message: "Saved"}}); await done;
    const now = title();
    previews[1].come({{ok: true, preview: waits}}); await wait(5);
    return [previews.length, told, now, title()];
    """
    got = ran(test, (WEB / "rules.js").read_text("utf-8"), RULES)
    off = "Settings lock · Off"
    assert got == [2, f"{off} from tomorrow", off, off]


def test_saved_rules_that_cannot_be_read_again_say_so(tmp_path):
    test = f"""
    const p = page(); next.come({rules_state(tmp_path)}); await p.load();
    await turn(false);
    const same = {{changes: [], edits: [], first: true, traded: false}};
    previews[0].come({{ok: true, preview: same}}); await wait(5);
    const go = bar().named("Review & save");
    await go.click(); next = null; saving.come({{ok: true, message: "Saved"}}); await go.click();
    return [bar().hidden, bar().textContent.includes(SAVED), !!go.disabled];
    """
    assert ran(test, (WEB / "rules.js").read_text("utf-8"), RULES) == [False, True, False]


@pytest.mark.parametrize("press", ["I'll set them myself", "Start with these rules"])
def test_the_first_rules_leave_no_dead_button(tmp_path, press):
    test = f"""
    const p = page(); next.come({rules_state(tmp_path, first=True)}); await p.load();
    next = null; saving.come({{ok: true, message: "Saved", preview: {{edits: []}}}});
    await root.named({json.dumps(press)}).click();
    const both = ["I'll set them myself", "Start with these rules"].map((x) => root.named(x));
    const under = root.all().find((x) => x.className === "under err");
    return [both.map((x) => !!x.disabled), !!under && under.textContent.startsWith(SAVED)];
    """
    assert ran(test, (WEB / "rules.js").read_text("utf-8"), RULES) == [[False, False], True]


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
    lock().children[3].checked = false; await lock().children[3].fire("change");
    bar().named("Review & save").click(); await wait(5);
    const early = bar().textContent.includes("Lock: off");
    previews[0].come(edits("Lock: off")); await wait(5);
    const shown = [bar().textContent.includes("Lock: off"), !!bar().named("Save"), previews.length];
    await turn(true); await turn(false);
    previews.at(-1).come({{ok: false, message: "No connection."}}); await wait(5);
    const again = !!bar().named("Try again");
    bar().named("Try again")?.click(); await wait(5);
    previews.at(-1).come(edits("Lock: off")); await wait(5);
    return [early, shown, again, !!bar().named("Save")];
    """
    got = ran(test, (WEB / "rules.js").read_text("utf-8"), RULES)
    assert got == [False, [True, True, 1], True, True]


def test_the_first_rules_say_what_the_other_button_leads_to(tmp_path):
    """The rules of a new account are the defaults, some of them on: not an empty list."""
    test = f"""
    const p = page(); next.come({rules_state(tmp_path, first=True)}); await p.load();
    return root.all().filter((x) => x.className === "under").at(-1).textContent;
    """
    on = [r for r in parse({}).rules if r.settings["enabled"] and works(r.template, r.settings)]
    said = ran(test, (WEB / "rules.js").read_text("utf-8"), RULES)
    assert said.endswith(f"where {len(on) - 1} rules are already on.")  # without `day_closed`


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
    assert always == ["Always on"] and others == 1
    assert count == len(on - {"day_closed"}) == len(on) - 1

    test = f"""
    let sent = null;
    const p = TbRules.page(root, {{
      load: () => next,
      save: (x) => {{ sent = x.settings; return saving; }},
      preview: () => later(), changed() {{}}, loaded() {{}},
    }});
    next.come({rules_state(tmp_path, first=True)}); await p.load();
    root.named("Start with these rules").click(); await wait(5);
    return Object.entries(sent.rules).filter(([, v]) => v.enabled).map(([name]) => name);
    """
    assert "day_closed" in ran(test, (WEB / "rules.js").read_text("utf-8"), RULES)


# ---- the check-out

CHECKOUT = (WEB / "checkout.html").read_text("utf-8").rpartition("<script>\n")[2]
CHECKOUT = CHECKOUT.partition("</script>")[0].replace('"use strict";', "")
CHECKOUT = "const setInterval = () => {};\n" + CHECKOUT.replace("\nload();\n", "\n")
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
