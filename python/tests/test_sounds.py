"""The alert sounds (D134): which one, how often, until when, and where they are set."""

from __future__ import annotations

import io
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import wave
from datetime import date
from pathlib import Path

import pytest
from fakes import earlier_trade
from test_after_session import DAY, write_day
from test_alerts import S, loss
from test_live_alerts import Clock, arrived, make, run_live
from test_rebuild import T0, fill, heartbeat, stop_order

import blackbox
from blackbox import assets
from blackbox.alerts import parse
from blackbox.alerts.editor import (
    current,
    dumps,
    from_form,
    lock_preview,
    settings_data,
    with_sound,
    write,
)
from blackbox.alerts.engine import AlertSession, Cause
from blackbox.alerts.params import SettingsError
from blackbox.alerts.settings import SOUND_PARAMS, load
from blackbox.alerts.signals import (
    AFTER_CODES,
    KINDS,
    ONCE,
    RANK,
    REPEAT,
    SOUNDS,
    kind_of,
    repeats,
)
from blackbox.alerts.sound import MUTED_FILE, Sound, scaled, sound_of
from blackbox.breaks import ADD_CODES
from blackbox.inbox import InputError, apply
from blackbox.session import LATE_CODES

WEB = Path(blackbox.__file__).parent / "web"
DEFAULTS = {p.name: p.default for p in SOUND_PARAMS}
QUIET = {"state_counter": {"enabled": False}, "session_deadline": {"enabled": False}}


def opened(t: int, name: str, size: float = 1.0) -> dict:
    return fill(1, t, name, "buy", 1.0, 100.0, "long", size)


def closed(t: int, size: float = 1.0) -> dict:
    return fill(9, t, "x", "sell", size, 100.0, "flat", 0.0)


# --------------------------------------------------------------------------- code -> sound


def test_every_alert_has_a_row_and_a_good_day_is_silent():
    assert [k.name for k in KINDS] == [
        "no_stop", "after_limit", "stop_moved", "no_plan", "limit", "violation", "pause", "info",
    ]  # fmt: skip
    assert kind_of("risk_zone", "info") is None
    assert kind_of("stop_late", "violation") == "no_stop"
    assert kind_of("no_stop_short", "info") == "info"
    assert kind_of("size_added", "violation") == "violation"
    assert kind_of("cross_account", "violation", {"state": "limit"}) == "after_limit"
    assert kind_of("cross_account", "violation", {"state": "pause"}) == "violation"
    assert [k.name for k in KINDS if repeats(k.name)] == [
        "no_stop", "after_limit", "stop_moved", "no_plan",
    ]  # fmt: skip


def test_every_way_to_enter_after_the_day_sounds_the_same():
    # the screen knows these codes too; one added there must have its sound
    assert set(LATE_CODES) - {"cross_account"} <= set(AFTER_CODES)
    assert set(ADD_CODES) <= set(AFTER_CODES)


# --------------------------------------------------------------------------- the files


def test_the_script_writes_the_files_of_the_package(tmp_path):
    script = Path(__file__).resolve().parents[2] / "scripts" / "sounds.py"
    subprocess.run([sys.executable, str(script), str(tmp_path)], check=True, timeout=60)
    made = {p.name: p.read_bytes() for p in tmp_path.glob("*.wav")}
    assert sorted(made) == sorted(f"{n}.wav" for n in SOUNDS)
    for name, data in made.items():
        assert (WEB / "sounds" / name).read_bytes() == data, name
        assert assets.asset(f"/assets/sounds/{name}") == ("audio/wav", data)


