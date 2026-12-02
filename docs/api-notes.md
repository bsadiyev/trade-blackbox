# MyFundedPerps API notes

Status of each fact:
- `doc` — read in the official docs (date in the section header). Not yet seen in real frames.
- `sandbox` — confirmed in recorded sandbox frames (fixture name given).
- `live` — confirmed on a live account.

The API is in beta; endpoints may change. When docs and frames disagree, frames win — record it here.

Sources: <https://docs.myfundedperpetuals.com> (index: `/llms.txt`, spec: `/openapi.yaml`).

## Hosts and keys — doc, 2026-11-24

| What | Live | Sandbox |
|---|---|---|
| REST | `https://developers.myfundedperpetuals.com/v1` | `https://sandbox.myfundedperpetuals.com/v1` (`/v1` confirmed, sandbox 2026-11-30) |
| Account stream | `wss://account-stream.myfundedperpetuals.com/v1/stream` | `wss://account-stream.myfundedperpetuals.com/v1/sandbox/stream` |
| Market data | `wss://api-stream.myfundedperpetuals.com/v1/market-data` | same feed as live |

- Key prefixes: `fp_live_` (live only), `fp_test_` (sandbox only). Wrong host → `401`.
- Created in Settings → API Keys: environment, access level (read-only or **Read And Trade**),
  account boundary (all accounts or one). Shown once; only a hash is stored. Up to 5 active keys per environment.
- Test keys require a challenge purchase in the last 90 days (or temporary access).
  Lapsed sandbox → `403 sandbox_access_expired`, stream close code `4001`.
- Sandbox: same engine, endpoints, order types, rate limits and rules as live, real market data.
  $100,000 simulated balance per sandbox account, up to 10 accounts per lifetime. Sandbox accounts can breach.

## Account stream — doc, 2026-11-24

- Auth: `Authorization: Bearer <key>` on the upgrade request. Read-only keys work.
- No subscribe message. Sequence: `hello` (`stream_id`, `environment`, heartbeat interval, `resumed`)
  → one `snapshot` per account (account, working orders, open positions, `latest_fill` = `{id, settled_at}` or null,
  `reason`: `added` / `resync`) → `snapshot_end` → events.
- Events (`type` / `event`):
  - `order`: `created`, `edited`, `triggered`, `partially_filled`, `filled`, `canceled`, `rejected`, `expired`
  - `fill` (no `event`)
  - `position`: `opened`, `changed`, `closed` (`closed` carries `close_reason`)
  - `account`: `updated` (`account`, `locked_out`, `changes`), `removed`
  - `price_alert`: `triggered`
- Every event: `seq`, `time` (epoch ms). Account/order/fill/position events: `account_id`.
- Fill fields: `id`, `order_id`, `client_order_id`, `price`, `size`, `notional`, `fee`, `realized_pnl`, `time`,
  `position_side_after` (`long`/`short`/`flat`), `position_size_after`, `side`, `order_type`, `market_id`, `symbol`.
- Bracket orders: `parent_order_id`, `bracket_role` (`take_profit` / `stop_loss`), `take_profit_order_id`, `stop_loss_order_id`.
  Canceled: `cancel_reason`. Rejected: `reject_reason`, `reject_rule_id`.
- The stream does **not** carry equity or rule room — those come from `GET /v1/accounts/{id}`.
- `seq` starts at 1, +1 per snapshot and event frame. `hello`, `heartbeat`, `pong`, `notice`, `error` have no `seq`.
- Resume: `?resume=<stream_id>&last_seq=<seq>&since=<time>`. Same stream held ~60 s (`resumed: true`, no snapshot).
  Otherwise new stream: replace state with snapshots, replayed events flagged `"replay": true`, window ~100 s,
  `snapshot_end.replay.complete` and `incomplete_accounts`.
- Liveness: `heartbeat` every 15 s, WS ping every 20 s. Client treats 45 s without frames as dead.
  Server closes after 60 s of client silence. Optional client ping: `{"op":"ping","id":1}`.
- Close codes: `1012` restart (reconnect now), `1011` snapshot failed (backoff), `4001` key revoked / sandbox lapsed
  (do not retry), `4008` client too slow (reconnect for snapshot), `4013` at capacity (backoff + jitter).
- Limits: up to 8 sockets per key; `accounts_truncated` notice if a key reaches too many accounts.

## Market data — doc, 2026-11-24

- ~~No authentication.~~ **Superseded 2026-12-03:** the socket now requires an API key,
  see "Market data authentication" below.
