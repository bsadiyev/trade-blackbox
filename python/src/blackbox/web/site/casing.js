// The casing of the trader's own pages under /my/ on the website (D86): "Sign out" beside the address.
// The pages are the PC's; the website adds the address, this button and this script when it serves them.
(() => {
  "use strict";
  const b = document.getElementById("signout");
  if (!b) return;
  b.addEventListener("click", async () => {
    b.disabled = true;
    let next = "/";
    try {
      const r = await fetch("/api/signout", {method: "POST", cache: "no-store",
        headers: {"Content-Type": "application/json", "X-Blackbox": "1"}, body: "{}"});
      next = (await r.json()).next || "/";
    } catch (e) { /* the cookie may be gone already: the start page says so */ }
    location.assign(next);
  });
})();
