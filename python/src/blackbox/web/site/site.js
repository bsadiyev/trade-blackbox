// The website of the hosted version (stage H3 part A). One script for every page: what runs is chosen by
// <body data-page>. Every text from the server is set with textContent, never as HTML. Tokens from mail links
// come after "#": read here, sent in a POST body, and removed from the address bar at once.
"use strict";
(() => {
  const $ = (id) => document.getElementById(id);
  const val = (id) => ($(id).value || "").trim();
  const raw = (id) => $(id).value || "";

  async function call(path, body, method) {
    try {
      const r = await fetch(path.startsWith("/") ? path : "/api/" + path, method === "GET" ? {cache: "no-store"} : {
        method: "POST", cache: "no-store",
        headers: {"Content-Type": "application/json", "X-Blackbox": "1"},
        body: JSON.stringify(body || {}),
      });
      const data = (r.headers.get("content-type") || "").startsWith("application/json") ? await r.json() : {};
      return Object.assign({status: r.status}, data, r.ok ? {} : {ok: false});
    } catch (e) {
      return {ok: false, error: "The site does not answer. Check the connection and try again."};
    }
  }

  function say(id, ok, text) {
    const el = $(id);
    el.textContent = text || "";
    el.className = "msg " + (ok ? "ok" : "bad");
  }

  function busy(button, on) { button.loading = on; button.disabled = on; }

  // Run `work` on the button's click and on Enter inside the form.
  function onSubmit(formId, buttonId, work) {
    const form = $(formId), button = $(buttonId);
    const go = async (e) => {
      if (e) e.preventDefault();
      if (button.disabled) return;
      busy(button, true);
      try { await work(); } finally { busy(button, false); }
    };
    button.addEventListener("click", go);
    form.addEventListener("keydown", (e) => { if (e.key === "Enter" && e.target.tagName !== "WA-BUTTON") go(e); });
  }

  function hashToken() {
    const m = /[#&]t=([A-Za-z0-9_-]{20,})/.exec(location.hash);
    history.replaceState(null, "", location.pathname);
    return m ? m[1] : "";
  }

  const when = (ms) => {
    const d = new Date(ms), mins = Math.round((Date.now() - ms) / 60000);
    if (mins < 2) return "active now";
    if (mins < 60) return `${mins} min ago`;
    return d.toLocaleString("en-GB", {month: "short", day: "numeric", hour: "2-digit", minute: "2-digit", hourCycle: "h23"});
  };

  const day = (ms) => new Date(ms).toLocaleDateString("en-GB", {year: "numeric", month: "short", day: "numeric"});

  const pages = {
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
        location.assign(r.next);
      });
      onSubmit("second", "check", async () => {
        const r = await call("signin/code", {ticket, code: val("code")});
        if (!r.ok) {
          say("codeMsg", false, r.error);
          if (r.status === 410) setTimeout(() => location.reload(), 2500);
          return;
        }
        location.assign(r.next);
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
      const show = async () => {
        const me = await call("me", null, "GET");
        if (me.status === 401) return location.assign("/signin");
        if (!me.email) return;
        $("who").textContent = me.email;
        $("emailNow").textContent = me.email;
        $("secondOff").hidden = me.second_step;
        $("secondOn").hidden = !me.second_step;
        $("recoveryLeft").textContent = String(me.recovery_left);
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
            b.size = "small"; b.appearance = "outlined"; b.textContent = "Sign out";
            b.addEventListener("click", async () => {
              const r = await call("sessions/revoke", {id: s.id});
              if (r.ok) show();
            });
            li.append(b);
          }
          list.append(li);
        }
        $("others").hidden = me.sessions.length < 2;
        $("delOff").hidden = !!me.deletion_ms;
        $("delOn").hidden = !me.deletion_ms;
        if (me.deletion_ms) $("delWhen").textContent = day(me.deletion_ms);
      };
      await show();
      // Feedback and the request to delete everything go to the operator (D113). No Enter to send:
      // Enter is a new line in the message.
      $("fbGo").addEventListener("click", async () => {
        busy($("fbGo"), true);
        const r = await call("feedback", {text: raw("fbText")});
        busy($("fbGo"), false);
        say("fbMsg", r.ok, r.ok ? "Sent. Thank you." : r.error);
        if (r.ok) $("fbText").value = "";
      });
      $("delAsk").addEventListener("click", () => {
        $("delAsk").hidden = true;
        $("delSure").hidden = false;
        say("delMsg", false, "The account, the key and every recorded day. After it is done, nothing can be restored.");
      });
      $("delSure").addEventListener("click", async () => {
        busy($("delSure"), true);
        const r = await call("deletion/request", {});
        busy($("delSure"), false);
        if (!r.ok) return say("delMsg", false, r.error);
        $("delAsk").hidden = false;
        $("delSure").hidden = true;
        say("delMsg", true, "");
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
      $("others").addEventListener("click", async () => {
        const r = await call("sessions/revoke-others", {});
        if (r.ok) show();
      });
      onSubmit("pwForm", "pwGo", async () => {
        if (raw("pwNew") !== raw("pwNew2")) return say("pwMsg", false, "The two new passwords differ.");
        const r = await call("password", {current: raw("pwCur"), new: raw("pwNew")});
        say("pwMsg", r.ok, r.ok ? "Password changed. Other devices were signed out." : r.error);
        if (r.ok) { for (const id of ["pwCur", "pwNew", "pwNew2"]) $(id).value = ""; show(); }
      });
      onSubmit("emForm", "emGo", async () => {
        const r = await call("email", {email: val("emNew"), password: raw("emPw")});
        say("emMsg", r.ok, r.ok ? "Open the link we sent to the new address. Until then, the old one stays." : r.error);
        if (r.ok) $("emPw").value = "";
      });
      $("secondStart").addEventListener("click", async () => {
        const r = await call("second/start", {});
        if (!r.ok && r.error) return say("secondMsg", false, r.error);
        $("secret").textContent = r.secret;
        const img = document.createElement("img");  // an image: the SVG never becomes part of the page
        img.alt = "QR code of the key";
        img.src = "/api/second/qr?" + Date.now();
        $("qr").replaceChildren(img);
        $("secondOff").hidden = true;
        $("secondSetup").hidden = false;
        $("setupCode").focus();
      });
      onSubmit("secondSetup", "secondEnable", async () => {
        const r = await call("second/enable", {code: val("setupCode")});
        if (!r.ok) return say("setupMsg", false, r.error);
        const codes = $("codes");
        codes.replaceChildren(...r.recovery.map((c) => { const d = document.createElement("div"); d.textContent = c; return d; }));
        $("secondSetup").hidden = true;
        $("secondCodes").hidden = false;
      });
      $("codesDone").addEventListener("click", () => { $("secondCodes").hidden = true; show(); showKey(); });

      // The API key (stage H4 part A): the notice, then the key; afterwards only its mask.
      let keyState = null;
      const RECORDING = {
        running: "Recording: on, around the clock.",
        starting: "Recording: starting.",
        waiting: "Recording: interrupted, starting again in a moment.",
        refused: "Recording stopped: the firm refused the key. It may have been revoked or have expired: disconnect it and connect a new one.",
        failed: "Recording stopped: the key could not be used. Disconnect it and connect it again.",
        none: "Recording: not running yet. Reload the page in a minute.",
        unknown: "Recording: its state is not known right now. Reload the page in a minute.",
      };
      const keyReady = () => {
        if (!keyState) return;
        const env = $("keyEnv2").value;
        const liveBlocked = env === "live" && !keyState.second_step;
        $("liveNeeds").hidden = !liveBlocked;
        $("keyGo").disabled = !($("tickNotice").checked && $("tickReadOnly").checked && env && !liveBlocked && raw("keyText").trim());
      };
      // the alert sounds of the session screen (D134), once a key is connected; "Listen" plays in this page
      let soundsAsked = false;
      const showSounds = (on) => {
        const card = $("soundCard");
        card.hidden = !on || !card.childElementCount;
        if (!on || soundsAsked) return;
        soundsAsked = true;
        const s = document.createElement("script");
        s.src = document.querySelector("script[src$='site.js']").src.replace(/site\.js$/, "sounds.js");
        s.onload = async () => {
          await TbSounds.card(card, {
            load: () => call("/my/api/sounds", null, "GET"),
            save: (changes) => call("/my/api/sounds", changes),
            listen: TbSounds.listen,
          });
          card.hidden = !card.childElementCount;
        };
        document.head.append(s);
      };
      const showKey = async () => {
        const k = await call("key", null, "GET");
        if (k.status === 401 || !Array.isArray(k.allowed)) return;
        keyState = k;
        $("keyClosed").hidden = k.allowed.length > 0 || !!k.key;
        $("keyOn").hidden = !k.key;
        // with a key this page is the trader's Settings tab (D88): the recording and the demo are on the
        // overview, the bar to the trader's own pages is shown
        $("demoCard").hidden = !!k.key;
        $("pageTitle").textContent = k.key ? "Settings" : "Account";
        $("pageLead").textContent = k.key
          ? "The key, the email address, the password, the second step and the devices of your account."
          : "Your account is ready. In the demo your rules are kept with the account.";
        if ($("siteNav")) $("siteNav").hidden = !k.key;
        // the casing, as on the pages under /my/ (D86): REC, home; the environment in the account menu
        const env = $("acctEnv"), recording = k.key && k.key.recording && k.key.recording.state === "running";
        $("rec").hidden = !k.key;
        $("rec").classList.toggle("is-off", !recording);
        $("rec").querySelector(".rec-label").textContent = recording ? "REC" : "OFF";
        if (env) {
          const kind = k.key ? `${k.key.env === "live" ? "Live" : "Sandbox"} key · ` : "";
          env.textContent = `${kind}v${env.dataset.version}`;
        }
        $("home").setAttribute("href", k.key ? "/my/" : "/app");
        $("keyForm").hidden = !!k.key || k.allowed.length === 0;
        showSounds(!!k.key);
        if (k.key) {
          $("keyEnv").textContent = k.key.env;
          $("keyMask").textContent = k.key.masked;
          $("keyAdded").textContent = day(k.key.added_ms);
          // The worker of part B: what the recording with this key is doing now; its screens under /my/ (D75).
          const rec = k.key.recording;
          const state = rec ? rec.state : "unknown";
          $("keyRec").textContent = RECORDING[state] || RECORDING.unknown;
          $("keyRec").className = state === "refused" || state === "failed" ? "msg bad" : "";
          return;
        }
        // the waiting list of the small beta (D112): the place, or the invitation
        const w = k.waiting;
        $("keyWait").hidden = !w;
        if (w) {
          $("keyWait").textContent = w.invited
            ? "A place is ready for you: connect your key below."
            : `The server is full for now. You are number ${w.position} on the waiting list; we will email you when a place is ready.`;
        }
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
        keyReady();
      };
      await showKey();
      for (const id of ["tickNotice", "tickReadOnly", "keyEnv2"]) $(id).addEventListener("change", keyReady);
      $("keyText").addEventListener("input", keyReady);
      onSubmit("keyForm", "keyGo", async () => {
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
        location.assign("/my/");  // with a key the overview is home (D88)
      });
      $("keyDrop").addEventListener("click", () => {
        $("keyDrop").hidden = true;
        $("keyDropSure").hidden = false;
        say("dropMsg", false, "The key is removed from this site; your recorded data stays.");
      });
      $("keyDropSure").addEventListener("click", async () => {
        busy($("keyDropSure"), true);
        const r = await call("key/disconnect", {});
        busy($("keyDropSure"), false);
        if (!r.ok) return say("dropMsg", false, r.error);
        $("keyDrop").hidden = false;
        $("keyDropSure").hidden = true;
        say("dropMsg", true, "");
        showKey();
      });
      onSubmit("secondOn", "secondDisable", async () => {
        const r = await call("second/disable", {password: raw("offPw"), code: val("offCode")});
        if (!r.ok) return say("offMsg", false, r.error);
        $("offPw").value = ""; $("offCode").value = "";
        show(); showKey();
      });
    },
  };

  const start = () => { const run = pages[document.body.dataset.page]; if (run) run(); };
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start); else start();
})();
