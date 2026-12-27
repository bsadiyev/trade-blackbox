// What the pages of the program and of the trader's own part of the website ask their server (D170). `post` always
// comes back with {ok, message}, so a save that failed is said in words; `lamp` keeps REC in the header true.
"use strict";
const TbWire = (() => {
  const DEMO = location.pathname.startsWith("/demo/"), SITE = DEMO || location.pathname.startsWith("/my/");
  const NO_ANSWER = SITE ? "The website does not answer. Try again." : "The program does not answer: is its window still open?";
  const SIGNED_OUT = "You are signed out, so nothing was saved. Sign in again in another tab, then press again.";
  const LOST = "NO LINK";

  async function post(path, body) {
    let r, data = null;
    try {
      r = await fetch(path, {
        method: "POST", cache: "no-store",
        headers: {"Content-Type": "application/json", "X-Blackbox": "1"},
        body: JSON.stringify(body || {}),
      });
      data = await r.json();
    } catch (e) { /* no answer, or the words of a server in front of the website */ }
    const said = data !== null && typeof data === "object" ? data : null;
    if (said && r.ok && said.ok !== false) return said;
    return {...said, ok: false, message: r?.status === 401 ? SIGNED_OUT : said?.message || said?.error || NO_ANSWER};
  }

  // the lamp and its word: "on", "off", or "lost" when the page does not know
  function light(rec, state) {
    rec.classList.toggle("is-off", state !== "on");
    rec.querySelector(".rec-label").textContent = DEMO ? "DEMO" : state === "lost" ? LOST : state === "on" ? "REC" : "OFF";
  }
  // a page that is read once keeps its lamp true: every 10 s while it is in view, as the day report does (D122)
  function lamp(rec, path) {
    if (DEMO) return;  // a recorded day: nothing can stop
    let timer = null;
    async function ask() {
      clearTimeout(timer);
      if (!document.hidden) {
        let state = "lost";
        try {
          const r = await fetch(path, {cache: "no-store"});
          if (r.ok) state = (await r.json()).recording.state === "idle" ? "off" : "on";
        } catch (e) { /* lost */ }
        light(rec, state);
      }
      timer = setTimeout(ask, 10000);
    }
    ask();  // at once: the page itself may not load
    document.addEventListener("visibilitychange", () => { if (!document.hidden) ask(); });
  }

  return {post, lamp, light, LOST, NO_ANSWER};
})();
