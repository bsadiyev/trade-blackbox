# Roadmap

Status values: `done`, `in progress`, `next`, `planned`.

## Direction (2026-12-08)

Three layers: **record** what happened (v0.1), **warn** while a habit repeats (v0.2), and **review** what it cost
and whether it is fading over weeks (the stages after the hosted version). The aim is practice with feedback: a trader sees which
habits cost what, in USD and R, and works on one at a time. No trade ideas, no promise of better results or
of passing an evaluation. Everything is built and proven on one firm's data (MyFundedPerps) first. Reasons: D31.

Delivery (2026-12-10, D49): the Windows program comes first, to work out the bugs and the interface in a beta.
The hosted version follows right after the beta, so a trader sets everything up in the browser with nothing to
install; the review layers are built on top of it. They carry names and no version numbers (D107): v0.3 and v0.4 became
releases of the hosted version.

## Foundation — done (2026-11-24)

Repository rules (`CLAUDE.md`), docs, CI (lint, tests on Ubuntu and Windows, secret scan),
Python skeleton: configuration loading with key masking, trading-day boundary.

## v0.1 — Recorder

Goal: run it before a session; it writes the raw event log and a trades table with MAE/MFE,
real risk after adds and time without a stop.

| Stage | What | Who | Status |
|---|---|---|---|
| 0. Setup | Python 3.12+, Git, clone, virtual env, `.env` with the sandbox key, `python -m blackbox check` passes | owner | done (2026-11-30) |
| 1. Record | `record --market provider:SYMBOL`: account stream and market data `ticks`, every frame as received into `events_<day>.jsonl`; start-up `GET /v1/accounts` and first `GET /v1/fills` page; resume with `last_seq`/`since` and close-code handling (moved from stage 3, D18). Owner runs the sandbox scenario from `docs/testing.md`, including disconnect tests | Claude builds, owner runs | done: scenario 1 run 2026-12-02 (steps 1–6, 8), scenario 2 run 2026-12-05 (step 7, D1, D2, H); fixtures 2026-12-03 and 2026-12-06. A resume inside the 60 s window is still unseen (stage 3) |
| 2. Recorder | Rebuild `fills_<day>.csv` and `trades_<day>.csv` from the raw log. Tests on the recorded, anonymized scenario. `rebuild` command | Claude | done (2026-12-03, PR #9); reversal in one order checked on the scenario 2 fixture (2026-12-06). Trades closed during an outage are not flagged yet: stage 3 |
| 3. Resilience | Account risk snapshots (`GET /v1/accounts/{id}`) into the raw log; 45 s watchdog, REST backfill of fills, `incomplete=gap` | Claude builds, owner tests | done (2026-12-06): risk snapshots (D25); watchdog, fills read after every new stream, `incomplete=gap`, 5 s retry cap on network errors (D26). Optional owner check: D1 with a ~30 s outage |
| 4. Release | Day summary when `record` stops (D28). README quick start, sample output on synthetic data, tag `v0.1.0`, update to the Builders Program | Claude + owner | done (2026-12-06): day summary (PR #16), README quick start, `examples/`, version 0.1.0. Tag, GitHub Release and the program update after merge |

Stage 1 is deliberately "record only": the docs do not describe every payload in full,
so the recorder logic is written against real frames, not guesses.

v0.1.0 released 2026-12-06 (tag, GitHub Release).

## v0.2 — Dashboard and behavior alerts

Port of `quantower/BehaviorAlerter.cs` (fast re-entry after a loss, losing streak with countdown,
position without a stop, size increase after the entry window, state counter, session deadline),
shown in a local dashboard, with sound on Windows and Telegram. Order and reasons: D30.
Besides these behavior patterns, `alerts.toml` holds the trader's own rules (for example a trade limit per day,
a stop required within N seconds, no adding to a losing position, trading hours): the base that the later review
measures against (D31). Stage 7b adds habits the BehaviorAlerter port does not cover: size and giveback on the
profit side of the day, bursts, same-side chains, a warm-up window, one day context across accounts, and a settings
lock (D37, D38).

| Stage | What | Who | Status |
|---|---|---|---|
| 5. Dashboard | Live local page (`dashboard`, `record --dashboard`), `report_<day>.html` from `rebuild`, demo page on synthetic data for GitHub Pages (D29) | Claude; owner enables Pages | done (2026-12-08): PR #18; demo at https://bsadiyev.github.io/trade-blackbox/demo/ |
| 6. Alert engine | Rules on the rebuild model, `alerts_<day>.jsonl`, `alerts --replay`, settings in `alerts.toml`: behavior patterns and the trader's own rules; loss / scratch / win in R (D30) | Claude | done (2026-12-09): six behavior patterns, four own-rule templates, rule registry and settings schema (D33). Session deadline extension prepared, not built |
| 7. Live alerts | Engine inside `record`, console lines, Windows sound, alert feed in the dashboard | Claude builds, owner tests | done (2026-12-09): built (D34), glass cockpit page (D35); sandbox check by the owner 2026-12-09: no stop, fast re-entry, short stretch without a stop, losing streak, restart catch-up, Windows sounds |
| 7b. Patterns beyond the loss branch | Rules for habits the stage 6 patterns miss (D37): `size_vs_base` (risk at entry above the trader's base risk × k, on any side of the day; base in `alerts.toml`, later from the check-in), `peak_giveback` (the day's closed result fell more than X% below its peak, once the peak reached a minimum), `tilt_burst` (N entries or a loss of X R within a rolling M minutes), `same_side_chain` (new trades on the same side, each at a worse price, after a stop), `warmup` (an entry within N minutes of the session start). One day context across accounts: a `pause` or `limit` on one account is reported when the trader enters on another. Settings lock (D38): a change that loosens a rule takes effect on the next trading day, a change that tightens it at once; changes and `--no-alerts` during a trading day are logged and shown in the report | Claude builds, owner tests | built (2026-12-09): part A, rules and the day context across accounts (D40, PR #27); part B, the settings lock (D41, PR #28, reached `main` with PR #29). Sandbox check by the owner pending |
| 8. Telegram | Bot API via `httpx`; token and chat id in `.env`, masked. Optional second recipient chosen by the trader: `limit` alerts and the day summary only, off by default (D38) | Claude builds, owner creates the bot | built (2026-12-09, D42): alerts and the day summary, `telegram chat-id` and `telegram test`, second recipient under the settings lock. Sandbox check by the owner pending |
| 9. Install without Python | One Windows program; the first start opens a setup page in the browser (key, rules, Telegram), everything after that happens in the browser. Key and data stay on the PC (D31). The settings page follows the settings lock (D38) | Claude builds, owner tests on a clean PC | done (2026-12-10): part A, the app page (`app`: setup, start and stop, dashboard, reports; key encrypted with DPAPI; D43). Part B, the rules page under the settings lock (D45). Part C, the Windows program (D47): `TradeBlackbox.exe` in a versioned folder in a zip, self-test on every build, SHA-256 and build provenance in CI, a draft release per tag, the icon. Checked by the owner on a PC without Python (2026-12-10), with the zip from the CI build: SmartScreen "Run anyway", setup, a sandbox trade recorded and shown on the dashboard |
| 10. Beta | The author's beta (D51): the owner is the only tester until the Builders Program brings others. The session screens and the report change during it (10a–10e), each part shipped as a 0.2.x release. Mechanics are checked on the sandbox: the scenario for stages 7b, 8 and 10a–10d (`docs/testing.md`, "Author's beta"). Behavior is measured over weeks from the owner's own logs with the measures listed there. Whether it runs on a live MyFundedPerps account is open: on the sandbox only, the beta shows the mechanics, not behavior. No telemetry | owner tests, Claude builds and fixes | in progress (2026-12-11): plan |
| 10a. Session screen | A base style (colours of the levels, type, sizes, components, light and dark), then mock-ups of the session screen in four states (calm, pause, violation, limit) for the owner's approval, then the screen built in it. **Process mode**: the state large, the day result small; on by default, a switch in the settings. **One large signal** in place of the feed, the feed below it. **Pause screen**: countdown, one short line ("Pause. Step away from the desk"), one "I'm back" button with no scale; the press is logged, an entry before it shows in the report as an entry during a pause. **Urge button**: one press, logged with its time, no strength scale. Presses go to a local file apart from the raw log, its format set in this stage (`docs/data-schema.md`). **Size hint**: the risk per trade from the settings divided by the stop distance the trader types gives the size, rounded down to the market's `size_step` and checked against `min_size` and `min_notional`; a hint on the screen only, it places nothing. The risk cannot be changed there. The recorder reads `GET /v1/markets` at start-up into the raw log for it; the size units were confirmed on the sandbox on 2026-12-11 (`api-notes.md`, question 14): `contract_size = 1`, `size` is the amount of the asset, and the terminal takes the size in USD | Claude builds, owner approves the mock-ups and tests | released in v0.2.1 (2026-12-11): mock-ups approved by the owner (session screen in four states, 8 and 16 accounts; entries copied across accounts, same market and side within 5 s, shown as one line). Part A, the base style and Web Awesome vendored (D52). Part B, the screen: process mode, the large signal, the pause screen, the urge button, copied entries as one row, presses in `presses_<day>.jsonl` (D53). Part C, the size hint: the market list in the raw log, the risk from `base_usd`, the dollar amount to type in the terminal (D54). |
| 10b. Before the session | Restructured with the owner on 2026-12-11 (D55). **Day plan**: at the first Start of a trading day a plan screen asks for the day's numbers, prefilled from yesterday's plan within the rules (base risk, daily limits, risk zone, pause, session start and length, break) and three optional 1–5 state scales (sleep, outside pressure, composure); "No session today" is an answer; on by default, a switch on the app page. Built to the approved mock-ups (Design canvas, 2026-12-12). The rules are a ceiling: the plan is equal or stricter; free until the day's first entry, tighten-only after it. Saved to `plan_<day>.jsonl` beside the raw log, applied at once while recording. **Risk zone**: an `info` alert when an account's day result reaches the trader's typical good day in USD, worded as a risk, never as congratulations; a line on the session screen for the rest of the day. **Break on schedule**: a break of M minutes N minutes after the session start, on the pause screen until "I'm back"; an entry during it is a violation. Both off by default | Claude builds, owner tests | built (2026-12-12): plan screen, rules, session screen. Released in v0.2.2 (2026-12-12), checked on the sandbox; the risk zone was checked by replaying three recorded sandbox days |
| 10c. After the session | Two parts (D56), built to the approved mock-ups. **Part A**: "End the day" in two presses with no undo that trading day, an entry or an add after it is a violation; the check-out with the facts of the day from the recording, irritation 0–10 and one line for the next session, both optional, the line shown in the next day plan. **Part B, after a day of violations** (was "After a limit"): the next trading day is marked when there was an entry after a daily limit or N violations (the trader's number, 3 by default); a limit that was kept marks nothing. Steps the trader chooses: off (default) / a reminder in the plan / an alert on any entry / the same plus one message to the second recipient. Weakening it takes effect after the marked day | Claude builds, owner tests | built and checked on the sandbox (2026-12-12): part A (D56), part B (D57). Released in v0.2.3 (2026-12-12) |
| 10d. Day chronology | In `report_<day>.html`: the chronology of the day (minute of the first sign, such as a fast re-entry or a size increase, and minute of the stop; the day's peak; the first rule break; entries during a pause; urges against entries within N minutes after them). On a day that ended at a `limit`, a statement of facts with no judgement. The distribution of past day results from the recorded days, with days closed on a small loss before the limit as their own category | Claude builds, owner tests | built (2026-12-12, D58), to the approved mock-ups; checked on the recorded sandbox days. Released in v0.2.4 (2026-12-12) |
| 10e. The app page | The base style of 10a applied to the setup, rules and app pages, and the page split into tabs by how often they are needed, ready for the hosted version: Session, Rules, Reports, Settings. A light / dark switch on every screen | Claude builds, owner tests | built (2026-12-12, D59). Released in v0.2.5 (2026-12-12); what to check on the sandbox is in `docs/testing.md` |
| 11. Release | Tag `v0.2.0`, GitHub Release with the Windows program, update to the Builders Program. Moved before the beta (D48) | Claude + owner | done (2026-12-10): version 0.2.0, CHANGELOG section. Tag, draft release from CI, VirusTotal link and publishing after merge |

GitHub Pages serves the `docs/` folder of `main`: the demo is `docs/demo/index.html`, the live screen in the middle
of the synthetic sample session (`examples/make_demo.py`), with the day report `docs/demo/report.html` beside it.
Both are generated by the code and checked by a test (D36). The site root (`docs/index.html`) redirects to the demo.

Alerts reach the trader through this tool's own channels only: sound, dashboard, Telegram. The firm's price
alerts are not used as a message channel, because creating one writes to the account (D31).

v0.2.0 released 2026-12-10 (tag, GitHub Release with the Windows program), ahead of the beta (D48).
v0.2.1 released 2026-12-11: stage 10a, the session screen and the size hint.
v0.2.2 released 2026-12-12: stage 10b, the day plan, the risk zone and the break on schedule.
v0.2.3 released 2026-12-12: stage 10c, closing the day, the check-out and the day after a day of violations.
v0.2.4 released 2026-12-12: stage 10d, the day chronology in the report.
v0.2.5 released 2026-12-12: stage 10e, the app page in tabs, a light / dark switch on every screen.
v0.2.6 released 2026-12-13: `GET` requests within the firm's hourly limit (D60).
v0.3.0 released 2026-12-13: the hosted version's server side (H2, H3, H4 part A); trades across midnight and compressed
logs in the Windows program.
v0.3.1 released 2026-12-15: the hosted version records with each connected key (H4 parts B, C1, C3): the app's pages
on the trader's own recording, "Start session" and prices; the session screen's view computed step by step (D77).
v0.3.2 released 2026-12-15: the day plan on the website (D78, D79): a rule that is off may be turned on in the plan,
the session's markets can be changed, the plan is offered before the screens; Docker updates without root (D80).
v0.4.0 released 2026-12-15: each worker of the hosted version under its trader's own user, isolated from the other
workers and from the keys (D81); updates in Docker that do not stop recording (D82).
v0.4.1 released 2026-12-15: the trader folders keep their set-group-id bit on every file system (D83), so the
website reads what a worker writes; `update.sh` sees a change to the supervisor's settings.
v0.4.2 released 2026-12-15: security review fixes (D84): a new account's confirmation link asks for its password,
and the live dashboard of the command line answers its own address only.
v0.4.3 released 2026-12-17: the session screen no longer shows "Not recording" after New York midnight; hardening
of the demos, request bodies, email addresses and worker folders (D85).
v0.4.4 released 2026-12-17: one casing on every page (D86), faster pages on days with prices (D87), and on the
website the overview as home for a trader with a key, with Settings in place of the account tab (D88).
v0.4.5 released 2026-12-18: the session screen in price R and dollars first (D90), what was kept today beside what
was broken, with one rule break on every page (D91), folded "Size raised" tags (D89), and the day plan offering
its ceiling.
v0.4.6 released 2026-12-19: one session across New York midnight with a rest of 4 hours before the next (D92, D93),
and the large signal held while a trade that broke a rule is open (D94).
v0.4.7 released 2026-12-19: prices of markets with two names (D95), a closed day that shows its rule breaks (D97), the
stop and the risk watched through the whole trade (D98), a limit on rule breaks that closes the day (D99) and one count
of rule breaks on every page (D100).
v0.4.8 released 2026-12-20: limits of the website per visitor, address and trader (D101), the session screen in two
columns (D102), a day report that says what was at stake (D103), a pause after a trade above the base risk (D104), the
settings lock as the trader's option (D105) and locked versions of every package (D106). New pictures in the README.
v0.4.9 released 2026-12-21: plain words on the screens and the open risk kept at "Day over" (D108), a user guide and a
Guide tab (D109) and a new start page of the website (D110).

**Next step (2026-12-20).** H4 part D, the shared bot and its messages, and part E, download, deletion, backups, the disk
quota and the partner key. The author's beta (stage 10) goes on beside them.

An external beta with other traders comes after the Builders Program, if it brings testers: a channel for feedback
and a short survey after two weeks, as first planned (D51).

## Hosted version — beside the author's beta (D49, D61)

The same recorder, alerts and rules as a service: anyone registers on a website by email and sees it at work on demo
data; a trader connects a read-only key and sets the rules there. Nothing to install, recording around the clock,
alerts in the browser and, when linked, in Telegram.

Design: [hosted.md](hosted.md). H2 and H3 run beside the author's beta; what the beta finds goes into the shared code.

| Stage | What | Who | Status |
|---|---|---|---|
| H0. Design | Stored keys, threats, sign-in, recording around the clock, deletion, stages | Claude, owner approves | done (2026-12-13, PR #55): `docs/hosted.md`; registration and sign-in by email, the demo (2026-12-13, D65) |
| H1. Request limit | `GET` requests within the firm's hourly limit (D60) | Claude | done (2026-12-13, PR #54) |
| H2. Server for one | Linux, recording around the clock for the owner's sandbox key, compressed logs, trades across midnight | Claude builds, owner chooses the server | done (2026-12-20, the criterion of D69): checked on the server with the sandbox key. Five New York midnights in a row closed the day by themselves at 00:03 with tables, report and a compressed log, and after each of three restarts on 2026-12-19 the recording went on in the same file within 4 seconds. Part A (2026-12-13, D62): compressed logs, trades across midnight. Part B (2026-12-13, D63): `record --unattended` closes the day by itself after midnight and tells by Telegram when recording breaks. Part C (2026-12-13, D64): install, service and updates on a Linux server ([server.md](server.md)). The server runs it in Docker, as the workers of H4 part B |
| H3. Website | HTTPS, open registration and sign-in by email, the demo, the four tabs, the session screen and reports | Claude builds, owner tests | done: [traderbox.norm.kz](https://traderbox.norm.kz/) is open, with registration and the demo (the criterion of D69). Part A (2026-12-13, D66): accounts: registration, address confirmed by mail, sign-in, the second step, password reset, devices (`blackbox site`). Part B (2026-12-13, D67): the demo, a recorded sandbox day replayed on the session screen (`/demo/`). Part C1 (2026-12-13, D68): the four tabs of the app on the demo: rules, day plan, check-out, report, phone width. Part D (2026-12-13, D69): the website on the server, behind Caddy with HTTPS ([server.md](server.md), section 9). The screens on the trader's own recording come with H4's workers (D69). Docker install for servers without Python 3.12 (2026-12-13, D71, [docker.md](docker.md)) |
| H4. Keys for every trader | The notice before a key, a worker per trader, one bot, deletion and download, backups, the partner key | Claude builds | in progress. Parts: A keys and the supervisor, B a worker per trader, C the screens on the trader's own recording, D the shared bot and messages, E download, deletion, backups, the disk quota, the partner key. Part A (2026-12-13, D70): the notice, the key sealed for the supervisor and checked with the firm, `BLACKBOX_KEYS` on the server ([server.md](server.md), section 10). Part B (2026-12-14, D73): a worker per stored key, started, restarted and stopped by the supervisor; the key page shows the recording. Part C1 (2026-12-15, D75): the pages of the app under `/my/` on the trader's own recording, presses, day plan, check-out, rules and reports, the website reading the trader's folder and the worker applying the inputs. Part C3 (2026-12-15, D76): "Start session" with up to three markets; prices recorded during the session and while a position is open, each market subscribed and dropped on its own. The session screen's view computed step by step (2026-12-15, D77), so a long session with prices stays small in memory. The day plan on the website (2026-12-15, D78, D79) and Docker updates without root (D80), released in `v0.3.2`. Each worker under its trader's own user, isolated from the other workers and from the keys (2026-12-15, D81). Updates that do not stop the recording of open positions (2026-12-15, D82); both released in `v0.4.0`. The trader folders keep their set-group-id bit on every file system (2026-12-15, D83), released in `v0.4.1`. Security review fixes (2026-12-15, D84), released in `v0.4.2`. Recording status after midnight and hardening (2026-12-17, D85), released in `v0.4.3`. One casing, faster pages on days with prices, the overview as home (2026-12-17, D86–D88), released in `v0.4.4`. The session screen's figures and what was kept (2026-12-18, D89–D91), released in `v0.4.5`. One session across New York midnight (2026-12-19, D92–D94), released in `v0.4.6`. One count of rule breaks and a limit on them (2026-12-19, D95–D100), released in `v0.4.7`. Limits of the website, the session screen in two columns, the settings lock as an option (2026-12-20, D101–D106), released in `v0.4.8`. Next: parts D and E |
| H5. Ready for many users | Privacy page, terms of use, the plan for a leak | owner | planned |

- Same code as the program: `record`, `rebuild` and the alert engine run per trader on the server; the app page
  becomes the website. The raw log stays the source of truth, per trader.
- Security design first, before any key is stored: keys encrypted at rest, never in URLs or logs, read-only keys
  only, a trader can delete the key and all data at any time.
- Before a key is connected, the trader reads and confirms a notice: an independent tool, a read-only key, the
  firm's terms on keys are the trader's to keep, how to revoke the key.
- The Windows program stays for traders who keep the key on their own PC.

## Daily review (planned as v0.3)

- **Condition builder** (D46): the trader writes new rules from parts, without code: "if <measure> <compare>
  <value> within <window> [and ...] then an alert of <level>". Measures from what the streams already give:
  entries, losing trades, losses in a row, the day result in USD and R, giveback from the peak, time since the
  last loss, time of day, size and risk at entry, time without a stop, adds, side, instrument. Windows: the day,
  the last N minutes, the last N trades. The behavior patterns become cases of it. A new condition applies at
  once; any edit of an existing one waits for the next trading day, except a threshold moved the stricter way.
  No formulas or code (safety, the settings lock). Built from the owner's own examples of conditions first.
- The check-in before a session is the day plan of stage 10b (today's limits and base risk; sleep, outside
  pressure and composure on a 1–5 scale) and the check-out after it moves to stage 10c (D55). Left here: the size of the first trade
  planned the day before. Stored locally, apart from the raw log. Red flags are computed from history, not asked: the previous
  trading day ended at a `limit` or at the firm's daily loss limit, two winning days in a row. "No session today"
  is a valid check-in and counts as a kept day.
- During the session: process mode, the pause screen and the urge button moved to stage 10a (D51), with no scales
  to fill in during a session. The thesis field before an entry is dropped: a field during the session is a
  decision the trader should not have to make there.
- Irritation after a pause, if wanted, is asked once in the check-out, about the day.
- Review after the session: share of rules kept, result of trades that broke a rule against clean trades,
  one focus for the next session. In the dashboard and in `report_<day>.html`.
- Review metrics (D39): trades that broke a rule and still made money, shown beside the total of all
  rule-breaking trades. The distribution of day results and urges against entries moved to stage 10d (D51, D55).
- **Chain review** after a day that ended at a `limit`: on top of the chronology of stage 10d, the trader adds the
  context, the trigger and the first thought.
- No streak counters ("N clean days in a row"): progress is a rolling share over two weeks (D39).
- What the streams cannot show (chart timeframes, fatigue, irritation, the reason for an entry) comes only from
  the trader's own input: check-in, check-out, the urge button. Nothing is inferred.
- **Status lines redesigned** (owner's request, 2026-12-12): the small green, yellow and red lines under the buttons
  of the app page, the day plan and the check-out ("Saved.", "test message sent", "Checking...", errors). One
  component for all of them in the base style, easy to notice, with a mark for the kind of message and not colour
  alone. Mock-ups for the owner's approval first.
- `history` over all recorded days, with a local cache in `sqlite3` (standard library) so weeks of logs are not
  re-read every time. The raw log stays the source of truth; the cache can be deleted and rebuilt.
- Honest statistics: every pattern is shown with its sample size, and no conclusion is drawn below a minimum
  number of trades.

## Behavior profile and weekly review (planned as v0.4)

- Patterns over weeks: result by time of day, behavior after a loss, losers held longer than winners,
  size after a win and after a loss, MAE against the stop.
- Personal thresholds derived from the trader's own data instead of fixed numbers (entry window, state counter).
- Minute of the first rule break since the session start, over all days; a personal break reminder set before it.
- Path after the intraday peak: what follows it and how many minutes pass until the first rule break.
  The day after a day that ended at a limit, as its own category.
- Rules-aware thresholds: `risk.daily_loss_room`, `risk.max_drawdown_room`, `requirements.*` from
  `GET /v1/accounts/{id}` and the effective trading policy. Risk expressed as a share of the remaining daily room.
- Payout zone: a warning when the distance to the payout threshold is smaller than the trader's typical good day,
  once the threshold is confirmed in recorded frames (`api-notes.md`). Until then the risk zone of stage 10b uses
  a threshold the trader enters.
- Weekly report: one goal for the week and progress on it.

## AI coach, opt-in (planned as v0.5)

Off by default. Before the first request the trader sees exactly what will be sent (aggregates only:
no keys, no account, order or fill ids), gives consent, and can withdraw it at any time.
Provider and model are decided at that stage.

- Weekly review and a short conversation in Telegram or in the dashboard.
- State and result: check-in answers set against rule breaks.
- Triggers: revenge re-entry, fear of missing out, fear of giving back the day's profit after an intraday peak;
  each with its own review questions.
- If-then plans written by the trader ("after two losses in a row, ten minutes away from the screen"),
  a reminder when one applies, and a check that it was kept.
- A pause protocol after a losing streak or a rule break.
- Limits: this is not therapy and does not replace a professional. When answers show strong distress,
  the coach suggests professional help.

## Later

- **Other platforms and firms.** One internal trade model with an adapter per source; history import from
  other terminals (Quantower TradeLogger first), so a trader's whole history sits in one place on their PC.
- **Running unattended.** Start with Windows or from the tray, restart after a crash, archive of old logs.
- **Languages.** English first; translations only on demand.
