# Roadmap

Status values: `done`, `in progress`, `next`, `planned`.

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

| Stage | What | Who | Status |
|---|---|---|---|
| 5. Dashboard | Live local page (`dashboard`, `record --dashboard`), `report_<day>.html` from `rebuild`, demo page on synthetic data for GitHub Pages (D29) | Claude; owner enables Pages | done (2026-12-08): PR #18; demo at https://bsadiyev.github.io/trade-blackbox/demo/ |
| 6. Alert engine | Rules on the rebuild model, `alerts_<day>.jsonl`, `alerts --replay`, settings in `alerts.toml`; loss / scratch / win in R (D30) | Claude | next |
| 7. Live alerts | Engine inside `record`, console lines, Windows sound, alert feed in the dashboard | Claude builds, owner tests | planned |
| 8. Telegram | Bot API via `httpx`; token and chat id in `.env`, masked | Claude builds, owner creates the bot | planned |
| 9. Release | Sandbox scenario for alerts, simpler install for other traders, tag `v0.2.0` | Claude + owner | planned |

GitHub Pages serves the `docs/` folder of `main`: the demo is `docs/demo/index.html`, and the site root
(`docs/index.html`) redirects to it.

**Next step (2026-12-08).** Stage 6: alert engine.

## v0.3 — Rules-aware thresholds

Thresholds derived from the account's own rules instead of fixed numbers:
`risk.daily_loss_room`, `risk.max_drawdown_room`, `requirements.*` from `GET /v1/accounts/{id}`
and the effective trading policy. Risk expressed as a share of the remaining daily room.

## Later — Hosted bot

A Telegram bot other traders can connect with a read-only key, without installing anything.
Keys stored encrypted. Not started; depends on v0.1–v0.3 proving useful.
