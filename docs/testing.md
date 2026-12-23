# Testing

## Automated tests

Every check of a pull request in one command, from the repository's root: `bash scripts/check.sh` (D96).
It runs the test files side by side, up to four processes at a time (D124).

```
cd python
pytest
ruff check .
```

CI runs both on Ubuntu and Windows (Python 3.12, 3.13 and 3.14) for every push and pull request,
plus a secret scan of the whole history.

Tests never touch the network. Anything that needs API data runs against fixtures in `python/tests/fixtures/`.

`python/tests/test_random_days.py` compares the program with a second calculation on random days (`random_days.py`: a
made-up firm that sends the frames and keeps what really happened). The days are the same in every run. A new number in
the trades table or a new rule that counts gets its line in the second calculation, written from `data-schema.md` and not
from the code.

## Looking at the screens

`python scripts/preview.py` starts the website on recorded data, without a key and without the network, and prints an
address (D124). The page lists every entry, exit and alert of the recorded days; a link sets the replay to that moment.
The trader's own pages under `/my/` work as well, with a recording that goes on. `--log <file>` adds a day, for example
one with a state the recorded days do not have. Port taken: `--port`.

## Fixtures policy

- Fixtures are recorded raw logs (`events_*.jsonl`) from the **sandbox** scenario below, stored gzip-compressed
  (`.jsonl.gz`: a tick-heavy log shrinks ~20x; `*.jsonl` stays git-ignored, so a raw log cannot slip in).
- Anonymization is done by `python -m blackbox anonymize <log> <fixture.jsonl.gz>` (`anonymize.py`).
  It replaces text inside each line and keeps every other byte as recorded. One id gets one fake
  everywhere it appears: a fill's `id` equals its `order_id` (api-notes), so both become the same `ord_N`.
- Before a fixture enters the repo it is anonymized: account ids, order ids, fill ids, position ids and
  stream ids are replaced with stable fakes (`acc_1`, `ord_1`, …). The account's `name`, `display_name`
  and `account_number` (in snapshots and in `GET /v1/accounts`) are replaced with fakes too
  (`Account 1`, `0000001`). The `costs` and `payouts_received` objects from `GET /v1/accounts` (what was paid
  for the account and what was paid out) keep their structure, with every number replaced by `0`.
  Prices, sizes and times stay real.
- Live-account logs never become fixtures.
- Each fixture has a short note in `python/tests/fixtures/README.md`: date, scenario steps, anything unusual.
- `examples/sample/` is not a fixture: it is synthetic (`examples/make_sample.py`), made for the README.
  `test_example.py` checks that the generator and `rebuild` still produce exactly the committed files.

## Sandbox scenario (stage 1)

Placed **manually** in the web terminal on the sandbox account, with the recorder running.
One liquid market (e.g. BTC on Binance), small size. Leave ~30 s between steps so events are easy to tell apart.

| # | Action | What it checks |
|---|---|---|
| 1 | Market entry with a stop attached, close manually | Stop at entry, `initial_risk_usd`, manual exit |
| 2 | Market entry without a stop, add a stop after ~60 s, close manually | `no_stop_sec`, stop appearing later |
| 3 | Entry with a stop, then add to the position with a second order | `adds`, average price, `risk_usd_max`, uncovered size |
| 4 | Entry, then close half, then close the rest | Partial exit inside one trade |
| 5 | Entry with a stop close to price; let the stop hit | `STOP` exit, `bracket_role` on the fill |
| 6 | Entry with a take profit close to price; let it hit | `TAKE` exit |
| 7 | Long, then sell twice the size in one order | Reversal: one trade closes, the next opens |
| 8 | Entry, move the stop once, close | Order `edited` events, risk after the move |

Disconnect tests (position open during each):

| # | Action | What it checks |
|---|---|---|
| D1 | Turn Wi-Fi off for ~60 s, back on | Resume of the same stream (`resumed: true`) |
| D2 | Turn Wi-Fi off for ~3 min, close the position on the phone meanwhile, back on | New stream, replay window, REST backfill, `incomplete=gap` |

