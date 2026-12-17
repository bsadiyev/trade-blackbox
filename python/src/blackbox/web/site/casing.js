// The casing of the website's pages for a signed-in trader (D86, D88): the account menu (the address, the
// environment and the version, Settings, the theme, "Sign out") and the New York clock where no page script
// keeps it. The pages under /my/ are the PC's; the website adds the menu and this script when it serves them.
(() => {
  "use strict";
  const $ = (id) => document.getElementById(id);
  const btn = $("acctBtn"), menu = $("acctMenu");
  if (btn && menu) {
    const open = (on) => {
      menu.hidden = !on;
      btn.setAttribute("aria-expanded", String(on));
    };
    btn.addEventListener("click", (e) => { e.stopPropagation(); open(menu.hidden); });
    document.addEventListener("click", (e) => { if (!menu.hidden && !menu.contains(e.target)) open(false); });
    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape" && !menu.hidden) { open(false); btn.focus(); }
    });
  }
  const out = $("signout");
  if (out) {
    out.addEventListener("click", async () => {
      out.disabled = true;
      let next = "/";
      try {
        const r = await fetch("/api/signout", {method: "POST", cache: "no-store",
          headers: {"Content-Type": "application/json", "X-Blackbox": "1"}, body: "{}"});
        next = (await r.json()).next || "/";
      } catch (e) { /* the cookie may be gone already: the start page says so */ }
      location.assign(next);
    });
  }
  const clock = document.querySelector("#clock[data-tick]");
  if (clock) {
    const ny = new Intl.DateTimeFormat("en-GB", {hour: "2-digit", minute: "2-digit", second: "2-digit",
      hourCycle: "h23", timeZone: "America/New_York"});
    const show = () => { clock.textContent = `${ny.format(new Date())} NY`; };
    show();
    setInterval(show, 1000);
  }
})();
