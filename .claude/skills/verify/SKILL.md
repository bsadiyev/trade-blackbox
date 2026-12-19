---
name: verify
description: Run the website on recorded sandbox data and look at the screens a change touches. Use before committing a change to a page, the session view, the alerts or the day report.
---

The goal is to see the changed screen with your own eyes, on fixture data, without a key and without the network.

1. Start the website from an empty folder, so no `.env` of the repository is read. From the repository's root, with
   `PY` the Python of `.venv`:

   ```bash
   work=$(mktemp -d) && cd "$work" && FP_DATA_DIR="$work" BLACKBOX_SITE_HOME="$work/site" BLACKBOX_KEYS= \
     BLACKBOX_SITE_URL=http://127.0.0.1:8770 "$PY" -m blackbox site --port 8770
   ```

   Windows may hold the port back (`winerror 10013`): take another one in both places. Run it in the background, or through the app's preview tools when the session has them.
2. Open `http://127.0.0.1:8770/demo/`: a recorded sandbox day is replayed on the real pages (session, rules, day
   plan, check-out, reports). No account is needed.
3. Go to the part that changed. The replay may not reach its state; then build the state from synthetic frames with
   the helpers of `python/tests/test_rebuild.py` and `test_session.py`, and serve `dashboard.session_page(view)`.
4. Look at 1280 px and at 375 px, light and dark: nothing overlaps, nothing is cut, no horizontal scroll, no error in
   the console.
5. Try one thing that should be refused, for example a looser rule on a recorded day.
6. Stop the website. Report what you looked at, with a screenshot, and what you could not reach.

A page changed: regenerate the published samples as `examples/README.md` says.
