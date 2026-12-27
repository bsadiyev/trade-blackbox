---
name: verify
description: Run the website on recorded sandbox data and look at the screens a change touches. Use before committing a change to a page, the session view, the alerts or the day report.
---

The goal is to see the changed screen with your own eyes, on recorded data, without a key and without the network.

1. Start `python scripts/preview.py` with the Python of `.venv`, in the background or through the app's preview tools
   (`preview` in `.claude/launch.json`). Windows may hold the port back (`winerror 10013`): take another one with
   `--port`.
2. Open `/preview` at the address it prints. It lists every entry, exit and alert of the recorded days: a link sets the
   replay to that moment, and the session screen, the day plan, the check-out and, after the end of the day, the report
   show it. The same page signs a test account in: its own pages are under `/my/`, its account page is `/app`.
3. A state that no recorded day has: write a log with the helpers of `examples/make_sample.py` or
   `python/tests/test_rebuild.py`, named `events_<day>.jsonl`, and add it with `--log`. Do not write a server of your own.
4. Look at 1280 px and at 375 px, light and dark: nothing overlaps, nothing is cut, no horizontal scroll, no error in
   the console (one 503 on `/my/dashboard/` before the first view is written is normal).
5. The change has an approved mock-up: put a screenshot of the same width beside it and list every difference. Fix each
   one or say why it stays.
6. Try one thing that should be refused, for example a looser rule on a recorded day.
7. A check script of your own deletes its temporary folders when it ends, the browser's profile too, after the browser
   and its child processes are closed: `tempfile.mkdtemp()` alone leaves them for good, about 40 MB for each profile.
8. Stop the preview. Report what you looked at, with a screenshot, and what you could not reach.

The setup pages of the PC program are not in the preview: run `python -m blackbox app --no-browser` with `BLACKBOX_HOME`
set to an empty folder.

A page changed: regenerate the published samples as `examples/README.md` says.
