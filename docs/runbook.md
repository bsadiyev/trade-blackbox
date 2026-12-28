# Runbook (Windows)

## Windows program (no Python needed)

From stage 9c (D47) the app ships as a Windows program: a folder in a zip, built by GitHub Actions from this
repository. Nothing is installed; the folder is the program.

1. Download `TradeBlackbox-<version>-windows-x64.zip` and its `.sha256` from the repository's **Releases** page.
2. Optional, recommended: check that the zip is the one the build made. In PowerShell, in the download folder:
   ```powershell
   Get-FileHash .\TradeBlackbox-0.4.25-windows-x64.zip
   ```
   The hash must equal the line in the `.sha256` file and in the release notes. With the GitHub CLI you can also
   check that GitHub Actions built it from this repository:
   ```powershell
   gh attestation verify .\TradeBlackbox-0.4.25-windows-x64.zip --repo bsadiyev/trade-blackbox
   ```
   The release notes link a VirusTotal scan of the same zip.
3. Unzip it anywhere you like, for example into `Documents`. It holds one folder, `TradeBlackbox-<version>`.
   Do not put it into `Documents\TradeBlackbox`: that is the default data folder.
4. Open the folder and double-click `TradeBlackbox.exe`. The first time, Windows SmartScreen may say "Windows
   protected your PC": the program is not code-signed yet (D43). Choose **More info → Run anyway**.
5. A console window opens with the page link, and the app page opens in the browser. From here it is the
   "App" section below; keep the console window open while you trade.

- Check the program itself: `TradeBlackbox.exe self-test` in a console in that folder. It checks its modules,
  pages, time zone data, TLS certificates, the Windows key protection and the sound, with no network calls.
- Every command of this runbook works with `TradeBlackbox.exe` in place of `python -m blackbox`
  (for example `TradeBlackbox.exe rebuild --day 2026-12-10`). A double click is the same as `TradeBlackbox.exe app`.
- Update: close the app, unzip the new version beside the old one, start the new one, delete the old folder.
  Settings, the encrypted key and the alert rules (`%APPDATA%\TradeBlackbox`) and the recorded days stay.
- Going back to a version before 0.4.15: first delete the part `[sound]` of `%APPDATA%\TradeBlackbox\alerts.toml`.
  Such a version does not know its settings and does not start recording with them. The rules stay. Going back from
  0.4.25 to 0.4.15 or any version between them needs no step, unless you wrote a part `[rules.resting_order]` into that
  file by hand: delete it first for a version before 0.4.23.
- Remove: close the app and delete the program folder. To remove the settings and the key as well, delete
  `%APPDATA%\TradeBlackbox`; recorded days stay in the data folder until you delete them.

### Build the program yourself

On Windows, from the repository root, in a separate virtual environment (PyInstaller is a build tool only):

