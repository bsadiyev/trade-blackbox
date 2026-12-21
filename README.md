# Trade Blackbox

[![CI](https://github.com/bsadiyev/trade-blackbox/actions/workflows/ci.yml/badge.svg)](https://github.com/bsadiyev/trade-blackbox/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/bsadiyev/trade-blackbox)](https://github.com/bsadiyev/trade-blackbox/releases/latest)

**A flight recorder and live discipline alerts for traders on MyFundedPerps.** It records every fill and price tick,
rebuilds each trade, and speaks up while a bad habit is happening. Read-only: it never places, changes or cancels
orders.

### [Try it online](https://traderbox.norm.kz/demo/) · [Day report](https://bsadiyev.github.io/trade-blackbox/demo/report.html) · [Download for Windows](https://github.com/bsadiyev/trade-blackbox/releases/latest) · [User guide](docs/guide.md)

> **Status: a working product on the MyFundedPerps API, v0.4.10 (2026-12-22).** A Windows program: unzip, double-click,
> paste a read-only key. The first prototype ran in Quantower; the port to the MyFundedPerps API is done and has been
> released since v0.1.0. Recording, live alerts and Telegram were used on sandbox accounts.
>
> **Hosted version (beta):** [traderbox.norm.kz](https://traderbox.norm.kz/). The demo replays a recorded sandbox day
> on the session screen, no account needed. Registration is open. Recording with a connected key on the server is
> a small beta with a limited number of places ([privacy and beta terms](https://traderbox.norm.kz/privacy)).
> **The confirmation email may land in spam for now:** check the spam folder. If the site is down,
> the same session screen runs as a [static demo](https://bsadiyev.github.io/trade-blackbox/demo/).

![Session screen: the signal "Size raised 370 s after entry: 2.5 → 3.5" over the open position with its scale in R, and "Rule breaks today 2 of 3"](docs/images/session-violation.png)

*Adding to a losing position. The screen says so while the trade is still open and the choice is still yours, and
counts it: 2 rule breaks of the 3 you allow yourself a day.*

## What problem it solves

A journal tells you *what* you traded. It rarely tells you how far a trade went against you before it worked, whether
the stop was still there after you added size, or that you re-entered 20 seconds after a loss for the third time today.
Many accounts are lost to these habits, not to bad entries.

It is for discretionary traders on prop-firm accounts whose entries are fine, but who give back days through how they
execute.

## One session with it

The pictures follow one invented day: a good start, two losses, and the habits that usually come next.

**1. Before: the day plan.** Your limits for today, set while you are calm. Each value can equal your rules or be
stricter. Looser works only with the settings lock turned off, and then the day's record shows it.

![Day plan: base risk, daily loss limit, trade limit, rule breaks, pause and session length, each with its ceiling from the settings](docs/images/screen-day-plan.png)

**2. During: one large signal.** Fast re-entry after a loss, a losing streak, no stop, a stop moved away, size added
after the entry, your daily limits. On the screen, by sound and in Telegram with your own bot.

*Trading to win it back:* after two losses in a row the screen holds a countdown until you press "I'm back". An entry
before that is recorded as an entry during a pause.

![Session screen: a pause after two losses in a row, a countdown at 3:40 and the line "Pause. Step away from the desk."](docs/images/session-pause.png)

*Not stopping on a bad day:* at the number of rule breaks you chose, the day is over. The program cannot block an order;
every new entry that day is reported as a violation.

![Session screen: "Day over.", the daily limit of 3 rule breaks reached at 10:41:02](docs/images/session-day-over.png)

**3. After: the check-out.** What you kept and what you broke, from the recording and not from memory, and two optional
answers.

![Check-out: what was kept, and what was counted: 5 trades, 3 rule breaks, one entry during a pause](docs/images/screen-check-out.png)

**4. The day report.** Where the day turned: the peak, the first rule break, the last entry, the limit.

![Day report: the closed result over time with the peak, the first rule break, the last entry and the daily limit numbered](docs/images/screen-day-report.png)

**Your rules stay where you set them.** A change that tightens a rule applies at the next start of recording, on the
website at once; one that loosens it waits for the next trading day, so a limit cannot be lifted in the middle of a bad session. The lock is
yours to turn off, from the next trading day. Every change is logged and shown in the day report.

## On the website and on a phone

<img src="docs/images/session-phone.png" width="300" align="right" alt="The session screen on a phone: the signal, then the open position with its scale in R, then the position size">

The same screens run in the browser at [traderbox.norm.kz](https://traderbox.norm.kz/), on a phone too. The
[demo](https://traderbox.norm.kz/demo/dashboard/) replays a recorded sandbox day. In the small beta of recording on
the server, the same pages work on the trader's own recording. A bar under the casing leads to every page.

*All pictures: v0.4.10, checked on 2026-12-22. The day, the prices and the account are synthetic: no real account is
shown.*

<br clear="right">

## Built on the MyFundedPerps API

| What it uses | What for |
|---|---|
| **Account stream** (WebSocket) | Fills, orders and positions as they happen: every trade is rebuilt from them, and the alerts run on them. Resumes after an outage |
| **Market data stream** (WebSocket) | Prices between the fills: how far a trade went against you and for you (MAE / MFE), open risk now |
| **REST** `GET /accounts`, `/accounts/{id}` | The list of accounts and risk snapshots, kept in the log |
| **REST** `GET /fills` | Fills missed during an outage |
| **REST** `GET /markets` | The market picker and the position size card |
| **Sandbox** | Development and checks: the rebuild is tested on anonymized recordings of sandbox sessions |

It needs only a **read-only key**. The code has a fixed list of these addresses and sends only `GET` requests: there is
no code for placing or canceling an order. The key stays on your PC, encrypted with Windows DPAPI for your Windows
user. No server, no telemetry.

## Quick start (Windows program)

You need Windows 10 or 11 and a **read-only** MyFundedPerps API key (Settings → API Keys; sandbox or live).

1. Download `TradeBlackbox-<version>-windows-x64.zip` from
   [Releases](https://github.com/bsadiyev/trade-blackbox/releases/latest) and unzip it.
2. Double-click `TradeBlackbox.exe` in the unzipped folder. The program is not code-signed yet: if Windows
   SmartScreen says "Windows protected your PC", choose **More info → Run anyway**.
3. The app page opens in the browser. Paste the key, pick the markets you trade, save; set your rules on
   the **Rules** tab and, if you like, Telegram in **Settings**.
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
`Documents\TradeBlackbox\events_<day>.jsonl` (one file per New York trading day) and reconnects by itself after
an outage. Press **Ctrl+C** after the session: it rebuilds `fills_<day>.csv` and `trades_<day>.csv` next to the log
and prints the day summary (here for the synthetic sample session):

```text
day 2026-11-16 (New York): 4 trades closed
  net        +35.53 USD  (2 won, 2 lost; +2.87 R over 2 trades with a stop at entry)
  worst MAE  73.20 USD, trade 2
  no stop    3 trades, 2 min 48 s in total
```

`python -m blackbox rebuild --day YYYY-MM-DD` rebuilds any day again from its log, offline.
`--market` takes the provider and the market's API symbol, not the terminal's display name (see the runbook).

**What one trade row holds** (full list: [docs/data-schema.md](docs/data-schema.md)):

- result gross, fees, net, and the firm's own realized P&L next to it;
- MAE / MFE in USD, bps and R, with time and position size at the extreme;
- stop at entry and initial risk, the highest risk after adds and stop moves, size without a stop,
  seconds without a stop;
- adds and partial exits by order, exit reason (`STOP`, `TAKE`, `MANUAL`, `MANUAL_NO_STOP`, ...);
- `incomplete` when an outage or a restart hid part of the trade: flagged, never guessed.

A complete example on synthetic data (raw log, fills, trades, HTML report): [examples/](examples/README.md).

**Screens.** From source: `record --dashboard` (or `python -m blackbox dashboard` next to a running `record`) opens the
session screen on a local page. When `record` stops, and on `rebuild`, the day report is saved as `report_<day>.html`:
the day minute by minute, what happened after a daily limit, where your recorded days ended and every alert. One local
file, no key in it and no network.

**Alerts.** `record` runs them live: a console line, a Windows sound per level and the dashboard feed;
`alerts_<day>.jsonl` keeps every alert. The behavior patterns are ported from the
Quantower version (fast re-entry after
a loss, losing streak, no stop, size increase, state counter, session deadline). On top of them, habits on any side of
the day: a stop moved away from the entry, risk above your base and a pause after such a trade, giveback from the day's peak, bursts of entries or losses, re-entries on the same
side at worse prices, a warm-up window (off by default) and an entry on one account during a pause or after a limit
on another. Your own rules are daily limits (trades, losses, rule breaks), stop within N seconds, no adding to a loser and trading hours. Settings: `alerts.toml`, template
[alerts.example.toml](alerts.example.toml). `python -m blackbox alerts --replay --day YYYY-MM-DD` runs the same rules
over a recorded day.

The key stays on your machine and is never printed or logged: in the program it is encrypted with Windows DPAPI
for your Windows user (`%APPDATA%\TradeBlackbox`), from source it sits in `.env` (ignored by git). No server, no
telemetry. The output files contain your account ids: do not commit or share them as they are.

## Where it comes from

The author trades futures on prop-firm accounts and found that the bad days rarely came from bad entries. The first
version, two C# strategies for Quantower, has run in the author's own sessions since August 2026:
[docs/quantower.md](docs/quantower.md). The MyFundedPerps API made it possible to turn it into something other traders
can use: a key that cannot trade, a live account stream that does not depend on the terminal, and a sandbox.

The goal is a record of what the journal leaves out and a prompt at the moment a habit starts to repeat. It does not
suggest trades and does not promise better results. When a trader can see what each habit cost, a bad run becomes
something to work on rather than a reason to quit.

It is built together with Claude (Anthropic's AI assistant, through Claude Code): the author sets the rules and the
plan, reviews every change and runs it on the sandbox. The working rules are in [CLAUDE.md](CLAUDE.md).

## Roadmap

**Working now.** The Windows program: recording, live alerts, the day plan, the check-out and the day report. The website
with the demo, open to everyone; recording with a connected key on the server, a small beta with a limited
number of places.

**Now:** the author tests the released version; what the tests find is fixed in short releases.

**Next, a small beta of the website:** up to 20 traders with their own keys, a privacy and beta terms page, feedback
from the website. **Then, ready for many users:** alerts in Telegram through one shared bot, a download of your data,
"Delete everything", encrypted backups, and a beta with a wide circle of traders.

**After that:**

1. **Rules from a questionnaire.** A few questions about your trading give a suggested set of rules; you review
   and accept it.
2. **Daily review.** The result of trades that broke a rule against clean ones, history over all days.
3. **Behavior profile.** Patterns over weeks, personal thresholds, thresholds that follow the account's own risk rules
   from the API, and recommended rules from your own behavior, each accepted by you.
4. **AI coach** (opt-in). A weekly review on aggregates only, after the trader's consent. Not therapy.
5. **Account lockout** (opt-in). After a limit, the firm's lockout of the account, with a key of its own. Read-only stays
   the default, and the tool places no orders.

Stages and status: [docs/roadmap.md](docs/roadmap.md). What changed in each version: [CHANGELOG.md](CHANGELOG.md).

## Documentation

| Document | What's inside |
|---|---|
| [docs/guide.md](docs/guide.md) | User guide: ways to start, a trading day step by step, questions |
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

## Privacy

The output files contain your account ids. The included `.gitignore` excludes them (`*.csv`, `*.jsonl`, `.env`); strip
the ids before sharing a file. The screens number the accounts and show no ids.

## Disclaimer

Independent open-source project. Not affiliated with, endorsed by or supported by MyFundedPerps or Quantower.

This is a personal tool shared as-is. It is not financial advice and gives no guarantee that the numbers are correct for your platform or broker. Always check against your broker's statements.

## License

[MIT](LICENSE)
