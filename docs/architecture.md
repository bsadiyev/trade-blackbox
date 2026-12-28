# Architecture

## Overview

Read-only, and the same code in two places: one Python process on the trader's PC (below), or one worker per trader on
a server behind a website ("Hosted version", at the end of "Components").

```
 MyFundedPerps                                   Trader's PC
 ─────────────                                   ───────────────────────────────────────────
 account stream (wss, key) ──┐
                             ├──► ingest ──► raw log  events_<day>.jsonl   (source of truth)
 market data (wss, key)    ──┤                   │
                             │                   ▼
 REST /v1 (key) ─────────────┘              recorder  (pure function)
   backfill fills,                               │
   account risk & rules                          ├──► fills_<day>.csv
                                                 ├──► trades_<day>.csv
                                                 ├──► report_<day>.html
                                                 └──► trade events ──► alert engine ──► alerts_<day>.jsonl
                                                                       (alerts.toml)    console, sound, dashboard, Telegram

                                            session screen, app page ──► browser, 127.0.0.1 only
```

The alert engine inside `record` skips price ticks: no rule reads them, and recording can run for days.

## Components

### ingest (v0.1, stage 1 and 3)
- Opens the account stream with the API key (`Authorization: Bearer`).
  Server speaks first: `hello` → one `snapshot` per account → `snapshot_end` → events.
- Tracks `seq` and the last server time heard, heartbeats included. On disconnect it reconnects with
  `resume`, `last_seq`, `since`, and after a restart with `since` alone (D120); close codes decide
  between reconnecting at once, backing off, a new stream or stopping (stage 1, `account_stream.py`).
  A dead link is detected by the
  `websockets` keepalive ping and a 45 s watchdog (no frame at all: close and resume, stage 3).
  Network errors retry within 5 s, so a short outage can still resume; server refusals back off up to 30 s.
- At start-up reads `GET /v1/accounts` and the first page of `GET /v1/fills` per account into the log.
- Reads account risk snapshots, `GET /v1/accounts/{id}`, into the log (stage 3, `risk_poll.py`, D25):
  after each `snapshot_end` and ~1 s after a `position` event, never periodically (D60);
  ≥ 6 s apart per account, ≤ 20 per minute. It watches account frames through a read-only callback and never
  parses the responses.
- `GetBudget` (`rest.py`, D60) counts every `GET` of the run over the rolling hour and holds the pause after a `429`.
  Risk snapshots stop at 40 `GET` an hour on the sandbox and 80 live, far below the firm's limit of 300 and 600
  (raised 2026-12-27); fills pages may use the rest, and a page refused with `429` is read again after the pause.
- Opens the market data socket with the same key (`Authorization: Bearer`, required since 2026-12-01, D22)
  and subscribes to `ticks`. A refused key stops only this socket; recording goes on. On the PC: the markets given with
  `record --market` or picked on the app page (D19). On the server: the markets of the session, of every open position
  and of the trades of the day, each subscribed and dropped on its own (`prices.py`, D76, D125).
- After every new stream (start-up, or a gap the server could not replay) reads the first page of
  `GET /v1/fills` per account again, so fills missed during an outage reach the log (stage 3, D26).
  `rebuild` uses them to close trades flagged `gap`.
- Writes every frame, as received, to the raw log with a local receive timestamp and its source.

