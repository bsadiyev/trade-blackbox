// "What is the record for?" on the Overview of the demo (D197): the prompt is shown and copied, the download is said.
(() => {
  "use strict";
  const $ = (id) => document.getElementById(id);
  const prompt = $("askPrompt"), copy = $("askCopy"), show = $("askShow");
  const say = (text) => { $("askSay").textContent = text; };
  const open = (on) => {
    prompt.hidden = !on;
    show.setAttribute("aria-expanded", String(on));
    show.textContent = on ? "Hide it" : "Read it";
  };
  let back = 0;
  const label = (text) => { clearTimeout(back); copy.textContent = text; };
  $("askGet").addEventListener("click", () => say("Downloading trading-days.zip. Next: copy the prompt, or write your own."));
  show.addEventListener("click", () => open(prompt.hidden));
  copy.addEventListener("click", async () => {
    try {
      await navigator.clipboard.writeText(prompt.textContent);
    } catch (e) {  // the browser refused: the text is opened and selected for a copy by hand
      label("Copy prompt");
      open(true);
      getSelection().selectAllChildren(prompt);
      return say("The browser did not allow the copy. The text is selected: press Ctrl+C or Cmd+C.");
    }
    label("Copied");
    back = setTimeout(label, 2500, "Copy prompt");
    say("Copied. Paste it into your AI together with the file.");
  });
})();