```powershell
py -m venv .venv-build
.\.venv-build\Scripts\Activate.ps1
cd python
pip install --require-hashes -r requirements\setup.txt -r requirements\windows.txt
pip install --no-deps --no-build-isolation -e .
python packaging\build.py
```
It writes `python\dist\TradeBlackbox\` (the program), the zip and its `.sha256`, after running the program's
self-test. Your own build has another hash than the release: only the release build carries the provenance. The release
build also compiles PyInstaller's bootloader from source (D50); a local build uses the prebuilt one.
The icon is drawn by `python packaging\icon.py` (writes `icon.svg` and `blackbox.ico`; the pages carry the same
drawing as their favicon, and a test checks they agree).

### Locked versions

CI, the release build and the servers install exact versions from `python/requirements/`, each file checked against its
SHA-256 (D106); `pyproject.toml` keeps the ranges. The files are written by a script, not by hand:

```powershell
pip install uv
python scripts\lock.py             # after a change of the dependencies in pyproject.toml
python scripts\lock.py --upgrade   # before a release, as a pull request of its own
```

A version is taken once it has been public for a week. A security fix that cannot wait: name a shorter time in `AGE`
of the script for that run. `test_requirements.py` fails when the files and `pyproject.toml` disagree. GitHub actions
are pinned to a commit with the version in a comment; change both together.

## One-time setup (from source, with Python)

1. **Python 3.12 or newer** from <https://www.python.org/downloads/>.
   In the installer tick **"Add python.exe to PATH"**.
2. **Git for Windows** from <https://git-scm.com/download/win> (default options are fine).
3. Open **PowerShell** and get the code:
   ```powershell
   cd $HOME\Documents
   git clone https://github.com/bsadiyev/trade-blackbox.git
   cd trade-blackbox
   ```
4. Create a virtual environment and install. `py` is the Python launcher installed with Python for Windows:
   ```powershell
   py -m venv .venv
   .\.venv\Scripts\Activate.ps1
   pip install -e .\python
   ```
   If PowerShell refuses to run `Activate.ps1`, allow local scripts once for your user:
   ```powershell
   Set-ExecutionPolicy -Scope CurrentUser RemoteSigned
   ```
   Then run `.\.venv\Scripts\Activate.ps1` again.
5. Create the key file: copy `.env.example` to `.env` in the repository root and put your key in it.
   ```powershell
   Copy-Item .env.example .env
   notepad .env
   ```
   `.env` is ignored by git. Never paste the key anywhere else.
6. Check:
   ```powershell
   python -m blackbox check
   ```
   It prints the environment, the masked key, the data folder and the current trading day.
   It does not connect to anything.

## Every session

```powershell
cd $HOME\Documents\trade-blackbox
.\.venv\Scripts\Activate.ps1
git pull
pip install -e .\python    # only needed when dependencies changed
```

### Record

```powershell
python -m blackbox record --market binance:BTCUSDT
```
- Runs until you press **Ctrl+C**; the last log line is then `{"type": "stop", "reason": "interrupted"}`.
  Closing the window instead leaves no `stop` line; the log stays valid.
- After it stops, it rebuilds `fills_<day>.csv` and `trades_<day>.csv` for every trading day of the run and
  prints the day summary (see below). `--no-rebuild` skips that. If the rebuild fails, the raw log is intact:
  run `rebuild --day` by hand.
- `--market provider:SYMBOL` adds price ticks for that market; repeat it for more markets.
  `SYMBOL` is the market's `coin` from `GET /v1/markets`, not the terminal's display name:
  NAS100-USD on the Composite venue is `--market composite:XYZ100` (about 13 ticks a second).
  Without `--market` only the account stream and REST are recorded.
- Writes `events_<trading-day>.jsonl` into the data folder (`Documents\TradeBlackbox`, or `FP_DATA_DIR`), and the prices
  into the folder `prices_<trading-day>` beside it, a file for each hour. Copy or move a day with both.
  The file switches at midnight New York time (04:00 UTC in summer, 05:00 UTC in winter);
  a `rotate` line closes the old file and opens the new one. Restarting on the same day appends to the same file.
- The console shows one line per connect, disconnect and start-up REST call. It never shows frame contents,
  account ids or the key.
- Account risk snapshots (`GET /v1/accounts/{id}`) are read after start-up and after each position change. They
  print nothing while they succeed; a failure prints `REST GET /accounts/{id}: HTTP …`.
- The firm limits `GET` requests per hour (300 sandbox, 600 live, all your default keys together). The recorder stops its
  snapshots well below it, at 40 and 80: `risk snapshots: hourly request limit, next in N min` means only they wait.
  Trades, prices and alerts come over WebSocket and do not count.
- On a lost connection it reconnects by itself and resumes the account stream. It stops by itself only
  when the key is refused (close `4001`, HTTP `401`/`403`), with exit code 3.
- Market data uses the same key (required by the API since 2026-12-01). If market data refuses it,
  the console shows `market data: refused (...)`, ticks stop for this run, and the account stream keeps recording.
- The files contain your account ids and names. Do not commit or share them as they are.

### Rebuild fills and trades

```powershell
python -m blackbox rebuild --day 2026-12-02
```
- Reads `events_<day>.jsonl` from the data folder and writes `fills_<day>.csv`, `trades_<day>.csv` and
  `report_<day>.html` next to it.
  Without `--day` it takes today's New York trading day. Offline: no key, no network; safe to run any time,
  also while `record` is running (it reads what is written so far). Rerunning overwrites these files.
- `--file PATH` rebuilds any log, also a `.jsonl.gz` one; `--out DIR` writes elsewhere.
- A trade held across New York midnight is whole on the day it closed, if recording ran through midnight. Keep the log
  of the day before in the same folder. The screens add the part made since midnight, which the day's money limit counts.
- Columns and definitions: `docs/data-schema.md`. Rows with a non-empty `incomplete` column cannot be fully trusted.
- Then it prints the day summary, from the same rows as the CSV. Example:
  ```text
  day 2026-12-02 (New York): 9 trades closed
    net        +41.14 USD  (4 won, 5 lost; +0.02 R over 5 trades with a stop at entry)
    worst move against you: 39.52 USD (trade 2)
    no stop    4 trades, 2 min 10 s in total
  ```
  `net` is after fees; R counts only trades that had a stop at entry. With several accounts each gets its own
  block, named by its environment and the last digits of its number, `Live ··4821` (D114), or `Account 1` while the
  number is unknown. The account id and the whole number are never shown.
  An `incomplete` line lists the flags of rows that cannot be fully trusted.

### Compress old logs

```powershell
python -m blackbox compress
```

- Turns the raw log of every finished day, with its prices, into `.gz` files, about 17 times smaller. `--day YYYY-MM-DD` does
  one day. Every command and the app read both forms.
- The plain file is deleted only after the compressed one was read back and compared. Today's log is left alone.

### Record unattended

```powershell
python -m blackbox record --market composite:XYZ100 --unattended
```

For a computer that records around the clock with nobody at the screen (stage H2). On your own PC use plain `record`
or the app. On a Linux server it runs as a service: [server.md](server.md).

- At 00:03 New York time (10:03 at UTC+5) the finished day is closed: tables, report, the day summary to Telegram, then
  the log is compressed. If the program was off at that time, the day is closed at the next start. Only days
  recorded with this option are touched.
- The prices of each hour are compressed a minute after it is over.
- The summary comes every day, with no trades too. If it does not come, look at the computer. Keep the summary on.
- Telegram also tells: no account stream for 5 minutes, the stream back, prices refused, the key refused, a day that
  could not be closed. With the whole connection down one message comes afterwards, with the time it lasted.
- When the key is refused, recording stops with exit code 3. Whatever starts the program must not restart it then.
- `alerts.toml` is read again at New York midnight, so a looser rule applies from the new day without a restart.
- Stopping does not close the day: start it again and it goes on. No account risk snapshots are read.
- Not together with `--dashboard` or `--no-rebuild`.

### Alerts over a recorded day

```powershell
python -m blackbox alerts --replay --day 2026-12-02
```
- Runs the alert rules over `events_<day>.jsonl` and writes `alerts_<day>.jsonl` next to it, then prints one line
  per alert, for example `20:09:07 UTC  Sandbox ··0377 trade 3  pause   fast_reentry: Entry 41 s after a loss`.
  Offline: no key, no network. `--file PATH` and `--out DIR` work as for `rebuild`.
- Settings: `alerts.toml` in the folder you run the command from (beside `.env`), or `--config PATH`.
  Without it every behavior pattern runs with its defaults. Start from the template:
  ```powershell
  Copy-Item alerts.example.toml alerts.toml
  ```
  A wrong value stops the command with the exact setting, e.g. `rules.no_stop.alert_sec: expected a whole number
  2–900, got 0`. `python -m blackbox alerts --list-rules` prints every rule with its settings and allowed values.
- `record` runs the same rules live (next section).

### Live alerts while recording

- `record` loads `alerts.toml` (or `--config PATH`) at start and prints `alerts: N rules from ... -> console,
  dashboard, sound`. A broken file stops it before anything is recorded; fix the file or add `--no-alerts`.
- Each alert prints one console line, for example
  `14:44:05 ALERT PAUSE fast_reentry: Entry 20 s after a loss (Sandbox ··0377, trade 4)`,
  plays its sound (D134, [sounds.md](sounds.md)) and appears in the
  dashboard's Alerts panel. A rule's `channels` decides which of these it uses; `alerts_<day>.jsonl` always
  gets every alert.
- Sounds: the `[sound]` table of `alerts.toml` (`alerts.example.toml` lists it), or the card "Sounds" in Settings. `on`
  and `volume` for all of them, `<name>_mode` = `off`, `once` or `repeat` for each, and a path to your own `.wav` file
  for each of the six sounds. A change applies within a few seconds while recording. On top of `volume` the Windows
  volume of the program counts. No sound at all: `self-test` must say `sound: winsound`; then look at the volume mixer.
- Mode Steady, `[lock] enabled = true` (D38, D179): `record` logs the settings in force at every start. After a restart on the same trading day
  it compares `alerts.toml` with them, rule by rule, once the data folder holds a trade (D140). A rule whose changes are all stricter (a lower limit, a
  longer pause or window, a rule turned on or added, a louder level, more channels) takes the new settings at once.
  A rule with any looser change (a higher limit, a shorter pause, a rule turned off or removed, a change to times,
  time zones or modes) keeps today's settings until the first start after New York midnight. Outcome bands wait
  too; sounds always apply, also the mark "sound" of a rule. Every change is printed, for example
  `loss_streak.losses 2 -> 3 (looser): from the next trading day`, and listed in the report under Session.
  A start with `--no-alerts` is logged and listed there as well. A `record` that runs past midnight keeps its
  settings; restart it to take the deferred changes.
- A rule judges while it is on (D156). A stricter rule counts from the start that took it, on the website from the save,
  not from the morning. A limit counts the whole day: one already passed is reported at that moment, and the day is over.
  A pause that has begun runs to its end with its own numbers, whatever happens to its rule.
- Mode Flexible, `[lock] enabled = false` (D105, D179): chosen in the section Mode of the Rules page. Flexible starts on
  the next trading day, Steady again at once. In Flexible a looser rule applies at the next start (on the website within
  seconds) and from then on: alerts made before stay, a limit already reached, a session length that ran out and a
  closed day hold until midnight in New York, and "Limits loosened" on the session screen, in the report and in the
  check-out names the change. Turning off the second recipient, a looser `after_violations` and the outcome bands wait
  for the next trading day in any case.
- `alerts --replay` without `--config` uses the settings `record` logged that day, each from when it applied, so it gives
  the alerts that ran; with `--config` it uses that file.
- After a restart on the same day `record` replays the day's log first (`alerts: N earlier today, replayed from the
  log (no sound)`), so streaks and counters continue and nothing sounds twice. An alert about something you did while
  the recorder was off comes at the start (D120).
- A timer alert (no stop, end of a countdown) comes about 1 s after it is due; an entry is judged about 0.5 s
  after its fills arrive.
- If the alert engine fails, the console shows `alerts stopped: ...` and recording continues;
  `python -m blackbox alerts --replay` rebuilds the alerts from the log later.

### Telegram

Alerts and the day summary in Telegram (stage 8, D42). Optional: without `TG_BOT_TOKEN` it is off.

1. In Telegram open **@BotFather**, send `/newbot`, choose a name and a username ending in `bot`.
   It answers with a token. Put it in `.env` as `TG_BOT_TOKEN=...`. The token is a secret like the API key:
   never paste it anywhere else. If it leaks, send `/revoke` to @BotFather and put the new one in `.env`.
2. Open your bot in Telegram and send `/start` (a bot cannot write first).
3. Find your chat id and put it in `.env` as `TG_CHAT_ID=...`:
   ```powershell
   python -m blackbox telegram chat-id
   ```
4. Send a test message:
   ```powershell
   python -m blackbox telegram test
   ```
5. `python -m blackbox check` shows `telegram : bot 123456789:***, chat id set, ...` (never the token).

What arrives:

- Each alert of a rule with `"telegram"` in `channels` (all rules by default), for example
  `⚠️ Rule break · fast re-entry after a loss` / `Entry 20 s after a loss` / `BTCUSDT, trade 4`. No account ids. Alerts found while
  `record` replays the day after a restart are not sent again; those about what happened while it was off are sent then.
- When `record` stops: the day summary (as printed in the console), with settings changes during the day and starts
  without alerts. `summary = false` under `[telegram]` in `alerts.toml` turns it off.
- At most one message per second; when many alerts come at once, those beyond a short queue are not sent to
  Telegram (the console says how many). A network error is tried twice more; after the day summary the console
  prints `sent to you` or `NOT sent to you: <reason>` for each recipient. `alerts_<day>.jsonl` always has all of them. Telegram errors never stop
  recording or the other alerts.

Second recipient (optional, D38): a person you choose (a mentor, a trading partner) gets `limit` alerts and the day
summary, and with `[rules.after_violations]` set to `message` one message on a marked day (D57), nothing else. They open the bot and send `/start`; `telegram chat-id` then lists their id: put it in `.env`
as `TG_SECOND_CHAT_ID=...` and set `second_recipient = true` under `[telegram]` in `alerts.toml`. Turning it on
works at once; turning it off, like any looser setting, waits until the next trading day. If it is on but the chat
id or the token is missing at a start, `record` says so and the report lists it under Session.

### Dashboard

```powershell
python -m blackbox dashboard
```
- Opens `http://127.0.0.1:8750/` in the browser: the session screen (stage 10a, D102). One large signal on top (calm,
  pause, a position without a stop, the daily limit), open positions in R ("?" explains the scale), "Today" with the day's
  figures and the plan, the trades; beside them "Urge to enter", "End the day", the accounts and the latest 8 alerts
  ("Show all" opens the rest). It reads the raw log that `record` is writing and updates every 2 s.
