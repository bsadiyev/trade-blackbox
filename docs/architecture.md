# Architecture

## Overview

One Python process on the trader's machine. Read-only.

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
                                                 └──► report_<day>.html
                                                 │
                                            dashboard (v0.2) ──► browser, 127.0.0.1 only
                                            behavior guard (v0.2) ──► sound, Telegram
```

## Components

### ingest (v0.1, stage 1 and 3)
- Opens the account stream with the API key (`Authorization: Bearer`).
  Server speaks first: `hello` → one `snapshot` per account → `snapshot_end` → events.
- Tracks `seq` and the `time` of the last sequenced frame. On disconnect it reconnects with
  `resume`, `last_seq`, `since`; close codes decide between reconnecting at once, backing off,
  a new stream or stopping (stage 1, `account_stream.py`). A dead link is detected by the
  `websockets` keepalive ping and a 45 s watchdog (no frame at all: close and resume, stage 3).
  Network errors retry within 5 s, so a short outage can still resume; server refusals back off up to 30 s.
- At start-up reads `GET /v1/accounts` and the first page of `GET /v1/fills` per account into the log.
- Reads account risk snapshots, `GET /v1/accounts/{id}`, into the log (stage 3, `risk_poll.py`, D25):
  after each `snapshot_end`, ~1 s after a `position` event, every 15 s while a position is open;
  ≥ 6 s apart per account, ≤ 20 per minute, paused on `429` for `Retry-After`. It watches account frames
  through a read-only callback and never parses the responses.
- Opens the market data socket with the same key (`Authorization: Bearer`, required since 2026-12-01, D22)
  and subscribes to `ticks`. A refused key stops only this socket; recording goes on. Stage 1: the markets given with
  `record --market` (D19). Later: only symbols with an open position, unsubscribing when flat.
- After every new stream (start-up, or a gap the server could not replay) reads the first page of
  `GET /v1/fills` per account again, so fills missed during an outage reach the log (stage 3, D26).
  `rebuild` uses them to close trades flagged `gap`.
- Writes every frame, as received, to the raw log with a local receive timestamp and its source.

### raw log
- `events_<trading-day>.jsonl`, one JSON object per line, append-only, flushed per line.
- Trading day = midnight `America/New_York` (the firm's daily loss reset).
- Never edited, never committed. Format: `docs/data-schema.md`.

### recorder (v0.1, stage 2, `rebuild.py`)
- Pure function: raw log in → fills and trades tables out. Same input, same output. No key, no network.
- Rebuilds positions flat-to-flat from fills: the position before each fill is derived from the fill itself
  (`position_side_after`, `position_size_after`, `side`, `size`), so no state is needed to classify it.
- Frames with the same server `time` are one action (a batch: fill, order, brackets, position, balance).
  Stops and risk are evaluated at the end of each batch, so a stop resized after an add is never seen
  half-way. All times are the server's (D24).
- Stops: working `reduce_only` stop orders on the closing side, bracket or not; several stops are counted
  farthest first (conservative). They give the stop at entry, risk after adds and stop moves, uncovered size
  and time without a stop.
- Extremes for MAE/MFE come from `mark` ticks while the position is open **and** from fill prices (D23).
- Flags rows it cannot fully trust (`incomplete`) and runs self-checks (`sanity`).
- `summary.py` prints a short day summary from the trades rows: trades closed and open, net result and R,
  worst MAE, time without a stop, flagged rows. Shown by `rebuild` and when `record` stops (D28).
- `anonymize.py` turns a sandbox log into a test fixture under the same policy (`docs/testing.md`).

### dashboard (v0.2, stage 5, `view.py`, `dashboard.py`, `web/dashboard.html`)
- `view.py` builds one JSON-ready day view from the raw log with the same `rebuild` code and `trade_row` values
  as the CSV: per-account summary, trades, open positions (mark, unrealized, stop, risk, time without a stop now),
  recorder and stream state. Accounts are numbered; no account, order or fill ids (D29).
- `rebuild` embeds the view into `report_<day>.html`, a self-contained page.
- `dashboard` serves the same page on 127.0.0.1 and answers `api/view`; it tails the day's raw log (only new lines
  are parsed) and follows New York midnight. `record --dashboard` runs it in a thread beside the recorder.
  The page polls every 2 s and makes no other requests.

### behavior guard (v0.2)
- Consumes the same event flow live. Alerts only; never blocks, closes or cancels.

## Pricing policy for excursions

- All venues: the `mark` price from the `ticks` channel (D23, supersedes D5). The channel sends no `mid`
  (api-notes, question 8). The column `price_source` states the source (`mark`).
- Fill prices always feed the extremes, so `MAE >= |loss|` holds by construction (MAE from average entry).

## Runtime

- Python 3.12+, `asyncio`, `websockets` for both sockets, `httpx` for REST.
- Configuration from environment / `.env` (`python/src/blackbox/config.py`).
- Data directory default: `Documents/TradeBlackbox` in the user's home; override with `FP_DATA_DIR`.
