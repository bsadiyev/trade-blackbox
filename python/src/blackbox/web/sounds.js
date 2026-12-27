// The alert sounds in a page (D134). `card` is the card "Sounds" of the settings, the same in the program and on the
// website. `player` plays the alerts on the website's session screen; the Windows program plays its own, so its session
// screen stays silent. Web Audio and not <audio>: the sounds are read like any other file, and a repeat has no gap.
"use strict";
const TbSounds = (() => {
  const BASE = document.currentScript.src.replace(/sounds\.js.*$/, "");

  // ---- one sound
  let ctx = null, playing = null;
  const files = new Map();
  const context = () => ctx || (ctx = new AudioContext());
  function read(name) {
    if (!files.has(name)) {
      files.set(name, fetch(`${BASE}sounds/${name}.wav`).then((r) => {
        if (!r.ok) throw new Error(String(r.status));
        return r.arrayBuffer();
      }).then((data) => context().decodeAudioData(data)).catch((e) => { files.delete(name); throw e; }));
    }
    return files.get(name);
  }
  let asked = 0;  // the last sound asked for: one that was still being read does not start after it
  function stop() {
    asked++;
    if (playing) try { playing.stop(); } catch (e) { /* it has ended */ }
    playing = null;
  }
  // plays `name` in place of the one that plays now; gives its length in ms
  async function play(name, volume) {
    const mine = ++asked, data = await read(name);
    if (mine !== asked) return 0;
    const source = context().createBufferSource(), gain = context().createGain();
    gain.gain.value = volume / 100;
    source.buffer = data;
    source.connect(gain).connect(context().destination);
    stop();
    source.start();
    playing = source;
    return data.duration * 1000;
  }

  // ---- a timer that also runs while the tab is hidden
  const waits = new Map();
  let ticker = null, count = 0;
  function after(ms, work) {
    if (ticker === null) {
      try {
        ticker = new Worker(`${BASE}ticker.js`);
        ticker.onmessage = (e) => { const w = waits.get(e.data); waits.delete(e.data); if (w) w.work(); };
        ticker.onerror = () => {  // no worker here: the page's own timers, slower in the background
          ticker = false;
          for (const w of waits.values()) setTimeout(w.work, Math.max(0, w.at - Date.now()));
          waits.clear();
        };
      } catch (e) { ticker = false; }
    }
    if (!ticker) { setTimeout(work, ms); return; }
    waits.set(++count, {work, at: Date.now() + ms});
    ticker.postMessage({id: count, ms});
  }

  // ---- the session screen of the website
  const FRESH_MS = 6000;  // an older view: the connection is lost, and nobody knows whether the cause is still there
  const LOCK = "tb-sounds";
  function player(changed) {
    let state = null, seen = 0, last = null, freeAt = 0, waiting = false;
    let mine = !navigator.locks, asked = false, elsewhere = false, missed = false;
    const running = () => ctx !== null && ctx.state === "running";
    // two tabs of one browser do not sound twice: one holds the lock, the next takes over when it closes
    const allowed = () => {
      if (!running()) return;
      missed = false;
      if (navigator.locks && !asked) {
        asked = true;
        navigator.locks.request(LOCK, () => { mine = true; step(); return new Promise(() => {}); }).catch(() => {
          mine = true;
        });
      }
      changed(); step();
    };
    context().onstatechange = allowed;
    const wake = () => { if (!running()) context().resume().then(allowed, () => {}); };
    for (const name of ["pointerdown", "pointerup", "keydown"]) addEventListener(name, wake, true);
    addEventListener("visibilitychange", wake);
    wake();
    // A reload by the browser takes the page's right to sound away, a reload by the page keeps it (D152). So the page
    // answers F5 and Ctrl+R itself. The browser's own button is out of its reach, and so is a reload past the cache.
    addEventListener("keydown", (e) => {
      const r = /^[a-z]$/i.test(e.key) ? e.key.toLowerCase() === "r" : e.code === "KeyR";  // any keyboard layout
      const plain = !e.shiftKey && !e.altKey, ctrl = e.ctrlKey || e.metaKey;
      if (!state || !state.on || !plain || !(e.key === "F5" ? !ctrl : ctrl && r)) return;
      e.preventDefault();
      location.reload();
    });

    async function sound(name) {
      freeAt = Infinity;  // while the file is read
      try { freeAt = Date.now() + await play(name, state.volume); }
      catch (e) { freeAt = Date.now() + 2000; }
    }
    function repeating() {
      const r = state && state.repeat;
      return r && !r.muted && running() && mine && Date.now() - seen < FRESH_MS ? r : null;
    }
    // sets the next repeat; just before it sounds its cause is looked at again
    function step() {
      const r = repeating();
      if (waiting || !r || freeAt === Infinity) return;
      waiting = true;
      after(Math.max(0, freeAt + r.gap_sec * 1000 - Date.now()), async () => {
        waiting = false;
        const now = repeating();
        if (!now) return;
        // a new alert sounded meanwhile: the repeat waits for its end
        if (freeAt + now.gap_sec * 1000 - Date.now() < 20) await sound(now.sound);
        step();
      });
    }
    return {
      // every view: what was told since the one before, and the cause that repeats
      async update(next) {
        const told = next.told || [], first = last === null;
        // an id is the time of the recorder's clock: set back, it would keep every new alert silent
        if (told.length && Math.max(...told.map((x) => x.id)) < last - 60000) last = 0;
        const news = first ? [] : told.filter((x) => x.id > last);
        last = Math.max(last === null ? 0 : last, ...told.map((x) => x.id));
        state = next; seen = Date.now();
        if (!running() && navigator.locks) {
          const held = (await navigator.locks.query()).held || [];
          elsewhere = held.some((x) => x.name === LOCK);
        }
        // an alert that should have been heard, or one that goes on until its cause is gone. With the first view the
        // browser may still be opening the sound
        if (!first && !running() && !elsewhere && (news.length || (next.repeat && !next.repeat.muted))) missed = true;
        if (news.length && running() && mine) await sound(news.sort((a, b) => a.rank - b.rank)[0].sound);
        step();
      },
      // an alert came and the browser allowed no sound. Before that nothing is said: any press turns the sound on
      blocked: () => missed && !!state && state.on && !running() && !elsewhere,
      wake,
      // "Mute" cuts the sound that plays; "Unmute" goes on at once
      mute(on) { if (on) { stop(); freeAt = Math.min(freeAt, Date.now()); } step(); },
    };
  }

  // ---- the card
  const SHAPES = {
    pause: '<path d="M6 1 11.5 11H.5z"/>',
    violation: '<path d="M6 .5 11.5 6 6 11.5.5 6z"/>',
    limit: '<rect x="1" y="1" width="10" height="10" rx="1.5"/>',
    info: '<circle class="o" cx="6" cy="6" r="4.5"/>',
  };
  const LEVEL_NAME = {info: "Quiet note", pause: "Amber alert", violation: "Red alert", limit: "Limit"};  // as on every screen (D138)
  const SPEAKER = '<svg viewBox="0 0 20 20" aria-hidden="true"><path d="M3 8v4h3l4 3.5v-11L6 8zM13 7.5a3.5 3.5 0 0 1 0 5M15.3 5a7 7 0 0 1 0 10"/></svg>';
  const WHY = "https://github.com/bsadiyev/trade-blackbox/blob/main/docs/sounds.md";
  // title, what it is, rows: its name in the settings, the level it looks like, title, what happened, and what the badge
  // of a repeat says (none: it never repeats)
  const GROUPS = [
    ["Act now", "You can still fix it. Repeat sounds until you do, or until you press Mute on the session screen.", [
      ["no_stop", "violation", "No stop", "An open position has no stop.", "continuous until a stop is set"],
      ["stop_moved", "violation", "Stop moved away", "The stop is further from the entry than it was.", "every 5 s until it is back"],
      ["after_limit", "violation", "Entry after the limit", "A new position, or an add to one, after your day was over.", "every 5 s until it is closed"],
      ["no_plan", "pause", "Entry without a plan", "The first trade before today's plan is set.", "every 15 s until it is set"],
    ]],
    ["Stop and think", "It has happened. One signal is enough.", [
      ["limit", "limit", "Limit reached", "One of your limits: the day is over."],
      ["violation", "violation", "Other red alerts", "Size added, an entry outside your hours, and the like."],
      ["pause", "pause", "Other amber alerts", "A losing streak, a fast re-entry, above your usual risk."],
    ]],
    ["Good to know", "Nothing to do now.", [
      ["info", "info", "Quiet notes", "A short time without a stop, and the like."],
    ]],
  ];
  const FILES = [
    ["pause", "No stop, and amber alerts"], ["violation", "Stop moved away, and other red alerts"], ["after_limit", "Entry after the limit"],
    ["no_plan", "Entry without a plan"], ["limit", "Limit reached"], ["info", "Quiet notes"],
  ];
  const make = (tag, cls, text) => {
    const e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text) e.textContent = text;
    return e;
  };

  // `el`: an empty section. `load()` gives {values, available, error, off, top}, `save(changes)` {ok, message, values},
  // `listen(kind, volume)` plays one sound and ends with it, `hush()`, where there is one, cuts it. A choice is saved at once: the settings lock has nothing to
  // say here. `off` and `top` say which sounds have no rule that is on (D161). Gives a function that reads them again.
  async function card(el, {load, save, listen, hush = null}) {
    const got = await load();
    if (!got || !got.values) return;
    let values = got.values, saved = got.values;  // as shown, and as the file has them
    const head = make("div", "tb-sounds-h"), lead = make("p", "tb-sounds-lead"), silent = make("p", "tb-sounds-lead"),
      rows = make("div"), message = make("p", "tb-sounds-msg"), why = make("a", "", "Why an airplane? ↗");
    el.classList.add("tb-sounds");
    message.setAttribute("role", "status");
    const draws = [];
    const draw = () => draws.forEach((f) => f());
    // Each choice is sent at once, so that leaving the page loses none. Two about one setting may then be saved in the
    // other order: when both are answered, what the card shows is sent once more
    const going = new Map(), unsure = new Set();
    async function set(changes) {
      const names = Object.keys(changes);
      values = {...values, ...changes};
      draw();
      message.textContent = "";
      for (const k of names) going.set(k, (going.get(k) || 0) + 1);
      const r = await save(changes);
      const ok = !!(r && r.ok);
      for (const k of names) {
        going.set(k, going.get(k) - 1);
        if (ok && going.get(k)) unsure.add(k);
      }
      if (ok) saved = {...saved, ...changes};
      else {  // back to the file, but for a setting that was changed again meanwhile
        const back = Object.keys(changes).filter((k) => values[k] === changes[k]);
        values = {...values, ...Object.fromEntries(back.map((k) => [k, saved[k]]))};
        draw();
      }
      message.textContent = ok ? r.message || "" : `Not saved. ${(r && (r.message || r.error)) || "Try again."}`;
      const last = names.filter((k) => !going.get(k)), again = last.filter((k) => unsure.delete(k));
      if (again.length) return set(Object.fromEntries(again.map((k) => [k, values[k]])));
      const other = last.filter((k) => values[k] !== saved[k]);  // an earlier choice was saved after a later one was not
      if (other.length) {
        values = {...values, ...Object.fromEntries(other.map((k) => [k, saved[k]]))};
        draw();
      }
      return ok;
    }

    // the title and what the sounds are; under them, in one line, the volume and the master switch
    const volume = make("div", "tb-sounds-vol"), label = make("label", "", "Volume"), range = make("input"), out = make("output");
    range.type = "range"; range.id = "soundVolume"; range.min = 10; range.max = 100; range.step = 5;
    label.htmlFor = range.id; out.htmlFor = range.id;
    let sliding = false;  // under the finger: an answer about another choice does not move it
    range.oninput = () => { sliding = true; out.textContent = `${range.value}%`; };
    range.onchange = () => { sliding = false; return set({volume: Number(range.value)}); };
    volume.append(label, range, out);
    const master = onOff("All sounds", () => values.on, (on) => set({on}));
    master.append(make("span", "", "All sounds"));
    draws.push(() => {
      if (!sliding) { range.value = values.volume; out.textContent = `${values.volume}%`; }
      el.classList.toggle("is-silent", !values.on);
      lead.hidden = !values.on; silent.hidden = values.on;
    });
    const title = make("h2", "", "Sounds");
    head.append(volume, master);
    why.href = WHY; why.target = "_blank"; why.rel = "noopener";
    lead.append(got.available ? "Modeled on airplane signals: clear at once, even under pressure. "
      : "The program plays sounds on Windows only. On this computer the alerts show on the screen. ", why);
    silent.textContent = "All sounds are off. Alerts still show on the screen, and your choices are kept.";

    // two states are a switch, three are a choice
    function onOff(name, get, put) {
      const b = make("button", "tb-sounds-sw");
      b.type = "button"; b.setAttribute("role", "switch"); b.setAttribute("aria-label", name);
      b.append(make("i"));
      b.onclick = () => put(!get());
      draws.push(() => b.setAttribute("aria-checked", String(get())));
      return b;
    }
    function choice(name, key) {
      const box = make("fieldset", "tb-sounds-modes");
      box.setAttribute("aria-label", name);
      for (const [mode, text] of [["off", "Off"], ["once", "Once"], ["repeat", "Repeat"]]) {
        const l = make("label"), input = make("input");
        input.type = "radio"; input.name = key; input.value = mode;
        input.onchange = () => set({[key]: mode});
        draws.push(() => { input.checked = values[key] === mode; });
        l.append(input, text);
        box.append(l);
      }
      return box;
    }
    const notes = [], ruleless = make("p", "tb-sounds-top");
    notes.push(() => {
      ruleless.hidden = !got.top;
      ruleless.replaceChildren(...(got.top ? [make("b", "", got.top[0]), ` ${got.top[1]}`] : []));
    });
    let now = null;
    for (const [title, about, list] of GROUPS) {
      const group = make("section", "tb-sounds-g");
      group.append(make("h3", "", title), make("p", "", about));
      for (const [kind, level, name, what, badge] of list) {
        const key = `${kind}_mode`, line = make("div", "tb-sounds-l"), text = make("div"), top = make("div", "tb-sounds-n", name),
          ear = make("button", "tb-sounds-ear");
        line.innerHTML = `<svg class="tb-shape is-${level}" viewBox="0 0 12 12" role="img"><title>${LEVEL_NAME[level]}</title>${SHAPES[level]}</svg>`;
        if (badge) {
          const b = make("span", "tb-sounds-b", badge);
          draws.push(() => { b.hidden = values[key] !== "repeat"; });
          top.append(b);
        }
        const told = make("div", "tb-sounds-w", what), why = make("b");
        told.append(" ", why);
        notes.push(() => {
          why.textContent = got.off?.[kind] || "";
          line.classList.toggle("is-idle", !!got.off?.[kind] && kind !== "after_limit");  // that one still sounds
        });
        text.append(top, told);
        const pick = badge ? choice(`Sound: ${name}`, key)
          : onOff(`Sound: ${name}`, () => values[key] !== "off", (on) => set({[key]: on ? "once" : "off"}));
        draws.push(() => { line.classList.toggle("is-off", values[key] === "off"); pick.disabled = !values.on || !!got.error; });
        ear.type = "button"; ear.innerHTML = SPEAKER; ear.title = "Listen";
        ear.setAttribute("aria-label", `Listen: ${name}`);
        ear.disabled = !got.available;
        ear.onclick = async () => {  // always heard, also with this sound or all of them off
          if (now) now.ear.classList.remove("on");
          if (now && now.ear === ear && hush) { now = null; hush(); return; }  // a second press stops it
          const run = now = {ear};
          ear.classList.add("on");
          message.textContent = "";
          const r = await Promise.resolve(listen(kind, Number(range.value))).catch(() => ({ok: false}));
          if (now === run && r && r.ok === false) message.textContent = r.message || "The sound could not be played.";
          if (now === run) { ear.classList.remove("on"); now = null; }
        };
        line.append(text, pick, ear);
        group.append(line);
      }
      rows.append(group);
    }

    // the trader's own files: in the program only, where a path means something
    const own = make("details", "tb-sounds-own");
    if ("pause" in values) {
      own.append(make("summary", "", "Your own .wav files"), make("p", "tb-sounds-w", "The full path of a .wav file on this PC. An empty line is the program's own sound."));
      for (const [name, title] of FILES) {
        const l = make("label", "", title), input = make("input");
        input.type = "text"; input.spellcheck = false; input.autocomplete = "off"; input.placeholder = "the program's own sound";
        input.onchange = async () => {
          const typed = input.value;
          if (!await set({[name]: typed.trim().replace(/^"(.*)"$/, "$1")})) input.value = typed;
        };
        draws.push(() => { input.value = values[name]; });
        l.append(input);
        own.append(l);
      }
    }
    notes.forEach((f) => f());
    el.replaceChildren(title, lead, silent, head, ruleless, rows, ...("pause" in values ? [own] : []), message);
    if (got.error) {  // said at the top: nothing below can be changed
      title.after(make("p", "tb-sounds-msg is-fault", `The settings file has an error, and nothing can be saved: ${got.error}`));
      range.disabled = master.disabled = true;
      for (const input of own.querySelectorAll("input")) input.disabled = true;
    }
    draw();
    return async () => {
      const next = await load().catch(() => null);
      if (!next) return;
      got.off = next.off; got.top = next.top;
      notes.forEach((f) => f());
    };
  }

  // "Listen" on the website: the page plays it itself
  const FILE_OF = {no_stop: "pause", stop_moved: "violation"};
  async function listen(kind, volume) {
    const mine = asked;
    await context().resume();
    if (mine !== asked) return;  // stopped before it began
    const ms = await play(FILE_OF[kind] || kind, volume);
    await new Promise((done) => setTimeout(done, ms));
  }

  return {card, player, after, listen, hush: stop};
})();