- After two losses in a row, or when a trade that went above your usual risk closes (D104), the pause screen
  counts down; "I'm back" becomes active when it ends, and the pause holds until you press it. "Urge to enter" only logs the time. Both presses go to `presses_<day>.jsonl` in the data
  folder; they place nothing.
- Run it in a second window next to `record`, or start both at once with `python -m blackbox record --dashboard ...`.
- Local files only: no key, no network. The page is served on 127.0.0.1, so other computers cannot open it.
- `--day YYYY-MM-DD` shows another day; `--port N` uses another port; `--no-browser` does not open the browser.
- `REC` in the orange casing is lit while account frames arrive (a heartbeat comes every 15 s). An amber `REC` means that
  the recorder runs and the page gets nothing new from it, `OFF` that nothing is recorded, `NO LINK` that the page gets no
  answer. A strip under it says when the account stream is silent, market data is down, recording has stopped or the figures
  are old, and what time they are from. While nothing is recorded or the figures are older than 10 s, the large signal says
  "Your day so far" instead of "In order" (D170). Times are New York time.
- `rebuild` writes the day report, `report_<day>.html`, next to the CSV files. It opens without the program and has
  no account ids.
- The report opens with the day minute by minute (D58): the closed result over time with its numbered moments, the
  time from the first sign to the last entry, what happened after a daily limit, pauses and urges, and where your
  recorded days ended. "Unknown" means it was not recorded: alerts did not run, or no daily limit was set.