- Subscribe: `{"op":"sub","id":1,"channel":"ticks","payload":{"symbols":["BTCUSDT"],"providers":["binance"]}}`,
  unsubscribe `{"op":"unsub","id":1}`.
- Channels: `ticks` (`provider`, `symbol`, `kind` = `mark`/`mid`/`last`, `price`, `time`, `receivedAt`),
  `books` (full snapshot each time, ≤ 1 per 150 ms), `trades`, `candles` (`1s`…`1M`), `marketStats`, `status`.
- Prices and sizes are decimal **strings**; times are epoch ms.
- Limits: 256 subscriptions/connection, 32 symbols and 6 providers per subscription,
  30 connection admissions per minute per source. Enable `permessage-deflate`.
  Server pings every 30 s; closes after 75 s without inbound frames or pongs.

## Market data authentication — doc and sandbox, 2026-12-03

Source: `/market-streaming.md` and `/authentication.md`, read 2026-12-03.

- **doc:** every connection must send an API key as `Authorization: Bearer <key>` on the upgrade request.
  The key is a regular trading API key (`fp_live_` or `fp_test_`), read-only or read-and-trade; a dedicated
  read-only key is recommended. Affiliate keys and CLI/MCP sessions are refused. No separate market data token.
- **doc:** URL unchanged (`wss://api-stream.myfundedperpetuals.com/v1/market-data`), one feed for live and sandbox.
- **doc:** the requirement took effect on **2026-12-01 17:00 UTC** (announced by a developer notice email).
  Before that, connections without a key or without compression still worked. Upgrade response headers
  `X-Developer-Feed-Auth` (`authenticated` / `unverified` / error code) and `X-Developer-Feed-Enforce-At`
  reported readiness during the transition.
- **doc:** a refused upgrade returns `{"error": {"code", "message"}}`. HTTP `401` codes: `api_key_required`,
  `invalid_api_key` (missing, revoked or unknown key; a sandbox key also needs current sandbox access).
  An open connection that loses compliance is closed with `4001` (`invalid_api_key`) or `4002` (`api_key_required`).
  Do not reconnect in a loop on `400` or `401`.
- **sandbox (probe 2026-12-02 19:40 UTC, no key sent):** `401 Unauthorized`, `Content-Type: application/json`,
  `www-authenticate: Bearer realm="MyFundedPerps API"`, `cache-control: no-store`, served via CloudFront.
  Body: `{"error":{"code":"api_key_required","message":"Send an API key as a Bearer token in the Authorization
  header. Create one in API Key Settings; a read-only key is enough."}}`. No `X-Developer-Feed-*` headers on the refusal.
- **sandbox (run 2026-12-02 19:46 UTC, `fp_test_` read-only key in `Authorization`):** upgrade accepted (`101`).
  Response headers: `x-developer-feed-auth: authenticated`, `x-developer-feed-enforce-at: 2026-12-01T17:00:00Z`,
  `sec-websocket-extensions: permessage-deflate; server_no_context_takeover; client_no_context_takeover`.
  A 25 s `record --market binance:BTCUSDT` run got `sub_ok`, `snapshot_end` and 24 `events` frames
  (all `tick` / `kind = mark`); frame shapes unchanged from 2026-11-30. The key was not in the log.
- **Discrepancy:** the 2026-11-24 doc reading and the 2026-11-30 sandbox runs (connected without a key) are
  outdated. The recorder's "never send the key to the market data socket" rule (`CLAUDE.md`) no longer matches
  the API. Rule changed 2026-12-03: the recorder sends the same read-only key (D22).

## Markets, Composite and NAS100 — doc and sandbox, 2026-12-03

Sources: `/market-streaming.md`, `/guides/trading-guide.md`, `/guides/challenges-and-rules.md`,
`/guides/tradable-assets.md`, `/guides/commissions-and-fees.md`, `/api-reference/markets/list-tradable-markets.md`.

- **doc:** providers: `hyperliquid`, `binance`, `bybit`, `composite`, `veranta`, `ostium`, `lighter`, `fpx`, `synthetic`;
  `lighter` and `fpx` no longer publish (the OpenAPI `Market.provider` enum still lists them).
  Subscribe with the market's `coin`, not the display name. "NAS100 uses `composite` (`XYZ100`) by default."
