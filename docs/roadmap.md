# Roadmap

Status values: `done`, `in progress`, `next`, `planned`. The details of each stage are in the decisions it names
([decisions.md](decisions.md)) and in [CHANGELOG.md](../CHANGELOG.md).

## Now (2026-12-29)

- **Testing.** The author tests the released version (0.4.27) on the sandbox, on the website and in the Windows
  program (stage 10). What the tests find is fixed in short releases.
- **Next: the three modes**, steps 1 to 4 of "Three modes" below. Steps 1, 2 and 4 are released: a day is judged only by
  the rules that are on (D161, 0.4.20), Flexible and Steady take the place of the settings lock (D179, 0.4.21), and a new
  trader is asked first how the rules hold (D187, 0.4.23). The start page of the website shows one trading day,
  with a film of it (D192, D194, 0.4.24). A finished day is a file for the trader's own AI (D198, D202, 0.4.25).
  "How you trade" comes next.
- **Then: the small beta opens (H5a, D111).** Up to 20 traders connect their own keys, sandbox or live, on the
  website. What it needs has been in the program since 0.4.15 ("Releases" below). It opens after the modes, so that
  the first thing a new trader meets is the choice of a mode, and the rules of the beta do not change on the way. The
  mode Strict follows while it runs. Backups, the shared bot and the rest of H4 parts D and E come after it.