- "Where your days end" reads the trades tables beside the raw log, up to the report's day. A day it names as missing
  needs `python -m blackbox rebuild --day YYYY-MM-DD` once; then rebuild the report's day again. Without a daily limit
  on any day it only says so: turn one on in Rules.
- A report keeps the look of the version that wrote it, until its day is rebuilt.

### App (setup and recording in the browser)

The same recorder with a page in the browser instead of commands and `.env` (stage 9a, D43). With the Windows
program, double-click `TradeBlackbox.exe` (see "Windows program" above). From source, in the activated virtual
environment:

```powershell
.\.venv\Scripts\Activate.ps1
python -m blackbox app
```
- The console prints `page: http://127.0.0.1:8760/?t=...` and opens it. Keep the console window open while you
  trade. The link works for this run only; a second start opens the running instance.
- The page has five tabs: Session (start, stop, day plan), Rules, Reports, Settings (Connection, Notifications, This
  PC; each card has its own Save), Guide (first steps, trading day, signals, questions; the full one is [guide.md](guide.md)). "Light" / "Dark" in the header of any screen switches the theme of all of them.
- First start: only the connection is shown. Choose sandbox or live, paste the read-only API key, add the markets you trade
  (NAS100 on Composite is `composite:XYZ100`, see `api-notes.md`), check the data folder, save. With a saved key,
  "Pick from the MyFundedPerps list" loads the firm's market list: search, tick the markets you trade (several are
  fine), save. Each market adds its ticks to the raw log (NAS100: about 47 000 lines an hour). "Check the saved key" makes one `GET /accounts` and shows only
  whether the key was accepted.
