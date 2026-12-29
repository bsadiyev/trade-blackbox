# Trade Blackbox

[![CI](https://github.com/bsadiyev/trade-blackbox/actions/workflows/ci.yml/badge.svg)](https://github.com/bsadiyev/trade-blackbox/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/bsadiyev/trade-blackbox)](https://github.com/bsadiyev/trade-blackbox/releases/latest)

**A flight recorder for your trading day on MyFundedPerps.** You decide while calm. It reminds you under pressure and
shows afterwards what really happened. It only reads your account: you trade in the firm's terminal as usual, and the
decision stays yours.

### [Try it online](https://traderbox.norm.kz/demo/dashboard/) · [Day report](https://bsadiyev.github.io/trade-blackbox/demo/report.html) · [Download for Windows](https://github.com/bsadiyev/trade-blackbox/releases/latest) · [User guide](docs/guide.md)

![Session screen: the signal "Size raised 6 min 10 s after entry: 2.5 → 3.5" over the open position with its scale in R, and "Rule breaks today 2 of 3" with both of them named](docs/images/session-violation.png)

*Adding to a losing position. The screen says so while the trade is still open: rule break 2 of the 3 you allow yourself a
day. Synthetic data.*

https://github.com/user-attachments/assets/5b8aeb80-c37b-4223-a6ce-9048f9cb4ef1

*One trading day in 30 seconds: the real screens with an invented day. With music and the sounds of the program.*

| In short | See for yourself |
|---|---|
| **Useful in the trading day** | It speaks up when you re-enter right after a loss, hold a position without a stop, or go past your daily limit. In the evening the report shows where the day turned: [an example](https://bsadiyev.github.io/trade-blackbox/demo/report.html) |
| **Your record, your AI** | You already have an AI assistant. What it lacks is an honest record of your days. On the website every finished day is a file for ChatGPT, Claude, Gemini or any other AI that reads files. There is a prompt to start with, or you write your own. [Try it with ten sample days](https://traderbox.norm.kz/demo/#session/ask), no account needed |
| **Works today** | [The demo](https://traderbox.norm.kz/demo/dashboard/) plays a recorded sandbox day on the real screens, no account needed. [The Windows program](https://github.com/bsadiyev/trade-blackbox/releases/latest) records your own account with a read-only key. [The website](https://traderbox.norm.kz/) does it with nothing to install: a small beta with a limited number of places ([terms](https://traderbox.norm.kz/privacy)) |
| **Open source** | [MIT license](LICENSE), [decisions](docs/decisions.md) with their reasons, [tests](python/tests) that [run](https://github.com/bsadiyev/trade-blackbox/actions/workflows/ci.yml) on every change |
| **In active development** | New versions have come out several times a week: [changelog](CHANGELOG.md), [releases](https://github.com/bsadiyev/trade-blackbox/releases), [what comes next](docs/roadmap.md) |

> **In the [MyFundedPerps Builders Program](https://myfundedperpetuals.com/builders) since December 2026.** Thank you to
> the MyFundedPerps team for this opportunity ([more below](#thank-you-myfundedperps)). An independent project, not the
> firm's software.

## What problem it solves

A trader is two people. The calm one, before the session, knows the risk and when to stop. The one under pressure,
after two losses or a good start that melts away, enters again at once, moves the stop, adds to a loser. In the
evening a journal tells *what* was traded. It rarely tells how far a trade went against you before it worked, whether
the stop was still there after you added size, or that you re-entered 20 seconds after a loss for the third time
today.

Trade Blackbox stands between the two. It keeps the limits the calm one set, says so at the moment they are forgotten,
and keeps the record for the evening.

This is not only the author's experience. In the records of 187,521 traders of one broker, the most common reaction to
an open loss was to move the stop further away. On the Chicago futures floor professionals took above-average risk
more often after a losing morning. [Sources, and what they do not show](docs/vision.md#what-research-shows)

It is for discretionary traders on prop-firm accounts whose entries are fine, but who give back days through how they
execute. It is also for a trader who has no rules yet and wants to see first how they trade: with no rule on, it records
and shows the day, without a reproach.

A pilot answers for the lives on board, a trader for the life of an account. The stakes are not the same, but the
moment is similar: real risk, little time, and a decision to make under pressure.

Hence the name. An airplane's black box keeps what happened, so that others can learn from it. This one keeps your
trading day, so that you can. The app is designed around what pilots are trained to do: set the limits on the ground,
act on a signal while there is still time, and go over the flight afterwards.

**What it is not.** Not a source of trade ideas, not a game with streaks and rewards, not a promise of better results.
It warns and cannot block an order: the decision stays yours. The principles behind the screens:
[docs/vision.md](docs/vision.md).

## One session with it

The pictures follow one invented day: a good start, two losses, and the habits that usually come next.

**1. Before: the day plan.** Your limits for today, set while you are calm. Each value can equal your rules or be
stricter. Looser works only in the mode Flexible, and then the day's record shows it.

![Today's plan: the usual risk, the daily limits, session length, session start and the pause after losses, each with a line that says whether it is as in the rules or stricter](docs/images/screen-day-plan.png)

**2. During: one large signal.** Fast re-entry after a loss, a losing streak, no stop, a stop moved away, size added
after the entry, your daily limits. On the screen and by sound, and from the Windows program also in Telegram with your
own bot.

*It sounds like an airplane on purpose.* In a cockpit a signal says how urgent it is, stops when its cause is gone, and
does not sound for trifles. The alerts work the same way. A position without a stop gets the two chimes you know from
the seat belt sign, a broken rule the buzz of an airplane that is not set for takeoff, and the day's limit one low
chime: the flight is over. [Every sound, and the reason for it](docs/sounds.md)

*Trading to win it back:* after two losses in a row the screen holds a countdown until you press "I'm back". An entry
before that is recorded as an entry during a pause.

![Session screen: a pause after two losses in a row, a countdown at 3:41 and the line "Pause. Step away from the desk."](docs/images/session-pause.png)

*Not stopping on a bad day:* at the number of rule breaks you chose, the day is over. The program cannot block an order;
every new entry that day is reported as a rule break.

![Session screen: "Day over.", the daily limit of 3 rule breaks reached at 10:41:02, and which rules were broken](docs/images/session-day-over.png)

**3. After: the check-out.** What you kept and what you broke, from the recording and not from memory, and two optional
answers.

![Check-out: what was kept, and what was counted: 5 trades, 3 rule breaks, one entry during a pause](docs/images/screen-check-out.png)

**4. The day report.** One sentence about how you traded that day, then where the day turned: the peak, the first rule
break, the last entry, the limit.

![Day report: the sentence "After a loss you entered again twice", the closed result over time with the peak, the first rule break, the last entry and the daily limit numbered](docs/images/screen-day-report.png)

**5. Your record, your AI.** The report shows what happened on one day. What you repeat from day to day is a longer
conversation, and you may already have someone for it. On the website, press **Take this day to your AI** in the report:
you get the day as a file, and a prompt to copy. The prompt asks where the day turned, which of your rules held and which
gave way, and how good the trades were apart from the money. It judges by your own rules and asks for no trade ideas. Or
write your own: the file is only data, and it can be looked at in many ways. Keep one chat for all your days, and ask it
about the week.

![The demo: "Your record. Your AI." with three steps, download the 10-day sample, copy the prompt, upload the file and paste the prompt, and beside it "Why I built this"](docs/images/screen-your-ai.png)

The tool itself sends nothing to an AI: you download the file and choose who reads it. It never has your full account
number. An AI can be wrong, so compare its numbers with the report.

**You choose how firmly your rules hold.** It is the first question after you connect a key. In *Steady* a change that
tightens a rule applies at the next start of recording, on the website at once; one that loosens it waits until tomorrow,
so a limit cannot be lifted in the middle of a bad session. That starts with your first trade. In *Flexible* both apply at
once. The change from Steady to Flexible waits until tomorrow too. Every change is logged and shown in the day report.

## On the website and on a phone

<img src="docs/images/session-phone.png" width="300" align="right" alt="The session screen on a phone: the signal, then the open position with its scale in R, then the urge button">

The same screens run in the browser at [traderbox.norm.kz](https://traderbox.norm.kz/), on a phone too. The
[demo](https://traderbox.norm.kz/demo/dashboard/) replays a recorded sandbox day. In the small beta of recording on
the server, the same pages work on the trader's own recording.

*The pictures: v0.4.24, taken on 2026-12-28, and "Your record. Your AI." from v0.4.25, taken on 2026-12-29. The day, the
prices and the account are synthetic: no real account is shown.*

<br clear="right">

## Built on the MyFundedPerps API

| What it uses | What for |
|---|---|
| **Account stream** (WebSocket) | Fills, orders and positions as they happen: every trade is rebuilt from them, and the alerts run on them. Resumes after an outage |
| **Market data stream** (WebSocket) | Prices between the fills: how far a trade went against you and your way (MAE / MFE), open risk now. On the website also what was traded in each market in 24 hours, for the order of the market picker |
| **REST** `GET /accounts`, `/accounts/{id}` | The list of accounts and risk snapshots, kept in the log |
| **REST** `GET /fills` | Fills missed during an outage |
| **REST** `GET /markets` | The market picker |
| **Sandbox** | Development and checks: the rebuild is tested on anonymized recordings of sandbox sessions |

It needs only a **read-only key**. The code has a fixed list of these addresses and sends the firm only `GET` requests:
there is no code for placing, changing or canceling an order. Where the key is kept:
[Privacy and your key](#privacy-and-your-key).

## Thank you, MyFundedPerps

Trade Blackbox was accepted into the [MyFundedPerps Builders Program](https://myfundedperpetuals.com/builders) in
December 2026. Thank you to the team for opening the platform to independent builders, and for the time they took to
look at this project.

Their API is what turned a personal tool into something other traders can use: a key that can only read, an account stream
that reports every order and fill and does not depend on the terminal, and a sandbox to build on from the first day. The
program also encourages tools that serve traders at other firms, and other firms and platforms are on this project's
[roadmap](docs/roadmap.md#later).

## Quick start (website)

1. Look around first: the [demo](https://traderbox.norm.kz/demo/dashboard/) needs no account and saves nothing.
2. Press **Create account** on [traderbox.norm.kz](https://traderbox.norm.kz/), open the link in the confirmation email
   and sign in.
3. To record your own account, read the notice in **Settings** and connect a **read-only** key, sandbox or live. A
   live key needs the second step at sign-in, under **Account & Security**. When every place is taken, you join a
   waiting list.
4. Choose how to start: "Show me how I trade" or "Hold me to what I set", then the numbers you know already, or **Just
   record for now**. Recording is on from the key, and no rule is on until you answer. The page **Guide** shows the next
   step.

If the website is down, the session screen also runs as a
[static demo](https://bsadiyev.github.io/trade-blackbox/demo/).

## Quick start (Windows program)

You need Windows 10 or 11 and a **read-only** MyFundedPerps API key (Settings → API Keys; sandbox or live).

1. Download `TradeBlackbox-<version>-windows-x64.zip` from
   [Releases](https://github.com/bsadiyev/trade-blackbox/releases/latest) and unzip it.
2. Double-click `TradeBlackbox.exe` in the unzipped folder. The program is not code-signed yet: if Windows
   SmartScreen says "Windows protected your PC", choose **More info → Run anyway**.
3. The app page opens in the browser. Paste the key, pick the markets you trade, save; choose your first rules on
   the **Rules** tab and, if you like, set up Telegram in **Settings**.
4. Before a session press **Start recording**, trade as usual, press **Stop** after it: the day is rebuilt and its
   report is on the page. Keep the console window open while you trade.

Every release carries a SHA-256, a build provenance attestation and a VirusTotal scan of the zip. How to check
them, update and remove: "Windows program" in [docs/runbook.md](docs/runbook.md).

## Quick start (from source, Python)

Windows, Python 3.12+, a **read-only** MyFundedPerps API key. Step by step, with troubleshooting:
[docs/runbook.md](docs/runbook.md).

```powershell
git clone https://github.com/bsadiyev/trade-blackbox.git
cd trade-blackbox
py -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e .\python
Copy-Item .env.example .env   # put your read-only API key into .env
python -m blackbox check      # validates the configuration, no network calls
```

Then, before a session:

```powershell
python -m blackbox record --market composite:XYZ100
```

Trade as usual in the web terminal. `record` writes every account stream frame and price tick to
`Documents\TradeBlackbox`: `events_<day>.jsonl`, one file per New York trading day, and the prices in the folder
`prices_<day>`. It reconnects by itself after an outage. Press **Ctrl+C** after the session: it rebuilds `fills_<day>.csv` and `trades_<day>.csv` next to the log
and prints the day summary (here for the synthetic sample session):

```text
day 2026-11-16 (New York): 4 trades closed
  net        +35.53 USD  (2 won, 2 lost; +2.87 R over 2 trades with a stop at entry)
  worst move against you: 73.20 USD (trade 2)
  no stop    3 trades, 2 min 48 s in total
```

`python -m blackbox rebuild --day YYYY-MM-DD` rebuilds any day again from its log, offline.
`--market` takes the provider and the market's API symbol, not the terminal's display name (see the runbook).

**What one trade row holds** (full list: [docs/data-schema.md](docs/data-schema.md)):

- result gross, fees, net, and the firm's own realized P&L next to it;
- how far it went against you and your way (MAE / MFE) in USD, bps and R, with time and position size at the extreme;
- stop at entry and initial risk, the highest risk after adds and stop moves, size without a stop,
  seconds without a stop;
- adds and partial exits by order, exit reason (`STOP`, `TAKE`, `MANUAL`, `MANUAL_NO_STOP`, `LOCKOUT`, ...);
- `incomplete` when an outage or a restart hid part of the trade: flagged, never guessed.

A complete example on synthetic data (raw log, fills, trades, HTML report): [examples/](examples/README.md).

**Screens.** From source: `record --dashboard` (or `python -m blackbox dashboard` next to a running `record`) opens the
session screen on a local page. When `record` stops, and on `rebuild`, the day report is saved as `report_<day>.html`:
the day minute by minute, what happened after a daily limit, where your recorded days ended and every alert. One local
file, no key in it and no network.

**Alerts.** `record` runs the rules live: a console line, a sound, the dashboard feed and, once set up,
Telegram; `alerts_<day>.jsonl` keeps every alert. What they watch:

- **After a loss:** a fast re-entry, a losing streak, re-entries on the same side at worse prices, a burst of entries or
  losses.
- **Risk:** no stop, a stop moved away from the entry, size added after the entry, a trade above your usual risk, with a pause
  after such a trade.
- **The day:** a first entry without a day plan (a reminder), giveback from the day's peak, the number of alerts in one
  day, the session length, an entry on one account during a pause or after a limit on another, a warm-up (off by
  default).
- **Your own limits:** trades, losses and rule breaks a day, a stop within N seconds, no adding to a loser, trading
  hours.

Every rule and its numbers: `alerts.toml`, template [alerts.example.toml](alerts.example.toml).
`python -m blackbox alerts --replay --day YYYY-MM-DD` runs the same rules over a recorded day.

## Where it comes from

The author trades futures on prop-firm accounts and found that the bad days rarely came from bad entries. The first
version, two C# strategies for Quantower, has run in the author's own sessions since August 2026:
[docs/quantower.md](docs/quantower.md). The version for the MyFundedPerps API has been out since 2026-12-06 (v0.1.0).

The author struggled with results and discipline, and after a bad day remembered the market and not what they had done. So
they started to record their trading and to go through it with an AI every day. It showed what kept repeating. That is why
the record can be taken along.

The goal is a record of what the journal leaves out and a prompt at the moment a habit starts to repeat. When a trader
can see what repeats and how it ends, a bad run becomes something to work on rather than a reason to quit.

It is built together with Claude (Anthropic's AI assistant, through Claude Code): the author sets the rules and the
plan, reviews every change and runs it on the sandbox. The working rules are in [CLAUDE.md](CLAUDE.md).

## Roadmap

**Working now.** The Windows program: recording, live alerts, the day plan, the check-out and the day report. The
website: the demo, open to everyone, and recording with a connected key, a small beta with a limited number of places.

**Now:** the author tests every version on sandbox accounts; what the tests find is fixed in short releases.

**Next, three modes: how firmly your rules hold.** *Flexible*: you change any rule when you want. *Steady*: a looser
rule waits for the next trading day. Both are there, and a new trader chooses between them first. *Strict*: you keep your
word for a week. With them comes "How you trade": which habits repeat in your own trades and how those trades ended, in
every mode.

**Then, other traders in the small beta:** up to 20, with their own keys and feedback from the website. **After it,
ready for many users:** alerts in Telegram through one shared bot, a download of your data, "Delete everything",
encrypted backups, and a beta with a wide circle of traders.

**After that:**

1. **Rules from a questionnaire.** The first rules from four numbers are there. Next: rules suggested
   from your answers and from your own recording, each with the reason for it.
2. **Daily review.** The result of trades that broke a rule vs. trades within your rules, history over all days.
3. **Behavior profile.** Patterns over weeks, personal thresholds, thresholds that follow the account's own risk rules
   from the API, and recommended rules from your own behavior, each accepted by you.
4. **AI coach** (opt-in). For those who want everything in one place, without copying and pasting: a weekly review on
   aggregates only, after the trader's consent. Not therapy. Your record as a file for your own AI stays.
5. **Account lockout**, after an active beta. After a limit the firm closes the account to new trades until the next
   day: a required part of the Strict mode, an option in the others. It needs a key with trading permission and closes
   open trades first. Without it the tool stays read-only.

Stages and status: [docs/roadmap.md](docs/roadmap.md). What changed in each version: [CHANGELOG.md](CHANGELOG.md).

## Documentation

| Document | What's inside |
|---|---|
| [docs/guide.md](docs/guide.md) | User guide: ways to start, a trading day step by step, questions |
| [docs/vision.md](docs/vision.md) | What it is for, the principles and the words of the screens |
| [docs/roadmap.md](docs/roadmap.md) | Stages and current status |
| [docs/architecture.md](docs/architecture.md) | Components and data flow |
| [docs/hosted.md](docs/hosted.md) | Design of the hosted version |
| [docs/decisions.md](docs/decisions.md) | Decision log with reasons and alternatives |
| [docs/api-notes.md](docs/api-notes.md) | MyFundedPerps API facts: documented vs verified, open questions |
| [docs/data-schema.md](docs/data-schema.md) | Raw log format, trades and fills columns |
| [docs/testing.md](docs/testing.md) | Sandbox test scenario and fixtures policy |
| [docs/quantower.md](docs/quantower.md) | The Quantower modules: TradeLogger and BehaviorAlerter |
| [docs/runbook.md](docs/runbook.md) | Setup and running on Windows |
| [docs/server.md](docs/server.md), [docs/docker.md](docs/docker.md) | Running it on a Linux server, the website included: with Python 3.12, or in Docker |
| [CHANGELOG.md](CHANGELOG.md) | What changed, by date and version |

## Privacy and your key

- **On your PC.** The key stays there and is never printed or logged. The Windows program encrypts it with Windows DPAPI
  for your Windows user (`%APPDATA%\TradeBlackbox`); from source it sits in `.env`, ignored by git. The program talks to
  the firm directly and sends no telemetry.
- **On the website.** The key is stored encrypted, and the part of the service that shows the pages cannot open it. Every
  trader's recording runs apart from the others. You can revoke the key at the firm at any time, and "Request deletion"
  is in Settings, under Account & Security. Read the notice before you connect a key; what is kept and why is in the
  [privacy and beta terms](https://traderbox.norm.kz/privacy), the design in [docs/hosted.md](docs/hosted.md).
- **The files.** The raw log and the CSV files contain your account ids. `.gitignore` excludes them (`*.csv`, `*.jsonl`,
  `.env`); strip the ids before you share a file. The screens and the report show only the last digits of an account
  number, and a setting hides those too.

## Disclaimer

An independent open-source project. A place in the MyFundedPerps Builders Program does not make it official MyFundedPerps
software: the firm does not make it and does not answer for it. Not affiliated with Quantower.

This is a personal tool shared as-is. It is not financial advice, promises no results and gives no guarantee that the
numbers are correct for your platform or broker. Always check against your broker's statements.

## License

[MIT](LICENSE)