### raw log
- `events_<trading-day>.jsonl`, one JSON object per line, append-only, flushed per line.
- Trading day = midnight `America/New_York` (the firm's daily loss reset).
- The prices are beside it, `prices_<trading-day>/<NN>.jsonl`, a file for each hour (D128): they are about 98% of a day,
  and only MAE, MFE and the open position need them. Each price line names its place in the events file, so `day_lines`
  (`logfiles.py`) gives both back as one log in the order of writing; `LogTail` does the same while the day grows.
- The rebuild and the recorder status take the prices as runs (`price_runs.py`, D146): one regular expression reads a
  block of lines, and all prices between two lines of the events file come as one `PriceRun` (`read_runs`). A line it does
  not know goes through `read_log`'s way. `tests/test_price_runs.py` compares both ways, line by line and by the tables.
- Never edited, never committed. Format: `docs/data-schema.md`.
- A finished day can be compressed (`logfiles.py`, D62): written to a temporary file, read back, compared byte for byte,
  and only then the plain file is deleted. `log_file` gives every reader the form that exists.

### unattended recording (stage H2 part B, `unattended.py`, D63)
- `record --unattended` adds one task beside the streams. It watches the time of the last account frame, and three
  minutes after New York midnight (and at every start) closes the finished days whose log is still uncompressed and
  carries the `unattended` record: rebuild and report, messages, compression last. An interrupted closing is
  therefore simply done again; the summary can then come twice.
- A minute after each hour it compresses the price file of that hour, checked byte for byte like a day, in a thread.
- On the hosted version each worker has a place given by the supervisor and closes its days 20 s times that place later,
  so they are not all closed at once (D131).
- The rebuild and the compression of a day run in a separate process, so frames are written without delay and the memory is
  given back when it ends.
- `Notices` repeats a message every minute for up to a day. Alerts keep their own queue, where a late one is dropped.
- `LiveAlerts` asks for the settings of the new day at its first account frame, before that frame is judged.

### recorder (v0.1, stage 2, `rebuild.py`)
- Pure function: raw log in → fills and trades tables out. Same input, same output. No key, no network.
- Rebuilds positions flat-to-flat from fills: the position before each fill is derived from the fill itself
  (`position_side_after`, `position_size_after`, `side`, `size`), so no state is needed to classify it.
- Across New York midnight (D62) `rebuild_log` first feeds the builder the earlier logs back to the entry of a trade
  still open then. At the `rotate` marker the tables start empty and the open trades, their stops and prices go on.
  The live alert engine passes the same marker, so its trade and account numbers match the new day's table.
- `RawLog` writes a `midnight` line at the top of the new file (`midnight.py`, D168): the open positions and the last
  price of each market. The engine keeps the day a held trade was opened on (`Engine.earlier`) until its last trade is
  closed, and that day's rules judge it. After a restart or in a replay `alerts/held.py` reads the days before again, with
  their own settings, plans and presses, and hands the open trades over.
- Frames with the same server `time` are one action (a batch: fill, order, brackets, position, balance).
  Stops and risk are evaluated at the end of each batch, so a stop resized after an add is never seen
  half-way. All times are the server's (D24).
- Stops: working `reduce_only` stop orders on the closing side, bracket or not; several stops are counted
  farthest first (conservative). They give the stop at entry, risk after adds and stop moves, uncovered size
  and time without a stop.
- Extremes for MAE/MFE come from `mark` ticks while the position is open **and** from fill prices (D23).
- Flags rows it cannot fully trust (`incomplete`) and runs self-checks (`sanity`).
- `summary.py` prints a short day summary from the trades rows: trades closed and open, net result and R,
  the worst move against the trader, time without a stop, flagged rows. Shown by `rebuild` and when `record` stops (D28).
- `anonymize.py` turns a sandbox log into a test fixture under the same policy (`docs/testing.md`).

### dashboard (v0.2, stages 5 and 7, `view.py`, `dashboard.py`, `web/dashboard.html`)
- `view.py` builds one JSON-ready day view from the raw log with the same `rebuild` code and `trade_row` values
  as the CSV: per-account summary, trades, open positions (mark, unrealized, stop, risk, time without a stop now),
  recorder and stream state. No account, order or fill ids (D29).
- `accounts.py` reads from the log which environment (sandbox or live) was recorded when, and names the accounts:
  `Live ··4821` (D114). Each environment of a day is a day view of its own (`day_views`); the live page shows the one of
  the key in use, the report and the check-out show each.
- The view also carries the day's alert feed and two of the trader's own settings (trade limit, stop deadline)
  from `alerts_<day>.jsonl`, and each closed trade's outcome (win / loss / scratch) with the file's bands.
- The page of the report is the glass cockpit (D35): an orange casing with hazard stripes; five figures (the largest risk at
  the stop, or the open risk when a position is left; time without a stop, day result, trades within the rules, trades against
  the limit); open positions as a tape in R;
  the trades table with rule tags; every alert of the day in a folded list (since stage 10d, D58). Light by
  default, with a switch. A loss stays neutral, a gain is green, the sign of a won trade is neutral too (D184); other colour means an alert level or a value the trader
  set. One bar under the casing has the day on the left and the environment on the right; a day with two has a switch
  between them (D121, D122).
- The tags of a trade come from `session.fold_alerts`, for the report and the session screen: one for a rule that fired
  more than once. The report embeds them as `tags` of each trade; the page sorts them and hides what is past the first
  four (D121).
- `rebuild` embeds the view into `report_<day>.html`, a self-contained page. `reports.py` adds the links to the days
  beside it when the app or the website serves the page (D103), and the mark `data-served`: such a page asks
  `../api/state` whether the recorder runs, for REC in its casing (D122). The file on the disk has neither.
- `report_view.py` completes the day view for the report (D150): every account gets its own chronology, rule breaks and past
  days, and a day of several accounts one more chronology with the moments of the trader and nothing summed. The page
  shows all accounts or one of them, chosen in its address (`#account-2`), and counts nothing itself. Over the common chart
  the trader chooses whose lines have a name (D155); the choice is of the open page only.
- `day_fact.py` (D183) writes the sentence at the top of the report, one for each account and one for all of them: the turn of
  the day chooses one of five questions, and each is a function of the day view. It is counted anew each time and never
  stored. The page only puts the time of day in and keeps a time or a sum on one line.
- `test_report_page.py` runs the script of the report in Node on real days, without a browser.
- `chronology.py` (stage 10d, D58) makes these parts, each time anew and never stored: `chronology` (closed result over
  time, entries, pauses, events, the facts after a daily limit, urges against entries, the trades that count under the
  rules), from the day view, every alert of the day and the presses; `day_ends`, how each recorded day up to this one ended
  on an account, from `trades_<day>.csv` and `alerts_<day>.jsonl` beside the raw log. An account is found in the days before by its id
  (`AccountNo.account_id`), which is in no page. The facts of pauses are the check-out's (`checkout.py`), the rule breaks
  those of `breaks.py`.
- The report's colours are copied from `theme.css` (D52), because the page loads nothing: change both.
- `dashboard` serves the session screen (below) on 127.0.0.1 and answers `api/view`; it tails the day's raw log (only new lines
  are parsed) and follows New York midnight. `record --dashboard` runs it in a thread beside the recorder.
  The page polls every 2 s and makes no other requests.