- Already set up for the commands? If the app is started in the folder with your `.env`, the page offers
  "Import from .env" (later in Settings, This PC): it takes the key, the data folder and the Telegram settings through the same checks as the
  form and shows only what it took, never the values. Markets are entered on the page. `alerts.toml` from the same
  folder is copied to the app's folder when the app has none yet; after that the app keeps its own copy (edit
  `%APPDATA%\TradeBlackbox\alerts.toml`; the console line `alerts: N rules from ...` says which file is in use).
- Telegram (Settings, Notifications): use the bot you already have (or create one with @BotFather) and paste its token, save, send `/start` to the bot, press "Find chats",
  pick "Use as mine" (and "Use as second recipient" if you use one), save, "Send a test message".
- Then: "Start recording" and "Stop" (Stop works like Ctrl+C: the day is rebuilt and the summary is sent),
  "Open the session screen", day reports on the Reports tab. Each start first asks the firm whether it accepts the key
  (D167): a refused key starts nothing, no answer within a few seconds does not hold the start. The settings cards cannot change while recording.
- "Process mode" on the Session tab: on, the session screen puts a big focus on your state and shows the day result small;
  off, the day result large. It applies at once, also while recording.
- "Hide account numbers" beside it: on, the screens, messages and new reports say `Account 1` instead of
  `Live ··4821`, for a screenshot. Reports made before keep the digits.