@pytest.mark.parametrize("width", [1, 2, 3, 4])
def test_the_volume_scales_the_samples(width):
    top = 2 ** (8 * width - 1) - 1
    values = [0, top, -top, top // 2]
    if width == 1:
        frames = bytes(128 + v for v in values)
    else:
        frames = b"".join(v.to_bytes(width, "little", signed=True) for v in values)
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(width)
        w.setframerate(8000)
        w.writeframes(frames)
    assert scaled(out.getvalue(), 100) == out.getvalue()
    with wave.open(io.BytesIO(scaled(out.getvalue(), 50))) as w:
        got = w.readframes(4)
        assert (w.getnchannels(), w.getsampwidth(), w.getframerate()) == (1, width, 8000)
    back = [
        got[i] - 128 if width == 1 else int.from_bytes(got[i : i + width], "little", signed=True)
        for i in range(0, len(got), width)
    ]
    assert all(abs(b - v / 2) <= 1 for b, v in zip(back, values, strict=True))


def test_an_own_file_takes_the_place_of_ours_and_a_lost_one_does_not_silence(tmp_path):
    own = tmp_path / "own.wav"
    own.write_bytes(b"not PCM, played as it is")
    assert sound_of("limit", DEFAULTS | {"limit": str(own)}, 50) == own.read_bytes()
    ours = (WEB / "sounds" / "limit.wav").read_bytes()
    assert sound_of("limit", DEFAULTS | {"limit": str(tmp_path / "gone.wav")}) == ours


# --------------------------------------------------------------------------- the causes


def feed(s: AlertSession, *records: dict) -> list[str]:
    for r in records:
        s.feed(arrived(r, 0))
    s.flush_batch()
    return [c.kind for c in s.engine.causes()]


def session(rules: dict | None = None) -> AlertSession:
    s = parse({"rules": QUIET | (rules or {})})
    return AlertSession(s.outcome, [r for r in s.rules if r.settings["enabled"]])


def test_no_stop_repeats_until_a_stop_is_set_and_begins_again_without_it():
    s = session()
    assert feed(s, opened(0, "a"), heartbeat(59 * S)) == []
    assert feed(s, heartbeat(61 * S)) == ["no_stop"]
    (first,) = s.engine.causes()
    assert feed(s, stop_order(2, 70 * S, "sl", "sell", 1.0, 99.0)) == []
    gone = stop_order(3, 80 * S, "sl", "sell", 1.0, 99.0, "canceled", "canceled")
    assert feed(s, gone, heartbeat(100 * S)) == []
    assert feed(s, heartbeat(150 * S)) == ["no_stop"]
    assert s.engine.causes()[0].id != first.id  # muted before, it sounds again
    assert feed(s, closed(160 * S)) == []


def test_a_moved_stop_repeats_until_it_is_back_and_counts_once():
    s = session()

    def stop(t: int, trigger: float) -> dict:
        return stop_order(t, t * S, "sl", "sell", 1.0, trigger, "updated")

    begun = [opened(0, "a"), stop_order(2, 1 * S, "sl", "sell", 1.0, 99.0), heartbeat(60 * S)]
    assert feed(s, *begun) == []
    assert feed(s, stop(70, 97.0)) == ["stop_moved"]
    assert feed(s, stop(80, 98.0)) == ["stop_moved"]  # nearer, still further than the first
    assert feed(s, stop(90, 98.96)) == []  # back, within the tolerance of the rule
    assert feed(s, stop(100, 96.0)) == ["stop_moved"]
    assert feed(s, closed(110 * S)) == []


def test_an_entry_after_the_limit_repeats_until_it_is_closed():
    s = session({"mine": {"template": "daily_limit", "count": "losses", "max": 1}})
    assert feed(s, *loss(0, "a"), heartbeat(90 * S)) == []  # the limit itself sounds once
    stop = stop_order(5, 100 * S, "sl", "sell", 1.0, 99.0)
    assert feed(s, opened(100 * S, "b"), stop) == ["after_limit"]
    (first,) = s.engine.causes()
    assert feed(s, opened(110 * S, "c", 2.0)) == ["after_limit"]  # an add is no new cause
    assert s.engine.causes()[0].id == first.id
    assert feed(s, closed(120 * S, 2.0)) == []


def test_an_entry_without_a_plan_repeats_until_the_plan_is_set():
    plan_on = {"recv_ms": T0 - S, "src": "meta", "frame": {"type": "day_plan", "on": True}}
    s = session()
    stop = stop_order(2, 1 * S, "sl", "sell", 1.0, 99.0)
    assert feed(s, plan_on, opened(0, "a"), stop) == ["no_plan"]
    s.engine.planned[DAY] = T0 + 5 * S
    assert s.engine.causes() == []


# --------------------------------------------------------------------------- the player


class Device:
    """Plays in no time, and remembers what and when."""

    def __init__(self) -> None:
        self.names = {sound_of(k.name, DEFAULTS): k.sound for k in KINDS}
        self.played: list[tuple[str, float]] = []
        self.new = threading.Condition()

    def __call__(self, data: bytes) -> None:
        with self.new:
            self.played.append((self.names[data], time.monotonic()))
            self.new.notify_all()

    def wait(self, count: int) -> list[str]:
        with self.new:
            assert self.new.wait_for(lambda: len(self.played) >= count, 5), self.played
        return [n for n, _ in self.played]


class Told:
    account, trade_no = 1, 1

    def __init__(self, code: str) -> None:
        self.code = code


def cause(kind: str, since: float = 1.0) -> Cause:
    return Cause(kind, Told(kind), since)


def modes(**given: str) -> dict:
    return DEFAULTS | {f"{k}_mode": v for k, v in given.items()}


def test_of_several_alerts_at_once_the_most_urgent_one_is_heard():
    device = Device()
    sound = Sound(DEFAULTS, device)
    for kind in ("info", "pause", "after_limit", "limit"):
        sound.play(kind)
    assert device.wait(1) == ["after_limit"]
    sound.close()
    assert len(device.played) == 1


def test_what_is_off_is_silent_except_for_listen():
    device = Device()
    sound = Sound(DEFAULTS | {"on": False}, device)
    sound.play("limit")
    sound.stand([cause("no_stop")])
    assert sound.listen("limit") is True
    assert device.wait(1) == ["limit"]
    sound.configure(modes(limit="off"))
    sound.play("limit")
    sound.play("info")  # off by default
    sound.close()
    assert len(device.played) == 1


def test_a_repeat_goes_on_until_its_cause_is_gone():
    device = Device()
    sound = Sound(modes(no_stop=REPEAT), device)
    sound.play("no_stop")
    sound.stand([cause("no_stop")])
    assert device.wait(4) == ["pause"] * 4
    gaps = [b - a for (_, a), (_, b) in zip(device.played, device.played[1:], strict=False)]
    assert min(gaps) > 0.1
    sound.stand([])
    time.sleep(0.05)
    heard = len(device.played)
    time.sleep(0.4)
    assert len(device.played) == heard
    sound.close()


def test_a_new_alert_is_heard_at_once_and_the_repeat_goes_on_after_it():
    device = Device()
    sound = Sound(modes(no_stop=REPEAT), device)
    sound.stand([cause("no_stop")])
    device.wait(2)
    sound.play("limit")
    device.wait(8)
    names = [n for n, _ in device.played]
    assert names.count("limit") == 1 and names[-1] == "pause"
    sound.close()


def test_one_repeat_at_a_time_and_mute_is_for_one_case(tmp_path):
    sound = Sound(modes(no_stop=REPEAT, stop_moved=REPEAT), page=True, folder=tmp_path)
    moved, bare = cause("stop_moved"), cause("no_stop", 5.0)
    sound.stand([moved, bare, cause("after_limit")])  # the last one is set to sound once
    assert sound.state()["repeat"] == {
        "id": bare.id, "kind": "no_stop", "sound": "pause", "gap_sec": 0.15,
        "until": "a stop is set", "muted": False,
    }  # fmt: skip
    assert sound.held() == {(1, 1, "stop_moved"), (1, 1, "no_stop")}
    assert sound.mute(bare.id) is True
    assert sound.state()["repeat"]["id"] == moved.id  # the next one goes on
    sound.mute(moved.id)
    assert (sound.state()["repeat"]["id"], sound.state()["repeat"]["muted"]) == (bare.id, True)
    again = Sound(sound.settings, page=True, folder=tmp_path)  # the worker started again
    again.stand([bare])
    assert again.state()["repeat"]["muted"] is True
    again.mute(bare.id, False)
    assert again.state()["repeat"]["muted"] is False
    again.stand([cause("no_stop", 9.0)])  # the stop was set and removed: a new case
    assert again.state()["repeat"]["muted"] is False
    assert again.mute("no_stop:1:1:77") is False
    assert json.loads((tmp_path / MUTED_FILE).read_text("utf-8")) == [moved.id]


def test_a_broken_device_does_not_end_the_sounds():
    calls = []

    def broken(data):
        calls.append(data)
        raise RuntimeError("no audio device")

    sound = Sound(DEFAULTS, broken)
    sound.play("limit")
    sound.close()
    assert (len(calls), sound.errors) == (1, 1)
    assert sound.listen("limit") is False
    sound.play("limit")  # a new recording: the player starts again
    sound.close()
    assert sound.errors == 3


def test_the_page_is_told_of_new_alerts_and_forgets_old_ones():
    clock = Clock(T0)
    sound = Sound(DEFAULTS, page=True, clock=clock)
    sound.play("limit")
    sound.play("violation")  # in the same millisecond
    told = sound.state()["told"]
    assert [(t["sound"], t["rank"]) for t in told] == [
        ("limit", RANK["limit"]), ("violation", RANK["violation"]),
    ]  # fmt: skip
    assert told[0]["id"] < told[1]["id"]
    clock.t += 61 * S
    assert sound.state()["told"] == []
    assert Sound(DEFAULTS).state() is None  # nobody plays here: the screen has nothing to say


# --------------------------------------------------------------------------- live


def test_live_the_repeat_ends_with_the_connection(tmp_path):
    clock = Clock(T0 - 3 * S)
    sound = Sound(modes(no_stop=REPEAT), page=True)
    live, _ = make(tmp_path, QUIET, clock, sound)
    run_live(live, clock, [arrived(opened(0, "a")), arrived(heartbeat(61 * S))])
    assert sound.state()["repeat"]["kind"] == "no_stop"
    down = {"recv_ms": clock.t, "src": "meta", "frame": {"type": "disconnect", "stream": "account"}}
    live.on_record(down)
    live.tick()
    assert sound.state()["repeat"] is None
    live.on_record(arrived(heartbeat(65 * S)) | {"recv_ms": clock.t})
    live.tick()
    assert sound.state()["repeat"]["kind"] == "no_stop"
    live.close()
    assert sound.state()["repeat"] is None


def test_live_a_rule_without_the_mark_sound_is_silent(tmp_path):
    clock = Clock(T0 - 3 * S)
    sound = Sound(modes(no_stop=REPEAT), page=True, clock=clock)
    rules = QUIET | {"no_stop": {"channels": ["console"]}}
    live, _ = make(tmp_path, rules, clock, sound)
    run_live(live, clock, [arrived(opened(0, "a")), arrived(heartbeat(61 * S))])
    assert sound.state()["repeat"] is None and sound.state()["told"] == []


def test_live_the_settings_file_is_read_again_while_recording(tmp_path):
    clock, path = Clock(T0), tmp_path / "alerts.toml"
    sound = Sound(DEFAULTS, page=True)
    live, statuses = make(tmp_path, QUIET, clock, sound)
    live.sound_file = path

    def pass_time() -> None:
        for _ in range(60):
            clock.t += 250
            live.tick()

    write(with_sound(parse({}), {"volume": 40}, files=True), path, "2026-12-23")
    pass_time()
    assert sound.settings["volume"] == 40
    seen = path.stat().st_mtime_ns
    path.write_text("[sound\n", encoding="utf-8")
    os.utime(path, ns=(seen, seen))  # two writes in one tick of the clock, as Windows may give them
    pass_time()
    assert sound.settings["volume"] == 40
    assert any("the sounds stay as they were" in s for s in statuses)


def test_the_card_of_an_alert_stays_while_its_sound_repeats(tmp_path):
    from blackbox.dashboard import LiveView

    records = [
        opened(0, "a"),
        stop_order(2, 1 * S, "sl", "sell", 1.0, 99.0),
        heartbeat(60 * S),
        stop_order(4, 70 * S, "sl", "sell", 1.0, 97.0, "updated"),
        *(heartbeat(t * S) for t in range(80, 240, 10)),
    ]
    write_day(tmp_path, records, close_ms=None)
    sound = Sound(DEFAULTS, page=True)
    shown = LiveView(tmp_path, date.fromisoformat(DAY), sound=sound).current()
    assert shown["session"]["signal"]["phrase"] == "This trade broke your rules."  # a minute later
    alert = next(a for a in shown["alerts"] if a["code"] == "stop_widened")
    told = Told("stop_widened")
    told.account, told.trade_no = alert["account"], alert["trade_no"]
    sound.configure(modes(stop_moved=REPEAT))
    sound.stand([Cause("stop_moved", told, 1.0)])
    held = LiveView(tmp_path, date.fromisoformat(DAY), sound=sound).current()
    signal = held["session"]["signal"]
    assert signal["level"] == "violation"
    assert signal["phrase"].startswith("Stop moved away 1 min 10 s")
    assert held["sound"]["repeat"]["until"] == "the stop is back"
    assert "sound" not in LiveView(tmp_path, date.fromisoformat(DAY)).current()


# --------------------------------------------------------------------------- the settings


def test_the_card_changes_the_sounds_and_the_rules_form_does_not(tmp_path):
    path = tmp_path / "alerts.toml"
    write(with_sound(parse({}), {"limit_mode": "off", "volume": 70}, files=False), path, DAY)
    assert (load(path).sound["limit_mode"], load(path).sound["volume"]) == ("off", 70)
    assert load(path).sound["no_stop_mode"] == ONCE
    form = settings_data(parse({}))  # opened before the card was used: its sounds are old
    saved, _ = current(path)
    assert from_form(form, set(), saved.sound).sound == saved.sound
    for bad in ({}, [], {"volume": 5}, {"limit_mode": REPEAT}, {"nope": 1}, {"pause": "C:/a.wav"}):
        with pytest.raises(SettingsError):
            with_sound(saved, bad, files=False)


def test_sounds_are_no_rules_for_the_lock(tmp_path):
    from blackbox.alerts.lock import lock_for_day

    before, log = parse({}), tmp_path / f"events_{DAY}.jsonl"
    write_day(tmp_path, [heartbeat(0)], close_ms=None)
    earlier_trade(tmp_path)
    _, record = lock_for_day(before, log)
    row = {"recv_ms": T0, "src": "meta", "frame": {"type": "alert_settings", **record}}
    with open(log, "a", encoding="utf-8") as f:
        f.write(json.dumps(row) + "\n")
    looser = parse({"rules": {"no_stop": {"alert_sec": 90}}})
    assert len(lock_preview(looser, log)["changes"]) == 1  # the day has rules in force
    after = with_sound(before, {"on": False, "volume": 10}, files=False)
    assert lock_preview(after, log)["changes"] == []


def test_the_worker_applies_the_sounds_and_mute(tmp_path):
    item = {"kind": "sounds", "values": {"no_stop_mode": REPEAT, "volume": 55}, "recv_ms": 1}
    assert apply(tmp_path, item, today=DAY) == "sounds"
    assert load(tmp_path / "alerts.toml").sound["no_stop_mode"] == REPEAT
    old = dumps(parse({"rules": {"fast_reentry": {"enabled": False}}}), DAY)
    apply(tmp_path, {"kind": "rules", "toml": old, "recv_ms": 2}, today=DAY)
    saved = load(tmp_path / "alerts.toml")
    assert saved.sound["volume"] == 55  # rules saved from an older page keep the sounds
    muted = []
    item = {"kind": "mute", "id": "no_stop:1:1:5", "on": True, "recv_ms": 3}
    assert apply(tmp_path, item, today=DAY, mute=lambda *a: muted.append(a)) == "mute"
    assert muted == [("no_stop:1:1:5", True)]
    bad = [
        {"kind": "sounds", "values": {"pause": "C:/secret.wav"}, "recv_ms": 1},
        {"kind": "sounds", "values": "x", "recv_ms": 1},
        {"kind": "mute", "id": "", "on": True, "recv_ms": 1},
        {"kind": "mute", "id": "x", "on": "yes", "recv_ms": 1},
    ]
    for item in bad:
        with pytest.raises(InputError):
            apply(tmp_path, item, today=DAY, mute=lambda *a: None)
    (tmp_path / "alerts.toml").write_text("[sound\n", encoding="utf-8")
    with pytest.raises(InputError):  # a file with an error is not replaced
        apply(tmp_path, {"kind": "sounds", "values": {"volume": 50}, "recv_ms": 1}, today=DAY)


# --------------------------------------------------------------------------- the page


def test_the_card_has_every_sound_with_its_file_and_its_gap():
    page = (WEB / "sounds.js").read_text("utf-8")
    rows = re.findall(
        r'\["(\w+)", "(?:violation|pause|limit|info)", "[^"]+", "[^"]+"(.*?)\],', page
    )
    assert sorted(name for name, _ in rows) == sorted(k.name for k in KINDS)
    badges = {name: badge for name, badge in rows}
    for kind in KINDS:
        assert bool(badges[kind.name]) == (kind.gap_sec is not None), kind.name
        if kind.gap_sec and kind.gap_sec >= 1:
            assert f"every {kind.gap_sec:g} s" in badges[kind.name]
    others = dict(re.findall(r'(\w+): "(\w+)"', re.search(r"FILE_OF = \{(.*?)\}", page)[1]))
    assert {k.name: others.get(k.name, k.name) for k in KINDS} == {k.name: k.sound for k in KINDS}
    own = re.findall(r'\["(\w+)", "[^"]+"\]', re.search(r"FILES = \[(.*?)\n  \];", page, re.S)[1])
    assert sorted(own) == sorted(SOUNDS)


def test_a_reload_keeps_the_sound_and_the_notice_waits_for_an_alert():
    """The page answers F5 and Ctrl+R itself, or the browser forgets that it may sound; the notice
    is for an alert that nobody heard, not for every reload (D152)."""
    page = (WEB / "sounds.js").read_text("utf-8")
    keys = re.search(r'addEventListener\("keydown", \(e\) => \{(.*?)\n    \}\);', page, re.S)[1]
    assert 'e.key === "F5"' in keys and 'e.code === "KeyR"' in keys
    assert keys.index("e.preventDefault()") < keys.index("location.reload()")
    # the name stays: for an hour after an update a browser may keep the script of the old version
    assert "blocked: () => missed && " in page
    assert "sounds.blocked()" in (WEB / "session.html").read_text("utf-8")


CARD = """
let made = [];
class El {
  constructor(tag) {
    made.push(this);
    Object.assign(this, {tag, kids: [], attrs: {}, textContent: ""});
    this.classList = {add() {}, remove() {}, toggle() {}};
  }
  append(...kids) { this.kids.push(...kids); }
  replaceChildren(...kids) { this.kids = kids; }
  setAttribute(name, value) { this.attrs[name] = value; }
  get lastChild() { return this.kids.at(-1); }
}
const document = {currentScript: {src: "/sounds.js"}, createElement: (tag) => new El(tag)};
SCRIPT
// `steps`: what is chosen, one after the other before any answer; `answers`: saved or not, of each
async function after(steps, answers) {
  made = [];
  const waiting = [];
  await TbSounds.card(new El("div"), {
    load: async () => ({values: VALUES, available: true}),
    // what the card sends once more on its own is saved
    save: () => new Promise((done) => {
      if (waiting.push(done) > answers.length) done({ok: true});
    }),
    listen: async () => ({ok: true}),
  });
  const range = made.find((e) => e.id === "soundVolume");
  const all = made.find((e) => e.attrs["aria-label"] === "All sounds");
  const done = steps.map((x) => x === "all" ? all.onclick() : (range.value = x, range.onchange()));
  for (const [i, ok] of answers.entries()) { waiting[i]({ok}); await done[i]; }
  return [range.value, all.attrs["aria-checked"]];
}
(async () => {
  const out = [];
  for (const [steps, answers] of CASES) out.push(await after(steps, answers));
  process.stdout.write(JSON.stringify(out));
})();
"""


def test_a_choice_that_was_not_saved_goes_back_to_what_the_file_has():
    """Also when several were on their way at once: the card never shows as saved what is not."""
    node = shutil.which("node")
    if node is None:
        pytest.skip("no node to run the script with")
    cases = [
        ([60, "all"], [False, False], [40, "true"]),
        ([60, "all"], [False, True], [40, "false"]),
        ([60, 70], [False, False], [40, "true"]),
        ([60, 70], [True, False], [60, "true"]),
        ([60, 70], [False, True], [70, "true"]),
    ]
    values = {"on": True, "volume": 40}
    text = CARD.replace("SCRIPT", (WEB / "sounds.js").read_text("utf-8"))
    text = text.replace("VALUES", json.dumps(values)).replace(
        "CASES", json.dumps([case[:2] for case in cases])
    )
    done = subprocess.run(
        [node, "-"], input=text, capture_output=True, encoding="utf-8", timeout=30
    )
    assert done.returncode == 0, done.stderr
    assert json.loads(done.stdout) == [case[2] for case in cases]
