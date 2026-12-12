# Trade Blackbox

[![CI](https://github.com/bsadiyev/trade-blackbox/actions/workflows/ci.yml/badge.svg)](https://github.com/bsadiyev/trade-blackbox/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/bsadiyev/trade-blackbox)](https://github.com/bsadiyev/trade-blackbox/releases/latest)

A flight recorder and behavior guard for discretionary traders on MyFundedPerps.

Broker journals tell you *what* you traded. They rarely tell you how much heat a trade took before it worked, whether the stop was actually there after you added size, or that you re-entered 20 seconds after a loss for the third time today. Trade Blackbox records that layer and speaks up while it is happening.

It never places, modifies or cancels orders. It reads, records and alerts.

![Session screen during a MyFundedPerps sandbox session: one large signal for a position left without a stop, with its timer, the account, the open position and the day's alerts and trades](docs/images/session-screen-sandbox.png)

*Session screen (v0.2.1) during a MyFundedPerps sandbox session, 2026-12-11: a position left without a stop for
1:20. Accounts are numbered; no ids on the page.*

**See it without installing:** the [live screen](https://bsadiyev.github.io/trade-blackbox/demo/)
in the middle of a synthetic session and the [day report](https://bsadiyev.github.io/trade-blackbox/demo/report.html)
written when it ended. Both pages come from the current code and the session in [examples/](examples/README.md);
a test fails if they drift from what the dashboard shows and `rebuild` writes.

**What works today (v0.2.5).** A Windows program: download the zip from
[Releases](https://github.com/bsadiyev/trade-blackbox/releases/latest), unzip, double-click `TradeBlackbox.exe`.
No Python, no install. Setup, recording, alert rules and reports happen on a local page in the browser.
It follows the account stream and prices, rebuilds every trade from fills (MAE / MFE in USD and R, risk at the
stop after adds, time without a stop) and warns while it happens: fast re-entry after a loss, a losing streak,
no stop, size added after the entry, your own daily limits. A day plan before the first entry can only tighten
your rules for the day; after the session you close the day and get a check-out with its facts, and the day report
shows the day minute by minute. Sound, the live dashboard and Telegram with your own bot.
Checked on MyFundedPerps sandbox sessions: the recorder and live alerts; the program on a PC without Python.
Checked in the beta that runs on this release: habits on the profit side and across accounts (size against your
base, giveback from the day's peak, bursts, same-side chains), the settings lock and Telegram.

## Why this exists

Trade Blackbox started as a personal tool. Its author trades futures on prop-firm accounts in Quantower
and found that the bad days rarely came from bad entries. They came from execution habits:
re-entering right after a loss, adding size without moving the stop, sitting in a position with no stop,
trading on after the plan for the day was done. A broker journal shows none of that while it happens,
and little of it afterwards.

So the two Quantower modules below were written for daily use, not as a demo: C# strategies running inside
the Quantower terminal. Since August 2026 the author trades only with them running, which keeps the journal
complete: every entry is in it, not a hand-picked sample.

The Python version in `python/` carries the same ideas to the MyFundedPerps API and develops them
into a service any trader can use, not only the author. It is being built together with Claude (Anthropic's AI
assistant, through Claude Code): the author sets the rules and the plan, reviews every change and runs it
on the sandbox; working rules for that collaboration are in [CLAUDE.md](CLAUDE.md).

## Why MyFundedPerps

In Quantower the tool is tied to one platform and one trader's setup. The MyFundedPerps API makes it possible
to turn it into something other traders can use:

- **Read-only keys.** The tool connects with a key that cannot trade, so it cannot place or cancel an order,
  not even by mistake. That makes it easier to trust with a funded account.
- **A live account stream.** Orders, fills and positions arrive as they happen, independent of the trading
  terminal. No platform plugin: it runs next to whatever you trade in.
- **Account rules in the API.** The remaining daily loss room and drawdown room are available per account,
  so alert thresholds can follow the account's own rules instead of numbers typed in by hand.
- **A sandbox with the same rules.** Every feature is tested on recorded sandbox sessions before it is used
  on a live account.

The goal is a service that helps traders keep their own rules: a record of what the platform's journal
leaves out, and a prompt at the moment a habit starts to repeat. It does not suggest trades and does not
promise better results. The decisions stay with the trader.

**Good for traders, good for the firm.** Most traders who fail an evaluation don't lack ideas. They repeat
one or two execution habits, often without noticing. When a trader can see what each habit cost and whether
it is fading week by week, a bad run becomes something to work on rather than a reason to quit. Over time
the same records show which patterns most often come before a breach, and that knowledge makes trader
education better.

## Who it's for

Discretionary traders on prop-firm accounts whose entries are fine, but who give back days or accounts
through how they execute.

- **See what the journal doesn't show.** How far each trade went against you and for you (MAE / MFE)
  in USD and in R, the real risk after adds and stop moves, how long a position had no stop.
- **Get a warning while it is happening.** Re-entry right after a loss, a losing streak,
  a position without a stop, size added after the entry, a limit you set yourself.
  A Windows sound, the dashboard and, with your own bot, Telegram.
- **Keep the rules you set when calm.** Tightening a rule applies at once; loosening it waits for the next
  trading day, so a limit cannot be lifted in the middle of a bad session. Every change is logged and shown
  in the day report.

## Status

| Part | Platform | State |
|---|---|---|
| `quantower/TradeLogger.cs` | Quantower (C#) | Working prototype, used on live futures sessions |
| `quantower/BehaviorAlerter.cs` | Quantower (C#) | Working prototype, used on live futures sessions |
| `python/` | MyFundedPerps API + WebSocket streams | **v0.2.5 released** (2026-12-12): the app page in tabs and a light / dark switch on every screen, on top of v0.2.4 (2026-12-12), the day chronology in the report, of v0.2.3 (2026-12-12), closing the day, the check-out and the day after a day of violations, of v0.2.2 (2026-12-12), the day plan, the risk zone and the break on schedule, of v0.2.1 (2026-12-11), the session screen with one large signal, the pause screen and a position size card, and of v0.2.0 (2026-12-10): recorder, dashboard and reports, behavior alerts and the trader's own rules under a settings lock, sound and Telegram, the app page and the Windows program `TradeBlackbox.exe`. Live alerts checked on the sandbox; the patterns beyond the loss branch and Telegram are checked during the beta. See [docs/roadmap.md](docs/roadmap.md) |

The Quantower modules are where the ideas were tested. The Python version carries them over to the MyFundedPerps API
and adds the dashboard, the trader's own rules, the settings lock, Telegram and the Windows program.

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

**Dashboard.** In the program: "Open the live dashboard" on the app page. From source: `record --dashboard` (or
`python -m blackbox dashboard` next to a running `record`). A local page
that follows the session: five figures on top (open risk at the stop, time without a stop, day result in R,
clean trades, trades against your limit), open positions as a tape in R, the alert feed and the trades with rule tags.
When `record` stops, and on `rebuild`, the day report is saved as `report_<day>.html`: the same figures, the day
minute by minute, what happened after a daily limit, where your recorded days ended, the trades table and every alert.
Local files only: no key, no network. Demo on a synthetic session:
[live screen](https://bsadiyev.github.io/trade-blackbox/demo/), [day report](https://bsadiyev.github.io/trade-blackbox/demo/report.html).

**Alerts.** `record` runs them live: a console line, a Windows sound per level and the dashboard feed;
`alerts_<day>.jsonl` keeps every alert. The behavior patterns are ported from BehaviorAlerter (fast re-entry after
a loss, losing streak, no stop, size increase, state counter, session deadline). Stage 7b adds habits on any side of
the day: risk above your base, giveback from the day's peak, bursts of entries or losses, re-entries on the same
side at worse prices, a warm-up window (off by default) and an entry on one account during a pause or after a limit
on another. A settings change that loosens a rule waits for the next trading day; one that tightens it applies at
once, and both are logged and shown in the report. Your own rules are daily limits,
stop within N seconds, no adding to a loser and trading hours. Settings: `alerts.toml`, template
[alerts.example.toml](alerts.example.toml). `python -m blackbox alerts --replay --day YYYY-MM-DD` runs the same rules
over a recorded day.

The key stays on your machine and is never printed or logged: in the program it is encrypted with Windows DPAPI
for your Windows user (`%APPDATA%\TradeBlackbox`), from source it sits in `.env` (ignored by git). No server, no
telemetry. The output files contain your account ids: do not commit or share them as they are.

## Documentation

| Document | What's inside |
|---|---|
| [docs/roadmap.md](docs/roadmap.md) | Stages and current status |
| [docs/architecture.md](docs/architecture.md) | Components and data flow |
| [docs/decisions.md](docs/decisions.md) | Decision log with reasons and alternatives |
| [docs/api-notes.md](docs/api-notes.md) | MyFundedPerps API facts: documented vs verified, open questions |
| [docs/data-schema.md](docs/data-schema.md) | Raw log format, trades and fills columns |
| [docs/testing.md](docs/testing.md) | Sandbox test scenario and fixtures policy |
| [docs/runbook.md](docs/runbook.md) | Setup and running on Windows |
| [CHANGELOG.md](CHANGELOG.md) | What changed, by date and version |

## TradeLogger

Passive trade journal. Listens to every fill on the account, groups fills into round trips (flat → flat) and writes one CSV row per round trip.

What it adds on top of a broker journal:

- **MAE / MFE** in ticks and USD, with timestamps and the position size at MAE. Measured from the average entry price, so `MAE >= |loss|` holds by construction.
- **Real risk, not planned risk.** Stop detected by trigger price; risk is size × quantity-weighted stop distance. Tracks the maximum risk over the life of the position and the **uncovered size** (contracts with no stop behind them) after adds.
- **Exit reason** by order id: `STOP`, `TAKE`, manual exit, manual exit with no stop.
- **Adds and partial exits** counted per order, not per fill.
- **Commission and net result** next to the broker's own numbers, so discrepancies are visible.
- **Data quality flags.** `incomplete` marks rows whose numbers cannot be fully trusted (`restart`, `no_ticks`); `sanity` runs self-checks such as `mae_lt_loss` or `mae_after_exit`.

Output files (weekly rotation by default): `trades_YYYY-Www.csv`, `fills_YYYY-Www.csv`, optional raw `events_YYYY-Www.csv`.

All file and order-collection work runs off the trading threads (background CSV writer, 1-second bracket scan), so the logger does not cause terminal lag at the moment a position closes.

![TradeLogger settings window in Quantower](docs/images/tradelogger-settings.png)

*Settings window in Quantower, v19 defaults.*

## BehaviorAlerter

Sound and text alerts for execution patterns that usually come before a bad day.

| Alert | Trigger | Level |
|---|---|---|
| A1 | New entry within N seconds after a losing trade | Pause |
| A2 | Losing streak; the streak number is audible (number of low beats) | Pause + countdown |
| A3 | Position without a stop (quiet for the first seconds, then on a schedule, sound from 60 s) | Violation |
| Size increase | Position grew after the entry window closed | Violation |
| A5b | Entry larger than base size right after a loss | Statistics only |
| State counter | Cumulative count of the four behavior events reached a threshold | Limit, once per session |
| Session deadline | N minutes from the session start (the first fill, or the day plan's start time) | Limit |

Design choices worth noting:

- Loss / scratch / win is decided in one place, by gross result in ticks per contract with a scratch band around zero.
- One user action is never read as two: duplicate fills are ignored, a reversal filled in several parts does not trigger A1, exits reported by fills are confirmed against the platform's position snapshot.
- Session P&L and drawdown from the intraday peak go to the log, not to the screen. A large always-visible P&L number pulls you into trading the number.
- Everything that can block (disk, sound, platform log, platform alerts) runs on one background queue.

Output: `behavior_YYYYMMDD.jsonl` (one JSON event per line), `state_YYYYMMDD.txt` (survives restarts), generated `.wav` files you can replace with your own.

![BehaviorAlerter settings window in Quantower](docs/images/behavioralerter-settings.png)

*Settings window in Quantower, captured on build 14. Build 15 drops the local time offset parameter: local time now follows the Windows time zone.*

## Building the Quantower modules

1. Visual Studio 2022 or later, new **Class Library** project.
2. Target framework must match your Quantower build (recent versions run on .NET 10: `net10.0-windows`).
3. Add a reference to `TradingPlatform.BusinessLayer.dll` from your Quantower installation and set **Copy Local = false**.
4. Add `TradeLogger.cs` and/or `BehaviorAlerter.cs`, build.
5. Put the built DLL into Quantower's `Settings\Scripts\Strategies` folder (or set it as the build output path) and restart Quantower. The modules appear under **Strategies**.

Code comments and on-screen messages are in Russian. Parameter names and the CSV / JSONL schemas are in English.

## Privacy

The logs contain your account name or id: the Quantower `account` column and platform log, and every Python output file. Do not commit them: the included `.gitignore` excludes `*.csv`, `*.jsonl`, state files and `.env`. Strip account identifiers before sharing screenshots.

## Roadmap

Python service for [MyFundedPerps](https://myfundedperpetuals.com) using the public REST API and WebSocket streams. Detailed stages and status: [docs/roadmap.md](docs/roadmap.md).

1. **Ingest** (v0.1.0, done). Account stream (fills, orders, positions) plus market data ticks, written to an append-only raw event log. Sequence numbers, resume and REST backfill cover disconnects. Account risk snapshots come from REST.
2. **Recorder** (v0.1.0, done). Trades and fills tables are recomputed from the raw log, so every metric can be rebuilt and tested by replay. MAE / MFE in USD and R.
3. **Behavior guard** (v0.2.0, released 2026-12-10; v0.2.1 with the session screen, 2026-12-11; v0.2.2 with the day plan, 2026-12-12; v0.2.3 with closing the day and the check-out, 2026-12-12; v0.2.4 with the day chronology, 2026-12-12; v0.2.5 with the app page in tabs, 2026-12-12). The same rules as BehaviorAlerter plus the trader's own rules, as sound, a dashboard feed and Telegram. Habits on the profit side of the day and across accounts, and settings that loosen only from the next trading day. One Windows program with setup in the browser. Next: a beta with a few traders on this release to work out the bugs and the interface, fixes as 0.2.x.
4. **Hosted version** (right after the beta). Connect a read-only key on a website and set the rules in the browser: nothing to install, recording around the clock. The Windows program stays for those who keep the key on their own PC.
5. **Daily review** (v0.3). Optional check-in and check-out, rules kept, the result of trades that broke a rule against clean ones, history over all days. A process mode with the state in place of the day result, a pause screen, days closed on a small loss as the main measure, no streak counters.
6. **Behavior profile** (v0.4). Patterns over weeks, personal thresholds and thresholds from the account's own risk rules, a weekly goal.
7. **AI coach** (v0.5, opt-in). Weekly review and conversation on aggregates only, after the trader's consent. Not therapy.
8. **Later.** Other platforms and firms.

Read-only keys only. The service never needs trading permissions.

## Disclaimer

Independent open-source project. Not affiliated with, endorsed by or supported by MyFundedPerps or Quantower.

This is a personal tool shared as-is. It is not financial advice and gives no guarantee that the numbers are correct for your platform or broker. Always check against your broker's statements.

## License

[MIT](LICENSE)
