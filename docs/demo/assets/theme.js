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

// ---- the sign of a mode: a picture for each id, the words come from the server; after the "·" the term goes on in small letters
const TbMode = (() => {
  const ICONS = {
    flexible: '<rect x="1.75" y="7.75" width="9.5" height="6.5" rx="1.5"/><path d="M8.75 7.5V4.5a2.5 2.5 0 0 1 5 0V6"/>',
    steady: '<rect x="2.75" y="7.75" width="10.5" height="6.5" rx="1.5"/><path d="M5.25 7.5V4.5a2.75 2.75 0 0 1 5.5 0v3"/>',
  };
  const esc = (x) => String(x).replace(/[&<>"]/g, (c) => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;"})[c]);
  const icon = (id) => `<svg class="tb-mode-i" viewBox="0 0 16 16" aria-hidden="true">${ICONS[id] || ""}</svg>`;
  const sign = (m) => `<span class="tb-mode">${icon(m.id)}<span><b>${esc(m.name)}</b> · ${esc(m.term.charAt(0).toLowerCase() + m.term.slice(1))}</span></span>`;
  return {icon, sign};
})();
