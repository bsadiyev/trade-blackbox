// The website of the hosted version (stage H3 part A). One script for every page: what runs is chosen by
// <body data-page>. Every text from the server is set with textContent, never as HTML. Tokens from mail links
// come after "#": read here, sent in a POST body, and removed from the address bar at once.
"use strict";
(() => {
  const $ = (id) => document.getElementById(id);
  const val = (id) => ($(id).value || "").trim();
  const raw = (id) => $(id).value || "";

  const NO_ANSWER = "The site does not answer. Check the connection and try again.";
  async function call(path, body, method) {
    try {
      const r = await fetch(path.startsWith("/") ? path : "/api/" + path, method === "GET" ? {cache: "no-store"} : {
        method: "POST", cache: "no-store",
        headers: {"Content-Type": "application/json", "X-Blackbox": "1"},
        body: JSON.stringify(body || {}),
      });
      const data = (r.headers.get("content-type") || "").startsWith("application/json") ? await r.json() : {};
      // an error of the server in front of the site has no text of ours
      return r.ok ? {status: r.status, ...data} : {status: r.status, error: NO_ANSWER, ...data, ok: false};
    } catch (e) {
      return {ok: false, error: NO_ANSWER};
    }
  }

  function say(id, ok, text) {
    const el = $(id);
    el.textContent = text || "";
    el.className = "msg " + (ok ? "ok" : "bad");
  }

  function busy(button, on) { button.loading = on; button.disabled = on; }

  // The button waits until `ready()`; what is typed in the form decides it again. Gives the function that looks.
  function waits(form, button, ready) {
    const look = () => { button.disabled = !!button.loading || !ready(); };
    for (const type of ["input", "change"]) form.addEventListener(type, look);
    look();
    return look;
  }

  // Run `work` on the button's click and on Enter inside the form.
  function onSubmit(formId, buttonId, work, ready = () => true) {
    const form = $(formId), button = $(buttonId), look = waits(form, button, ready);
    const go = async (e) => {
      if (e) e.preventDefault();
      if (button.disabled) return;
      busy(button, true);
      try { await work(); } finally { button.loading = false; look(); }
    };
    button.addEventListener("click", go);
    form.addEventListener("keydown", (e) => { if (e.key === "Enter" && e.target.tagName !== "WA-BUTTON") go(e); });
    return look;
  }

  const filled = (...ids) => ids.every((id) => raw(id).trim());

  // The sections of Settings, each with an address of its own (D135): /app#sounds.
  const SECTIONS = ["connection", "sounds", "account", "feedback"];
  const section = () => { const name = location.hash.slice(1).split("/")[0]; return SECTIONS.includes(name) ? name : ""; };

  // The page a message is about (D136): #feedback/report/2026-12-02, from the link at the bottom of that page. Only a
  // known page and a real day count. The session screen names no day, it may be open since yesterday: today in New York.
  const PAGES = {session: "Session screen", report: "Day report", checkout: "Check-out"};
  const isDay = (text) => {
    const at = /^\d{4}-\d{2}-\d{2}$/.test(text) ? new Date(`${text}T00:00:00Z`) : NaN;
    return !isNaN(at) && at.toISOString().startsWith(text);
  };
  const about = () => {
    const [name, page, day, ...more] = location.hash.slice(1).split("/");
    if (name !== "feedback" || !Object.hasOwn(PAGES, page) || more.length) return null;
    if (day === undefined && page === "session")
      return {page, day: new Intl.DateTimeFormat("en-CA", {timeZone: "America/New_York"}).format(new Date())};
    return isDay(day) ? {page, day} : null;
  };
  // what is kept of the address: the section, and the page a message is about
  const address = () => { const a = about(); return a ? `feedback/${a.page}/${a.day}` : section(); };

  function hashToken() {
    const m = /[#&]t=([A-Za-z0-9_-]{20,})/.exec(location.hash);
    history.replaceState(null, "", location.pathname);
    return m ? m[1] : "";
  }

  const when = (ms) => {
    const d = new Date(ms), mins = Math.round((Date.now() - ms) / 60000);
    if (mins < 2) return "active now";
    if (mins < 60) return `${mins} min ago`;
    return `${day(ms)} ${d.toLocaleTimeString("en-GB", {hour: "2-digit", minute: "2-digit"})}`;
  };

  const day = (ms) => new Date(ms).toLocaleDateString("en-CA");  // 2026-12-26, in the time of this browser

  // The film on the start page (D192). It plays by itself, without sound, while it is on the screen; not for a visitor
  // who asked for less motion or less data. "Pause" holds, also after scrolling away and back. Without this script the
  // browser's own controls stay.
  function film() {
    const video = $("filmVideo"), big = $("filmBig"), play = $("filmPlay"), sound = $("filmSound");
    if (!video) return;  // no film yet: its still
    let wanted = !matchMedia("(prefers-reduced-motion: reduce)").matches && !(navigator.connection && navigator.connection.saveData);
    let begun = false, seen = false;
    const name = (button, on, text) => { button.classList.toggle("is-on", on); button.querySelector("b").textContent = text; };
    const show = () => {  // on the events of the film only: a button that is redrawn all the time loses clicks
      if (!video.paused) begun = true;
      big.hidden = begun;
      name(play, !video.paused, video.paused ? "Play" : "Pause");
      name(sound, !video.muted, video.muted ? "Unmute" : "Mute");
    };
    const go = () => video.play().catch((e) => { if (e.name !== "AbortError") { wanted = false; show(); } });  // the browser said no
    const press = () => { wanted = video.paused; if (wanted) go(); else video.pause(); };
    play.addEventListener("click", press);
    big.addEventListener("click", () => { press(); play.focus(); });
    sound.addEventListener("click", () => { video.muted = !video.muted; if (!video.muted && video.paused) press(); });
    for (const type of ["play", "pause", "volumechange"]) video.addEventListener(type, show);
    video.controls = false;
    play.hidden = sound.hidden = false;
    show();
    new IntersectionObserver((all) => {
      const now = all[all.length - 1].isIntersecting;
      if (now === seen) return;
      seen = now;
      if (wanted) { if (seen) go(); else video.pause(); }
    }, {threshold: 0.4}).observe(video);
  }

  const pages = {
    start: film,

    create() {
      onSubmit("form", "go", async () => {
        const email = val("email");
        const r = await call("register", {email, password: raw("password")});
        if (!r.ok) return say("msg", false, r.error);
        $("sentTo").textContent = email;
        $("form").hidden = true;
        $("sent").hidden = false;
      });
      $("resend").addEventListener("click", async () => {
        busy($("resend"), true);
        const r = await call("resend", {email: $("sentTo").textContent});
        busy($("resend"), false);
        say("resendMsg", r.ok, r.ok ? "Sent again. Check the spam folder too." : r.error);
      });
    },

    signin() {
      let ticket = "";
      // a mail or a page links to a section of Settings; the browser keeps it over the redirect to this page
      const next = (home) => (section() ? `/app#${address()}` : home);
      onSubmit("form", "go", async () => {
        const r = await call("signin", {email: val("email"), password: raw("password"), keep: $("keep").checked});
        if (r.step === "code") {
          ticket = r.ticket;
          $("form").hidden = true;
          $("second").hidden = false;
          $("code").focus();
          return;
        }
        if (!r.ok) return say("msg", false, r.error);
        location.assign(next(r.next));
      });
      onSubmit("second", "check", async () => {
        const r = await call("signin/code", {ticket, code: val("code")});
        if (!r.ok) {
          say("codeMsg", false, r.error);
          if (r.status === 410) setTimeout(() => location.reload(), 2500);
          return;
        }
        location.assign(next(r.next));
      });
      $("useRecovery").addEventListener("click", (e) => {
        e.preventDefault();
        $("code").label = "Recovery code";
        $("code").placeholder = "xxxxx-xxxxx";
        $("code").removeAttribute("maxlength");
        $("code").inputmode = "text";
        $("useRecovery").hidden = true;
        $("code").focus();
      });
    },

    reset() {
      const token = hashToken();
      if (token) { $("ask").hidden = true; $("choose").hidden = false; }
      onSubmit("ask", "send", async () => {
        const r = await call("reset", {email: val("email")});
        if (!r.ok) return say("msg", false, r.error);
        say("msg", true, "If an account uses this address, a link is on its way. It works for 30 minutes.");
      });
      onSubmit("choose", "save", async () => {
        if (raw("p1") !== raw("p2")) return say("saveMsg", false, "The two passwords differ.");
        const r = await call("reset/finish", {token, password: raw("p1")});
        if (!r.ok) return say("saveMsg", false, r.error);
        $("choose").hidden = true;
        $("done").hidden = false;
      });
    },

    async confirm() {
      // A new account's link also asks for its password (D84); a link for a new address does not.
      const token = hashToken();
      if (!token) return say("msg", false, "This link is not complete. Open it from the message again.");
      const r = await call("confirm", {token});
      $("wait").hidden = true;
      if (r.ok) return location.replace(r.next);
      if (r.status !== 401) return say("msg", false, r.error);
      $("ask").hidden = false;
      $("go").hidden = false;
      $("password").focus();
      onSubmit("form", "go", async () => {
        const again = await call("confirm", {token, password: raw("password")});
        if (!again.ok) return say("msg", false, again.error);
        location.replace(again.next);
      });
    },

    async app() {
      // ---- what cannot be taken back asks once more; Cancel, Escape and another section put it back
      const armed = [];
      // `field`: what has to be filled in first; it has the focus then, and is emptied with the way back
      const askTwice = (ask, sure, no, msg, text, field = null) => {
        const arm = (on) => {
          if (on === !$(sure).hidden) return;
          $(ask).hidden = on;
          $(sure).hidden = $(no).hidden = !on;
          say(msg, !on, on ? text : "");
          if (field) field.show(on);
        };
        $(ask).addEventListener("click", async () => {
          arm(true);
          if (field) await $(field.input).updateComplete;
          $(field ? field.input : no).focus();
        });
        const back = () => { arm(false); $(ask).focus(); };
        $(no).addEventListener("click", back);
        for (const id of [sure, no, ...(field ? [field.input] : [])]) $(id).addEventListener("keydown", (e) => { if (e.key === "Escape" && !$(sure).loading) back(); });
        armed.push(() => arm(false));
        return () => arm(false);
      };

      // ---- the sections: the menu holds plain links, so "back" works and a section can be linked to
      let keyed = null;  // whether a key is connected; null: not known yet
      const go = () => {
        const want = section(), noSounds = want === "sounds" && !keyed;
        if (noSounds && keyed === null) return;  // decided when the key is known
        const name = noSounds || !want ? "connection" : want;
        const kept = name === want ? address() : name;
        if (location.hash && location.hash !== `#${kept}`) history.replaceState(null, "", `#${kept}`);
        const a = about();
        $("fbAbout").hidden = !a;
        $("fbPage").textContent = a ? `${PAGES[a.page]}, ${a.day}` : "";
        $("soundsTip").hidden = !noSounds;
        for (const one of SECTIONS) $(`pane${one[0].toUpperCase()}${one.slice(1)}`).hidden = one !== name;
        for (const a of $("setNav").children) {
          if (a.hash === `#${name}`) {
            a.setAttribute("aria-current", "true");
            a.scrollIntoView({block: "nearest", inline: "nearest"});
          } else a.removeAttribute("aria-current");
        }
      };
      // after a mouse or a finger the section keeps no focus: a later key press would draw the ring around it
      $("setNav").addEventListener("click", (e) => { if (e.detail && document.activeElement) document.activeElement.blur(); });
      window.addEventListener("hashchange", () => { for (const f of armed) f(); go(); window.scrollTo(0, 0); });
      go();

      // ---- "Sign-in": a row opens its form under it, one at a time; Cancel and Escape close it and empty it
      const folds = {};
      const unfold = (name) => {
        for (const [one, f] of Object.entries(folds)) {
          const on = one === name;
          $(one).hidden = !on;
          $(f.opener).classList.toggle("is-open", on);
          if (!on) {
            for (const i of $(one).querySelectorAll("wa-input")) i.value = "";
            for (const m of $(one).querySelectorAll(".msg")) m.textContent = "";
            if (f.closed) f.closed();
          }
          f.look();
        }
        $("secondStart").appearance = name ? "outlined" : "accent";  // one filled button at a time
        if (name) for (const id of ["emDone", "pwDone", "secondMsg"]) say(id, true, "");
      };
      const fold = (form, opener, {look, open = async () => true, closed = null}) => {
        folds[form] = {opener, look, closed};
        $(opener).addEventListener("click", async () => {
          busy($(opener), true);
          const ok = await open();
          busy($(opener), false);
          if (!ok) return;
          unfold(form);
          await $(form).querySelector("wa-input").updateComplete;
          $(form).querySelector("wa-input").focus();
        });
        const back = () => { unfold(null); $(opener).focus(); };
        $(form).querySelector("[data-cancel]").addEventListener("click", back);
        $(form).addEventListener("keydown", (e) => { if (e.key === "Escape" && !$(form).querySelector("[loading]")) back(); });
        return back;
      };

      let shown = 0;
      const show = async () => {
        const mine = ++shown, me = await call("me", null, "GET");
        if (me.status === 401) return location.assign(`/signin${location.hash}`);
        if (!me.email || mine !== shown) return;  // a later question knows more
        $("who").textContent = me.email;
        $("emailNow").textContent = me.email;
        $("secondNow").textContent = me.second_step ? "On" : "Off";
        $("secondNow").className = me.second_step ? "is-on" : "";
        $("secondHint").textContent = me.second_step
          ? `Recovery codes left: ${me.recovery_left}`
          : "With it on, signing in also asks for a code from an authenticator app on your phone. A live key needs it.";
        $("secondStart").hidden = me.second_step;
        $("offOpen").hidden = !me.second_step || !$("secondCodes").hidden;
        const list = $("devices");
        list.replaceChildren();
        for (const s of me.sessions) {
          const li = document.createElement("li");
          const what = document.createElement("span");
          what.className = "what";
          what.textContent = s.device + (s.this ? " (this device)" : "");
          const at = document.createElement("span");
          at.className = "when";
          at.textContent = s.this ? "now" : when(s.seen_ms);
          li.append(what, at);
          if (!s.this) {
            const b = document.createElement("wa-button");
            b.size = "small"; b.appearance = "outlined"; b.pill = true; b.textContent = "Sign out";
            b.addEventListener("click", () => signOut(b, "sessions/revoke", {id: s.id}));
            li.append(b);
          }
          list.append(li);
        }
        $("othersRow").hidden = me.sessions.length < 3;  // with one other device its own "Sign out" does the same
        $("delOff").hidden = !!me.deletion_ms;
        $("delOn").hidden = !me.deletion_ms;
        if (me.deletion_ms) $("delWhen").textContent = day(me.deletion_ms);
      };

      // the button waits for the new list, and a refusal is said: a device that is still signed in must not look signed out
      const signOut = async (button, path, body) => {
        busy(button, true);
        const r = await call(path, body);
        say("devMsg", r.ok, r.ok ? "" : r.error);
        if (r.ok) await show();
        busy(button, false);
      };

      const closeEmail = fold("emForm", "emOpen", {look: onSubmit("emForm", "emGo", async () => {
        const r = await call("email", {email: val("emNew"), password: raw("emPw")});
        if (!r.ok) return say("emMsg", false, r.error);
        closeEmail();
        say("emDone", true, "Open the link we sent to the new address. Until then, the old one stays.");
      }, () => filled("emNew", "emPw"))});
      const closePassword = fold("pwForm", "pwOpen", {look: onSubmit("pwForm", "pwGo", async () => {
        if (raw("pwNew") !== raw("pwNew2")) return say("pwMsg", false, "The two new passwords differ.");
        const r = await call("password", {current: raw("pwCur"), new: raw("pwNew")});
        if (!r.ok) return say("pwMsg", false, r.error);
        closePassword();
        say("pwDone", true, "Password changed. Other devices were signed out.");
        show();
      }, () => filled("pwCur", "pwNew", "pwNew2"))});
      fold("secondSetup", "secondStart", {
        look: onSubmit("secondSetup", "secondEnable", async () => {
          const r = await call("second/enable", {password: raw("setupPw"), code: val("setupCode")});
          if (!r.ok) return say("setupMsg", false, r.error);
          $("codes").replaceChildren(...r.recovery.map((c) => {
            const d = document.createElement("div");
            d.textContent = c;
            return d;
          }));
          unfold(null);
          $("secondCodes").hidden = false;
          show(); showKey();
        }, () => filled("setupPw") && /^\d{6}$/.test(val("setupCode"))),
        async open() {
          const r = await call("second/start", {});
          if (!r.secret) { say("secondMsg", false, r.error || "It did not work. Try again."); return false; }
          $("secret").textContent = r.secret;
          const img = document.createElement("img");  // an image: the SVG never becomes part of the page
          img.alt = "QR code of the key";
          img.src = "/api/second/qr?" + Date.now();
          $("qr").replaceChildren(img);
          return true;
        },
        closed() { $("secret").textContent = ""; $("qr").replaceChildren(); },
      });
      $("codesDone").addEventListener("click", () => {
        $("secondCodes").hidden = true;
        $("codes").replaceChildren();
        show();
      });
      const closeOff = fold("secondOff", "offOpen", {look: onSubmit("secondOff", "secondDisable", async () => {
        const r = await call("second/disable", {password: raw("offPw"), code: val("offCode")});
        if (!r.ok) return say("offMsg", false, r.error);
        closeOff();
        show(); showKey();
      }, () => filled("offPw", "offCode"))});

      // Feedback and the request to delete everything go to the operator (D113). No Enter to send:
      // Enter is a new line in the message.
      const fbLook = waits($("fbForm"), $("fbGo"), () => filled("fbText"));
      $("fbGo").addEventListener("click", async () => {
        busy($("fbGo"), true);
        const a = about();
        const r = await call("feedback", {text: raw("fbText"), about: a ? `${a.page}/${a.day}` : ""});
        $("fbGo").loading = false;
        say("fbMsg", r.ok, r.ok ? "Sent. Thank you." : r.error);
        if (r.ok) $("fbText").value = "";
        fbLook();
      });
      $("fbAboutOff").addEventListener("click", () => {
        history.replaceState(null, "", "#feedback");
        go();
        $("fbText").focus();
      });
      // the password first; no Enter to send: this one takes a click on the button that names it
      const delLook = waits($("delPwRow"), $("delSure"), () => filled("delPw"));
      const delBack = askTwice("delAsk", "delSure", "delNo", "delMsg",
        "The account, the key and every recorded day. After it is done, nothing can be restored.",
        {input: "delPw", show(on) { $("delPwRow").hidden = !on; $("delPw").value = ""; say("delWrong", true, ""); delLook(); }});
      $("delSure").addEventListener("click", async () => {
        busy($("delSure"), true);
        say("delWrong", true, "");
        const r = await call("deletion/request", {password: raw("delPw")});
        busy($("delSure"), false);
        delLook();
        if (!r.ok) return say("delWrong", false, r.error);
        delBack();
        say("delCancelMsg", true, "");
        show();
      });
      $("delCancel").addEventListener("click", async () => {
        busy($("delCancel"), true);
        const r = await call("deletion/cancel", {});
        busy($("delCancel"), false);
        if (!r.ok) return say("delCancelMsg", false, r.error);
        show();
      });
      $("others").addEventListener("click", () => signOut($("others"), "sessions/revoke-others", {}));

      // The API key (stage H4 part A): the notice, then the key; afterwards only its mask.
      let keyState = null;
      const RECORDING = {
        starting: "Recording: starting.",
        waiting: "Recording: interrupted, starting again in a moment.",
        refused: "Recording stopped: the firm refused the key. It may have been revoked or have expired: disconnect it and connect a new one.",
        failed: "Recording stopped: the key could not be used. Disconnect it and connect it again.",
        none: "Recording: not running yet. The page asks again by itself.",
        unknown: "Recording: its state is not known right now. The page asks again by itself.",
      };
      const keyReady = () => {
        if (!keyState) return false;
        const env = $("keyEnv2").value;
        const liveBlocked = env === "live" && !keyState.second_step;
        $("liveNeeds").hidden = !liveBlocked;
        return $("tickNotice").checked && $("tickReadOnly").checked && !!env && !liveBlocked && filled("keyText");
      };
      const keyLook = onSubmit("keyForm", "keyGo", async () => {
        say("keyMsg", true, "Checking the key with the firm…");
        const r = await call("key/connect", {
          env: $("keyEnv2").value, key: raw("keyText"),
          notice: Number($("notice").dataset.notice), read_only: $("tickReadOnly").checked,
        });
        if (!r.ok) {
          if (r.status === 409) await showKey();  // perhaps a place on the waiting list now
          const queued = keyState && keyState.waiting && !keyState.waiting.invited;
          return say("keyMsg", false, queued ? "" : r.error);  // the waiting line says it then
        }
        $("keyText").value = "";
        say("keyMsg", true, "");
        try { sessionStorage.setItem("tb-key-connected", "1"); } catch (e) { /* the page there says less */ }
        location.assign("/my/");  // with a key the overview is home (D88); a new trader's first rules come first (D140)
      }, keyReady);

      // the alert sounds of the session screen (D134), once a key is connected; "Listen" plays in this page
      let soundsAsked = false;
      const loadSounds = () => {
        if (soundsAsked) return;
        soundsAsked = true;
        const card = $("soundCard"), done = () => {
          card.hidden = !card.childElementCount;
          $("soundFail").hidden = !card.hidden;
        };
        const s = document.createElement("script");
        s.src = document.querySelector("script[src$='site.js']").src.replace(/site\.js$/, "sounds.js");
        s.onerror = done;
        s.onload = async () => {
          await TbSounds.card(card, {
            load: () => call("/my/api/sounds", null, "GET"),
            save: (changes) => call("/my/api/sounds", changes),
            listen: TbSounds.listen,
            hush: TbSounds.hush,
          });
          done();
        };
        document.head.append(s);
      };
      // the lamp, and the line about the recording under the key; `recording`: null when it is not known
      const lamp = (on, word) => {
        $("rec").classList.toggle("is-off", !on);
        $("rec").querySelector(".rec-label").textContent = word;
      };
      const showRecording = (rec) => {
        const state = rec ? rec.state : "unknown", running = state === "running";
        lamp(running, running ? "REC" : "OFF");
        if (running) {
          const on = document.createElement("span");
          on.className = "is-on";
          on.textContent = "on";
          $("keyRec").replaceChildren("Recording: ", on, ", around the clock.");
        } else $("keyRec").textContent = RECORDING[state] || RECORDING.unknown;
        $("keyRec").className = state === "refused" || state === "failed" ? "msg bad" : "";
      };
      const keyLost = () => {
        lamp(false, "NO LINK");
        $("keyRec").textContent = "Recording: no connection to the site, its state is not known. The page asks again by itself.";
        $("keyRec").className = "";
        $("keyFail").hidden = keyed !== null;
      };
      let keyAsked = 0, keyShown = 0;
      const showKey = async () => {
        const mine = ++keyAsked, k = await call("key", null, "GET");
        if (mine < keyShown) return;  // a later answer is shown
        if (!Array.isArray(k.allowed)) return keyLost();
        keyShown = mine;
        $("keyFail").hidden = true;
        keyState = k;
        keyed = !!k.key;
        $("navSounds").hidden = !keyed;
        if (keyed) loadSounds();
        $("keyClosed").hidden = k.allowed.length > 0 || keyed;
        $("keyOn").hidden = !keyed;
        // with a key this page is the trader's Settings tab (D88): the recording and the demo are on the
        // overview, the bar to the trader's own pages is shown
        // while a key can be connected it is the one thing to do here, and the demo is a line under it (D187)
        const open = !keyed && k.allowed.length > 0, first = open && !k.rules;
        $("demoCard").hidden = keyed || open;
        $("demoLine").hidden = !open;
        $("hKey").textContent = first ? "Your account is ready. One step is left: your key" : "API key";
        $("keyFirst").hidden = !first;
        if ($("siteNav")) $("siteNav").hidden = !keyed;
        // the casing, as on the pages under /my/ (D86): REC, home; the environment in the account menu
        const env = $("acctEnv");
        $("rec").hidden = !keyed;
        if (env) {
          const kind = keyed ? `${k.key.env === "live" ? "Live" : "Sandbox"} key · ` : "";
          env.textContent = `${kind}v${env.dataset.version}`;
        }
        $("home").setAttribute("href", keyed ? "/my/" : "/app");
        $("keyForm").hidden = !open;
        if (keyed) {
          $("keyEnv").textContent = k.key.env === "live" ? "Live" : "Sandbox";
          $("keyMask").textContent = k.key.masked;
          $("keyAdded").textContent = day(k.key.added_ms);
          // The worker of part B: what the recording with this key is doing now; its screens under /my/ (D75).
          return showRecording(k.key.recording);
        }
        // the waiting list of the small beta (D112): the place, or the invitation
        const w = k.waiting;
        $("keyWait").hidden = !w;
        if (w) {
          $("keyWait").textContent = w.invited
            ? "A place is ready for you: connect your key below."
            : `The server is full for now. You are number ${w.position} on the waiting list; we will email you when a place is ready.`;
        }
        $("keyRules").hidden = !k.rules;
        const same = String(k.notice_version) === $("notice").dataset.notice;
        if (k.notice_confirmed_ms && same) {
          $("noticeSeen").textContent = "Accepted by you: " + day(k.notice_confirmed_ms);
          $("noticeSeen").hidden = false;
          $("tickNotice").checked = true;
        }
        const group = $("keyEnv2");
        const was = group.value;
        group.replaceChildren(...k.allowed.map((env) => {
          const r = document.createElement("wa-radio");
          r.value = env;
          r.textContent = env === "live" ? "Live" : "Sandbox";
          return r;
        }));
        group.value = k.allowed.includes(was) ? was : k.allowed[0];
        keyLook();
      };
      // the lamp stays true while the page is open; the forms under it are left alone
      const askAgain = async () => {
        if (document.hidden || keyed === false) return;
        if (keyed === null) { await showKey(); return go(); }
        const mine = ++keyAsked, k = await call("key", null, "GET");
        if (mine < keyShown || !keyed) return;
        if (!Array.isArray(k.allowed)) return keyLost();
        if (k.key) { keyShown = mine; showRecording(k.key.recording); } else await showKey();  // disconnected in another tab
      };
      setInterval(askAgain, 10000);
      document.addEventListener("visibilitychange", askAgain);
      const dropBack = askTwice("keyDrop", "keyDropSure", "keyDropNo", "dropMsg",
        "Recording stops and the key is removed from this site; your recorded data stays.");
      $("keyDropSure").addEventListener("click", async () => {
        busy($("keyDropSure"), true);
        const r = await call("key/disconnect", {});
        busy($("keyDropSure"), false);
        if (!r.ok) return say("dropMsg", false, r.error);
        dropBack();
        await showKey();
        go();
      });

      await Promise.all([show(), showKey()]).finally(() => $("stripes").classList.remove("is-loading"));
      if (about() && document.activeElement === document.body) $("fbText").focus({preventScroll: true});  // opened to write
      if (keyed === null && section() === "sounds") location.replace("#connection");  // the key's state did not come
      go();
    },
  };

  const start = () => { const run = pages[document.body.dataset.page]; if (run) run(); };
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start); else start();
})();
