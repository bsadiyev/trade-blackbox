// "Take this day to your AI" in a trader's own report (D198): the file is what the page shows, every account or the one that is open.
/* global view, one, account */
(() => {
  "use strict";
  const $ = (id) => document.getElementById(id);
  const files = JSON.parse($("askFiles").textContent), prompt = $("askPrompt"), from = $("askDay").dataset.from;
  // the account in sight; a report written before D150 shows one at a time under another name
  const open = () => typeof one !== "undefined" ? one : typeof account !== "undefined" ? account : null;
  const file = () => {
    const mine = files.filter((f) => f.env === (view.env || "")), no = open();
    return mine.find((f) => f.account === no) || mine[0] || files[0];
  };
  const say = (text) => { $("askSay").textContent = text; $("askSay").parentElement.classList.toggle("is-said", !!text); };
  const next = (id) => { for (const x of ["askGet", "askCopy"]) $(x).classList.toggle("is-next", x === id); };
  let back = 0, now = null, got = false;
  const copied = (on) => { clearTimeout(back); $("askCopy").classList.toggle("is-on", on); };
  const words = () => {  // the page draws itself again for many reasons: only another file begins at step 1 again
    if (file() === now) return;
    now = file();
    got = false;
    $("askDayP").textContent = now.text;
    say("");
    next("askGet");
    copied(false);
  };
  const show = (on) => {
    prompt.hidden = !on;
    $("askShow").setAttribute("aria-expanded", String(on));
    $("askShow").classList.toggle("is-on", on);
  };
  $("askGet").addEventListener("click", async () => {
    const asked = now, where = new URLSearchParams({env: asked.env, account: asked.account ?? ""});
    let zip = null;
    try {
      const r = await fetch(`${from}?${where}`, {cache: "no-store"});
      if (r.ok) zip = await r.blob();
    } catch (e) { /* no connection: said below */ }
    if (asked !== now) return;  // another account was opened meanwhile
    if (!zip) return say("The file did not come. Reload the page and try again.");
    const a = document.createElement("a");
    a.href = URL.createObjectURL(zip);
    a.download = asked.name;
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 60000);
    got = true;
    say(`Downloading ${asked.name}. Next: copy the prompt, or write your own.`);
    next("askCopy");
  });
  $("askShow").addEventListener("click", () => show(prompt.hidden));
  $("askCopy").addEventListener("click", async () => {
    try {
      await navigator.clipboard.writeText(prompt.textContent);
    } catch (e) {  // the browser refused: the text is opened and selected for a copy by hand
      copied(false);
      show(true);
      getSelection().selectAllChildren(prompt);
      return say("The browser did not allow the copy. The text is selected: press Ctrl+C or Cmd+C.");
    }
    copied(true);
    back = setTimeout(copied, 2500, false);
    say(got ? "Copied. Paste it into your AI together with the file." : "Copied. Next: download this day.");
    next(got ? "" : "askGet");
  });
  const drawn = window.render;  // the report draws itself: the strip goes with it
  window.render = () => { drawn(); words(); };
  words();
})();
