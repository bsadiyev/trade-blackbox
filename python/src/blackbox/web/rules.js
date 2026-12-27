// The Rules page (D139), one for the website, the demo and the program. The server describes it (`schema`: sections,
// rules, fields and their words) and answers from when each edit counts; nothing of the modes is worked
// out here. Three states: in force today (`in_force`), saved (`current`) and the draft on the screen. While the trader
// types, nodes are updated and never rebuilt, so the cursor and a press are not lost.
// A new trader first gets four numbers and three questions (D140); "Quick setup" is the same over the saved rules.
"use strict";
const TbRules = (() => {
  const LEVEL_NAME = {info: "Quiet note", pause: "Amber alert", violation: "Red alert", limit: "Limit"};  // as on every screen (D138)
  const SHAPES = {
    info: '<circle class="o" cx="6" cy="6" r="4.5"/>',
    pause: '<path d="M6 1 11.5 11H.5z"/>',
    violation: '<path d="M6 .5 11.5 6 6 11.5.5 6z"/>',
    limit: '<rect x="1" y="1" width="10" height="10" rx="1.5"/>',
  };
  const ONE = {trades: "trade", losses: "loss", breaks: "break", alerts: "alert", "re-entries": "re-entry", entries: "entry", changes: "change", rules: "rule"};
  const ZONES = ["America/New_York", "America/Chicago", "Europe/London", "UTC"];
  const ZONE = Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC";
  const TIME = /^([01]?\d|2[0-3]):[0-5]\d$/, NUMBER = /^(\d+\.?\d*|\.\d+)$/;
  const NB = "\u00a0";

  const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);
  // "1,5" is one and a half, "1,000" and "12,500.50" are thousands; "0,125" is no group of thousands
  function clean(raw) {
    const s = String(raw ?? "").trim();
    return /^[1-9]\d{0,2}(,\d{3})+(\.\d*)?$/.test(s) ? s.replaceAll(",", "") : s.replace(",", ".");
  }
  const lower = (s) => s.charAt(0).toLowerCase() + s.slice(1);
  const upper = (s) => s.charAt(0).toUpperCase() + s.slice(1);
  const plural = (n, word) => n + NB + (n === 1 ? ONE[word] : word);
  function el(tag, cls, ...inside) {
    const e = document.createElement(tag);
    if (cls) e.className = cls;
    e.append(...inside);
    return e;
  }
  function drawn(markup) { const box = document.createElement("template"); box.innerHTML = markup; return box.content.firstElementChild; }
  function shape(level) {
    if (!Object.keys(SHAPES).includes(level)) level = "info";  // it goes into markup
    const s = drawn(`<svg class="tb-shape is-${level}" viewBox="0 0 12 12" role="img"><title>${LEVEL_NAME[level]}</title>${SHAPES[level]}</svg>`);
    s.dataset.level = level;
    return s;
  }
  const chevron = () => drawn('<svg class="ch" viewBox="0 0 12 12" aria-hidden="true"><path d="M2 4l4 4 4-4"/></svg>');

  // ---- values in words, as `layout.value_text` on the server
  function number(x) {
    const [whole, part] = String(x).split(".");
    return whole.replace(/\B(?=(\d{3})+(?!\d))/g, NB) + (part === undefined ? "" : "." + part);
  }
  const duration = (sec) => sec >= 60 && sec % 60 === 0 ? sec / 60 + NB + "min" : sec + NB + "s";
  // "local" is the clock of the computer that checks the rules: on the website the server's, for a rule that is on. One
  // that is off gets the browser's zone when it is turned on (D137)
  let onSite = false;
  const city = (zone, on) => zone === "local" && onSite && on ? "Server time"
    : zone === "local" || zone === ZONE ? "Your time" : zone.split("/").pop().replaceAll("_", " ");
  function text(f, v, beside) {
    if (typeof v !== "number") return f.kind === "timezone" ? city(v, beside?.enabled) : (f.choices.find(([c]) => c === v) || [v, String(v)])[1];
    if (f.seconds) return duration(v);
    let unit = f.unit, prefix = f.prefix;
    if (f.units) { unit = f.units[1][beside[f.units[0]]]; if (unit === "USD") [unit, prefix] = ["", "$"]; }
    if (v === 1 && ONE[unit]) unit = ONE[unit];
    return prefix + number(v) + (/^[%×]?$/.test(unit) ? "" : NB) + unit;
  }

  // from which risk the rule about the usual risk speaks, in USD; also under that number on the day plan
  const riskAlert = (base, k, quiet) => `${quiet ? "note" : "alert"} above $${number(+(base * k).toFixed(2))}`;

  // the value of a rule in its line; t: a setting in words, v: the settings. "" is a number the trader has not set yet
  const VALUE = {
    daily_limit: (t) => t("max"),
    session_deadline: (t) => t("minutes"),
    state_counter: (t, v) => t("threshold") + (v.severity === "limit" ? "" : " · " + lower(LEVEL_NAME[v.severity])),
    day_closed: () => "",  // always on: said in place of the switch (D161)
    firm_limit: () => "",
    resting_order: () => "",
    cross_account: () => "during a pause or limit",
    after_violations: (t, v) => `${t("violations")} · ${v.action === "reminder" ? "reminder" : "every entry is reported"}`,
    size_vs_base: (t, v) => v.base_usd > 0 ? `${t("base_usd")} · ${riskAlert(v.base_usd, v.k, v.severity === "info")}` : "",
    stop_within: (t) => `within ${t("seconds")}`,
    no_stop: (t) => `alert after ${t("alert_sec")}`,
    stop_widened: () => "once per trade",
    no_add_to_loser: () => "every add",
    size_increase: (t) => `after ${t("entry_window_sec")}`,
    trading_hours: (t, v) => `${v.start}–${v.end} · ${t("timezone")}`,
    warmup: (t) => `first ${t("minutes")}`,
    scheduled_break: (t) => `${t("minutes")} after ${t("after_min")}`,
    no_plan: () => "first entry",
    fast_reentry: (t) => `within ${t("window_sec")}`,
    loss_streak: (t, v) => `${plural(v.losses, "losses")} · ${t("countdown_sec")} pause`,
    same_side_chain: (t) => t("reentries"),
    tilt_burst: (t, v) => [v.entries && plural(v.entries, "entries"), v.loss_r && t("loss_r")].filter(Boolean).join(" or ") +
      (v.entries || v.loss_r ? ` in ${t("window_min")}` : "not counted"),
    peak_giveback: (t) => `${t("giveback_pct")} from ${t("min_peak")}`,
    risk_zone: (t) => t("threshold"),
  };

  // what is wrong with a number, in a few words; f: the field as the server describes it (also the day plan's)
  function badNumber(f, v) {
    const zero = f.min === 0 && !f.above, say = f.seconds ? duration : number;
    if (typeof v !== "number" || (v === 0 && !zero)) return zero ? "0 or more" : "A number above 0";
    if (f.whole && !Number.isInteger(v)) return "A whole number";
    if (v < f.min || (f.max !== null && v > f.max)) return f.max === null ? `${say(f.min)} or more` : `${say(f.min)} to ${say(f.max)}`;
    return "";
  }

  // a list of the kit; its width is that of its longest choice
  function choice(options, value, levels) {
    const s = el("wa-select");
    for (const [c, words] of options) {
      const line = el("wa-option", "", words);
      line.value = c;
      if (levels) { const sign = shape(c); sign.slot = "start"; line.append(sign); line.label = words; }
      s.append(line);
    }
    s.setAttribute("value", value);
    s.value = value;
    s.style.setProperty("--chars", Math.max(...options.map(([, words]) => words.length)));
    return s;
  }

  // ---- the menu of a page in sections, here, on the Guide and on the day plan: under 1024 px a row that scrolls. The section shown is
  // brought into it only when it is cut off, and the row fades where it goes on. Returns: do that now
  function menu(nav) {
    const fade = () => nav.classList.toggle("more", nav.scrollWidth - nav.clientWidth - nav.scrollLeft > 4);
    const toCurrent = () => {
      const at = nav.querySelector("[aria-current]");
      if (at && nav.scrollWidth > nav.clientWidth) {
        const row = nav.getBoundingClientRect(), box = at.getBoundingClientRect();
        if (box.left < row.left + 4) nav.scrollLeft += box.left - row.left - 20;
        else if (box.right > row.right - 44) nav.scrollLeft += box.right - row.right + 64;
      }
      fade();
    };
    nav.addEventListener("scroll", fade, {passive: true});
    new ResizeObserver(toCurrent).observe(nav);  // also when its tab is opened
    return toCurrent;
  }

  // ---- the page. o: load, preview, save and own (requests; own: "I'll set them myself"), changed (after every edit),
  // loaded (what the server sent), started (the first rules are saved and the trader was led to them)
  function page(root, o) {
    let data = null;     // GET api/rules
    let draft = null;    // the settings on the screen in the structure of alerts.toml; a wrong value is kept as typed
    let mode = "";       // the mode chosen on the screen, by its id
    let answer = null;   // what the server says about the draft: its edits in words, what waits
    let asked = 0, timer = 0, fresh = false, failed = "", said = "";
    let section = "limits", reviewing = false, byMode = false;
    let choosing = false, chosen = false;  // the first rules are on the screen; they were chosen on this page
    let led = "";        // what the home page says of the recording, above the first step
    const pressed = new Set();  // questions answered by a press, not left as they were offered
    const opened = new Set(), tuned = new Set(), units = new Map();
    let rows = [];       // what is on the screen: {update}
    let skew = 0;        // ms to add to this device's clock: the next trading day comes by the server's
    const now = () => Date.now() + skew;
    const KNOWS = "tb-modes-known";  // this browser has said once what became of the "Settings lock" switch
    let knows = false;
    try { knows = !!localStorage.getItem(KNOWS); } catch (e) { /* storage is off: said again on the next visit */ }
    function knowsModes() {
      knows = true;
      try { localStorage.setItem(KNOWS, "1"); } catch (e) { /* said again on the next visit */ }
    }
    // a request that did not go through is said, whatever went wrong, and leaves no dead button
    async function sent(request) {
      let r = null;
      try { r = await request(); } catch (e) { /* said below */ }
      return r?.ok ? r : {...r, ok: false, message: r?.message || "It did not work. Try again."};
    }

    const own = () => !!data.own, demo = () => !!data.site, program = () => !data.own && !data.site;
    const saved = (name) => name ? data.current.rules[name] : data.current.outcome;
    const every = () => data.schema.sections.flatMap((s) => s.rules);
    function described(name, v) {
      const fits = (r) => r.template === v.template && Object.entries(r.fixed).every(([k, x]) => v[k] === x);
      return every().find((r) => r.name === name && fits(r)) || every().find(fits);
    }
    const fieldsOf = (name) => name ? described(name, draft.rules[name]).fields.filter((f) => program() || !f.program) : data.schema.bands.fields;
    const shown = (f, v) => !f.when || f.when[1].includes(v[f.when[0]]);
    const titleOf = (name) => {
      const r = described(name, draft.rules[name]);
      return r.name === name ? r.title : name.replaceAll("_", " ");
    };

    // what is wrong with a value, in a few words. One that is in the file is left alone: the program took it
    function wrong(f, v, was) {
      if (same(v, was)) return "";
      if (f.kind === "time") return TIME.test(v) ? "" : "A time, HH:MM";
      if (f.param === "counts") return v.length ? "" : "Choose at least one";
      return f.kind === "int" || f.kind === "float" ? badNumber(f, v) : "";
    }
    const byClock = (v) => "timezone" in v && (v.mode || "time") === "time";
    const values = (name) => name ? draft.rules[name] : draft.outcome;
    const wrongIn = (name) => fieldsOf(name).find((f) => shown(f, values(name)) && wrong(f, values(name)[f.param], saved(name)[f.param]));
    function firstWrong() {
      for (const name of Object.keys(draft.rules)) {
        const f = wrongIn(name);  // also in a rule that is off: saving would drop the value without a word
        if (f) return {name, f};
      }
      const f = wrongIn("");
      return f ? {name: "", f} : null;
    }
    function differs(name) {
      const v = values(name), was = saved(name);
      return v.enabled !== was.enabled || fieldsOf(name).some((f) => shown(f, v) && !wrong(f, v[f.param], was[f.param]) &&
        (!same(v[f.param], was[f.param]) || (f.units && v[f.units[0]] !== was[f.units[0]])));
    }
    const dirty = () => !!data && !choosing && (Object.keys(data.current.rules).some((n) => !draft.rules[n] || differs(n)) || differs("") ||
      mode !== data.saved_mode || !!firstWrong());

    const modeOnly = () => mode !== data.saved_mode && !firstWrong() && !differs("") && Object.keys(data.current.rules).every((n) => draft.rules[n] && !differs(n));
    // the draft as the server takes it: a value it would refuse goes as it is saved
    function payload() {
      const out = structuredClone(draft);
      for (const name of ["", ...Object.keys(out.rules)]) {
        const v = name ? out.rules[name] : out.outcome;
        for (const f of fieldsOf(name)) if (wrong(f, v[f.param], saved(name)[f.param])) v[f.param] = structuredClone(saved(name)[f.param]);
      }
      out.telegram = structuredClone(data.current.telegram);  // saved with the notifications
      return {settings: out, mode, timezone: ZONE};
    }

    const nextAt = () => new Date(data.next_start_ms).toLocaleTimeString("en-GB", {hour: "2-digit", minute: "2-digit"});
    // a sentence of the server: where it says {tomorrow}, the time on the trader's clock stands beside the word
    const clock = (s) => s.split("{tomorrow}").flatMap((x, i) => i ? ["tomorrow, ", el("span", "m", nextAt()), " your time", x] : [x]);

    // ---- the server's answer
    function touched() {
      said = failed = "";
      fresh = false;
      news = [];
      clearTimeout(timer);
      if (choosing) {  // not compared with the saved ones; asked only whether a limit is passed already
        if (data.traded) timer = setTimeout(ask, 150);
        update();
        return o.changed();
      }
      if (dirty() && modeOnly()) reviewing = byMode = true;
      else if (byMode) reviewing = byMode = false;  // opened by itself, not by a press
      if (!dirty()) { asked++; answer = null; reviewing = false; }
      else timer = setTimeout(ask, 150);
      update();
      o.changed();
    }
    async function ask() {
      const n = ++asked, r = await sent(() => o.preview(payload()));
      if (n !== asked) return;
      fresh = !!r.ok;
      failed = r.ok ? "" : r.message;
      if (r.ok) answer = r.preview;
      update();
    }
    // from when a change of a rule counts, as the server says it; name: "" for the bands
    const WHEN = {tomorrow: "from tomorrow", session: "from the next session", pause: "from the next pause", ends: "ends your day"};
    const whenOf = (name) => {
      const mine = (answer ? answer.edits : data.waits).filter((e) => !e.section && (e.rule || "") === name);
      return ["ends", ...Object.keys(WHEN)].find((w) => mine.some((e) => e.when === w)) || (mine.some((e) => e.would) ? "would" : "");
    };
    function waiting(name) {
      const when = whenOf(name);
      if (when === "would") return "Steady would hold this until tomorrow";
      if (when === "ends") return WHEN.ends;
      if (when === "pause" || when === "session") return (draft.rules[name].enabled ? "" : "off ") + WHEN[when];
      if (!when) return "";
      const v = draft.rules[name], today = data.in_force.rules[name], now = wrongIn(name) ? "—" : valueText(name, v);
      const before = today && today.template === v.template ? valueText(name, today) : "";
      return (v.enabled ? "" : "off ") + "from tomorrow" + (v.enabled && before && before !== now ? `, today: ${before}` : "");
    }

    // ---- one field
    let ids = 0;
    function numberField(name, f, node, note) {
      const input = document.createElement("input"), box = el("span", "in"), id = `rf${++ids}`, key = `${name}|${f.param}`;
      const unit = () => units.get(key) || (values(name)[f.param] >= 60 && values(name)[f.param] % 60 === 0 ? "min" : "s");
      const typed = () => {
        const v = values(name)[f.param];
        return typeof v !== "number" ? v : f.seconds && unit() === "min" ? String(+(v / 60).toFixed(3)) : String(v);
      };
      const label = el("label", "", f.label);
      label.htmlFor = input.id = id;
      input.inputMode = "decimal"; input.autocomplete = "off"; input.spellcheck = false;
      input.setAttribute("aria-describedby", note.id);
      const prefix = el("em", "", f.prefix), suffix = el("em", "", f.unit);
      box.append(prefix, input);
      input.addEventListener("input", () => {
        const raw = clean(input.value);
        if (f.seconds) units.set(key, unit());
        values(name)[f.param] = !NUMBER.test(raw) ? raw : f.seconds && unit() === "min" ? Math.round(Number(raw) * 60000) / 1000 : Number(raw);
        touched();
      });
      input.addEventListener("change", () => { input.value = typed(); });
      let select = null;
      if (f.seconds || f.units) {
        select = f.seconds ? choice([["s", "s"], ["min", "min"]], unit()) : choice(Object.entries(f.units[1]), values(name)[f.units[0]]);
        select.classList.add("unit");
        select.label = `${f.label}, unit`;
        select.addEventListener("change", () => {
          if (f.units) values(name)[f.units[0]] = select.value;
          else {  // the number stays as typed: 10 s becomes 10 min
            const v = values(name)[f.param], from = unit();
            units.set(key, select.value);
            if (typeof v === "number" && from !== select.value) values(name)[f.param] = select.value === "min" ? v * 60 : Math.round(v / 60 * 1000) / 1000;
          }
          touched();
        });
        box.append(select);
        box.classList.add("has-unit");
      } else if (f.unit) box.append(suffix);
      input.value = typed();
      node.append(label, box, note);
      return (error) => {
        box.classList.toggle("bad", !!error);
        input.setAttribute("aria-invalid", !!error);
        prefix.hidden = !f.prefix;
      };
    }
    function timeField(name, f, node, note) {
      const input = document.createElement("input"), box = el("span", "in", input), label = el("label", "", f.label);
      label.htmlFor = input.id = `rf${++ids}`;
      input.placeholder = "HH:MM"; input.autocomplete = "off"; input.maxLength = 5;
      input.setAttribute("aria-describedby", note.id);
      input.value = values(name)[f.param];
      input.addEventListener("input", () => {
        const raw = input.value.trim();
        values(name)[f.param] = TIME.test(raw) ? raw.padStart(5, "0") : raw;
        touched();
      });
      input.addEventListener("change", () => { input.value = values(name)[f.param]; });
      node.append(label, box, note);
      return (error) => { box.classList.toggle("bad", !!error); input.setAttribute("aria-invalid", !!error); };
    }
    function choiceField(name, f, node, note) {
      const now = values(name)[f.param];
      let options = f.choices.filter(([c, , offered]) => offered || c === now || (program() && f.param === "action"));
      if (f.kind === "timezone") {
        const mine = program() ? "local" : ZONE, zone = program() || now !== "local" ? now : ZONE;
        options = [[mine, `Your time (${ZONE.split("/").pop().replaceAll("_", " ")})`]];
        for (const z of [...ZONES, zone]) if (!options.some(([x]) => x === z) && (z !== ZONE || z === zone)) options.push([z, z.split("/").pop().replaceAll("_", " ")]);
      }
      const s = choice(options, f.kind === "timezone" && !program() && now === "local" ? ZONE : now, f.levels);
      s.label = f.label;
      s.addEventListener("change", () => {
        const was = saved(name);  // in a rule that is off, "Your time" is still what the file says
        const same = f.kind === "timezone" && s.value === ZONE && was.timezone === "local" && !(was.enabled && byClock(was));
        values(name)[f.param] = same ? "local" : s.value;
        touched();
      });
      node.append(s, note);
      return () => {
        if (!f.levels) return;
        const level = values(name)[f.param], sign = s.querySelector(":scope > .tb-shape");
        if (sign?.dataset.level === level) return;
        sign?.remove();
        const next = shape(level);
        next.slot = "start";
        s.prepend(next);
      };
    }
    // the alerts that count: chips that can be taken away, and a list to add from
    function chipsField(name, f, node, note) {
      const box = el("div", "chips");
      box.setAttribute("role", "group");
      box.setAttribute("aria-label", f.label);
      const words = (c) => upper((f.choices.find(([x]) => x === c) || [c, c.replaceAll("_", " ")])[1]);
      function draw(focus) {
        const list = values(name)[f.param], rest = f.choices.filter(([c]) => !list.includes(c)).map(([c]) => [c, words(c)]);
        const put = (next, at) => { values(name)[f.param] = next; draw(at); touched(); };
        box.replaceChildren(...list.map((c, i) => {
          const off = el("button", "", "×");
          off.type = "button";
          off.setAttribute("aria-label", `Do not count: ${words(c)}`);
          off.addEventListener("click", () => put(list.filter((x) => x !== c), i));
          return el("span", "chip", words(c), off);
        }));
        if (rest.length) {
          const add = choice(rest, "");
          add.label = "Add an alert";
          add.placeholder = "Add";
          add.className = "add";
          // the order of the file stays, so taking an alert away and adding it back is no change
          add.addEventListener("change", () => {
            if (!add.value) return;
            const was = saved(name)[f.param], next = [...list, add.value];
            put([...was.filter((c) => next.includes(c)), ...next.filter((c) => !was.includes(c))], -1);
          });
          box.append(add);
        }
        if (focus !== undefined) (box.querySelectorAll(".chip button")[focus] || box.querySelector(".add") || box.querySelector(".chip button"))?.focus();
      }
      draw();
      node.classList.add("wide");
      node.append(box, note);
      return () => {};
    }
    function placesField(name, f, node, note) {
      const box = el("div", "places");
      for (const [c, words] of f.choices) {
        const b = el("wa-checkbox", "", words);
        b.checked = values(name)[f.param].includes(c);
        b.addEventListener("change", () => {
          const on = new Set(values(name)[f.param]);
          if (b.checked) on.add(c); else on.delete(c);
          values(name)[f.param] = f.choices.map(([x]) => x).filter((x) => on.has(x));
          touched();
        });
        box.append(b);
      }
      box.setAttribute("role", "group");
      box.setAttribute("aria-label", f.label);
      node.classList.add("wide");
      node.append(el("span", "name", f.label), box, note);
      return () => {};
    }
    function field(name, f) {
      const node = el("div", "fl"), note = el("small");
      note.id = `rn${++ids}`;
      const kind = {int: numberField, float: numberField, time: timeField, choice: choiceField, timezone: choiceField}[f.kind] ||
        (f.param === "counts" ? chipsField : placesField);
      const control = kind(name, f, node, note);
      if (program()) node.title = `In alerts.toml: ${f.param}`;
      node.dataset.param = f.param;
      return {f, node, update() {
        const v = values(name), error = wrong(f, v[f.param], saved(name)[f.param]);
        node.hidden = !shown(f, v);
        control(error);
        if (note.textContent !== (error || f.note)) note.textContent = error || f.note;
        note.className = error ? "err" : "";
        if (error) note.setAttribute("role", "alert"); else note.removeAttribute("role");
      }};
    }

    // ---- one rule: its line, and its fields once it is opened
    function valueText(name, v) {
      const by = Object.fromEntries(fieldsOf(name).map((f) => [f.param, f]));
      return VALUE[v.template]((param) => text(by[param], v[param], v), v);
    }
    function row(name, removable) {
      const v = draft.rules[name], r = described(name, v), title = titleOf(name);
      const node = el("div", "r"), head = el("button", "ro"), value = el("span", "v"), wait = el("small"), body = el("div", "f");
      const sw = el("wa-switch", "", el("span", "sr", title));
      const said = document.createTextNode("");
      head.type = "button";
      body.id = `rb${++ids}`;
      head.setAttribute("aria-controls", body.id);
      value.append(said, wait);
      const label = el("span", "n", title);
      if (r.name !== name) label.append(" ", el("span", "own", lower(r.title)));
      head.append(shape("info"), label, value, chevron());
      sw.checked = !!v.enabled;
      sw.addEventListener("change", () => {
        v.enabled = sw.checked;
        if (!v.enabled && wrongIn(name)) {  // turned off, it does not hold up the saving
          for (const f of fieldsOf(name)) if (wrong(f, v[f.param], saved(name)[f.param])) { v[f.param] = structuredClone(saved(name)[f.param]); units.delete(`${name}|${f.param}`); }
          body.replaceChildren();
          fields = null;
        }
        touched();
      });
      head.addEventListener("click", () => {
        if (opened.has(name)) opened.delete(name); else opened.add(name);
        me.update();
      });
      node.append(el("div", "rh", head, r.always ? el("span", "always", "Always on") : sw), body);
      node.dataset.rule = name;

      const about = el("p");
      let fields = null;
      function fill() {
        fields = fieldsOf(name).map((f) => field(name, f));
        const main = el("div", "fs", ...fields.filter((x) => !x.f.fine && !x.f.program).map((x) => x.node));
        const less = fields.filter((x) => x.f.fine).map((x) => x.node), places = fields.filter((x) => x.f.program).map((x) => x.node);
        body.append(about, main);
        if (name === "after_violations" && !demo() && data.traded) body.append(el("p", "always-waits", "In every mode a looser change here waits until tomorrow."));
        if (less.length) {
          const more = el("details", "more", el("summary", "", "Fine tuning"), el("div", "fs", ...less));
          more.open = tuned.has(name);
          more.addEventListener("toggle", () => { if (more.open) tuned.add(name); else tuned.delete(name); });
          body.append(more);
        }
        body.append(...places);
        if (program()) body.append(el("p", "file", "In alerts.toml: ", el("code", "", `[rules.${name}]`)));
        if (removable) {
          const off = el("button", "b", "Remove this rule");
          off.type = "button";
          off.addEventListener("click", () => { delete draft.rules[name]; draw(); touched(); });
          body.append(off);
        }
      }
      const me = {update() {
        const open = opened.has(name);
        if (open && !fields) fill();
        node.classList.toggle("open", open);
        node.classList.toggle("off", !v.enabled);
        head.setAttribute("aria-expanded", open);
        body.hidden = !open;
        const now = wrongIn(name) ? "—" : valueText(name, v);
        said.data = now || (r.always ? "" : v.enabled ? "Set your usual risk" : "not set");
        value.classList.toggle("need", !now && !r.always && v.enabled);
        wait.textContent = waiting(name);
        const level = v.template === "after_violations" && v.action === "reminder" ? "info" : v.severity, sign = head.firstElementChild;
        if (sign.dataset.level !== level) sign.replaceWith(shape(level));
        if (!fields) return;
        about.textContent = Array.isArray(r.text) ? r.text[1][v[r.text[0]]] : r.text;
        for (const x of fields) x.update();
      }};
      return {...me, node};
    }

    // ---- the first step, and "Quick setup" (D140) over the saved rules: four numbers and three questions. Both write into
    // the draft, so an edit made here and one made in a section are the same edit
    const quick = () => data.schema.quick;
    const numberFor = (name) => quick().numbers.find((n) => n.rule === name);
    const fieldFor = (n) => fieldsOf(n.rule).find((f) => f.param === n.param);
    const zeroIsNone = (n) => { const f = fieldFor(n); return f.min === 0 && !f.above; };  // 0 is a rule without its number
    const used = (name, v) => { const n = numberFor(name); return v.enabled && !(n && v[n.param] === 0 && zeroIsNone(n)); };

    function begin() {  // the first step: every rule off, whatever the defaults are
      draft = structuredClone(data.defaults);
      mode = picked || data.default_mode;
      draft.telegram = structuredClone(data.current.telegram);
      for (const [name, v] of Object.entries(draft.rules)) v.enabled = !!described(name, v)?.always;
    }
    function setNumber(n, raw) {
      const v = draft.rules[n.rule], was = saved(n.rule), typed = clean(raw);
      if (typed && !(choosing && Number(typed) === 0 && zeroIsNone(n))) {
        v.enabled = true;
        v[n.param] = NUMBER.test(typed) ? Number(typed) : typed;
      } else if (!choosing && zeroIsNone(n) && was.enabled) v[n.param] = 0;
      else { v.enabled = false; v[n.param] = was[n.param]; }
    }
    const answerOf = (q) => {
      const on = q.rules.map((name) => draft.rules[name]).filter((v) => v.enabled);
      return !on.length ? "" : on.some((v) => v.severity !== "info") ? "happens" : "rarely";
    };
    function setAnswer(q, answer) {
      for (const name of q.rules) {
        const v = draft.rules[name], was = saved(name);
        v.enabled = true;
        v.severity = answer === "rarely" ? "info" : was.enabled && was.severity !== "info" ? was.severity : data.defaults.rules[name].severity;
      }
    }
    const answers = () => Object.fromEntries(quick().questions.filter((q) => answerOf(q) && pressed.has(q.id))
      .map((q) => [q.id, {answer: answerOf(q), chosen: true}]));
    // what saving would change in a rule, in a few words
    function difference(name) {
      const n = numberFor(name), v = draft.rules[name], was = saved(name), on = used(name, v), before = used(name, was);
      const old = n ? text(fieldFor(n), was[n.param], was) : valueText(name, was);
      if (on && !before) return "turns on";
      if (!on && before) return `was ${old}`;
      if (!differs(name)) return "";
      if (on && n && !same(v[n.param], was[n.param])) return `was ${old}`;
      if (on && v.severity !== was.severity) return `${LEVEL_NAME[v.severity]}, was ${lower(LEVEL_NAME[was.severity])}`;
      return on && !n && old !== valueText(name, v) ? `was ${old}` : "changed in Rules";
    }

    // ---- the first step (D187): first how firmly the rules hold, two equal cards; then the numbers, each may stay empty.
    // Only what the trader typed or ticked is on
    let picked = "";  // the mode pressed on the first step, "" while the cards stand
    function wayCard(m) {
      const sign = el("span"), go = el("span", "pick", `Choose ${m.name}`), card = el("button", "way");
      sign.innerHTML = TbMode.sign({...m, term: lower(m.term)});
      card.type = "button";
      card.append(...(m.door ? [el("b", "door", m.door), sign] : [sign]), el("span", "says", m.says), go);
      card.addEventListener("click", () => pick(m.id));
      return card;
    }
    function pick(id) {
      picked = id;
      mode = id || data.default_mode;
      draw();
      scrollTo(0, 0);
      (id ? heading : setup.querySelector(".way"))?.focus({preventScroll: true});
      if (id && data.traded) touched();
    }
    const listenOn = () => quick().warn.some((w) => w.rules.some((name) => draft.rules[name].enabled));
    const anyNumber = () => quick().numbers.some((n) => used(n.rule, draft.rules[n.rule]));
    const nothing = () => !anyNumber() && !listenOn();

    async function begun(just) {  // the answer is saved; "just": with no rule on
      if (just) { begin(); mode = "flexible"; }
      const n = Object.entries(draft.rules).filter(([name, v]) => used(name, v) && !described(name, v)?.always).length;
      const r = await sent(() => o.save({...payload(), first: true}));
      if (!r.ok && !r.chosen) { failed = r.message; return update(); }
      const numbers = anyNumber();
      chosen = true;
      if (r.ok && !program()) return o.started({count: n, numbers, applied: r.applied !== false});
      // answered already in another tab: the page shows what was chosen there. The program has its Start on another tab
      if (!await reread()) return;
      news = !r.ok ? [r.message] : [el("b", "", n ? `${plural(n, "rules")} ${n === 1 ? "is" : "are"} on.` : "No rule is on."), n ? ` ${n === 1 ? "It applies" : "They apply"} at the next start.` : " Add rules here whenever you want."];
      update();
      scrollTo(0, 0);
    }
    function cardsStep() {
      const ways = el("div", "ways", ...data.modes.map(wayCard)), just = el("button", "ln", "Just record for now"), says = el("p", "under");
      just.type = "button";
      just.addEventListener("click", () => { just.disabled = true; begun(true).finally(() => { just.disabled = false; }); });
      rows.push({update() {
        says.className = failed ? "under err" : "under";
        if (failed) says.setAttribute("role", "alert"); else says.removeAttribute("role");
        says.textContent = failed || "No rules for now: only an entry after your own “End the day” counts as a rule break. You start in Flexible.";
      }});
      return [ways, el("p", "both", data.same), el("div", "justly", just, says)];
    }
    function numbersStep() {
      const soon = program() ? "at the next start" : "now", m = data.modes.find((x) => x.id === picked), sign = el("span"), back = el("button", "ln", "Change");
      sign.innerHTML = TbMode.sign({...m, term: lower(m.term)});
      back.type = "button";
      back.setAttribute("aria-label", "Change the mode");
      back.addEventListener("click", () => pick(""));
      const numbers = numbersCard();
      numbers.className = "part-n";
      const warn = el("div", "warn");
      for (const w of quick().warn) {
        const input = document.createElement("input"), label = el("label", "tick", input, el("span", "", w.text, el("small", "", w.note)));
        input.type = "checkbox";
        input.addEventListener("change", () => { for (const name of w.rules) draft.rules[name].enabled = input.checked; touched(); });
        rows.push({update() { input.checked = w.rules.every((name) => draft.rules[name].enabled); }});
        warn.append(label);
      }
      // a limit the day has passed, or that the day could not be read; the rest is said on this page already
      const toSay = () => nothing() ? [] : ((data.traded && answer?.notes) || []).filter((t) => t.limit || t.head);
      const go = el("button", "b go", ""), under = el("p", "under"), tells = el("div", "notes");
      go.type = "button";
      tells.setAttribute("role", "status");
      go.addEventListener("click", async (e) => {
        if (firstWrong() || e.detail > 1) return;
        go.disabled = true;
        const read = !data.traded || nothing() || fresh;
        if (!read) { clearTimeout(timer); await ask(); }  // pressed before the answer about a passed limit came
        if (read || (fresh && !toSay().length)) await begun(false);
        go.disabled = !!firstWrong();
      });
      rows.push({update() {
        const notes = toSay(), ends = notes.some((t) => t.limit);
        tells.hidden = !notes.length;
        const heard = JSON.stringify(notes);  // not read out again while the numbers stay
        if (tells.heard !== heard) tells.replaceChildren(...notes.map((t) => el("div", t.limit ? "tell is-limit" : "tell", ...(t.limit ? [shape("limit")] : []), el("p", "", el("b", "", t.head), " ", ...clock(t.text)))));
        tells.heard = heard;
        go.disabled = !!firstWrong();
        go.textContent = nothing() ? "Just record" : ends ? "Save and end the day" : "Start with these rules";
        under.className = failed ? "under err" : "under";
        if (failed) under.setAttribute("role", "alert"); else under.removeAttribute("role");
        under.replaceChildren(...(failed ? [failed] : nothing() ? [`Nothing is filled in, so no rule is on. ${m.name} is kept for the rules you add later.`]
          : picked === "flexible" ? [`The rules apply ${soon}. You can change them in Rules at any moment.`]
          : data.traded ? clock(`The rules apply ${soon}. From now on a looser rule waits until {tomorrow}.`)
          : [`The rules apply ${soon}. You can change them until your first trade; after it a looser rule waits until tomorrow.`]));
      }});
      return [el("section", "card first", el("div", "chosen", sign, back), numbers, el("h2", "also", "Also warn me when I…"), warn, el("div", "first-foot", tells, el("div", "acts", go), under))];
    }
    function firstStep() {
      const top = el("p", "note good");
      top.setAttribute("role", "status");
      let told = null;  // the same words are not read out again
      rows.push({update() {
        const none = `No rule is on until you ${picked ? "start" : "choose"}.`, now = [data.traded, led, none].join();
        if (told === now) return;
        told = now;
        top.replaceChildren(...(data.traded ? [el("b", "", "Your trades are recorded, no rule is on yet."), " Once you start, today's trades count towards your limits."]
          : led ? [el("b", "", led), " ", none] : [none]));
      }});
      return [top, ...(picked ? numbersStep() : cardsStep())];
    }

    function numbersCard() {
      const four = el("div", "four");
      for (const n of quick().numbers) {
        const f = fieldFor(n), input = document.createElement("input"), box = el("span", "in"), hint = el("small"), label = el("label", "", n.label);
        const typed = () => used(n.rule, draft.rules[n.rule]) ? String(draft.rules[n.rule][n.param]) : "";
        label.htmlFor = input.id = `rf${++ids}`;
        hint.id = `rn${ids}`;
        input.inputMode = "decimal"; input.autocomplete = "off"; input.spellcheck = false; input.placeholder = n.empty;
        input.setAttribute("aria-describedby", hint.id);
        input.value = typed();
        input.addEventListener("input", () => { setNumber(n, input.value); touched(); });
        input.addEventListener("change", () => { input.value = typed(); });
        box.append(...(f.prefix ? [el("em", "", f.prefix)] : []), input, ...(f.unit === "min" ? [el("em", "", f.unit)] : []));
        const node = el("div", "fl", label, box, hint);
        node.dataset.rule = n.rule;
        four.append(node);
        rows.push({update() {
          const v = draft.rules[n.rule], error = v.enabled ? wrong(f, v[n.param], saved(n.rule)[n.param]) : "";
          box.classList.toggle("bad", !!error);
          input.setAttribute("aria-invalid", !!error);
          const words = !error ? hintFor(n, v) : error === "A number above 0" ? `${error}, or empty` : error;
          if (hint.textContent !== words) hint.textContent = words;
          hint.className = error ? "err" : "";
          if (error) hint.setAttribute("role", "alert"); else hint.removeAttribute("role");
        }});
      }
      return el("section", "card", el("h2", "", choosing ? "Your numbers" : "Four numbers"), el("p", "lead", !choosing ? "As they are in your rules now. Empty one and its rule turns off."
        : `You know them already. ${own() ? "They are for the account you connected. " : ""}Any of them can stay empty: then there is no such rule.`), el("div", "four-in", four));
    }
    function hintFor(n, v) {
      if (n.rule === "session_deadline" && v.mode === "time") return `from ${v.start} every day`;
      if (choosing && n.rule === "size_vs_base")
        return used(n.rule, v) ? `at your stop, ${riskAlert(v.base_usd, v.k, v.severity === "info")}` : "Without it nothing tells you when a trade is bigger than usual";
      if (n.rule !== "max_loss_usd" || !used(n.rule, v)) return n.note;
      const base = numberFor("size_vs_base"), risk = draft.rules[base.rule];
      if (!used(base.rule, risk) || wrongIn(base.rule)) return n.note;
      const ratio = v[n.param] / risk[base.param], trades = +ratio.toFixed(1);
      if (ratio < 1) return `less than one losing trade of $${number(risk[base.param])}`;
      return `${trades}${NB}losing ${trades === 1 ? "trade" : "trades"} of $${number(risk[base.param])}`;
    }
    function questionsCard(flash) {
      const box = el("div", "qs");
      for (const q of quick().questions) {
        const seg = el("div", "seg"), titles = q.rules.map(titleOf).join(" · ");
        seg.setAttribute("role", "group");
        seg.setAttribute("aria-label", q.text);
        const buttons = quick().answers.map(([answer, words]) => {
          const b = el("button", "", words);
          b.type = "button";
          b.addEventListener("click", () => {
            if (answerOf(q) === answer) return update();
            pressed.add(q.id);
            setAnswer(q, answer);
            touched();
            flash(q.rules);
          });
          seg.append(b);
          return [answer, b];
        });
        box.append(el("div", "q", el("span", "", q.text, el("small", "", titles)), seg));
        rows.push({update() { for (const [answer, b] of buttons) b.setAttribute("aria-pressed", answerOf(q) === answer); }});
      }
      const kept = own() ? " Your answers are kept with your account." : program() ? " Your answers stay on this PC." : "";
      return el("section", "card", el("h2", "", "What do you know about yourself?"),
        el("p", "lead", `“It happens”: the rule warns you. “Rarely” makes it a quiet note, without a sound.${kept}`), box);
    }
    // one rule in the list beside the questions
    function listed(name) {
      const words = el("small"), value = el("span", "v"), node = el("div", "pre", shape("info"), el("span", "", titleOf(name), words), value);
      rows.push({update() {
        const v = draft.rules[name], on = used(name, v), n = numberFor(name), change = difference(name);
        const sign = node.firstElementChild;
        if (sign.dataset.level !== v.severity) sign.replaceWith(shape(v.severity));
        value.textContent = wrongIn(name) && v.enabled ? "—" : on ? valueText(name, v)
          : used(name, saved(name)) ? "turns off" : n && zeroIsNone(n) ? n.empty : "off";
        words.textContent = change || waiting(name) || (on && !n && v.severity === "info" ? LEVEL_NAME.info : "");
        node.classList.toggle("dim", !on);
        node.classList.toggle("chg", !!change);
      }});
      return node;
    }
    function listCard() {
      const names = quick().numbers.map((n) => n.rule), asked = quick().questions.flatMap((q) => q.rules);
      const nodes = Object.fromEntries([...names, ...asked].map((name) => [name, listed(name)]));
      const flash = (rules) => { for (const name of rules) { nodes[name].classList.remove("hot"); void nodes[name].offsetWidth; nodes[name].classList.add("hot"); } };
      const lead = el("p", "lead");
      const node = el("section", "card", el("h2", "", "After this setup"), lead, el("h3", "gr", "From your numbers"), ...names.map((x) => nodes[x]),
        el("h3", "gr", "From your answers"), ...asked.map((x) => nodes[x]));
      rows.push({update() {
        lead.textContent = `${[...names, ...asked].some(difference) ? "The marked rules change when you save." : "Nothing changed yet."} Your other rules stay as they are.`;
      }});
      return {node, flash};
    }
    function setupCards() {
      if (choosing) return firstStep();
      const numbers = numbersCard(), list = listCard();
      return [numbers, questionsCard(list.flash), list.node];
    }

    // ---- the frame: the sections on the left, the mode, the section, the rules of the file, the bar
    let news = [];       // said once above the sections, after the first rules
    const heading = el("h1"), told = el("p", "note good"), setup = el("div", "stack fr");
    told.setAttribute("role", "status");
    const nav = el("nav", "nav"), stack = el("div", "stack"), signCard = el("div", "card sign"), card = el("section", "card list");
    const others = el("section", "card list"), foot = el("div", "foot-line"), note = el("p", "note bad"), bar = el("div", "bar");
    nav.setAttribute("aria-label", "Sections of the rules");
    const toCurrent = menu(nav);
    const always = el("section", "card every");  // what no mode changes, in the section Mode
    always.hidden = true;
    stack.append(note, told, signCard, el("div", "stack part", setup, card, others, foot), always, bar);
    root.append(heading, nav, stack);
    const lost = el("div", "note bad"), again = el("button", "b line", "Try again");
    lost.setAttribute("role", "alert");
    lost.hidden = true;
    again.type = "button";
    again.addEventListener("click", () => load());
    lost.append(el("p", "", "The rules did not load, so nothing is shown here. The page tries again by itself."), again);
    stack.prepend(lost);

    const signTitle = el("div"), signText = el("p"), signTime = el("p", "t"), toMode = el("button", "b line", "Change mode"), stay = el("button", "b line", "Stay in Steady");
    toMode.type = stay.type = "button";
    signCard.append(signTitle, signText, signTime, el("div", "acts2", stay, toMode));
    const open = (part) => { section = part; news = []; o.opened?.(part); if (data) { draw(); scrollTo(0, 0); } };
    toMode.addEventListener("click", () => { open("mode"); card.querySelector("input:checked")?.focus({preventScroll: true}); });
    stay.addEventListener("click", () => { mode = data.mode.id; touched(); line.tabIndex = -1; line.focus(); });  // the button is gone: the change is not saved yet
    // said once after the update, to those who knew the "Settings lock" switch; goes away in a later release
    const renamed = el("div", "note good once"), gotIt = el("button", "b line", "OK");
    gotIt.type = "button";
    gotIt.addEventListener("click", () => { knowsModes(); update(); heading.focus({preventScroll: true}); });
    stack.prepend(renamed);
    
    const list = el("ul"), notes = el("div", "notes"), line = el("span"), undo = el("button", "b plain", "Undo"), go = el("button", "b go", "Review & save");
    list.tabIndex = 0;
    list.setAttribute("aria-label", "Changes");
    undo.type = go.type = "button";
    line.setAttribute("role", "status");
    notes.setAttribute("role", "status");
    bar.append(list, notes, el("div", "top", line, undo, go));
    bar.addEventListener("keydown", (e) => { if (e.repeat && e.key === "Enter") e.preventDefault(); });
    undo.addEventListener("click", () => { reset(); draw(); touched(); });
    go.addEventListener("click", async (e) => {
      if (e?.detail > 1) return;  // the second click of a double click: the changes are not read yet
      if (!reviewing) {
        if (dirty() && !fresh) { clearTimeout(timer); await ask(); }  // the list is of this draft, not of the one before
        if (!dirty() && !data.error) return update();  // undone meanwhile
        reviewing = true;
        update();
        if (answer?.edits.some((x) => x.when === "ends")) { notes.tabIndex = -1; notes.focus(); }
        return;
      }
      if (firstWrong()) return;
      if (dirty() && !fresh) return ask();  // the answer did not come: once more
      go.disabled = true;
      const r = await sent(() => o.save({...payload(), ...(pressed.size ? {answers: answers()} : {})}));
      if (!r.ok) { failed = r.message; return update(); }
      if (!await reread()) return;
      said = r.message;
      const held = !document.activeElement || document.activeElement === document.body;  // the button went away under the keyboard
      update();
      if (held) { line.tabIndex = -1; line.focus({preventScroll: true}); }
      // on the website the news is short and nothing is left to do; elsewhere it says when the rules apply
      if (own() && said.length < 40) { const mine = said; setTimeout(() => { if (said === mine) { said = ""; update(); } }, 5000); }
    });

    function show({name, f}) {  // the field that stops the saving
      if (section === "quick" && name && numberFor(name)?.param === f.param) {
        const input = setup.querySelector(`[data-rule="${name}"] input`);
        input.scrollIntoView({block: "center"});
        return input.focus({preventScroll: true});
      }
      const at = data.schema.sections.find((s) => s.rules.some((r) => r.name === name));
      // a rule of the file only stands under every section, not beside "Quick setup"
      section = !name ? "bands" : at ? at.id : section === "quick" ? data.schema.sections[0].id : section;
      opened.add(name);
      if (f.fine) tuned.add(name);
      draw();
      const box = name ? root.querySelector(`[data-rule="${CSS.escape(name)}"]`) : card;
      const to = box.querySelector(`[data-param="${f.param}"] :is(input, button, wa-select)`);
      to?.scrollIntoView({block: "center"});
      to?.focus({preventScroll: true});
    }

    function reset() {
      clearTimeout(timer);
      asked++;  // an answer on its way is about the draft that goes now
      pressed.clear();
      draft = structuredClone(data.current);
      mode = data.saved_mode;
      if (choosing) begin();
      else if (!program()) {  // a rule that goes by the server's clock now gets this browser's zone: an edit to save (D137)
        for (const v of Object.values(draft.rules)) if (v.enabled && v.timezone === "local" && byClock(v)) v.timezone = ZONE;
      }
      units.clear();
      reviewing = false;
      answer = null;
      failed = said = "";
    }

    function draw() {
      const known = every().filter((r) => described(r.name, draft.rules[r.name] || {}) === r);
      const on = (r) => draft.rules[r.name].enabled;
      heading.textContent = !choosing ? "Rules" : picked ? "Your first rules" : "Two ways to start";
      heading.tabIndex = -1;
      root.classList.toggle("is-first", choosing);
      nav.hidden = signCard.hidden = choosing;
      root.classList.toggle("at-mode", section === "mode" && !choosing);
      always.hidden = section !== "mode" || choosing;
      if (!["mode", "bands", "quick", ...data.schema.sections.map((s) => s.id)].includes(section)) section = "limits";  // an address nobody has
      nav.replaceChildren(...[{id: "mode", title: "Mode"}, ...data.schema.sections, data.schema.bands, {id: "quick", title: "Quick setup"}].map((s) => {
        const b = el("button", "", s.title), mine = known.filter((r) => s.rules?.includes(r) && !r.always);
        b.type = "button";
        if (s.rules) b.append(el("i", "", ""));
        else if (s.id === "bands") b.classList.add("apart");
        else if (s.id === "mode") { b.append(el("i", "word")); }
        if (s === data.schema.sections[0]) b.classList.add("apart");
        if (s.id === section) b.setAttribute("aria-current", "true");
        b.count = () => { if (s.id === "mode") { const i = b.querySelector("i"); i.innerHTML = TbMode.icon(data.mode.id); i.append(data.mode.name); } else if (s.rules) b.lastElementChild.textContent = `${mine.filter(on).length}/${mine.length}`; };
        b.addEventListener("click", () => { section = s.id; news = []; o.opened?.(s.id); draw(); });
        return b;
      }));
      rows = [];
      const shortly = choosing || section === "quick";
      setup.hidden = !shortly;
      setup.replaceChildren(...(shortly ? setupCards() : []));
      card.hidden = foot.hidden = shortly;
      if (shortly) others.hidden = true; else if (section === "mode") drawMode(); else drawSection(known);
      note.hidden = !data.error;
      note.textContent = data.error ? "The rules file cannot be read, so this page shows the defaults. Saving replaces it; the old file is kept as alerts.toml.bak. " + data.error : "";
      update();
      toCurrent();
    }

    // ---- for how long the trader gives themself their word. The cards are built from a list, so a third one stands beside them
    function drawMode() {
      const lead = el("p", "lead"), set = el("div", "modes"), both = el("ul");
      set.setAttribute("role", "radiogroup");
      set.setAttribute("aria-label", "Mode");
      for (const m of data.modes) {
        const input = document.createElement("input"), tag = el("span", "tag");
        input.type = "radio"; input.name = "tb-mode-choice"; input.value = m.id;
        input.addEventListener("change", () => { mode = m.id; touched(); });
        const term = el("span", "mt");
        term.innerHTML = TbMode.icon(m.id);
        term.append(m.term);
        const node = el("label", "mode", el("span", "mh", input, el("b", "", m.name), tag), term, el("span", "mw", ...clock(m.text)));
        set.append(node);
        rows.push({update() {
          const chosen = mode === m.id, now = data.mode.id === m.id, next = data.saved_mode === m.id;
          const unsaved = mode !== data.saved_mode;  // a badge says what holds, not what is only chosen
          input.checked = chosen;
          node.classList.toggle("on", chosen);
          tag.replaceChildren(...(now && (next || unsaved) ? ["Now"] : now ? ["Until tomorrow", ...(data.mode.timed ? [" · ", untilNextDay()[0]] : [])] : next && !unsaved ? ["From tomorrow"] : []));
          tag.hidden = !tag.textContent;
        }});
      }
      for (const x of data.both) both.append(el("li", "", x));
      lead.textContent = "Choose when a looser rule takes effect. Your rules and numbers stay the same.";
      card.replaceChildren(el("h2", "", "Mode"), lead, set);
      always.replaceChildren(el("h2", "", "The same in every mode"), both);
      others.hidden = foot.hidden = true;
    }

    function drawSection(known) {
      const s = data.schema.sections.find((x) => x.id === section) || data.schema.bands;
      card.replaceChildren(el("h2", "", s.title), el("p", "", s.text));
      if (s.rules) {
        let heading = "";
        for (const r of known.filter((x) => s.rules.includes(x))) {
          if (r.heading !== heading) card.append(el("h3", "", heading = r.heading));
          const x = row(r.name);
          rows.push(x);
          card.append(x.node);
        }
      } else card.append(bands());
      const mine = Object.keys(draft.rules).filter((name) => !known.some((r) => r.name === name));
      others.hidden = !mine.length;
      others.replaceChildren(el("h2", "", "Other rules from your file"));
      for (const name of mine) { const x = row(name, true); rows.push(x); others.append(x.node); }
      const defaults = el("button", "b line", "Reset all rules");
      defaults.type = "button";
      defaults.addEventListener("click", () => {
        const telegram = draft.telegram;
        draft = structuredClone(data.defaults);
        mode = data.default_mode;
        draft.telegram = telegram;
        units.clear();
        draw();
        touched();
      });
      foot.replaceChildren(defaults, el("span", "", "In every section, back to the defaults. Nothing is saved until you press Save."));
      if (program()) foot.append(el("span", "file", "File: ", el("code", "", data.file), data.exists ? "" : " (not created yet: the defaults apply)"));
    }

    function bands() {
      const s = data.schema.bands, fields = s.fields.map((f) => field("", f)), state = el("p");
      rows.push({update() {
        for (const x of fields) x.update();
        const v = data.in_force.outcome, by = Object.fromEntries(s.fields.map((f) => [f.param, f]));
        const today = `${text(by.r_band, v.r_band)} with a stop, ${v.scratch_mode === "fees" ? text(by.fee_multiple, v.fee_multiple) : text(by.usd_band, v.usd_band)} without one`;
        state.replaceChildren(...(whenOf("") === "tomorrow" ? [el("b", "", "From tomorrow."), ` Today: ${today}.`]
          : [demo() || !data.traded ? "" : "In every mode a change here waits until tomorrow, so that one day is measured one way."]));
      }});
      return el("div", "f", el("p", "", s.about), el("div", "fs", ...fields.map((x) => x.node)), state);
    }

    function untilNextDay() {
      const min = Math.max(0, Math.ceil((data.next_start_ms - now()) / 60000)), h = Math.floor(min / 60);
      return [el("b", "", [h && h + NB + "h", (min % 60 || !h) && min % 60 + NB + "min"].filter(Boolean).join(NB)), ` to the next day, `, el("span", "at", el("span", "m", nextAt()), " your time")];
    }

    function drawSign() {
      const m = data.mode;
      signTitle.innerHTML = TbMode.sign(m);
      signText.replaceChildren(...clock(m.text));
      signTime.replaceChildren(...(m.timed ? untilNextDay() : []));
      signTime.hidden = !m.timed;
      stay.hidden = !m.stay || mode === m.id;
      toMode.hidden = section === "mode";
      renamed.hidden = !data.renamed || choosing || knows;
      if (!renamed.hidden) {
        if (!renamed.childElementCount) renamed.append(el("p"), gotIt);
        if (renamed.firstElementChild.textContent !== data.renamed.join(" ")) renamed.firstElementChild.replaceChildren(el("b", "", data.renamed[0]), " ", data.renamed[1]);
      }
      if (section === "mode" && !choosing) for (const r of rows) r.update();
    }

    function drawBar() {
      if (choosing) { bar.hidden = true; return; }  // the first rules have buttons of their own
      const stop = firstWrong(), open = !!stop || dirty() || !!data.error, edits = answer ? answer.edits : [];
      const when = demo() ? "when the day is replayed" : program() ? "at the next start" : "now";
      bar.hidden = !(open || said || failed);
      if (bar.hidden) return;
      const words = {...WHEN, now: when, "": when, stays: ""}, ends = edits.some((e) => e.when === "ends"), alone = edits.length === 1 && !!edits[0].section;
      const kinds = ["ends", "now", "pause", "session", "tomorrow"].map((w) => [w, edits.filter((e) => (e.when === "stays" || !e.when ? "now" : e.when) === w).length]).filter(([, n]) => n);
      list.hidden = !(reviewing && open && edits.length) || alone;
      const tells = (open && answer?.notes) || [];
      notes.hidden = !tells.length;
      const heard = JSON.stringify(tells);
      if (notes.heard !== heard) notes.replaceChildren(...tells.map((t) => el("div", t.limit ? "tell is-limit" : "tell", ...(t.limit ? [shape("limit")] : []), el("p", "", ...(t.head ? [el("b", "", t.head), " "] : []), ...clock(t.text)))));
      notes.heard = heard;
      if (!list.hidden) list.replaceChildren(...edits.map((e) => el("li", "", el("span", "", e.text), el("em", e.when === "ends" ? "is-end" : "", demo() ? "" : words[e.when || "now"]))));
      undo.hidden = go.hidden = !open;
      undo.disabled = !dirty() && !stop;
      go.disabled = !!stop || (reviewing && dirty() && !fresh && !failed);
      go.textContent = failed ? "Try again" : !reviewing ? "Review & save" : ends ? "Save and end the day" : "Save";
      if (failed) line.replaceChildren(el("b", "err", failed));
      else if (stop) {
        const b = el("button", "ln", "Show");
        b.type = "button";
        b.addEventListener("click", () => show(stop));
        const title = stop.name ? titleOf(stop.name) : data.schema.bands.title;
        line.replaceChildren(el("b", "err", `${title}: ${lower(wrong(stop.f, values(stop.name)[stop.f.param], saved(stop.name)[stop.f.param]))}`), " ", b);
      } else if (!open) line.replaceChildren(...clock(said));
      else if (!edits.length) line.replaceChildren(el("b", "", data.error ? "The file is replaced when you save" : "Unsaved changes"));
      else if (alone) line.replaceChildren(el("b", "", edits[0].text), demo() || edits[0].when === "stays" ? "" : ` · ${words[edits[0].when || "now"]}`);
      else line.replaceChildren(el("b", "", plural(edits.length, "changes")), " · " + (kinds.length === 1
        ? (kinds[0][0] === "ends" ? edits.length === 1 ? "" : "this " : edits.length === 1 ? "applies " : "apply ") + words[kinds[0][0]] : kinds.map(([w, n]) => `${n} ${words[w]}`).join(", ")));
    }

    function update() {
      for (const b of nav.children) b.count();
      told.hidden = !news.length;
      told.replaceChildren(...news);
      drawSign();
      for (const x of rows) x.update();
      drawBar();
    }

    // ---- loading. keep: the draft stays, only what the server says of the day and the notifications is new
    let retry = 0;
    async function load(keep) {
      const next = await o.load();
      if (!next) {
        if (!data) {  // the empty frame would pass for a page without rules
          lost.hidden = false;
          nav.hidden = signCard.hidden = bar.hidden = true;
          clearTimeout(retry);
          retry = setTimeout(load, 5000);
        }
        return false;
      }
      clearTimeout(retry);
      lost.hidden = true;
      data = next;
      onSite = !program();
      skew = data.now_ms ? data.now_ms - Date.now() : 0;
      const known = draft && Object.keys(draft.rules).every((name) => next.current.rules[name]), before = choosing;
      choosing = !!data.first_rules && !chosen;
      if (!demo() && !data.traded) knowsModes();  // who trades first now never saw the switch
      if (!keep || !known || choosing !== before) { reset(); draw(); } else fresh = false;
      if (dirty() && !choosing) await ask(); else update();
      o.changed();
      o.loaded(data);
      return true;
    }
    // after a save. Without an answer the page still shows the state before it: say so
    async function reread() {
      if (await load()) return true;
      failed = "Saved, but the page could not be read again. Reload it.";
      update();
      return false;
    }
    // once a minute: the time to the next trading day; after midnight in New York what waited is in force
    async function tick() {
      if (!data || demo()) return;  // the demo replays a day that is long over
      if (now() < data.next_start_ms) return drawSign();
      await load(true);
    }
    // words: what the home page knows of the recording, said above the first step
    function lead(words) {
      if (led === words) return;
      led = words;
      if (data && choosing) update();
    }
    // how many rules are on today, counted as the first rules count them; one without a switch is not among them
    const count = () => Object.entries(data.in_force.rules).filter(([name, v]) => used(name, v) && !described(name, v)?.always).length;
    return {load, tick, dirty, lead, count, open, data: () => data};
  }
  return {page, menu, choice, badNumber, clean, number, duration, riskAlert};
})();