Why ~60 s for D1: a short outage may go unnoticed. TCP keeps the connection open, and the recorder
detects a dead link through the `websockets` keepalive ping (sent every 20 s, 20 s to answer), so it
notices the loss 20-40 s after it starts. A 30 s outage can end before that and test nothing.
With ~60 s the loss is always detected, and the reconnect still falls inside the server's resume
window (it notices client silence after 60 s and holds the stream ~60 s more), so `resumed: true` is expected.
Scenario 2 showed that on Windows turning Wi-Fi off closes the sockets at once, so the detection delay above
did not apply there. Since stage 3 network errors retry within 5 s and a 45 s watchdog covers a silent link,
so a ~30 s outage now has a chance to resume the same stream (`resumed: true`, not seen yet).

After the session: stop the recorder (Ctrl+C) and start it once more for a few seconds, so the start-up
`GET /v1/fills` captures the scenario's fills (open question 2). Then send the day's `events_*.jsonl` file. It is anonymized before it becomes a fixture.

## Sandbox scenario 2

Run 2026-12-05, fixture `scenario_2026-12-05.jsonl.gz`; results in `api-notes.md` ("Seen in sandbox — scenario 2").
Covers what the 2026-12-02 run did not (`api-notes.md`, "Seen in sandbox — scenario"). Run it with a build
that writes account risk snapshots (roadmap, stage 3), so the same log also answers open question 10.
Same market as scenario 1: `record --market composite:XYZ100`, small size.

| # | Action | What it checks |
|---|---|---|
| 7 | Long, then **one** sell order of twice the size (not close + new entry) | `close_reason = reversal`, one fill or two (open question 11), `REVERSE` in the rebuild |
| H | Hold a position across a full hour in UTC (e.g. open at :55, close at :05) | Where the hourly swap shows up: position `fees` or `funding`, balance (open questions 3, 4) |
| D1 | Position open: Wi-Fi off for ~60 s, back on | `resumed: true` expected (open question 12) |
| D2 | Position open: Wi-Fi off for ~3 min, close the position on the phone meanwhile, back on | New stream, replay window, fills missed during the outage |

- Leave ~30 s between steps; for D1 and D2 note the local times when Wi-Fi went off and on.
- H can run alongside D1 or D2 to save time: one position, held over the hour, with the outages inside it.
- D2: close on the phone through mobile data, not Wi-Fi, so the PC stays offline.
- Finish as in scenario 1: stop, restart for a few seconds for the start-up REST calls, send the log.

## Author's beta

Stage 10 (D51). The owner is the only tester until other traders join the small beta (D111). Two parts: the mechanics on
the sandbox, and behavior measured over weeks from the owner's own logs. On the sandbox the money is not the
trader's own, so the states the alerts are for rarely appear there: behavior is measured only on a live
MyFundedPerps account. Whether the beta runs on one is open.

### Mechanics on the sandbox

One scenario per release; each stage adds its steps to this list when it is built.

