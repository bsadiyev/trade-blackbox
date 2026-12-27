// The light / dark switch of every screen (stage 10e, D59). Loaded in the head, before anything is drawn.
// Until the trader presses it, every page is dark, as written in its markup (D172); after that, one choice for all
// screens, kept in this browser. A change in one tab reaches the other open tabs at once.
(() => {
  "use strict";
  const KEY = "bb-theme";
  const root = document.documentElement;
  const isLight = () => root.classList.contains("wa-light");
  const label = () => {
    for (const b of document.querySelectorAll(".tb-theme-btn")) {
      const next = isLight() ? "Dark" : "Light";
      b.textContent = b.hasAttribute("data-long") ? `${next} theme` : next;
      b.setAttribute("aria-label", `Switch to the ${next.toLowerCase()} theme`);
    }
  };
  const apply = (theme) => {
    if (theme !== "light" && theme !== "dark") return;
    root.classList.toggle("wa-light", theme === "light");
    root.classList.toggle("wa-dark", theme === "dark");
    label();
  };
  try { apply(localStorage.getItem(KEY)); } catch (e) { /* storage is off: the page's own theme */ }
  addEventListener("storage", (e) => { if (e.key === KEY) apply(e.newValue); });
  document.addEventListener("DOMContentLoaded", () => {
    label();
    for (const b of document.querySelectorAll(".tb-theme-btn")) {
      b.addEventListener("click", () => {
        const next = isLight() ? "dark" : "light";
        apply(next);
        try { localStorage.setItem(KEY, next); } catch (e) { /* the choice lasts until the page closes */ }
      });
    }
  });
})();