- **After it: ready for many users (H5b).** A beta with a wide circle of traders, with a channel for feedback and a
  short survey after two weeks (D51). What it waited for on the firm's side is there: the project is in the
  [MyFundedPerps Builders Program](https://myfundedperpetuals.com/builders) since December 2026.

## Direction

What the tool is for, its principles and its words are in [vision.md](vision.md). In short: it brings the decisions a
trader made while calm back when the pressure is on, and shows afterwards what really happened. It is practice with
feedback: a trader sees which habits repeat and how those trades ended, and works on one at a time. No trade ideas, no
promise of better results or of passing an evaluation. Everything is built and proven on one firm's data
(MyFundedPerps) first. Reasons: D31, D148.

Delivery (D49): the Windows program came first, to work out the bugs and the interface in a beta. The hosted version
follows, so a trader sets everything up in the browser with nothing to install; the review stages are built on top of
it. They carry names and no version numbers (D107).

## Foundation — done (2026-11-24)

Repository rules (`CLAUDE.md`), docs, CI (lint, tests on Ubuntu and Windows, secret scan), Python skeleton:
configuration loading with key masking, trading-day boundary.

## v0.1 — Recorder — done (2026-12-06)

Run it before a session; it writes the raw event log and a trades table with MAE/MFE, real risk after adds and time
without a stop. The recorder logic is written against recorded frames, not guesses.

| Stage | What | Status |
|---|---|---|
| 0. Setup | Python 3.12+, clone, `.env` with the sandbox key, `python -m blackbox check` | done (2026-11-30) |
| 1. Record | `record`: account stream and market data, every frame as received into `events_<day>.jsonl`; start-up REST reads; resume and close codes (D18). Sandbox scenarios of `docs/testing.md` | done (2026-12-05); fixtures 2026-12-03 and 2026-12-06 |
| 2. Recorder | `rebuild`: `fills_<day>.csv` and `trades_<day>.csv` from the raw log, tested on the recorded scenarios | done (2026-12-03, PR #9) |
| 3. Resilience | Account risk snapshots (D25); 45 s watchdog, fills read after every new stream, `incomplete=gap` (D26) | done (2026-12-06). A resume inside the 60 s window is still unseen |
| 4. Release | Day summary when `record` stops (D28), README quick start, `examples/`, tag `v0.1.0` | done (2026-12-06) |

## v0.2 — Dashboard and behavior alerts — the author's beta in progress

The port of `quantower/BehaviorAlerter.cs` and the trader's own rules in `alerts.toml` (D30, D31), shown in a local
dashboard, with sound and Telegram, packed as one Windows program. Then the session screens and the report,
changed during the author's beta.

| Stage | What | Status |
|---|---|---|
| 5. Dashboard | Live local page, `report_<day>.html`, demo on GitHub Pages (D29, D36) | done (2026-12-08, PR #18) |
| 6. Alert engine | Rules on the rebuild model, `alerts_<day>.jsonl`, `alerts --replay`, settings in `alerts.toml`; loss / scratch / win in R (D30, D33) | done (2026-12-09) |
| 7. Live alerts | Engine inside `record`, console lines, Windows sound, alert feed in the dashboard (D34, D35) | done (2026-12-09), checked on the sandbox |
| 7b. Patterns beyond the loss branch | Size above the base risk, giveback from the peak, bursts, same-side chains, warm-up, one day context across accounts (D37, D40); the settings lock (D38, D41) | built (2026-12-09); the owner's sandbox check is pending |
| 8. Telegram | Alerts and the day summary, `telegram chat-id` and `telegram test`, an optional second recipient (D38, D42) | built (2026-12-09); the owner's sandbox check is pending |
| 9. Install without Python | `TradeBlackbox.exe`: setup, rules and the dashboard in the browser, key encrypted with DPAPI (D43, D45, D47) | done (2026-12-10), checked on a PC without Python |
| 10. Beta | The author's beta (D51): the owner is the only tester until other traders join (see "Now"). Mechanics on the sandbox (`docs/testing.md`, "Author's beta"); behavior over weeks from the owner's own logs. No telemetry | in progress |
| 10a. Session screen | Base style (D52); process mode, one large signal, pause screen, urge button (D53); size hint (D54, taken out by D116) | done (v0.2.1) |
| 10b. Before the session | Day plan, risk zone, break on schedule (D55) | done (v0.2.2) |
| 10c. After the session | "End the day", the check-out (D56); the day after a day of violations (D57) | done (v0.2.3) |
| 10d. Day chronology | Chronology of the day and distribution of day results in the report (D58) | done (v0.2.4) |
| 10e. The app page | The base style on every page, tabs Session, Rules, Reports, Settings, light / dark (D59) | done (v0.2.5) |
| 11. Release | Tag `v0.2.0` with the Windows program, before the beta (D48) | done (2026-12-10) |

GitHub Pages serves the `docs/` folder of `main`: the demo `docs/demo/index.html` and the day report
`docs/demo/report.html`, generated by the code from a synthetic session and checked by a test (D36).

Alerts reach the trader through this tool's own channels only: sound, the screens, Telegram. The firm's price alerts
are not used as a message channel, because creating one writes to the account (D31).

## Hosted version (D49, D61)

The same recorder, alerts and rules as a service: anyone registers on a website by email and sees it at work on demo
data; a trader connects a read-only key and sets the rules there. Nothing to install, recording around the clock,
alerts in the browser and, when linked, in Telegram. Design: [hosted.md](hosted.md).

| Stage | What | Status |
|---|---|---|
| H0. Design | Stored keys, threats, sign-in, recording around the clock, deletion, stages (D65) | done (2026-12-13, PR #55) |
| H1. Request limit | `GET` requests within the firm's hourly limit (D60) | done (2026-12-13, PR #54) |
| H2. Server for one | Recording around the clock on a Linux server: compressed logs, trades across midnight, the day closed by itself, install and updates (D62–D64, D71; [server.md](server.md), [docker.md](docker.md)) | done (2026-12-20): five New York midnights and three restarts checked on the server |
| H3. Website | Registration and sign-in by email, the demo, the app's tabs, HTTPS (D66–D69) | done: [traderbox.norm.kz](https://traderbox.norm.kz/) |
| H4. Keys for every trader | Parts below | in progress |
| H5a. Small beta | Up to 20 traders with their own keys (D111): the privacy and beta terms page, feedback and a deletion request on the website, a waiting list when the server is full, account tools on the server (`blackbox users`). Before it opens: a command that mails every trader, for a change of the terms or the end of the beta | next, after steps 1 to 4 of the modes |
| H5b. Ready for many users | H4 parts D and E, the terms checked against the law on personal data, the plan for a leak. Opens the beta with a wide circle of traders | planned |

H4 is done when every route is tested with a second user, a restore from backup has been tried and a security review
has passed after parts D and E.

| H4 part | What | Status |
|---|---|---|
| A. Keys | The notice before a key, the key sealed for the supervisor and checked with the firm (D70) | done (2026-12-13) |
| B. A worker per trader | Started, restarted and stopped by the supervisor (D73) | done (2026-12-14) |
| C. Screens on the trader's own recording | The app's pages under `/my/` (D75), "Start session" and prices (D76, D77), the day plan on the website (D78, D79) | done (2026-12-15) |
| Isolation and updates | Each worker under its trader's own user (D81, D83); updates that do not stop recording (D80, D82); security review fixes (D84) | done (2026-12-15) |
| D. Shared bot | Telegram through one bot, linked from the website; the second recipient | planned, after H5a |
| E. Data | Download, "Delete everything", encrypted backups off the server, the disk quota, the partner key; the terms of D129: prices of a day deleted after 90 days with its tables kept, and the pause of an account without a trade for 30 days, with the email 7 days before | planned, after H5a |

- Same code as the program: `record`, `rebuild` and the alert engine run per trader on the server; the raw log stays
  the source of truth, per trader.
- Keys are encrypted at rest, never in URLs or logs, read-only only; a trader can delete the key and all data at any
  time. Before a key is connected, the trader reads and confirms a notice.
- The Windows program stays for traders who keep the key on their own PC.

## Releases

| Version | Date | What |
|---|---|---|
| 0.1.0 | 2026-12-06 | The recorder |
| 0.2.0 | 2026-12-10 | Alerts, dashboard, Telegram, the Windows program |
| 0.2.1–0.2.5 | 2026-12-11 – 12-12 | Stages 10a–10e |
| 0.2.6 | 2026-12-13 | `GET` requests within the hourly limit (D60) |
| 0.3.0 | 2026-12-13 | The server side: H2, H3, H4 part A |
| 0.3.1–0.3.2 | 2026-12-15 | Recording with each connected key, the screens and the day plan on the website |
| 0.4.0–0.4.2 | 2026-12-15 | Isolated workers, updates without stopping recording, security review fixes |
| 0.4.3–0.4.9 | 2026-12-17 – 12-21 | Fixes and changes from the author's tests (D85–D110): one session across New York midnight, one count of rule breaks, limits of the website, the session screen in two columns, the user guide |
| 0.4.10 | 2026-12-22 | The small beta of the website: privacy and beta terms, feedback, a deletion request, a waiting list, account tools (D111–D113); a calmer day report |
| 0.4.11 | 2026-12-22 | Sandbox and live counted apart, accounts named by their last digits (D114); a broken pause counted at once (D115); no position size card, more alerts (D116) |
| 0.4.12 | 2026-12-22 | The Overview shows the key in use (D117); a loss of more than 1 R says why (D118) |
| 0.4.13 | 2026-12-22 | What was missed during a restart is judged and asked for (D119, D120); the day report for two environments and many adds, with the real state of the recorder (D121, D122); limits reached exactly; the Builders Program in the notice (D123) |
| 0.4.14 | 2026-12-23 | Prices until midnight after a trade (D125); plus, minus and equals signs, tags that fit (D126); prices in files of an hour (D128); room on the disk watched (D130); days closed in turn (D131); Reports says that a report is being prepared |
| 0.4.15 | 2026-12-23 | For the small beta: an email when recording stopped (D132), a reminder without a day plan and adds after a limit (D133), alert sounds (D134), Settings, Rules and the Guide in sections (D135, D139, D141), feedback links (D136), trading hours by the trader's clock (D137), one set of words and shapes (D138), first rules and a lock from the first trade (D140) |
| 0.4.16 | 2026-12-24 | Today's plan in sections, by the trader's clock (D145); the market list starts with the trader's and the most traded markets (D144); one account alone on the session screen (D143); pauses, risk and stop counted right after the day is over (D142); the risk of all positions in an account's block |
| 0.4.17 | 2026-12-24 | Every result is of one account, on the session screen, in the check-out and in the day report (D147, D150); a short session screen with many accounts (D149); a start that does not read the prices, and a day of prices read about three times faster (D146); what the tool is for, in one page (D148) |
| 0.4.18 | 2026-12-24 | A page opens in one step, and the header and the menu stand still (D151); the sound of the website stays after a reload, and the notice comes only for an alert that was not heard (D152) |
| 0.4.19 | 2026-12-25 | A rule judges while it is on (D156); your own rule beside the time since the last loss (D160); one word for one thing (D158); the trader chooses the lines of the day's chart (D155); a demo with a day plan and its report at once (D157); no Ctrl+F5 after an update (D154); the website and the supervisor when many ask at once (D159) |
| 0.4.20 | 2026-12-27 | A day is judged only by the rules that are on (D161); two different trades are two rule breaks (D169); a page says so when recording, the connection or a save has failed (D170); the plan says until when it holds (D166) and from which risk the alert comes (D171); the key is checked before recording starts (D167); two columns under one header (D163, D164); Reports with the rule breaks of each day (D173); dark until a theme is chosen (D172); the exit reason "lockout" (D165); the password at the second step and the deletion request (D174) |
| 0.4.21 | 2026-12-27 | Two modes, Flexible and Steady, in place of the settings lock, and what a change does today before it is saved (D179); a position held over midnight in New York is watched on, by the plan of its day (D168), however many days it is held (D177), with a note about the firm's new daily loss limit (D176); a pause holds on every account at every level (D178); late trades no longer replace the alerts of the day before; the demo opens right after a loss (D180) |
| 0.4.22 | 2026-12-27 | An alert says a long time in minutes, as the day report does (D182); a link to the website has a title, a sentence and a picture, and the start page and the README begin with what the tool is for (D181) |
| 0.4.23 | 2026-12-27 | A new trader starts with one question, how the rules hold, and no rule is on before the answer (D187); the session screen says what each rule break was (D184); a limit order that can still fill when no entry is allowed is named (D186); the day report begins with how the trader traded (D183) and with the dollars (D185); bounds and a mail about wrong codes on the website (D188, D189); a removed key leaves everywhere (D190) |
| 0.4.24 | 2026-12-28 | The start page of the website shows one trading day on the real screens (D192), with a film of 30 seconds (D194); a stop order that can still open a trade when no entry is allowed is named like a limit order (D191); the plan and the day's result in one typeface (D193) |
| 0.4.25 | 2026-12-29 | A finished day is a file for the trader's own AI, with a prompt for a detailed review (D198, D201); ten sample days to try it in the demo, without an account (D197); the start page and the Guide say what the record is for (D199, D200); a new order of the Guide, with both modes side by side (D196) |
| 0.4.26 | 2026-12-29 | The rule breaks on the card "Today" add up to their number (D203); a stop past the entry shows what it brings after fees, and a position without R has a scale in price (D204); the prompt for a finished day asks for a story with few numbers, and its file holds data only (D205) |
| 0.4.27 | 2026-12-29 | One layout and one set of words on the session screen and the day report: the whole table of trades on a narrow window, a large loss named as a loss, the limit that ended the day named with its time (D208); the beta terms on prices and on accounts without trades (D129) |

## Three modes: Flexible, Steady, Strict — next

One strictness for everybody frightens a new trader away or gives way on a bad day. The trader chooses how firmly the
rules hold: until they change their mind, until tomorrow or for a week. A mode changes only that, step 2 ("Hold") of the
cycle in [vision.md](vision.md), and the lockout in Strict is a part of it. Which rules are on, and their numbers, stay
the trader's own, a rule that is on works in full in every mode, and recording and counting are the same in all three.

- **Flexible**: every change applies at once. For a trader who wants to see first how they trade, and for one who
  does not want to be held. A limit that was reached and a day that was ended still hold until midnight in New York.
- **Steady**: a stricter rule applies at once, a looser one waits for the next
  trading day. The mode has no minimum time.
- **Strict**: for a trader who wants the rules to hold. It is turned on for a week at least, so that nobody jumps
  between modes. The account lockout (below) is a required part of it once it is built. From then on Strict needs a
  key with trading permission, and the page says so before the trader turns it on.

| Step | What | Status |
|---|---|---|
| 1. Only the rules that are on | With no rule on, the screens and the report say that they record: facts, no praise and no blame. "Kept" names only rules that are on. After "End the day" every new entry is reported (D161) | done (0.4.20) |
| 2. Flexible and Steady | The section Mode in Rules takes the place of the switch "Settings lock", and every screen names the mode (D179). Before a save the page says what the change does today. A new built-in rule comes switched off | done (0.4.21) |
| 3. "How you trade" | In every mode the main habits are counted from the recording, and a habit without a rule raises no alert. After five days with trades a page shows which habits repeat, in how many cases, and how those trades ended. Until then the day reports are there from the first day | planned |
| 4. The first question | A new trader chooses first how the rules hold: "Show me how I trade" is Flexible, "Hold me to what I set" is Steady. Then come the same four numbers, any of which may stay empty, or none with "Just record". Until the answer no rule is on, and the screen says so (D187) | done (0.4.23) |
| 5. Strict | The week, with its last day on the screens | planned, while the small beta runs |

Recommended rules come later, from "Behavior profile and weekly review".

## Rules from a questionnaire — first part done (0.4.15)

Setting up the rules is the longest step for a new trader. A short questionnaire makes it simpler. Done: four numbers give
the first rules (D187), and "Quick setup" has them at any time with three questions about habits (D140). Planned is the
longer form:

- It asks only what the recording cannot show: the most the trader is ready to lose in a day, the session hours, what
  they want to work on. Markets, account size, risk per trade and what usually goes wrong come from the recording
  ("How you trade") and are shown, not asked.
- The answers and the recording give a suggested set of rules with their numbers, each with one line saying where it
  comes from. The trader reviews the set, changes any number and accepts it; nothing is saved without that.
- The accepted set is an ordinary `alerts.toml`: every later change follows the mode, as for rules set by hand.
- The questionnaire can be taken again later; a new set is offered as a change, not applied by itself.

## Daily review — planned

- **Condition builder** (D46): the trader writes new rules from parts, without code: "if <measure> <compare>
  <value> within <window> [and ...] then an alert of <level>". Measures from what the streams already give:
  entries, losing trades, losses in a row, the day result in USD and R, giveback from the peak, time since the
  last loss, time of day, size and risk at entry, time without a stop, adds, side, instrument. Windows: the day,
  the last N minutes, the last N trades. The behavior patterns become cases of it. A new condition applies at
  once; a change of an existing one follows the mode, like every rule.
  No formulas or code. Built from the owner's own examples of conditions first.
- **The day plan** (stage 10b) gains the size of the first trade, planned the day before. Red flags are computed from
  history, not asked: the previous trading day ended at a `limit` or at the firm's daily loss limit, two winning days in
  a row.
- **Review after the session**: share of rules kept, result of trades that broke a rule vs. trades within your rules, one focus
  for the next session. Trades that broke a rule and still made money are shown beside the total of all rule-breaking
  trades (D39).
- **Chain review** after a day that ended at a `limit`: on top of the chronology of stage 10d, the trader adds the
  context, the trigger and the first thought.
- **Status lines** under the buttons ("Saved.", "Checking...", errors): one component in the base style, easy to
  notice, with a mark for the kind of message and not colour alone. Mock-ups for the owner's approval first.
- `history` over all recorded days, with a local cache in `sqlite3` so weeks of logs are not re-read every time. The
  raw log stays the source of truth; the cache can be deleted and rebuilt.
- No streak counters ("N clean days in a row"): progress is a rolling share over two weeks (D39).
- What the streams cannot show (chart timeframes, fatigue, the reason for an entry) comes only from the trader's own
  input: the day plan, the check-out, the urge button. Nothing is inferred.
- Honest statistics: every pattern is shown with its sample size, and no conclusion is drawn below a minimum number of
  trades.

## Behavior profile and weekly review — planned

It carries "How you trade" (step 3 of "Three modes") on from the first days to weeks and months.

- Patterns over weeks: result by time of day, behavior after a loss, losers held longer than winners,
  size after a win and after a loss, MAE against the stop.
- Personal thresholds derived from the trader's own data instead of fixed numbers (entry window, state counter).
- Minute of the first rule break since the session start, over all days; a personal break reminder set before it.
- Path after the intraday peak: what follows it and how many minutes pass until the first rule break.
  The day after a day that ended at a limit, as its own category.
- Rules-aware thresholds: `risk.daily_loss_room`, `risk.max_drawdown_room`, `requirements.*` from
  `GET /v1/accounts/{id}` and the effective trading policy. Risk expressed as a share of the remaining daily room.
- Payout zone: a warning when the distance to the payout threshold is smaller than the trader's good-day mark,
  once the threshold is confirmed in recorded frames (`api-notes.md`). Until then the risk zone of stage 10b uses
  a threshold the trader enters.
- Weekly report: one goal for the week and progress on it.
- **Recommendations from the trader's own behavior**: a rule or a number suggested from the patterns above, such as a
  pause after the second loss when re-entries after it lose most, or trading hours that leave out the worst time of
  day. Each recommendation names the data behind it and its sample size, and none is made below a minimum number of
  trades. The trader accepts or declines it; nothing changes by itself, and an accepted one follows the mode.

## AI coach, opt-in — planned

An option for a trader who wants everything in one place, without downloading a file and pasting a prompt. The main way
stays the record as a file for the AI the trader already uses (D197, D198, D202).

Off by default. Before the first request the trader sees exactly what will be sent (aggregates only:
no keys, no account, order or fill ids), gives consent, and can withdraw it at any time.
Provider and model are decided at that stage.

- Weekly review and a short conversation in Telegram or on the screens.
- State and result: the day plan's answers set against rule breaks.
- Triggers: revenge re-entry, fear of missing out, fear of giving back the day's profit after an intraday peak;
  each with its own review questions.
- If-then plans written by the trader ("after two losses in a row, ten minutes away from the screen"),
  a reminder when one applies, and a check that it was kept.
- A pause protocol after a losing streak or a rule break.
- Limits: this is not therapy and does not replace a professional. When answers show strong distress,
  the coach suggests professional help.

## Account lockout — planned, after the beta

Alerts warn; the trader still decides. A lockout acts directly: after a daily limit or a day closed for rule breaks,
the account stops accepting new trades. The firm offers it as Trader Lockout (`POST /v1/trader-lockout`, the same as
Settings > Trading on its website). What the firm documents of it and what a study on the sandbox showed on 2026-12-26
is in [api-notes.md](api-notes.md).

- **Where it belongs**: a required part of the Strict mode, an option in the other two. Until it is built, Strict
  works without it, and a week that is already running ends without it.
- **When**: after the stages above have proven themselves with traders in an active beta. It is the first part of the
  tool that acts on an account, so everything it relies on has to be right first.
- **Studied on the sandbox** (2026-12-26): lockouts turned on by hand, recorded from start to end with the read-only
  key, on a flat account, with an open position and with a working order. The account stream says at once until when the
  account is locked, and says by itself when it is open again. A trade the firm closed for it has its own exit reason
  already (D165).
- **A step without leaving read-only**: at "Day over" a link to the firm's own lockout setting, so the trader turns it
  on in one click; the tool reads whether the account is locked and until when. The screen can say "Locked until
  19:26" also when the tool is started after the lockout began: the first snapshot of the account has the end time.
- **The lockout by the tool**: a lockout needs a key with trading permission, so it leaves the read-only boundary of
  the project. It is decided at that stage, with a row in `decisions.md` and a security review, and the README, the
  notice before a key and the repository rules change with it. A key with trading permission is asked for only where
  the lockout is on; without it the tool stays read-only.
- **Orders and positions**: on a locked account the trader can close nothing by hand, move no stop and cancel no
  order. So the account has to be flat first: working orders are canceled and open positions closed at the market
  price, and only then is it locked. The firm does all of it in the one lockout request (`close_trades_first`). In the
  study it canceled the stop, the take profit and a working entry order, closed the position and locked the account in
  about a second. The tool opens no trades, also with such a key.
- **A short lockout after losses in a row**: for 15 minutes, the shortest of the durations the firm lists, instead of
  the rest of the day. A part of Strict, an option in Steady. The countdown after losses in a row reminds, and the
  trader can still enter; a lockout holds until its time is up. After how many losses it starts, the trader sets
  beforehand. It needs the same key and the same study as the lockout after a limit, so it comes with it, not before.
  What is left open at its start stays live, as the study showed: a resting entry order fills on a locked account, and
  the stop of a position works, but the trader can neither move nor close anything until the end.
- **Agreed in advance**: neither the trader nor the firm's support can lift a lockout early. The trader says outside a
  session which rules start it, that open trades are closed for it and how long it lasts, and the choice follows the
  mode. Only complete data starts it: a gap in the recording never does.

## Later

- **Other platforms and firms.** One internal trade model with an adapter per source; history import from
  other terminals (Quantower TradeLogger first), so a trader's whole history sits in one place.
- **Running unattended on the PC.** Start with Windows or from the tray, restart after a crash, archive of old logs.
- **Languages.** English first; translations only on demand.