- **sandbox:** `GET /v1/markets` → `{"data": [...]}`, 110 markets, providers `binance`, `composite`, `hyperliquid`,
  `veranta`. With `?venues=all`: 225 markets, plus `bybit` and `ostium`. Market fields: `market_id`
  (`<provider>|<coin>`), `provider`, `symbol`, `coin`, `default_venue`, `max_leverage`, `min_notional`, `min_size`,
  `size_decimals`, `size_step`, `tick_size`, `contract_size`.
- **sandbox:** the web terminal's **NAS100-USD / Composite** is `market_id = composite|XYZ100`, `provider = composite`,
  `coin = symbol = XYZ100`, `default_venue = true`. The alternative venue is `hyperliquid|xyz:XYZ100`
  (`coin = xyz:XYZ100`, `symbol = XYZ100`). Neither the API nor the frames use the name `NAS100`.
  → `record --market composite:XYZ100`.
- **sandbox (run 2026-12-02 19:55 UTC, 40 s, `composite:XYZ100`):** `sub_ok` with
  `sub = ticks {"symbols":["XYZ100"],"providers":["composite"]}`, `snapshot_end`, then 535 `events` frames
  (1–2 events each), 545 ticks. Every tick: `type = tick`, `provider = composite`, `symbol = XYZ100`,
  `kind = mark`, `price` (string), `time` (int ms), `receivedAt` (ISO string). No `mid` or `last`.
  Median 71 ms between ticks (max 301 ms): about 13 ticks/s, roughly 47 000 log lines per hour.
- **doc, valuation:** loss rules and profit target value positions at the order book midpoint
  "On Binance, Bybit, and Hyperliquid markets"; **Composite is not named** there. For triggers the trading guide
  says Veranta, Ostium and Composite markets follow "the market's mid (mark) price", which suggests that on
  Composite `mark` is the mid. Not stated for loss rules (question 10).
- **doc, Composite:** a consolidated 24/7 order book for NAS100, built from Hyperliquid, Binance and Bybit.
  Market orders walk the order book. NAS100 can be switched to Hyperliquid in the terminal's Venue picker.
- **doc, hours:** NAS100 is priced from Composite "all around the clock". The weekend auto-close does not apply to
  24/7 markets, NAS100 included. Session tables exist only for FX, US30 and SP500 on Ostium. No NAS100 holiday,
  maintenance or closed hours are stated. Index chart days run 18:00–17:00 New York (chart grouping only).
- **doc, fees:** indices commission 0.0025% per fill; swap 0.015% per day, charged hourly at 1/24.
  `max_leverage = 12` for `composite|XYZ100` (sandbox `GET /v1/markets`).

## REST — doc, 2026-11-24

- `GET /v1/accounts`, `GET /v1/accounts/{id}`: account fields and `risk` snapshot marked from book mids:
  `equity`, `unrealized_pnl`, `daily_loss_floor`, `max_drawdown_floor`, `daily_loss_room`, `max_drawdown_room`,
  `remaining_profit`, `remaining_profit_equity`, `marks_complete`, `missing_markets`,
  `requirements` (`daily_loss_pct`, `max_drawdown_pct`, `profit_target_pct`, `consistency_pct`, `minimum_trading_days`).
  No reset-time field, no environment flag.
- `GET /v1/fills?account_id=…&limit≤100&cursor=…`: newest settlement first, cursor pagination
  (`has_more`, `next_cursor`). Items are **Order objects** with `status = filled`
  (`fill_price`, `filled_size`, `fee`, `realized_pnl`, `position_side_after`, `position_size_after`, …).
- Position object: `id`, `side`, `size`, `entry_price`, `exit_price`, `opened_at`, `closed_at`, `realized_pnl`,
  `fees`, `funding`, `close_reason` (`user`, `take_profit`, `stop_loss`, `liquidation`, `reversal`, `system`).
  Per-trade realized P&L, fees and funding are said to come from closed positions.

## Rules and fees — doc, 2026-11-24

- Daily loss: measured from start-of-day equity at **midnight America/New_York** (04:00 UTC in EDT, 05:00 UTC in EST).
- Max drawdown: **static** floor (starting balance minus allowance), not trailing.
- Loss rules use equity including open P&L, checked whenever the valuation price moves.
  Binance, Bybit, Hyperliquid positions valued at the **order book midpoint**.
- Commission per fill on notional, both directions; crypto 0.03%.
- Swap: hourly charge (crypto 0.03% per day / 24) on size held at each hourly boundary, applied before settlement.
  Venue funding rates do not change the balance.