- Sandbox and live on one day (D114): each has its own limits, pauses, rule breaks and "End the day". The session screen
  shows the environment of the key in use, the check-out shows both, and the report has a switch between them at the
  top (D121). A position left open when the key changes is no longer watched; its trade is marked "exit not seen".
- Day plan (0.2.2, D55): the first "Start recording" of a trading day opens the "Today's plan" screen, filled in
  from yesterday's plan (or your alert rules). Change a number to make it stricter for today; a value above your
  rule keeps "Start recording" off until it is fixed. Set the session start by your own clock, or leave "first trade"
  to count from the first entry; answer the three questions under "State" if you like. "No session today" notes the
  day with these answers and starts nothing; a later Start opens the plan again. Until the day's first entry the plan can be changed; after it,
  "Make stricter" in the card "Today" of the session screen opens it to tighten only, and a saved change applies within a
  second. Once the day is ended the plan is read only. The plan is kept in `plan_<day>.jsonl` in the data folder. To start without it, untick "Show the day plan
  at the first Start" on the Session tab. The risk zone and the break are off until you turn them on in your
  alert rules (`[rules.risk_zone]`, `[rules.scheduled_break]`).
- End the day (0.2.3, D56): "End the day" on the session screen, then "End the day" once more. There is no undo that trading
  day. Recording goes on and an open position stays yours to manage and close; a new entry on any account, or an add,
  is reported as a rule break (`[rules.day_closed]`: always on and red, D161 and D168). It is a note on
  this PC: nothing is sent to the firm, and the terminal still lets you trade. After a rule break the ended day is not green: the signal says how many rule breaks
  the day had (D97).
- Check-out: the button on the ended day, or "check-out" beside a day report on the app page. It shows the facts of
  the day and takes two optional answers: irritation 0-10 and one line for the next session, shown in the next day
  plan. They are kept in `checkout_<day>.jsonl` in the data folder.
- After a day of rule breaks (0.2.3, D57): off until you turn on "The day after a day of rule breaks" in your alert rules. The
  next trading day is marked when a day had an entry after a daily limit, or as many rule breaks as your number (3 by
  default), counted as "Rule breaks today" on the session screen (D100). `action` is how far it goes: `reminder` (the day plan says so, "No session today" comes first), `alert`
  (every entry that day is a rule break), `message` (the same, and your second recipient gets one message at the first
  entry). Turning it off or down takes effect after the marked day. "Your name for the message" is in the Telegram
  settings (`TG_YOUR_NAME` in `.env`); without it the message says "the trader".
- Where things are: settings in `%APPDATA%\TradeBlackbox` (`settings.json`, `secrets.json`, `alerts.toml`),
  data in the data folder as before. The key and the bot token in `secrets.json` are encrypted by Windows for
  your Windows user: another user or another PC cannot read them, so after moving to a new PC enter them again.
  To remove everything, close the app and delete that folder.
- The app does not read `.env` or `./alerts.toml`; the commands above still do. Alert rules for the app go to
  `%APPDATA%\TradeBlackbox\alerts.toml` (same format as `alerts.example.toml`), set on the page in Rules.
