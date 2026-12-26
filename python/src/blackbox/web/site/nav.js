// The website's bar of pages, before the first frame is drawn (D151). It stands right after the bar and is not
// deferred, so that neither the mark of the open page nor the bar itself moves before the trader's eyes.
(() => {
  "use strict";
  const bar = document.querySelector(".tb-sitenav");
  if (!bar) return;
  // Rules, Reports and Guide are one page with Overview, which the server marks: the address names the open one
  const links = [...bar.querySelectorAll("a")], tab = location.hash.split("/")[0];
  const open = tab && links.find((a) => a.hash === tab && a.pathname === location.pathname);
  if (open) {
    for (const a of links) a.removeAttribute("aria-current");
    open.setAttribute("aria-current", "page");
  }
  // on a phone the bar scrolls: the open page's link is brought into it, and the bar fades where it goes on
  const fade = () => bar.classList.toggle("more", bar.scrollWidth - bar.clientWidth - bar.scrollLeft > 4);
  const toCurrent = () => {
    const here = bar.querySelector("[aria-current]");
    if (here && bar.scrollWidth > bar.clientWidth) {
      const row = bar.getBoundingClientRect(), box = here.getBoundingClientRect();
      if (box.left < row.left + 4) bar.scrollLeft += box.left - row.left - 20;
      else if (box.right > row.right - 44) bar.scrollLeft += box.right - row.right + 64;
    }
    fade();
  };
  toCurrent();
  bar.addEventListener("scroll", fade, {passive: true});
  new ResizeObserver(fade).observe(bar);  // also when the PC's page shows it
  globalThis.TbNav = {toCurrent};  // a tab of the page was opened: app.html asks
})();