### session screen (v0.2, stage 10a, `session.py`, `presses.py`, `web/session.html`, D53)
- `session.py` adds `view["session"]` to the day view: the large signal (no stop > an entry after a limit, still
  open > limit > pause > an alert held 60 s > a session past midnight that is over (D93, `sessions.py`) > an open
  trade that broke a rule (D94) > calm), the account tiles sorted attention first, open positions and trades with entries
  copied across accounts (same market and side within 5 s) as one row with the result of each account on its own line
  (D147), or in the few lines of `many.py` when there are more than three (D149), the alerts grouped the same way, the plan
  as names and values from the alert settings (with the day plan's values on top) and the urge count. Pauses come from
  `loss_streak`, `risk_pause` (D104) and `scheduled_break` alerts and the presses; the one that ends last is shown. `today` holds the day's figures and what was kept, the
  same in every state of the signal (D102). `_after_loss` puts the trader's rule beside the time since the last loss while
  `fast_reentry` would report a new entry on one of the accounts (D160); the page hides it at `until_ms` by itself. `say` turns an alert's message into the screen's text ("→", "×"); the
  alert file and Telegram keep the plain characters.
- The market list: `record` logs `GET /v1/markets?venues=all` at start and after each New York midnight, for the
  website's market picker (D76) and the raw log. The size hint that read it (D54) is gone (D116); `session.hint` stays
  in the view, empty, for a page opened before the update.
- `presses.py` appends the trader's presses to `presses_<day>.jsonl` and reads them back (D53).
- `web/session.html` is the live page of `blackbox dashboard` and of the app's `/dashboard/`, built with Web
  Awesome and `theme.css`. It polls `api/view` every 2 s, moves its clocks every second, and posts presses to
  `api/press` (same host and origin, JSON with `X-Blackbox`). Process mode comes from the app settings.
  Two columns of their own height, one on a narrow screen, where `order` places the cards (D102). The R scale is drawn
  for the width of its card and again when the window changes. The page also reads a view without `today`: a worker
  keeps its version while a position is open.
- The GitHub Pages demo is the same page with the view embedded and the assets copied beside it; its buttons are
  off.

### day plan (v0.2, stage 10b, `alerts/plan.py`, D55)
- The plan page (`web/plan.html`, served by the app at `/plan/`, in sections as Rules and the Guide, D145) reads
  `GET /api/plan`. `plan.page_state` answers for the program, the website and the demo alike: the rows (`plan.form`: the
  plannable settings of the rules in force under the settings lock as the ceiling, prefilled from today's plan, else the
  last plan within the ceiling, else the rules, each number with its unit and range as on the Rules page), the first
  fill, "No session today" and the end of the day. The website adds the markets. The page posts `/api/plan/save` (with
  `record` it also starts recording, on the website the session) and `/api/plan/no-session` with the state answers.
  `plan.check` refuses a value looser than the ceiling, or after the day's first entry looser than the plan in force or a
  moved start; `plan.save` appends the version to `plan_<day>.jsonl`. After the end of the day a save is refused (409). `/api/record/start` first asks the firm about the key (`key_refused`, D167), then answers `need_plan` on
  the first start of a trading day while the switch is on, and the app page opens `/plan/`. The session screen
  links back to it (the link of "Plan" in the card "Today": "Set today's plan", "Change", after the first entry "Make
  stricter") when the app serves it.
- `AlertSession` takes plan versions and applies each from its `recv_ms` (`plan.merge` keeps only stricter values
  and turns the start time into `mode = "time"` of the deadline, the break and the warm-up;
  `Engine.apply_plan` sets them for that trading day, also on rules already running). `LiveAlerts` reads the file
  every second and writes a `plan` line to `alerts_<day>.jsonl`; `alerts --replay` reads the file beside the log.
- An entry without a plan (D133): `record` writes whether the day plan is on into the raw log (`LiveAlerts.day_plan`,
  read from `display.json` by `plan.day_plan_on`; the program writes it there too), at the start, at a change and at the
  top of every new day file. `AlertSession` hands it to the engine, live and in a replay, and the rule `no_plan` asks
  `DayShared.plan_missing`. Its code is in `breaks.STATE_CODES`, so nothing counts it as a rule break.

### closing the day and the check-out (v0.2, stage 10c, `presses.py`, `checkout.py`, D56)
- "End the day" is a press of kind `close` in `presses_<day>.jsonl`; the first one of a day counts and a past day
  cannot be closed. `LiveAlerts` reads the file every second (with the plan) and calls `Engine.close_day`, which
  sets `DayShared.closed_at` for all accounts; the rule `day_closed` reports entries and adds after it. It is always on
  (`Rule.always`, D161): `Rule.read` turns an older file's `enabled = false` into on and amber.
  `alerts --replay` reads the same file beside the log, so a replay gives the same alerts.
- The limit on rule breaks (D99) sets `closed_at` in the engine itself, so a replay finds the close in the log, and
  `LiveAlerts` writes the `close` line with `by` = `limit` for the screens, the prices and the website.
- `resting.py` says which working limit and stop orders could still open or enlarge a position (D186, D191). The session
  view asks it for the block in the large signal and beside "End the day now?". `AlertSession` notes each new entry order,
  and `Engine._look_at_orders` asks the rules (`Rule.bars`, `Rule.own_pauses`) whether an entry was allowed when it was
  placed. The rule `resting_order` holds only its settings.
- `session.py` shows the closed day as a calm state, the violation while its position is open (at least 60 s), and
  the close itself as a row in the alerts. A closed day has no pause to wait for.
- The check-out (`web/checkout.html`, served by the app at `/checkout/`, `?day=` for an earlier recorded day) reads
  `GET /api/checkout`: `checkout.facts` computes the facts from the day view every time, and the saved answers come
  from `checkout_<day>.jsonl`. `limit_*` is the first daily limit reached, `closed_limit` the one that closed the day
  (`checkout.closing_limit`, D121). `POST /api/checkout/save` appends one line. The plan screen shows the line for the
  next session (`checkout.last_note`: the latest check-out of the previous 14 days).

### after a day of violations (v0.2, stage 10c, `marked.py`, D57)
- `marked.mark(folder, day, threshold)` reads the day before's `alerts_<day>.jsonl`, counts with
  `breaks.breaks` (D100) and returns why the day is marked, or None. The engine gets it as `marks` and the rule
  `after_violations` asks for it at an entry; `record`, the day plan and `alerts --replay` use the same function.
- `LiveAlerts` writes the `marked` line at the start, or after midnight once the server's clock is in the new day,
  and sends the one message (`Telegram.marked_day`). An entry already in the log after a restart counts as told.
- `lock.day_versions` turns the day's `alert_settings` records into the settings the day ran with and since when
  (D105). `AlertSession` applies them between the frames, as it does the day plan; `Engine.reached` names the rules that
  already ended the day, which keep their settings. `record` and `alerts --replay` use the same functions.
- A rule judges while it is on (D156). `AlertSession.apply_plans` first closes everything that came before a change, then
  applies it. A `Rule` keeps the versions of its settings: `as_of` judges by those of the event's own time, also what is
  learned late, `comes` and `runs_out` count its timers through them, and `look` counts the day as it stands when a rule was
  turned on or changed. After a break in the recording that look waits until the stream has told what was missed. A pause
  that has begun is a `Pause` with its own numbers, and a rule that is off still reports entries in it (`held`).
- What the screens say of the rules goes by the time in which one could be broken (D161). `breaks.can_break` says it of one
  set of rules; `watch.watched` goes through the `config` and `settings` lines of the day's alert file and gives the spans,
  `watch.said` their words. The view has them as `rules.watch`; `session.py`, `kept.py`, `checkout.py`, `chronology.py` and
  `report_view.py` ask it, and no page counts for itself. `editor.silent_sounds` says the same of the sounds.
- `lock.in_force` is the one place that applies the settings lock: against the day's last `alert_settings` record,
  or, at a day's first start, against the settings of the day before when that marks the day. Nothing is held before the
  first trade in the trader's folder: `lock.traded` looks for it in the tables of fills, then in the logs (D140).
- `alerts/modes.py` (D179) says in words what the lock does. `mode_of` turns `[lock] enabled` into a mode and back. `today`
  reads the day so far from the alert file and the day view, `answer` gives every edit one of now, tomorrow, after this
  pause, after this session or "ends your day", with the notes above the button. A test compares these answers with the
  alerts of random days. The sentences of the pages, the sign and the cards come from there, `web/theme.js` (`TbMode`) draws
  the sign.

### page assets (v0.2, stage 10a, `assets.py`, `web/theme.css`, `web/vendor/webawesome/`, D52)
- Web Awesome 3.16 (MIT), the free components the pages use, vendored as a built file: one classic script, one
  stylesheet, the system icons as files, `LICENSES.md` and `manifest.json` (versions, SHA-256 of every file). The
  recipe is `python/packaging/webawesome` (pinned versions, `entry.js`, `build.mjs`); nothing is installed or
  downloaded at runtime.
- `web/theme.css` is our base style over the kit's tokens (`.wa-dark.tb-theme` on every page until the trader
  chooses, `.wa-light.tb-theme` for the light theme); `.tb-limit` re-colours a component to the limit level; `.m` sets numbers in the monospaced stack.
- `assets.asset(route)` maps `/assets/theme.css` and `/assets/webawesome/<file>` to package resources through a
  fixed table built from the manifest; any other path is not served. The app page server (behind its cookie) and
  `blackbox dashboard` both use it. `assets.verify()` checks the files against the manifest for the self-test.
- On the website the pages load these files and the site's own from `/assets/<mark>/`, a mark of the content of all of
  them (`web.asset_base()`, D154). Under the current mark a browser may keep a file for good; under another one, asked for
  by a page that was open during an update, it gets the file of the running version and does not keep it. The scripts build
  the addresses of other files from their own, so a new page needs only `__BLACKBOX_ASSETS__`.
- Web Awesome's icon libraries resolve to `/assets/webawesome/icons/`, so components never fetch a data: URL (blocked
  by the CSP) or the Font Awesome CDN. The day report stays self-contained and does not use the kit.