| Release | What to check |
|---|---|
| 0.2.0 | Stage 7b: `size_vs_base`, `peak_giveback`, `tilt_burst`, `same_side_chain`, `warmup`, the day context across accounts, the settings lock (a loosened rule waits for the next trading day). Stage 8: alerts and the day summary in Telegram, the second recipient |
| 2026-12-11 | Size units (`api-notes.md`, question 14): done. `GET /v1/markets` recorded, `contract_size = 1` on every market; the terminal sizes in USD, the fill's `size` is that amount in the asset rounded down to `size_step` |
| 0.2.1 | Stage 10a: process mode and its switch on the app page (the screen changes within 2 s, no restart), the large signal in each state (calm; a position left without a stop past the rule; two losses in a row; the daily limit), the pause screen (countdown, "I'm back" inactive until it ends, the pause holds until the press; one entry after the countdown and before the press, shown in the report as an entry during a pause), the urge button (count and time), `presses_<day>.jsonl` beside the raw log, one entry copied on two accounts within 5 s shown as one row, the size hint against the terminal's size for the same risk and stop |
| 0.2.2 | Stage 10b (D55). Before: turn on `risk_zone` (a small USD threshold the sandbox can reach) and `scheduled_break` (`after_min` 5, `minutes` 2) in the rules. Day plan: the first Start of the trading day opens "Today's plan", prefilled from the last plan or the rules; a value above its rule keeps Start off with the lock message; set a stricter trade limit and a session start a few minutes ahead, answer a scale, "Start with this plan"; `plan_<day>.jsonl` beside the raw log and a `plan` line in `alerts_<day>.jsonl`; the chips "Set before the session" show the plan (Session from–to, Break from–to). "Tighten today's plan" after the first entry: the banner, the start locked, a looser value refused, a stricter one applies within a second without a restart. "No session today" on another day (or after deleting the plan file): noted, then Start opens the plan again. The switch off: Start records without asking. Risk zone: one `info` alert per account, the line under the signal stays. Break: "Break · on schedule" at the planned time, its countdown, "I'm back"; an entry during the countdown is `entry_in_break`, one after it and before the press is tagged in the report |
| 0.2.3 | Stage 10c part A (D56). With a position open: "End the day", then "Not now" (nothing happens), then "End the day" and "Close the day". The screen says the day is closed with 1 position open; the size hint and "Tighten today's plan" go away. Move the stop and close the position: no alert. Open a new trade: the violation within 2 s on the screen, sound and Telegram, held while the trade is open, then "Day closed" again. Add to a position after the close: a violation, once per order. Restart the recording: the day is still closed. Check-out: compare its facts with the terminal, save with both answers empty, then with a line; the next trading day the plan shows that line. Part B (D57), on a day whose day before has violations in its `alerts_<day>.jsonl`: turn on `after_violations` with `action = "message"`, a number at or below that day's count, a second recipient and a name. The plan shows why today is marked and "No session today" is the main button. Start, open a trade: the violation on the screen, sound and Telegram, and one message to the second recipient; a second trade adds a violation but no message, also after a restart. Set the rule to off and start again: still in force. With `reminder` an entry gives no alert. With a number above the count, and no entry after a limit, nothing is marked |
| 0.2.4 | Stage 10d (D58), on the day report, no new recording needed if the data folder has such days. A day with a pause and a daily limit: compare the times of the first sign, the first rule break, the limit and the last entry with the alerts and the trades table of the same report; the entries after the limit and their result with the trades table. A day without `alerts_<day>.jsonl`: everything about rules says unknown. Urge presses: one followed by an entry within 10 minutes and one not. Where days end: every day of the data folder up to the report's day is there, in the right category; a day never rebuilt is named below |
| 0.2.5 | Stage 10e (D59), on the app page. Session: Start and Stop, with REC in the header and the buttons following; both switches keep their state after a reload. Rules: open a rule, change a number (a dot on the tab), go to Settings and back (the edit is still there), Review, Save, reload; a looser change waits in the box with the lock on a day that already has a recording. Settings: save the connection with the key field empty (the key stays); the market list; the Telegram test message; turning `second_recipient` off on a recorded day waits in Notifications. The light / dark switch on each screen: the choice holds on the others, also in an open tab, and in a day report opened from the Reports tab; the report has the same header. |
| 0.2.6 | Request limit (D60). Open a position, hold it for 5 minutes, add once, close it: the raw log has one `GET /v1/accounts/<id>` after each of the three actions and none in between; the trade and its alerts are as usual. Any `limits` field or HTTP `429` in the raw log goes to `api-notes.md` |
| 0.3.0 | Windows program: record through a New York midnight with a position open, close it after midnight: the trade is whole on the closing day, not flagged. `blackbox compress`, then `rebuild` of that day: the same tables. On the app page the start of the next trading day, when it is not today or tomorrow, shows as "14 Dec". Website: the account page shows dates as "13 Dec 2026" in a browser set to another language |
| 0.3.2 | Server: after the update the worker's first lines show 0.3.2, and `docker compose ps` works without sudo for a member of the group `docker`. Website, a trading day with no plan: the account page leads with "Plan today"; the session screen opens the plan first, once per tab; "Look at the session screen first" stays on the screen. With `base_usd = 0` in the rules, a base risk in the plan is accepted and the ceiling says "off in your settings". Pick two markets, reload, they are still picked; start; change one with "Save markets": the worker's log names the market dropped and the one subscribed. The next update with `docker/update.sh` as that user, no sudo |
| 0.4.15 | D136. Website, on a PC and on a phone: "Send feedback" at the bottom of the session screen, of a day report from before the update and of the check-out opens the form in a new tab with the right page and day. The session screen stays open and an alert after the click still sounds. Send a message from the report: the operator's mail and `users.sh feedback` have "About: Day report, <day>" as the first line. Take the label away with the cross and send: no such line. Sign out, open `/app#feedback/report/<day>`: the label is there after the sign-in. The demo and the program have no such line |
| 0.4.15 | D135. Website, Settings, on a PC and on a phone: the four sections, "back" goes to the one before. A link `/app#account` opened signed out: after the sign-in the same section. Change the password: other devices are signed out, this one stays. Turn the second step on and off, with the recovery codes saved. Tab and Enter alone reach every row, Esc closes its form. The program: the light theme, the buttons and the card "Sounds" |
| 0.4.15 | D134, program. Settings, Sounds: listen to all eight rows and set the volume. While recording: open a position without a stop, one signal after a minute with the browser closed. "No stop" on Repeat: the signal goes on until the stop is set; the same with "Mute", then set the stop, take it off, wait a minute: it sounds again. "Stop moved away" on Repeat: every 5 s until the stop is back, and "Rule breaks today" grows by one only. A limit of 1 trade and "Entry after the limit" on Repeat: until the position is closed. "Entry without a plan": until the plan is saved. All sounds off during a repeat: silent at once |
| 0.4.15 | D134, website, in Chrome, Edge, Firefox and on a phone. The card "Sounds" is on Settings. The session screen opened for the first time: the blue line about the click, gone after "Turn on the sound". The page in the background for more than 5 minutes, then a position without a stop: the signal comes within about 3 s of the alert. Two tabs of the session screen: one sound, not two. The page reloaded: old alerts stay silent, a repeat goes on. The server's worker stopped: a repeat ends within 20 s |
| 0.4.15 | D133. A day with no plan saved and the day plan on: the first entry gives one yellow "Reminder · entry without a day plan", "Rule breaks today" stays 0, the second entry gives none. The next day with the plan saved: none. With a limit of 2 trades: add to the second trade, nothing; enter a third and add to it, a violation each. With a limit of 1 losing trade: lose one, enter and add, a violation each. Two losses in a row, then an entry during the pause: a violation. Program: with "Show the day plan at the first Start" off no reminder comes |
| 0.4.15 | D132. Website, sandbox key connected, no open position. On the server `docker compose stop supervisor`, wait 7 minutes: one mail "recording stopped" with the time in New York. `docker compose start supervisor`: within two minutes one mail "recording is back" with how long it took, and REC is on. Stopped for 3 minutes only: no mail. Revoke the sandbox key at the firm and restart `supervisor`: one mail "the firm refused your API key" within two minutes; after a new key is connected no "is back" mail comes |
| 0.4.14 | Website, Reports open shortly before New York midnight: from midnight the tape runs and the page says that the report of the day is being prepared; a few minutes later the day is in the list by itself and the tape is gone. The page opened again on a slow connection: "Loading the reports…" with the tape |
| 0.4.14 | D131. Server with one trader: the day is closed three minutes after New York midnight, as before. With a second key connected: its day is closed 20 s later, and both reports open. Start `supervisor` again during the day: the place of each is the same, no day is closed twice |
| 0.4.14 | D130. Server: `df -h /var/lib/blackbox` shows how much is free. Set `BLACKBOX_DISK_WARN_GB` in `site.env` above that number and start `site` again: a mail "the disk is filling up" with the same numbers, and recording goes on. Take the line out and start `site` again: no second mail. With `BLACKBOX_DISK_STOP_GB` above it too, a second account that connects a key joins the waiting list |
| 0.4.14 | D128. Website, `BLACKBOX_CHECK_LOG=1` on the server for 3 trading days with trades. In the trader's folder the prices are in `prices_<day>/`, and two minutes after an hour its file is a `.gz`. After each New York midnight the supervisor's log says "price files hold the same N lines as the full log" and `check/` has the current day only. The trades of the day have MAE and MFE as before. The reports and the trades of the days before the update open as they did. Then the setting is taken out |
| 0.4.14 | D126. Session screen, a day with a won short, a lost trade and one within the band: plus, minus, equals; the day report has the same signs in a disc. A trade with several rule breaks: the gravest tag first, on a phone the tags use the whole width. One trade more than the trade limit: "Trades today" says "N, limit M" in the colour of a limit. A reached limit: its time is in the first line under "Day over." |
| 0.4.14 | D125. Website, a trading day with no session: the strip at the top recommends "Start session". Open and close a position: the trade says "no prices for the first N s" with N below 10, and a line over the trades says why. Open and close a second one in the same market: no such mark. The worker's log has one `subscribe` for the market and no `unsubscribe` until New York midnight. "End the day", then one more trade there: no mark either. On another day press "Start session" with the market first: no mark at all and no strip |
| 0.4.13 | D123. Website, a key connected before the update: it keeps recording and nothing is asked. Disconnect it: the notice names the MyFundedPerps Builders Program, its tick box is empty and "Accepted by you" is not shown; the key connects only after the tick. "Privacy and beta terms" says the same about the program |
| 0.4.13 | D122. A day report on the website and in the app while the recording runs: "REC" with a red lamp and a running clock. Stop the recording: "OFF" and a grey lamp within 10 s, on the report, the plan, the check-out and the session screen. The bar under the tabs: the day between the days beside it, the switch with the digits of both accounts; a day with one key has its account there. `report_<day>.html` opened from the folder: "DAY REPORT", no lamp, no links |
| 0.4.13 | D121. The report of a day with a sandbox and a live key, on the PC and on a phone, dark and light: the switch at the top shows both results, stays in sight while scrolling and changes the whole page. A trade with several adds has one tag "N adds: a → b"; the number is that of the terminal's orders less the entry. More than five rules in one trade: four tags and "+N more", which opens and closes. No sideways scroll. A day closed by the limit on rule breaks after another limit was reached: the check-out names both, each with its own time and the entries after it |
| 0.4.13 | D120. Sandbox, no trade for 3 minutes. Stop the recording, open a position with a stop, move nothing, start the recording again within a minute. The trade has its stop at the entry, its R and no `restart` or `no_entry`; an alert it raised comes once, at the start. Once more with the position opened and closed while the recording is off. Then turn the connection of the PC off for 20 s and trade on the phone meanwhile: the same |
| 0.4.13 | D119. The recording off for more than 2 minutes. Sandbox, a base risk and `stop_within` on, a day that has closed trades. Press "End the day", stop the recording, open a position with a stop in the terminal, start the recording again. Within 2 s the position is on the session screen with the terminal's entry time, price and size and "no R · the entry was not recorded"; "Entry after you closed the day" is there at the time of the entry, with sound and Telegram. Close the position: the result and the fees are those of the terminal, the right side says "entry not recorded", the day report says the same, `trades_<day>.csv` has `no_entry`. "Stop within" does not count the trade. If the firm sent the missed events again, the trade is whole and has no flag |
| 0.4.12 | D118. Close a sandbox trade with a stop at a loss of more than 1 R (a large size and a close stop are enough: the fees and the fill add up). The session screen shows under the R "$N past the stop · $N fees", the day report shows the same in its last column. The risk at the entry plus both parts is the loss in dollars, and the fees are those of the terminal. A loss below 1 R, a trade with no stop at the entry or at the exit and a trade whose risk grew have no such line |
| 0.4.12 | D117. Website, a trading day with a live key that has alerts and a closed day, then a sandbox key: "Today" on the Overview says "Sandbox", its session is not started and its alerts are 0; "Live today" has the close and the same number of alerts as "Alerts today" on the live session screen; "Check-out" offers "Fill in". With one key a day: no second line. The foot of the session screen says "Updating from events_…" |
| 0.4.11 | D114. One trading day with a sandbox key and then a live key (the live run is the owner's). On the sandbox break a rule and close a trade; if possible leave a small position open. Change the key and start again: the session screen names the live environment, its limits, rule breaks and pauses start from zero, no sandbox position is shown as open. The report has two results at the top, pressing one shows its trades; the trade left open says "exit not seen" and is marked incomplete; the check-out has a block for each environment. Accounts are called `Sandbox ··NNNN` and `Live ··NNNN` on the screens, in the console and in Telegram, and keep that name the next day; the second Telegram recipient gets no digits. "Hide account numbers" on: "Account 1" everywhere, off again: the digits are back |
| 0.4.11 | D115. After a pause starts, enter without pressing "I'm back": "Pause kept" says 0 of 1 at once, on the session screen, in the report and in the check-out. A pause that runs or waits for the press, with no entry: not counted yet; after "I'm back" with no entry: 1 of 1 |
| 0.4.11 | D116. Session screen, on the PC and on a phone, dark and light: no "Position size" card; "Urge to enter" is first in the right column, on a phone right after the open position. A day with more than 9 alerts: the latest 8 and "Show all", which opens the rest and closes them again. Rules and day plan: "Risk above the base" and "Base risk per trade" work as before. A session screen left open during the update keeps its accounts and alerts |
| 0.4.10 | D113. Website: "Privacy and beta terms" opens from the footer signed out and signed in, from the registration and from beside the notice before a key. Account page: send feedback, the operator's mail arrives and `users.sh feedback` shows the message; "Request deletion", then "Yes, delete everything": two mails (trader, operator), the page shows the date, `users.sh list` says "asks for deletion"; after a reload "Cancel the request" takes it back |
| 0.4.10 | Day report of a day that reached the limit on rule breaks: the date line starts at the left edge of the cards; one numbered moment "Daily limit reached, day closed"; the seconds after the limit match the two clocks. Trades: outlined tags, "Rule break · Risk …, …× your base of … · pause … s" as one tag; MAE and MFE in dollars with R under them, "no R: risk grew" where the risk grew; a size with an add reads "2 → 3"; "incomplete price data" with a hint. Kept in two columns on a wide screen. Session: "First entry to last exit"; "Settings changed" under the rows, a waiting change listed once after a restart |
| 0.4.9 | D110. The website signed out: the start page has the picture of the session screen (on a phone its own), "Download for Windows", "open" and "user guide" open GitHub in a new tab, the picture opens the demo, the note names the closed beta |
| 0.4.9 | D109. Tab "Guide", last in the bar: six steps and four colors, every link opens its page. The Windows program speaks of Start recording and Stop, the website with a key of Plan and Start session, the demo needs no key. Windows program without a saved key: the link on the Welcome card opens the guide, "Settings" in its first step leads back to the connection. Account page without a key: "Quick start" |
| 0.4.9 | D108. Reach the limit on rule breaks with a position open: "Day over." and under "Today" still "Open risk at stop" and "Trades today"; "Day closed" is the first of the alerts of that second. A trade above the base risk: "Rule break · risk above the base". An open position: "after … fees" under its result. Settings lock off: no lock beside the base risk. Rules: names in words, a held change reads "… : 3 → 4"; on the website no console, sound or Telegram, in the Windows program the name for `alerts.toml` inside an opened rule. Check-out: one line for the limit that closed the day and the entries after it. On a phone long tags wrap inside their frame |
| 0.4.8 | Session screen (D102), on the PC and on a phone, dark and light. No position: no "Open positions" card, "Today" right under the signal. Open a position with a stop: the R scale fills the card, "?" opens the explanation and it stays open; "Position size" is on the position's market. Add twice: the tag is "2 adds: a → b (×k)", the tile says "Size raised". Close a part: ▼ with "50% left". Five alerts are all shown, a sixth leaves the latest 4 and "Show all 6". The violation keeps "Today" under it, with "Rule breaks today" in orange, in violet at the limit. "Make stricter" opens the plan. Overview the next day with the check-out left empty: a card "Earlier day", and its page says which day it is for. Day report (D103) of a trade with an add: dollars first, then "R of the entry risk · risk grew ×N", the same in the check-out; "Max risk at stop" names the trade; MAE and MFE in dollars. Open the report from the program or the website: the links lead to the day before and after. Pause after a trade above the base risk (D104): set the base risk, open a trade above it, close it: the countdown starts at the close, "I'm back" works when it ends; an entry during it is reported once; `pause_sec` = 0 in Rules turns it off. Settings lock as an option (D105): turn it off on the Rules page: it waits for the next trading day. That day loosen a limit not reached yet: it applies, the alerts before stay, "Limits loosened" is in "Today", the report and the check-out. Reach a limit, then raise it: entries are still reported. A day plan looser than the rules is saved and marked. Turn the lock on: it holds at once |
| 0.4.7 | Trade `BTC`: the open position has its price, the closed trade MAE and MFE, no `no_ticks`. Move the stop further than at entry by more than 5%, later than 5 s: "Stop moved away", once. Add until the risk at the stop is above base × k: "risk above the base", once. Set a stop 30 s after the entry: the bar is "from the first stop", "Stop within 1:00" is kept. Rules: turn on "Max rule breaks per day", 2; add twice in one trade, the screen says "1 of 2"; break a rule in a second trade: "Day over.", "The day is closed.", the check-out opens. Add to the open position: "Added to a position after the day was closed." A new entry: "Entry over the daily limit", one violation. "Day closed by your limit on rule breaks" is in the alerts, the check-out and the report. The number of rule breaks is the same on the session screen, in the check-out and in the report, repeats in brackets. Report: "First sign to the last entry or add" counts the adds, "Last add" is in the list. Without the limit, "End the day" after a rule break: "Day closed · N rule breaks", not green |
| 0.4.6 | Session screen. Add to an open position with a stop, wait two minutes: the signal stays "This trade broke your rules." with the size and the risk at the stop, the tile says "Rule break"; close it: "In order". Two adds within 5 seconds on one account: two lines under Alerts today. Move the stop away after an add: "stop moved away N× · size ×N". Enter after the session deadline: the entry is the signal while the position is open, then "Day over." gives the count of entries after it and the time of the last one. Across New York midnight, with the start counted from the first fill: the deadline comes at the session's own time; the screen says "Session over.", the New York time of the next session and a countdown, then "Ready for a new session."; the Telegram message of the deadline gives the same time |
| 0.4.5 | Session screen with an open position and a stop at entry: the bar is in price R ("now", "stop", "low", "high", a tick on every whole R); after a partial exit "now" stays at the price's distance from the entry, the exit is marked ½ or ¼, the dollars read "taken · open"; move the stop past the entry: "locked at stop"; move it further away than at entry: "stop moved away · risk N× the entry risk". Trades today: dollars first, R or "no stop at entry" under them. Several adds as separate orders: one "Size raised ×N" tag. Calm state: "Trades by your rules" and "Rule breaks today", and "Kept today" chips once their occasion arose: an urge press with no entry for 10 min gives "Urge passed", a pause released with "I'm back" and no entry in it "Pause kept". The check-out lists "Kept" first; a fast re-entry is under "Rules broken". The day report has a "Kept" card that agrees with "Clean trades". Day plan: a value above its ceiling offers "Use …" |
| 0.4.4 | Website, signed in with a key: sign-in leads to `/my/`; the tabs have no Account, Settings opens the key, email, password, second step and devices. The account button opens a menu with the address, "Sandbox key · v0.4.4", Settings, the theme and "Sign out"; Escape and a click outside close it. "Today" shows the plan, the session and the alerts; before "End the day" the check-out line says it opens with it, after it "Fill in". The plan, check-out and settings have the same left edge. Open the check-out of a day with a session and prices: it shows within a second. Open the session screen, leave it for a minute, open it again: it shows at once. Windows: the app page shows the environment and the version at its foot |
| 0.4.3 | Server, after `update.sh v0.4.3`: `--check-isolation` ends with `isolation: ok` (it now also reads `fs.protected_hardlinks` and `fs.protected_symlinks`). After a worker has moved to 0.4.3, the session screen shows REC on and no "Not recording" strip on a day the worker started before. Website: a sign-up with `a,b@example.com` is refused; signing in to an existing account works. Four demo tabs from one address: the fourth says too many demos are open |
| 0.4.2 | Server, after `update.sh v0.4.2`: the supervisor's container keeps its start time. Website: create an account; the link from the mail asks for the password; a wrong one is refused and the link still works with the right one, which signs in. Sign up again with the same unconfirmed address and another password: only the newest link with the new password confirms it. Windows, command line: `blackbox dashboard` opens on `http://127.0.0.1:8750/`; the same page by another name that points at 127.0.0.1 (a line in `hosts`) answers `forbidden` |
| 0.4.1 | Server, after `update.sh v0.4.1 --force`: `--check-isolation` ends with `isolation: ok`; `ls -ln` of the trader's folder shows every file with the group 10001 (also `markets.json`), and the folder and `inbox` carry the set-group-id bit (`drwxr-s---`, `drwxrws---`). Open the session screen: `view.json` is new and has the group 10001; the plan page lists the markets. A press on the website reaches the worker's log. The next update with no setting changed keeps the supervisor's container (`"supervisor_moves": true`) |
| 0.4.0 | Server, after the move to 0.4.0 by hand: `blackbox-keeper --check-isolation ...` ends with `isolation: ok`; `ls -ln /var/lib/blackbox/traders` shows the trader's folder owned by 300000 + the trader's number; the worker's first lines show 0.4.0 and `open positions: N`; `blackbox-keeper ctl '{"op": "state"}'` names the release and the positions. The session screen and the reports still open on the website. Then, with a position open, update to a later commit or tag: the supervisor's container keeps its start time, the log says "now on release ..."; the worker moves only after the position is closed, and the trade is whole |
| 0.3.1 | Server with the sandbox key: the worker's first lines show 0.3.1. On the website, day plan: "Start session" with two markets; the worker's log has a `subscribe` per market and ticks follow; the session screen shows the markets. Open and close a position on a third market: its prices are recorded while it is open, then it is dropped. "End the day": an `unsubscribe` per market, then `idle`; the account stream goes on. Keep the session screen open for an hour: the worker's memory stays within a few tens of MB of its start. Windows program: the live session screen on a day with a position held across midnight shows its entry |

### Measures

Counted from the trader's own logs (`events`, `trades`, `alerts`, the presses of 10a); no telemetry. None of them
is the day result: they measure whether a bad day stops early.

| Measure | From the logs |
|---|---|
| Days that reached the daily loss limit | Days with a loss at the firm's limit, against trading days |
| Bad days closed on a small loss | Days between zero and the limit in the distribution of day results |
| Time from the first sign to the stop | Minute of the first sign (a fast re-entry, a size increase) against the minute of the last trade |
| Entries during a pause | Trades between a `pause` alert and the end of its countdown or the "I'm back" press |
| Re-entries right after a stop | Trades within the `fast_reentry` window after a losing trade, per day |
| Size increases after a loss and at the day's peak | Risk at entry against the trader's base risk |
| Time without a stop | Minutes in a position without a stop, per day |
| Trading after a limit | Trades on any account during the next trading day, when "after a limit" is on |
| Actions during a session | Settings changes and button presses other than "I'm back" and the urge button |

Results go into `docs/decisions.md` as a new entry when the beta ends: what held, what did not, with the counts
and the number of days behind them (one trader: a small sample, said so).