- The Rules tab (stage 9b, D45; a page of its own design since D139): the section Mode with a card for each mode (D179); four sections, Daily
  limits, Risk & stops, Hours & plan, Tilt, and the result bands. A rule is one line with its level, name, value and
  switch; a click opens its numbers, its level, "Fine tuning" where there is some, "Where it goes", and its name in the
  file. "Quick setup" has four numbers and three questions for the same rules (D140), and `first_rules.json` beside
  `alerts.toml` keeps the answers. With nothing chosen and nothing recorded yet the tab opens with "Two ways to start"
  (D187), and no rule is on until the answer. Back to a version before it: a trader who has not answered keeps an
  `alerts.toml` with every rule off, records without rules and finds the Rules page with all of them switched off; nothing
  turns on by itself. With a newer version again the question is back, unless rules were set meanwhile. Rules with other names
  from a hand-edited file are listed below, as they are. The day summary and the second
  recipient are in Settings, Notifications, with their own Save and the same mode. The sounds have their own card in
  Settings, saved at once and never locked.
  The bar at the bottom counts the edits, and which apply at the next start (tighter) or wait for the next trading day
  (looser). It also says what a change does to the day so far: a limit already passed ends the day, a pause that has begun
  runs on. "Review & save" opens the list, "Save" writes the file; a change of the mode alone needs no review. A rule that waits says so in its line, with the value
  that holds today; the sign of the mode shows the time left to the next trading day and when it starts on your clock. Saved rules
  apply when recording starts (again): a running recording keeps the rules it started with. A number the program would
  refuse is marked where it is typed, and stops the saving only in a rule that is on. The file is written with only the
  values that differ from the defaults; a file edited by hand is kept once as `alerts.toml.bak` (its comments are not
  carried over). A dot on the tab marks unsaved edits. "Undo" takes them back; "Reset all rules" fills the page with the default
  rules, saved only on "Save". A file that does not read is named on top, and saving replaces it.
- `--port N` tries another first port; `--no-browser` only prints the link. Close the app with "Close the app" in
  Settings, This PC, or Ctrl+C in its window; closing the window with X stops recording without the rebuild (run
  `python -m blackbox rebuild` later).

### Website of the hosted version (development)

The website (stage H3) needs the `server` extra. On this PC it runs on `http://127.0.0.1:8770` and writes
every message it would send into a folder instead of mailing it:

```
pip install -e ".[server]"
blackbox site
```

Data goes to `<data folder>/site`: `app.db`, `secret.key` (the key that encrypts second-step secrets; keep it with
the database, never in the repository) and `mail/` with one `.eml` file per message. Links in those files are encoded
(`=3D` stands for `=`); open the file in a mail program or copy the link from it there. The demo is at
`http://127.0.0.1:8770/demo/dashboard/` (the session screen) and `http://127.0.0.1:8770/demo/` (the tabs of the app);
each open demo writes its alerts, presses, day plan and check-out to `<home>/demo/` and deletes them when its page is
closed. A signed-in account keeps its demo rules and the process mode in `<home>/users/<id>/`. Settings for a server
(`BLACKBOX_SITE_URL`, `BLACKBOX_SITE_HOME`, `BLACKBOX_SMTP_*`, `BLACKBOX_DEMO_MAX`) are listed in `python/src/blackbox/site/config.py`;
the install on a server is in [server.md](server.md), section 9.

### Make a test fixture (sandbox logs only)

```powershell
python -m blackbox anonymize "$HOME\Documents\TradeBlackbox\events_2026-12-02.jsonl" python\tests\fixtures\scenario_2026-12-02.jsonl.gz
```
- Replaces ids, account names and numbers, zeroes `costs` and `payouts_received`, writes gzip, and refuses
  if anything original is left or the log is from a live run. Policy: `docs/testing.md`.

## Claude Code

Start `claude` from the repository root, so the project settings and `CLAUDE.md` are picked up:
```powershell
cd $HOME\Documents\trade-blackbox
claude
```

The project settings live in `.claude/settings.json` (committed):
- **Key files are off limits.** Claude Code's Read and Edit tools are denied access to `.env`, `.env.local`
  and `.env.*.local`. `.env.example` stays readable and editable, so it can document new settings.
- **Commands that lose work or publish are off limits**: `git reset --hard`, `git clean`, `git restore`, dropping a stash,
  a forced push, merging a pull request, publishing or deleting a release, deleting the repository.
- **Every action asks first** (`"defaultMode": "default"`): file edits and shell commands need your approval; changes to
  these settings, the workflows and `scripts/` always ask. The rules for the key files cover the built-in file tools
  only. A shell command such as `type .env` is not blocked by them, so read each command before approving it.

Personal overrides (extra allowed commands, another mode) go into `.claude/settings.local.json`.
It is ignored by git. Do not use it to lift the `.env` deny rules.