- The app page (`web/app.html`, stage 10e, D59), the day plan and the check-out are served by `app.styled_page`, which
  puts the asset prefix into the page. An empty field of the kit has the value null: read it through `typed(id)`.
- The app page has five tabs; the address after `#` names the open one. Guide holds one text per place (PC, the
  trader's own recording, the demo), chosen by `data-where` on the body. Connection, Notifications and This PC each
  send only their own fields to `POST /api/setup`. Rules and Notifications edit two parts of one `alerts.toml`
  (`NOTIFY` in the script): each saves the whole file with the other part as last read.
- Reports on the website: `site.report_due` of the state names the last finished day whose log is still plain and that has
  no report. The tape of the casing runs for it while Reports is open; an hour after midnight, or after the worker's
  start, it is `late`.
- `report_days` of the state, and of `api/reports` for all days, says what each day of the list had (`report_days.py`,
  D173): for each environment the trades, the rule breaks with the gravest level and what the rules could tell
  (`watch.kind`), and whether the check-out is saved. It reads `alerts_<day>.jsonl`, `trades_<day>.csv` and
  `checkout_<day>.jsonl`, and a day again only when one of them has another time or size.
- `web/theme.js`, loaded in the head of every screen, holds the light / dark switch (`.tb-theme-btn`): the choice is
  in `localStorage` (`bb-theme`), and without one every page is dark (D172). A report written before gets the same when it
  is served (`reports.with_days`), and a report is printed light. The day report cannot load it, so `web/dashboard.html` holds a copy of the header's styles and of the switch: change both together.
- The sides of the header are one value, `--space-casing` (D163): the edges of the session screen's cards in a window wider
  than 1440 px, 56 px below that. `.tb-casing`, `.tb-strip`, the website's menu and the demo's line over the report use it;
  the content of a page uses `--space-page` and `--page-max`, the same on every page (D164). `reports.py` adds it to a report written before, when it is served.

### alert engine (v0.2, stage 6, `alerts/`, D33)
- Alerts only; never blocks, closes or cancels anything.
- Input: `TradeEvent`s from the same `rebuild` builder that writes the CSV (`entry`, `add`, `reduce`, `exit`,
  `stop`), emitted at the end of each batch, so a stop sent with the entry is already seen. `AlertSession` feeds
  raw-log records to the builder and keeps a clock in server time from the account stream (a heartbeat every
  15 s). Replay of a finished log and the live run (stage 7) go through the same path.
- `Context` (`engine.py`): the shared state of one account's trading day: first fill, entries, closed trades
  with their outcome (loss / scratch / win), losing streak, closed result in USD and R, open trades and their
  stop state. Only the engine writes it; every rule reads it. A new trading day starts a new context and new
  rule instances.
- Rules (`rules.py`): one class each, registered with `@register`. A rule declares its `template`, `codes` and
  `params` and overrides what it needs: `on_event` (a trade event), `next_due` / `on_due` (a timer in server
  time; a timed alert carries its due time), `on_alert` (another rule's alert, e.g. "Too many alerts").
  Behavior patterns (`builtin = True`) run by default under their own name; own-rule templates run only where
  `alerts.toml` names them, any number of times with different settings.
- Settings (`settings.py`, `params.py`): every parameter is declared once with its type, default and limits.
  The same declaration validates `alerts.toml` (all errors reported at once, with the setting's path), fills in
  defaults, prints `alerts --list-rules`, and gives the Rules tab its limits and choices (D45). Every rule also has
  `enabled`, `severity` and `channels`. `params_id` tags each alert with the version of its rule's settings.
- **Adding a rule**: write a `Rule` subclass in `rules.py` with `@register`, its `params` and hooks; its line and fields
  in `layout.py` and its value in words in `web/rules.js` (a test names what is missing); add its codes to
  `docs/data-schema.md` and a test.
- Planned on this base: the session deadline extension earned by the day's closed result (the context already
  holds it in USD and R); rules-aware thresholds from the account (roadmap, "Behavior profile").

### live alerts (v0.2, stage 7, `alerts/live.py`, `alerts/sound.py`, D34)
- `RawLog.listener` receives every record right after its line is written; `LiveAlerts.on_record` feeds it to
  the `AlertSession`. All of it runs in the recorder's asyncio thread; a task calls `tick()` every 0.25 s.
- `tick()` closes a batch that has been quiet for 0.5 s and moves the engine clock to
  PC time − (offset of the latest account frame) − 1 s, never past a pending batch.
- Start: `catch_up()` replays the day's log silently and rewrites `alerts_<day>.jsonl` (config line first). Recording
  begins after it, so nothing on the way to `record` reads the prices (D128): no rule needs them, and the engine's clock
  follows the account stream. `tests/test_start_without_prices.py` holds this.
  Each alert is appended and flushed, then sent to the rule's channels: console (`status`), sound,
  dashboard (the page reads the file through `read_feed`).
- Any exception in the engine sets `failed`, prints one line and stops the alerts; the log goes on.

### Sounds (`alerts/signals.py`, `alerts/sound.py`, `web/sounds.js`, D134)
- `signals.py` is the table: alert code -> row -> sound file, urgency and, where the cause can be removed, the gap of a
  repeat. `kind_of` gives the row of an alert.
- `Engine.causes()` says which causes are still there (a position without a stop, a stop still further away than the
  first one, a position opened after the limit or without a plan). A rule answers for its own in `Rule.stands`.
- `Sound` stands between the alerts and the player: `play` for a new alert, `stand` for the causes, `mute` for one of
  them, `state` for the session screen. Of several alerts at once the most urgent one is heard, one cause repeats at a
  time, and before each time the cause is looked at again. A lost connection ends a repeat.
- In the program a thread plays the files through `winsound`, scaled to the volume; the page stays silent. On the
  website the page plays them: `sounds.js` (Web Audio) with the clock in a worker (`ticker.js`), because the timers of
  a hidden tab run once a minute. Of several tabs of one browser one sounds (Web Locks).
- `[sound]` of `alerts.toml` is not under the settings lock. `LiveAlerts` looks at the file while it records, so a
  change applies at once and replays nothing.
- `web/sounds.js` also draws the card "Sounds", the same in the program (Settings) and on `/app`.

### Telegram (v0.2, stage 8, `telegram.py`, D42)
- `Bot`: synchronous `httpx` client for three Bot API methods only (`sendMessage`, `getMe`, `getUpdates`) on
  `api.telegram.org`; a test checks that it posts nowhere else. The token sits in the URL path, so errors keep only
  the exception class or the HTTP status and Telegram's description, and httpx's INFO log is silenced.
- `Bot._call` tries a network error or a 5xx again after 1 s and 3 s; a refusal (4xx) is not retried.
- `Outbox`: a worker thread with a queue of 20 messages, one message per second per chat, one retry after a 429
  (wait capped at 30 s). `put` never blocks; overflow is dropped and counted. Closed after `record` stops.
- `Telegram`: who gets what. `LiveAlerts` hands it every alert after the catch-up; the trader gets alerts of rules
  with `"telegram"` in `channels`, the second recipient gets `limit` alerts. After `record` and the rebuild,
  `_telegram_summaries` sends the day summary (`summary_lines` plus `session_notes` from the log's `meta` records)
  on the main thread.
- Secrets: `TG_BOT_TOKEN`, `TG_CHAT_ID`, `TG_SECOND_CHAT_ID` from `.env` (`TelegramConfig`, masked `repr`).
  `[telegram]` in `alerts.toml` holds only `summary` and `second_recipient`; the raw log gets a `telegram` meta
  record with booleans, never a token or a chat id.

### app (v0.2, stage 9a, `app.py`, `appstore.py`, `web/app.html`, D43)
- `AppStore`: settings in `%APPDATA%\TradeBlackbox` (`BLACKBOX_HOME` overrides). `settings.json` (environment,
  markets, data folder, chat ids), `secrets.json` (API key, bot token; DPAPI on Windows), the app's `alerts.toml`.
  `environ()` gives the same names as `.env`, so `load_config` and `load_telegram_config` validate both paths.
- `App` + `make_handler`: a `ThreadingHTTPServer` on 127.0.0.1. Guards: per-run token, exchanged for an HttpOnly
  SameSite=Strict cookie; local `Host`; POST actions need JSON, `X-Blackbox: 1` and no foreign `Origin`.
  Routes: `/` (setup and control page), `/api/state` (masks only, never a secret), `/api/setup`,
  `/api/record/start|stop`, `/api/key/check`, `/api/markets` (D44), `/api/import-env`, `/api/rules` and `/api/rules/preview|save` (D45), `/api/telegram/chats|test`, `/api/quit`, `/dashboard/` (the live
  dashboard of stage 5), `/reports/report_<day>.html`, `/assets/...` (page assets, D52). CSP: `default-src 'none'`,
  inline scripts and styles plus files from `'self'`, requests to `'self'` only.
- `Recorder`: one `record` run in a thread of the app process (`__main__._record` with `environ`, `alerts_default`
  and a `stop` event; `_until_stopped` cancels the run like Ctrl+C). `Console` keeps the last printed lines for the
  page.

- `alerts/layout.py` (D139): the Rules page as data: its sections, the order of the rules, the label, unit and note of
  every field, and the values in words, which the lists of changes use too. Limits and choices come from the rule
  declarations.
- `alerts/editor.py` (stage 9b, D45): `form_schema` (the layout for the page), `from_form` (the posted
  form checked by `parse`, as the file is), `dumps` / `write` (`alerts.toml` with only non-default values, read
  back before it replaces the file; a hand-edited file is kept as `.bak`), `lock_preview` (`apply_lock` against
  the day's last `alert_settings` record, reading only those lines of the log), `page_state` (the saved rules, those in
  force today and what waits) and `read_page` (the posted draft with its edits in words, each now or from tomorrow).
- `alerts/first.py` (D140, D187): the first step of a new trader, with the two cards, the four numbers and the ticks; the
  three questions of "Quick setup"; `first_rules.json` with the answers. The page makes ordinary settings of them; no rule
  and no alert knows about the answers. `prepare` runs before the first recording in a folder nobody has used: it writes
  the mark that the question waits (`offered_ms`), then a rules file with every rule off. `due` says whether the question
  still waits. The day plan comes first only when a rule has a number for it or its reminder is on (`plan.asked`), unless
  the trader has set that switch.
- `web/rules.js` (D139): draws the page from that description, the same for the website, the demo and the program. It keeps
  the draft and works out nothing of the lock: after an edit it posts the draft to `/api/rules/preview` and shows the answer.
- The Guide (`web/app.html`, D141) is one page for the three places. Its texts are in the page: a class says for which
  place, `data-if` in which state of the trader. `drawGuide` works the state out from what the page has anyway, the
  state, the rules and today's plan, and asks the server for nothing. The menu is the one of the Rules page. The card of
  the modes (D196) has no words of its own: `guideWay` makes a tile of each entry in `modes` of `/api/rules`.

### Hosted version (stages H2 to H4, `site/`, `companion.py`, `inbox.py`)

```text
browser ── HTTPS ── Caddy or nginx ── website ──(local socket)── supervisor ──┬── worker, trader 1 ── MyFundedPerps
                                        │  ▲                                  └── worker, trader 2 ── ...
                     inputs/<id>/ ◄─────┘  └───── traders/<id>/ (read only) ◄── written by the trader's worker
```

- Website (`site/web.py`, `blackbox site`): accounts, the demo (`site/demo.py`) and the pages of the PC app on the
  trader's own recording (`site/own.py`, D75). It reads a trader's folder and never writes there; what it
  reads there are plain files only, of a bounded size, through `files.py` (D175, D188). It also watches the
  free space on the disk of the recordings (`site/disk.py`, D130), and once a minute it asks the supervisor whether every
  connected key records, to tell the trader by mail when it does not (`site/watch.py`, D132), and has a key dropped
  whose connecting did not come to an end (`site/connect.py`, D190).
- Supervisor (`site/supervisor.py`, `site/workers.py`): the one process that opens the stored keys (`site/keys.py`,
  D70). It starts, restarts and stops a worker per key, each under its trader's own user (`site/isolation.py`, D81), and
  in Docker moves them to a new release while no position is open (`site/releases.py`, D82).
- Worker (`blackbox worker`): `record --unattended` with `companion.py` beside it, which applies what the trader did on the
  website (`inbox.py`), decides which prices to record (`prices.py`, `session_markets.py`, D76), reads what was traded in each
  market for the order of the market list (`market_volume.py`, D144) and writes the session screen's view, `view.json`.
- Design, threats and stages: [hosted.md](hosted.md). Install: [docker.md](docker.md), [server.md](server.md).

## Pricing policy for excursions

- All venues: the `mark` price from the `ticks` channel (D23, supersedes D5). The channel sends no `mid`
  (api-notes, question 8). The column `price_source` states the source (`mark`).
- Fill prices always feed the extremes, so `MAE >= |loss|` holds by construction (MAE from average entry).

## Runtime

- Python 3.12+, `asyncio`, `websockets` for both sockets, `httpx` for REST and the Telegram Bot API.
- The website and the supervisor need the extra `server`: `starlette`, `uvicorn`, `PyNaCl`, `argon2-cffi`, `segno`.
- Configuration from environment / `.env` (`python/src/blackbox/config.py`).
- Data directory default: `Documents/TradeBlackbox` in the user's home; override with `FP_DATA_DIR`.