- Built-in journal: R = net P&L / initial risk from the stop attached at entry; moving the stop does not change it.
  No MAE/MFE. Calendar groups trades by New York trading day.

## Seen in sandbox — 2026-11-30

Short runs (`record --market binance:BTCUSDT`, ~20 s) on two sandbox accounts with no orders,
positions or fills yet. Field names and types only; values are not kept here.
No fixture yet: the first one comes from the stage 1 scenario log.
Where these differ from the doc sections above, these win.

- **Account stream**
  - `hello`: `type`, `stream_id`, `environment`, `resumed`, `heartbeat_interval_ms` (int), `server_time` (int).
  - `snapshot`: `type`, `seq`, `account_id`, `account`, `orders`, `positions`, `latest_fill` (null when no fills).
    On a fresh connect there is **no `reason`** and **no `time`**.
    `account`: `id`, `name`, `display_name`, `account_number`, `stage`, `status`, `locked_out`,
    `balance`, `starting_balance`, `created_at`. Numbers are JSON numbers, not strings.
    `created_at` is a float in epoch **milliseconds**.
  - `snapshot_end`: `type`, `seq`, `time`, `accounts` (count). No `replay` on a fresh connect.
  - `heartbeat`: `type`, `time`, `upstream_connected` (bool). No `seq`.
  - Not seen yet: order, fill, position events; non-empty `orders`, `positions`, `latest_fill`.
- **REST**
  - `GET /v1/accounts` → `{"data": [...]}` (not `items`). Items: `id`, `name`, `display_name`, `account_number`,
    `stage`, `status`, `balance`, `starting_balance`, `created_at`, `costs` (`paid`/`refunded`/`net` ×
    `cash`/`store_credit`/`total`), `payouts_received` (`cash`, `store_credit`, `total`, `count`).
    **No `risk` object in the list**: the documented risk snapshot is expected only on `GET /v1/accounts/{id}`.
  - `GET /v1/fills?account_id=…&limit=100` → `{"data": [...], "has_more": bool}`; with no fills `data` is empty
    and there is no `next_cursor`.
- **Market data**
  - Subscribe ack: `{"op": "sub_ok", "id", "sub", "snapshotBoundary"}`, then `{"op": "snapshot_end", "id"}`.
  - Ticks come wrapped: `{"op": "events", "sub", "events": [...]}`; each event has `type` (`tick`), `provider`,
    `symbol`, `kind`, `price` (string), `time` (int ms), `receivedAt` (**ISO 8601 string**, not epoch ms).
  - Binance BTCUSDT: only `kind = mark` in ~20 s. No `mid` seen (see question 8).

## Open questions

1. ~~Sandbox REST path~~ — closed 2026-11-30: `https://sandbox.myfundedperpetuals.com/v1` answers `200`.
2. Stream fill `id` vs REST `GET /v1/fills` items (Order objects): which id matches for backfill
   (`id`, `partial_of_order_id`, `partial_fill_root_order_id`)?
   2026-11-30: still open, the sandbox accounts had no fills yet. The scenario plus a recorder restart
   (start-up `GET /v1/fills`) answers it.
3. Does the stream fill `fee` include swap charges, or do swaps appear only on positions / account balance?
4. Position `funding` vs "venue funding does not change balance": what does `funding` contain — the swap fee?
5. Units of `opened_at` / `closed_at` on positions (ms like the rest?).
6. How a stop attached at entry appears: separate `order` events with `bracket_role = stop_loss`, and when
   (before or after the entry fill)?
7. Partial close by the user: which `close_reason` and `order_type` appear on the reducing fill?
8. Which `ticks.kind` values are actually emitted for each provider (is `mid` always present)?
   2026-11-30: Binance gave only `mark` in a ~20 s run. If `mid` never comes on `ticks`, excursions on mid (D5)
   need the `books` channel or another source. To be checked on the scenario log.
9. ~~Market data key~~ — closed 2026-12-03: the same read-only key (D22); the sandbox `fp_test_` key is accepted
   and the upgrade answers `x-developer-feed-auth: authenticated` (sandbox run 2026-12-02 UTC).
10. At what price are Composite positions (`composite|XYZ100`) valued for the loss rules: the Composite book mid,
    or the `mark` that `ticks` sends? The docs name only Binance, Bybit and Hyperliquid for "order book midpoint".
    2026-12-03: Composite `ticks` sent only `kind = mark` in a 40 s run. Check on the scenario log:
    compare `risk.equity` from `GET /v1/accounts/{id}` with the position valued at the recorded `mark`; or ask support.