Personal instructions for Claude go into `CLAUDE.local.md` in the repository root. Claude Code loads it
automatically next to `CLAUDE.md`; git ignores it, so it never reaches the repository. Its content is the
owner's own and is not documented here. It adds context only: the rules in `CLAUDE.md` (read-only tool,
key handling, no raw data in git) still apply and are not overridden by it.
The file exists only in the folder where it was created. A Claude Code session running in a separate
git worktree does not see it; if that is needed, keep the text in a file under `~/.claude/` and import it
from `CLAUDE.local.md` with a line `@~/.claude/<file>.md` (Claude Code asks once to approve such an import).

Claude Code on this PC may run the program against the **sandbox** (`FP_ENV=sandbox`). The repository rules
still apply: raw logs and CSV output are never committed, test fixtures contain only anonymized data.

## Troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| `FP_API_KEY is not set` | No `.env` in the folder you run from | Run from the repository root, check `.env` exists |
| `key prefix does not match FP_ENV` | `fp_test_` key with `FP_ENV=live` or the reverse | Fix `FP_ENV` or use the right key |
| HTTP `401` | Invalid or revoked key, or wrong environment | Check the key in Settings → API Keys |
| HTTP `403 sandbox_access_expired` / close `4001` | Sandbox access lapsed | Needs a challenge purchase in the last 90 days or renewed access |
| `record` prints `disconnected ... reconnect in N s` again and again | No internet, or the server is restarting | Nothing to do: it keeps retrying (network errors up to 5 s apart, server refusals up to 30 s). Check the connection if it lasts |
| `account stream: disconnected (watchdog: no frames for 45 s ...)` | The link died without an error | Nothing to do: it resumes by itself |
| `trades_<day>.csv` row with `incomplete = tick_gap` | Market data dropped while the trade was open; on the website also: the market was not recorded yet at the entry (no "Start session", or not among its markets) | Expected after a disconnect. On the website start the day with "Start session" (D125). The trade may have moved further against you or your way in that stretch (MAE/MFE) |
| `trades_<day>.csv` row with `incomplete = gap` | An outage hid part of the trade (e.g. closed on the phone while the PC was offline) | Expected. The exit comes from REST if the recorder ran after the outage; how far the trade moved against you or your way (MAE/MFE) covers only the time it was watching |
| HTTP `429` | Too many connections or `GET` requests (30/min and 300/hour sandbox, 60/min and 600/hour live, shared by all your default keys) | Nothing to do: `record` waits and reads the fills again. If it repeats, stop other programs that poll the API with your keys |
| `git pull` / `git push` to GitHub hangs or times out | GitHub unreachable on this network | Connect through a VPN and retry |
| Server `time` in the log is ~14 s ahead of the PC's receive time | Windows clock behind | Harmless: rebuild uses server time. To fix: Settings → Time & language → Date & time → Sync now |
| `ZoneInfoNotFoundError` | `tzdata` missing | `pip install -e .\python` again |
| "Windows protected your PC" on the first start of `TradeBlackbox.exe` | SmartScreen: the program is not code-signed | **More info → Run anyway**, after checking the hash (see "Windows program") |
| Antivirus quarantines `TradeBlackbox.exe` | A false positive on PyInstaller programs, common for unsigned ones | Check the hash and the VirusTotal link of the release; restore the file and allow the folder, or run from source. Report it in an issue with the antivirus name |
| The program's window closes right away | An error at start | A double click waits for Enter after an error, so the message can be read. From a console run `TradeBlackbox.exe self-test` and read its `FAIL` line |
| `telegram ... HTTP 401 ... check TG_BOT_TOKEN` | Wrong or revoked bot token | Copy the token from @BotFather again (`/token` or `/revoke`) |
| `telegram chat-id` prints `No messages yet` | Nobody sent `/start` to the bot in the last 24 hours | Send `/start` to the bot, run it again |
| `telegram ... HTTP 400 Bad Request: chat not found` | Wrong chat id, or that person never sent `/start` | Check `TG_CHAT_ID` / `TG_SECOND_CHAT_ID` with `telegram chat-id` |
| `telegram: message not sent: ... network error (ConnectError)` | `api.telegram.org` not reachable for a while (link, VPN, provider) | Recording goes on; each message is tried 3 times. If it repeats, check that Telegram opens in a browser on this PC |
| `telegram ... HTTP 403 ... blocked by the user` | The recipient blocked the bot | They unblock it in Telegram |
