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
- The stream does **not** carry equity or rule room — those come from `GET /v1/accounts/{id}`. The loss limits
  themselves were seen in a snapshot later: "account limits on the stream", 2026-12-19.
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

## REST: risk snapshot, positions, quote, request budgets — doc, 2026-12-06

Sources: `/errors-and-rate-limits.md`, `/api-reference/accounts/get-a-challenge-account.md`,
`/api-reference/positions/list-open-positions.md`, `/api-reference/positions/get-a-position.md`,
`/api-reference/markets/get-an-execution-quote.md`, read 2026-12-06. Nothing here is seen in frames yet.

- **`GET /v1/accounts/{account_id}`**: identity, realized balance and "a fresh risk snapshot marked from
  authoritative book mids". `risk` (`AccountRisk`), all fields required:
  `observed_at` (server time, ms), `marks_complete` (true only when every open position had a fresh mark),
  `missing_markets`, `equity` (balance + unrealized P&L), `unrealized_pnl`, `margin_used`, `available_balance`,
  `gross_exposure` (mark-valued open notional), `daily_loss_floor`, `max_drawdown_floor`,
  `daily_loss_room` (equity − daily floor), `max_drawdown_room` (equity − drawdown floor), `remaining_profit`
  (realized only), `remaining_profit_equity` (with unrealized; the evaluation passes at zero), `requirements`
  (`daily_loss_pct`, `max_drawdown_pct`, `profit_target_pct`, `consistency_pct`, `minimum_trading_days`).
  Equity, unrealized P&L, exposure, floors and rooms are **null when marks are incomplete**.
  New against the 2026-11-24 reading: `observed_at`, `margin_used`, `available_balance`, `gross_exposure`.
- **`GET /v1/positions?account_id=…`**: open positions (complete bounded set, `{"data": [...]}`);
  `status=closed` adds cursor pagination (`limit` ≤ 100, default 50, `has_more`, `next_cursor`).
  **`GET /v1/positions/{position_id}`**: one open or closed position, `{"data": Position}`.
- **`GET /v1/markets/{market_id}/quote`** (pipe URL-encoded): `bid`, `ask`, `mid` ("real book midpoint") and
  `time` from "a fresh authoritative execution book". With `side` and `size` it also estimates the fill;
  on Binance, Bybit, Hyperliquid and **Composite** it walks the book up to a slippage cap from the midpoint.
  Sized quotes report `reference_kind` = `venue_mark` or `book_mid`. Read-only, but it costs one `GET`.
- **Request budgets.** About 300 requests/min per source IP per host (live and sandbox count separately).
  On top of that, a per-key `GET` limit on `/v1/*`: **60/min live (`fp_live_`), 30/min sandbox (`fp_test_`)**.
  Order and close requests do not count against it (irrelevant here: the tool sends none).
  Over the limit: `429` `rate_limited`, `Retry-After: 60`, `X-RateLimit-Scope: api_key`, `X-RateLimit-Limit`.
  Responses do not show the remaining budget: pace below the limit and wait `Retry-After` after a `429`.
  The docs ask not to poll account, position, order, fill and quote endpoints every second: use the account stream.
- **Hourly limit — doc, 2026-12-27** (`/errors-and-rate-limits.md`; the firm announced the new numbers the same day).
  On top of the per-minute burst, which stays: **600 `GET` per rolling hour live, 300 sandbox**, shared by all default
  keys of the user, live and sandbox apart. `GET /v1/markets` does not count, orders and closes do not either. Keys with
  a custom limit and partner keys have their own. Over the limit: `429` with `Retry-After` and `X-RateLimit-Limit` 600
  or 300. Asking again while the hour is full makes the wait longer: 1, then 5, then 15 minutes, for all keys together.
- **Before: doc, 2026-12-13.** 120 live and 60 sandbox, announced by the firm as enforced since 2026-12-10 05:00 UTC.
  A response carrying `X-RateLimit-Warning` was above the limit in the warning period. Neither that header nor a `429`
  has been recorded yet.
- **Sandbox, 2026-12-11:** 69 `GET` in one rolling hour, all answered `200`, after the enforcement date. Why none
  was refused is not known; do not rely on it.
- Consequence for the recorder: no periodic `GET`; its own count stays below the hourly limit (D60). Its snapshots still
  stop at 40 `GET` an hour on the sandbox and 80 live, two thirds of the limits before 2026-12-27.

## Partners, third parties and key access — doc, 2026-12-13

Sources: the firm's Terms (`https://myfundedperpetuals.com/terms`, last updated 2026-12-08), `/authentication.md`,
`/errors-and-rate-limits.md`, `/settings/api-keys.md`. Not legal advice; the text of the Terms decides.

- **Keys and third parties.** Sharing API keys is prohibited, except using one's own key with an "Approved API
  Partner": a platform the firm has approved in writing through its partner program. Commercial use of the service
  and use of the firm's trademarks need prior written consent. No clause on redistributing market data was found.
- **Partner key.** Issued on request to platforms that call the live API for many traders. Sent as
  `X-MFP-Partner-Key` beside the trader's own `Authorization`; grants no access by itself. Requests with it bypass the
  per-IP limit and count against the partner's budget, for most partners also a budget per trader. Ignored on the
  sandbox. Budgets, the way to apply and its role on the WebSockets are not documented.
- **Access level of a key.** Read Only or Read And Trade, chosen at creation. No endpoint or header tells it; the docs
  name only the `403` a read-only key gets on a trading request, which this tool never sends.
- **Revocation** blocks new requests at once; open streams stop within about a minute.
- Connections, as documented on 2026-12-13: market data 5 per key and 512 per address; account stream 8 per key and
  about a thousand per address.

## Trader Lockout — doc, 2026-12-24

From `/openapi.yaml`, `settings/trading.md` and `account-streaming.md`. What recorded frames show of it is in the next
section.

- `GET /v1/trader-lockout` → `data[]`: `account_id`, `name`, `trader_lockout` (`id`, `started_at`, `expires_at` in
  epoch ms, or null). Read scope is enough.
- `POST /v1/trader-lockout` needs trade scope. Exactly one of `account_ids` and `all_accounts: true`; exactly one of
  `duration` (`15m`, `30m`, `1h`, `2h`, `4h`, `8h`, `12h`, `24h`, `next_midnight_et`) and `expires_at` (at most 90 days
  away); `acknowledged: true` is required. The website offers the same choices.
- It cannot be ended or shortened, by the user or by support; a later request can only extend it. Asking for less than
  what is running → `409`, `trader_lockout_ends_later`.
- While it runs, new orders, edits, cancels, manual closes and exit-order changes are refused: `422`,
  `account_trader_lockout_active`, with `error.details.expires_at`. Orders accepted before stay and can fill, stops,
  targets and resting entries alike.
- `close_trades_first` (default `false`; the website closes by default): cancels the working orders, closes the
  positions at market and locks only once every account is flat, within about 70 s. If not all could be closed: `409`,
  `trader_lockout_not_locked`; nothing is locked, and what was closed stays closed. After `409`,
  `trader_lockout_outcome_unknown`, read the lockout, the positions and the orders before another try.
- Rate limit per user: 5 at once, refilling at 10 an hour, refused requests included; with `close_trades_first` one at
  once, refilling at 4 an hour.
- Account stream: `account` / `updated` when it starts and when it ends, with `locked_out` and
  `trader_lockout.expires_at` (null when unlocked). `trader_lockout_until` may stay after the end: `locked_out` is the
  current state.
- It is no breach and changes neither the status of an evaluation nor payouts; the inactivity clocks keep running.

## Seen in sandbox — Trader Lockout, 2026-12-26

Seven lockouts of 15 minutes, turned on by hand on the firm's website for one evaluation account and recorded with a
read-only key, six between 08:05 and 10:06 UTC and one at 14:12 UTC. No fixture. Where these differ from the doc section
above, these win.

- **Start**: `account` / `updated`, `changes` = `locked_out`, `trader_lockout`, `trader_lockout_until`. `locked_out` is
  `true`, `trader_lockout` is `{"expires_at": …}` with no other field, and `trader_lockout_until` holds the same time
  (floats, epoch ms). So the end is known from the first frame.
- **End**: the same event comes by itself 10 to 11 ms after `expires_at`, seven times of seven, with `changes` =
  `locked_out`, `trader_lockout`. `locked_out` is `false`, the whole `trader_lockout` is `null`, not only its
  `expires_at`, and `trader_lockout_until` keeps the past time, also in later frames. An account that was never locked
  has `trader_lockout: null` and no `trader_lockout_until`.
- **At connect**: the snapshot of an account that is locked already says so in its `account`: `locked_out: true`,
  `trader_lockout.expires_at` and `trader_lockout_until`, the same as at the start. When the lockout began is not told.
- **REST**: `GET /v1/accounts` and `GET /v1/accounts/{id}`, read during a lockout, have none of the three fields, and
  `status` stays `active`.
- **A position left open** (`Keep Trades Open` ticked on the website): its stop filled 48 s after the start, and the
  take profit was canceled with `oco`, as on an open account.
- **An entry order left working**: a limit order filled 4 min after the start. The stop and the take profit attached to
  it were created with the fill, and the position stayed open until after the lockout. Two other limit orders whose
  price was not reached kept working through a whole lockout and after it.
- **The firm closes first** (`Keep Trades Open` not ticked), seen twice. It takes one step after another, by the times
  in the frames:
  - a position with a stop and a take profit: take profit canceled, stop canceled 0.13 s later, position closed by a
    reduce-only market order 0.24 s after that, `locked_out: true` 0.39 s after the close;
  - a position with a stop, a limit order for a part of it and a limit entry order: stop canceled, the first limit order
    0.16 s later, the entry order 0.15 s after that, position closed 0.29 s later, `locked_out: true` 0.39 s after the
    close. So the firm cancels a working entry order too, and the more orders there are, the longer the position is
    without a stop: 0.24 s and 0.59 s here.
  - Every cancel carries `cancel_reason = user` and the position `close_reason = user`, as when the trader does it. No
    field names the lockout; the only sign is the `locked_out: true` right after (D165).
  - A close by hand cancels the stop and the take profit itself, with `reduce_only`: so in all 13 of the 24 closes by
    hand in the recordings of six days that had one. None had an order canceled with `user` in the 13 s before it.
- **A refused action** (a new order, moving a stop, closing a position, canceling an order) shows "Trading Locked" on
  the firm's website and leaves no frame on the account stream.
- **Length**: from `locked_out: true` to `expires_at` it was 14:23 to 14:50, not 15:00. The website names the end
  before the lockout is confirmed. Its countdown follows the PC's clock, which was about 7.6 s behind the server, and
  most likely the end is counted by that clock too, from the moment the confirmation opens.
- **Not seen**: several accounts locked at once; `GET /v1/trader-lockout`; other lengths; a close that fails.

## Seen in sandbox — account risk read, 2026-12-06

Short `record` run (no positions, two sandbox accounts) with the stage 3 build. Field names and types only.
Not a fixture yet: risk snapshots with an open position come from scenario 2.

- `GET /v1/accounts/{id}` → `200`, `{"data": {...}}` (one object, not a list). `data` = the `GET /v1/accounts` item
  fields (`id`, `name`, `display_name`, `account_number`, `stage`, `status`, `balance`, `starting_balance`,
  `created_at`, `costs`, `payouts_received`) **plus `risk`**. So the risk object exists only on this endpoint.
- `risk` keys match the 2026-12-06 doc section exactly: `observed_at` (int ms), `marks_complete` (bool),
  `missing_markets` (list, empty), `equity`, `unrealized_pnl`, `margin_used`, `available_balance`, `gross_exposure`,
  `daily_loss_floor`, `max_drawdown_floor`, `daily_loss_room`, `max_drawdown_room`, `remaining_profit`,
  `remaining_profit_equity` (JSON numbers; whole values spelled as ints), `requirements` (`consistency_pct`,
  `daily_loss_pct`, `max_drawdown_pct`, `profit_target_pct` numbers; `minimum_trading_days` `null`).
- With no position, `marks_complete` was true and every value non-null.
- The response carries `costs` and `payouts_received` like the list: the anonymizer zeroes them here too.

## Rules and fees — doc, 2026-11-24

- Daily loss: measured from start-of-day equity at **midnight America/New_York** (04:00 UTC in EDT, 05:00 UTC in EST).
- Daily loss, read again 2026-12-26 (docs.myfundedperpetuals.com: challenges and rules, elite and direct accounts, trading
  settings, payouts): 3% of the starting balance on Select, Prime, Signature and Elite 3% DLL; none on Elite No DLL and
  Direct. The reference is the equity with open P&L at midnight New York, and reaching the floor fails the account. A swap
  fee charged at that moment belongs to the day that ends; a withdrawal is no daily loss. The sandbox account of 2026-12-19
  had 4%, so the percentage is read and never assumed.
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

## Seen in sandbox — scenario, 2026-12-02

Fixture: `python/tests/fixtures/scenario_2026-12-02.jsonl.gz` (anonymized). One account, `composite:XYZ100`,
scenario steps 1–6 and 8 of `docs/testing.md` between 20:05 and 20:18 UTC, then a restart for start-up REST.
Where these differ from the doc sections above, these win.

- **Frame envelope.** Event payloads are **nested**, not flat: `fill` frames carry `fill: {...}`, `order` frames
  `order: {...}`, `position` frames `position: {...}`, `account` frames `account: {...}` plus `changes`
  (only `["balance"]` seen). Every event frame has `seq`, `time` (int ms), `account_id`, and `event` (not on `fill`).
- **Batches.** One user action produces several frames with the same `time`, in this order:
  `fill` → `order/filled` → `order/created` (brackets) → `position/opened|changed|closed` → `account/updated`.
  Exits add `order/canceled` for the remaining brackets before the position frame.
- **Times.** Frame `time` is an int; payload times are **floats** in epoch ms (`fill.time`, `opened_at`,
  `closed_at`, `requested_at`, `settled_at`, `canceled_at`, `triggered_at`, `latest_fill.settled_at`).
- **Fill** fields: `account_id`, `coin`, `fee`, `id`, `market_id`, `notional`, `order_id`, `order_type`
  (`market` / `stop_market` / `take_profit`), `position_side_after`, `position_size_after`, `price`, `provider`,
  `realized_pnl`, `reduce_only`, `side`, `size`, `symbol`, `time`. No `client_order_id`, no `bracket_role`
  (the role is on the order). `fill.id == fill.order_id` for all 20 fills (every order filled in one piece).
  The same on a sandbox session of 2026-12-16 with ten adds to one position: 25 fills, 25 orders, one fill each
  (`sandbox`). A partial fill has not been seen yet.
- **Order** events seen: `created`, `edited`, `filled`, `canceled`. Not seen: `triggered`, `partially_filled`,
  `rejected`, `expired`; a stop or take profit that hits goes straight to `fill` + `order/filled`.
  `filled_size` is `0` on filled orders (stream and REST): do not use it, use `size` / the fill.
- **Stop at entry** (Q6): the entry `order/filled` carries `attached_stop_loss_price`, `attached_take_profit_price`,
  `stop_loss_order_id`, `take_profit_order_id`; in the same batch come `order/created` with `bracket_role`
  (`stop_loss`: `type = stop_market`; `take_profit`: `type = take_profit`), `parent_order_id`, `trigger_price`,
  `reduce_only: true`, `status: resting`. A stop added later is a plain `stop_market`, `reduce_only: true`,
  **without** `bracket_role` or `parent_order_id`. Moving a stop or target: `order/edited` with the new
  `trigger_price`. After an add, the stop is `edited` to the new position size (`size` changes, `initial_size` stays).
  On exit, remaining brackets are `canceled` with `cancel_reason = reduce_only`; canceled by hand: `user`.
- **Position**: `entry_price` is the average after adds; `fees` cumulative over all fills of the position;
  `realized_pnl` is **gross** (before fees), cumulative over partial exits; `funding` `0.0` throughout.
  `close_reason` only on `closed`: `user`, `stop_loss`, `take_profit` seen. Partial close (Q7): reducing fill with
  `reduce_only: true`, `order_type = market`; `position/changed` without `close_reason`.
- **Account**: `balance` after each fill = previous balance − `fee` + `realized_pnl` (20 of 20 fills).
  No equity on the stream.
- **Ids** (Q2): stream `fill.id` = `fill.order_id` = REST `GET /v1/fills` item `id` (20 of 20).
  `snapshot.latest_fill.id` = the newest REST item `id`. REST items are Order objects as documented; whole numbers
  are spelled as ints (`0`, `12`) where the stream sends floats (`0.0`, `12.0`). Bracket fills add `bracket_role`,
  `parent_order_id`, `trigger_price`, `triggered_at`; entries with brackets add the `attached_*` / `*_order_id` fields.
- **Server restart.** Twice a `{"type": "reconnect", "reason": "service_restart"}` frame (no `seq`, undocumented)
  came before close `1012`. The resume that followed was answered with `resumed: false` and a new `stream_id`:
  fresh snapshots, `snapshot_end.replay = {complete, incomplete_accounts, window_exceeded}`. No `resumed: true` seen.
- `hello.environment` is `"test"` on sandbox. Snapshots never carried `reason` or `time`, also after the restarts.
- **Clock.** The PC clock was ~13.9 s behind the server (frame `time` − `recv_ms`, stable within 0.1 s; ticks the same).
  Rebuild logic must order and match by server `time`, not `recv_ms`.
- Ticks: 15 107, all `composite` / `XYZ100` / `kind = mark` (Q8). One market socket drop
  (`ConnectionClosedError`, 20:08:14 UTC) cost a 2 s tick gap; the account stream was not affected.
- Not covered by this log: step 7 as one order (the reversal was done as two orders, so `close_reason = reversal`
  is unseen), disconnect tests D1 and D2 (no client-side outage: the longest account gap is one 15 s heartbeat).
  The file also holds an earlier run of the old build (market data `401` loop, no `stop` line: window closed).

## Seen in sandbox — scenario 2, 2026-12-05

Fixture: `python/tests/fixtures/scenario_2026-12-05.jsonl.gz` (anonymized). Two accounts, trades on one,
`composite:XYZ100`, 21:35–22:03 UTC, recorded with risk snapshots (D25). Where these differ from the doc
sections above, these win.

- **Reversal in one order** (Q11): one `fill` (`size` = old + new, `position_side_after` = the new side), then
  `order/filled`, then `position/opened` for the **new** side **before** `position/closed` for the old one
  (`close_reason = reversal`), then `account/updated`. The fill's `realized_pnl` is the closed position's.
  The fill `fee` is split: the closed position's `fees` include the closing share, the new position starts
  with the rest. The new size is the remainder after the size step (1.037 − 0.5187 → 0.5183).
- **Outages.** Turning Wi-Fi off closed both sockets at once on Windows (`ConnectionClosedError`, then DNS errors
  while offline); no keepalive wait. D1: offline ~65 s, back on the stream after ~77 s because the retry delay had
  grown to ~30 s (a risk read got through at 21:38:51, the stream reconnected at 21:39:02). D2: ~4 min.
  Both resumes were answered `resumed: false`, new `stream_id`, fresh snapshots, `snapshot_end.replay =
  {complete: false, incomplete_accounts: [], window_exceeded: true}`, no replayed events.
- **Missed fill.** The position closed on the phone during D2 never appeared on the stream: the new snapshot
  simply had no position, and `account/updated` for that balance change was not sent either. The fill is in the
  REST `GET /v1/fills` page of the restart; the balance change is visible in the next risk snapshot.
- **Snapshot with an open position** (first time seen, after D1): `positions` items carry the same fields as the
  `position` event payload (`id`, `side`, `size`, `entry_price`, `opened_at`, `fees`, `funding`, ...).
  Snapshots still carry no `reason` and no `time`.
  `opened_at` is the `time` of the position's first fill: the same number in all 69 `opened`, `changed` and snapshot
  positions of the sandbox recordings of 2026-12-02 to 2026-12-19, also after adds, partial exits and reversals (counted
  on 2026-12-22). A trade whose entry was not recorded starts from it (D119).
- **Risk snapshot vs ticks** (Q10): for 34 snapshots with an open position and ticks in the second before,
  the price implied by `risk.unrealized_pnl` equals the one implied by `risk.gross_exposure`, and in 32 equals
  the last `mark` tick before `observed_at` exactly (the other two: a neighbouring tick within 40 ms).
  `marks_complete` was true throughout. So on Composite the firm values positions at the `mark` that `ticks` sends.
- **Hourly swap** (Q3): a position held 21:57:38–22:02:37 UTC showed no swap anywhere: position `fees` = the two
  fill fees, `funding` 0, fill `realized_pnl` gross, balance unchanged in every risk snapshot until the close,
  and the balance after the close = before − fee + `realized_pnl`.
- REST: risk reads during the outages failed with network errors (`status: null`) and were retried every 6 s;
  no `429` in the whole run (45 reads answered `200`).

## Seen in sandbox — D1 repeat, 2026-12-05 22:32–22:36 UTC

Not a fixture (the facts are covered by synthetic tests). Stage 3 build: network errors retry within 5 s.

- Wi-Fi off at 22:34:15 with a short position open; the account stream reconnected at 22:34:56 (~41 s), retries
  1–5 s apart. Answer: `resumed: false`, new `stream_id`, but `snapshot_end.replay = {complete: true,
  incomplete_accounts: [], window_exceeded: false}`.
- The snapshot carried the open position. The replay sent `fill` and `order/filled` of the last batch before the
  outage (`replay: true`, same fill id) although they had been received: `since` appears to be inclusive.
  `position/opened` and `account/updated` of that batch were not replayed. `rebuild` skipped the duplicate fill.
- Ticks stopped from 22:34:15 to 22:34:53 while the position was open (now flagged `tick_gap`, D27).
- After the new stream the first fills page was read again for both accounts (D26).

## Seen in sandbox — size units, 2026-12-11

Not a fixture. Question 14. `GET /v1/markets` read once, then two BTC trades placed by hand in the web terminal
(08:32–08:33 UTC) while `record` ran.

- **`GET /v1/markets`** (no `venues`): 107 markets (110 on 2026-12-03): `binance` 99, `veranta` 6, `composite` 1,
  `hyperliquid` 1, all `default_venue = true`. Fields as listed above. `contract_size = 1` and `min_notional = 10`
  on all 107. `min_size = size_step` on all; `size_step` depends on the market, e.g. `binance|BTCUSDT` 0.001,
  `binance|SOLUSDT` 0.01, `binance|DOGEUSDT` 1, `veranta|EURUSD` 0.1, `composite|XYZ100` 0.0001.
  `tick_size = 1e-08` everywhere, which is not the price step the terminal shows.
- **Web terminal:** the size field is in **USD** (a unit switch sits beside it; the other unit was not tried),
  with a percentage slider and quick sizes ($15,000, $20,000, $30,000). There are no contracts.
- **Fills:** both trades `size = 0.321` BTC: buy at 46642.7 (`notional` 14972.31), stopped out at once;
  buy at 46621.9, closed by take-profit. `notional = size × price` exactly. 15,000 USD / price is 0.32159 and
  0.32174, rounded down to `size_step` 0.001 → 0.321 both times: the USD amount is converted to the asset and
  rounded down, so the filled `notional` is a little under the amount entered.
- **For the size hint (10a):** size = risk / stop distance in the asset, rounded down to `size_step`; with
  `contract_size = 1` no further factor. The terminal takes USD, so the number a trader types there is the
  notional (size × price); whether the hint shows it next to the size is settled with the 10a mock-ups.
  Settled (D54): the dollar amount is the main figure, the size in the asset is shown under it.

## Seen in sandbox — market list in the raw log, 2026-12-11

Fixture: `python/tests/fixtures/markets_2026-12-11.json` (5 of the 107 markets). `record` (stage 10a part C)
reads `GET /v1/markets?venues=all` after the accounts read and again after each New York midnight (D54).

- **sandbox:** `?venues=all` returned 107 markets this time, all `default_venue = true`, the same set as without
  `venues`; on 2026-12-03 it returned 225 (with `bybit` and `ostium`). The recorder asks with `venues=all`, so a
  market of another venue is covered when the sandbox lists it again.
- Fields unchanged: `market_id`, `provider`, `symbol`, `coin`, `default_venue`, `max_leverage`, `min_notional`,
  `min_size`, `size_decimals`, `size_step`, `tick_size`, `contract_size`. `symbol` is the short name (`BTC`),
  `coin` the stream name (`BTCUSDT`); ticks carry `provider` and `coin` as `symbol`, so the hint keys prices by
  `market_id` = `provider|coin`.

## Seen in sandbox — subscriptions on one socket, 2026-12-15

A probe script on the market socket alone (no account), 160 s: `sub` `composite:XYZ100`, after 40 s a second `sub`
`binance:BTCUSDT` on the same socket, after 80 s `unsub` of it, after 110 s `unsub` of an id never used, after 120 s
`sub` of BTCUSDT again. Fixture: `market_subs_2026-12-15.jsonl.gz` (market frames only).

- **sandbox:** a `sub` on an open socket is answered like the first: `sub_ok` (`id`, `sub` = the subscription key as a
  string, `ticks {"symbols":[...],"providers":[...]}`, `snapshotBoundary: true`), then `snapshot_end` (`id`). The
  first tick follows within about 0.2 s.
- **sandbox:** `{"op":"unsub","id":N}` stops that subscription's ticks at once. **No frame answers it**: no
  acknowledgement, no error. An `unsub` with an unknown id is silent too.
- **sandbox:** the other subscription kept ticking through the `sub` and the `unsub` (largest gap 0.47 s).
- **sandbox:** a second `sub` of the market dropped earlier works the same as the first, with a new id.
- Every `events` frame carries `sub`, the key of its subscription; each tick `type`, `provider`, `symbol` (the coin),
  `kind` (`mark`), `price`, `time`, `receivedAt`.

The recorder therefore logs an `unsubscribe` when it sends it (D76): there is nothing to wait for.

## Seen in sandbox — volumes of the markets, 2026-12-24

A probe script on the market socket alone (no account), 25 s: `GET /v1/markets?venues=all`, then `marketStats` for every
market of the answer, one `sub` per provider and 32 symbols. Fixture: `market_stats_2026-12-24.jsonl.gz`, the same read
by the recorder ten minutes later: the list, its 14 frames and 72 volumes (`xyz:SP500` is not in the form `provider:coin`).

- **sandbox:** the list has 79 markets now (110 on 2026-12-03, 107 on 2026-12-11): `binance` 71, `veranta` 6,
  `composite` 1, `hyperliquid` 1. No symbol stands twice. Gold is `XAU`, silver `XAG`.
- **sandbox:** `marketStats` is answered like `ticks`: `sub_ok`, one or more `events` frames, `snapshot_end`. All six
  subscriptions were complete 1.4 s after the connection was opened, 17 frames, 40 KB. Without an `unsub` it goes on.
- **sandbox:** an event has `type` (`marketStats`), `provider`, `symbol` (the coin), `markPx`, `change24hPct`,
  `openInterestUsd`, `dayNtlVlm`, the funding fields, `time`, `receivedAt`. The statistics are JSON numbers.
- **doc:** an event is a patch: a field that is left out keeps its value, `null` clears it.
- **sandbox:** `dayNtlVlm` came for 73 markets, before the `snapshot_end` of their subscription. The six currency pairs of
  `veranta` sent no event at all. Its size fits the traded volume of 24 hours in USD (BTC 11.1 billion).
- **doc:** at most 256 subscriptions per connection, 32 symbols in one; new connections from one address and
  connections per key are limited.

The worker of the hosted version reads it once after the market list, for the order of the picker (D144).

## Seen in sandbox — replay after a break, 2026-12-22

Not a fixture. One steady account stream and three that were cut and opened again (30 s and 70 s away), one trade with
a stop and a target made in the breaks. `python/tests/test_missed_events.py` follows these facts.

- **`since` alone** (no `resume`, no `last_seq`) is accepted on a new connection: `resumed: false`, fresh snapshots, then
  the replay, then `snapshot_end` with `replay`. Without `since` there is no `replay` in `snapshot_end`.
- **The window** counts from `since`, not from the length of the break: 77 s old gave `complete: true`; 144 s old gave
  `complete: false, window_exceeded: true` after a break of 3 s, because `since` was the last numbered frame of a quiet
  account. The `time` of the last heartbeat works as `since`.
- **What is replayed:** `fill`, `order/filled`, `order/canceled`, `position/closed`, in the order they happened. The
  objects inside are the same as in the live frames, field by field.
- **What is not:** `order/created`, `position/opened`, `account/updated`. Working orders and open positions are in the
  snapshot, in their state now. `order/edited` was not tried.
- **The frame's `time` and `seq` are those of the replay**, one `time` for all of it. The times of the events are inside:
  `fill.time`, `order.settled_at`, `order.canceled_at`, `order.requested_at`, `position.closed_at`. The last one is
  the time of the fill that closed the position (12 of 12 in the fixtures).
- `resumed: true` seen for the first time: 14 s and 32 s after the last heartbeat, with `resume`, `last_seq` and `since`.
  The same request after 5 s and, another time, after 32 s got `resumed: false` with a complete replay.
- **The size of a stop sent with a reversal** is not recorded yet. The six entries with a stop in the fixtures open a
  position from flat, and there the order's `size` equals `position_size_after`. The tool takes the latter for the stop.
- **An entry order keeps `attached_stop_loss_price`** after its stop was moved: 5 of 5 such entries, read again over REST later.
- No account frame came with a `time` earlier than a heartbeat received before it (524 frames).

## Seen in sandbox — account limits on the stream, 2026-12-19

Fixture `btc_2026-12-19.jsonl.gz`. The fixtures of 2026-12-02 and 2026-12-05 do not have these fields.

- `snapshot.account.risk_limits` of the active evaluation account: `daily_loss_floor` and `max_drawdown_floor` in USD of
  balance, `remaining_profit`, and `requirements` with `daily_loss_pct`, `max_drawdown_pct`, `profit_target_pct`. There
  the floor was the balance less 4% of the starting balance.
- The snapshot of an account with `status` `failed` has no `risk_limits`.
- Equity and the room left are still not on the stream.

## Seen in sandbox — the daily loss floor after midnight, 2026-12-27

One night, one account of $100,000 with 4%, a BTC long held over midnight in New York, the stream open all the time. Times
are the server's.

- 00:01:31.7: a frame `account`, `event` `updated`, `changes` `["risk_limits"]`, with the new
  `risk_limits.daily_loss_floor`. Nothing had been traded.
- The new floor was the equity at midnight with open P&L, less 4% of the starting balance: 95,768.62 + 4,000 = 99,768.62,
  which is the balance with the position valued at 49,175.05. The last price of the `midnight` line was 49,176.28.
- 00:00:37.6: `GET /accounts/{id}` still had the floor of the day before (96,000), with `marks_complete` `true`. A read half a
  minute after midnight is too early for the new floor. The next read, at 00:10:03, had it.
- After the position was closed the balance was $0.05 below the equity at midnight. The part since midnight of D168 was
  −$0.58; the $0.53 between them is the difference of the two prices.

## Open questions

17. `risk_limits` (2026-12-24): a stream that stays open gets the new `daily_loss_floor` after midnight in New York, seen
    once in the sandbox (2026-12-27, above). Open: is the field there on live, does the frame come on an account without a
    position, and how long after midnight does it come on other days?

1. ~~Sandbox REST path~~ — closed 2026-11-30: `https://sandbox.myfundedperpetuals.com/v1` answers `200`.
2. ~~Stream fill id vs REST item id~~ — closed 2026-12-03: stream `fill.id` = `fill.order_id` = REST item `id`
   (scenario fixture). Not seen: an order filled in several pieces, where `fill.id` may differ from `order_id`.
3. Swap charges: the fill `fee` is commission only (= 0.0025% of `notional`, all 20 fills). Where swaps appear
   (position `fees`, `funding`, balance) is still open: no position was held across an hourly boundary.
   2026-12-05: a position held across 22:00 UTC was charged no swap at all (scenario 2). Either the sandbox
   does not charge swaps on Composite, or it charges them at another time. Still open; ask support if it matters.
4. Position `funding`: `0.0` on every position, also across an hourly boundary (scenario 2). Open with question 3.
   2026-12-08: questions 3 and 4 matter for the multi-day review (roadmap, "Daily review"): if swaps or funding are charged
   outside the fills, results over weeks are incomplete. Settle them before that stage.
13. Price alerts (doc, 2026-12-08): `POST /v1/price-alerts` (`market_id`, `price`, `note` up to 80 characters),
    a read-scope key is enough, at most 25 armed alerts per user; a fire arrives on the account stream as
    `price_alert` / `triggered`. Only price crossings on the `mark`; no order, fill or risk alerts, no webhook,
    no way for an integration to post a message into the terminal. Not used as a message channel (D31).
5. ~~Units of `opened_at` / `closed_at`~~ — closed 2026-12-03: epoch ms, as floats.
6. ~~How a stop attached at entry appears~~ — closed 2026-12-03: see "Stop at entry" above.
7. ~~Partial close~~ — closed 2026-12-03: reducing fill `order_type = market`, `reduce_only: true`;
   no `close_reason` until the position closes (`user`).
8. ~~Which `ticks.kind` values~~ — closed 2026-12-03 for Binance BTCUSDT and Composite XYZ100: only `mark`,
   never `mid` (15 107 Composite ticks). Excursions on the book midpoint (D5) need the `books` channel,
   or D5 changes to `mark` (stage 2 decision).
9. ~~Market data key~~ — closed 2026-12-03: the same read-only key (D22); the sandbox `fp_test_` key is accepted
   and the upgrade answers `x-developer-feed-auth: authenticated` (sandbox run 2026-12-02 UTC).
10. ~~At what price are Composite positions (`composite|XYZ100`) valued for the loss rules: the Composite book mid,
    or the `mark` that `ticks` sends? The docs name only Binance, Bybit and Hyperliquid for "order book midpoint".
    2026-12-03: Composite `ticks` sent only `kind = mark` in a 40 s run. Check on the scenario log:
    compare `risk.equity` from `GET /v1/accounts/{id}` with the position valued at the recorded `mark`; or ask support.
    2026-12-03: still open. The scenario log has no `GET /v1/accounts/{id}` (the recorder does not call it).
    2026-12-06: two read-only ways to check it on recorded data: `risk.unrealized_pnl` from
    `GET /v1/accounts/{id}` against the position valued at the `mark` of the same moment, or `mid` from
    `GET /v1/markets/composite%7CXYZ100/quote` against that `mark`. Both need the recorder to call them.
    2026-12-06: the recorder now logs `GET /v1/accounts/{id}` (D25); the check runs on the scenario 2 log.
    ~~ — closed 2026-12-06 (sandbox): at the `mark` that `ticks` sends; see "Seen in sandbox — scenario 2".
11. ~~Reversal in one order~~ — closed 2026-12-06: one fill; `position/opened` (new) before `position/closed`
    (old, `close_reason = reversal`). See "Seen in sandbox — scenario 2".
12. Client-side outage (D1, D2): does a resume after ~60 s answer `resumed: true`, and what does the replay window
    deliver after ~3 min? Not yet recorded. After server restarts (`1012`) the resume got `resumed: false`.
    2026-12-06: after ~77 s and ~4 min: `resumed: false`, `window_exceeded: true`, nothing replayed; a fill made
    during the outage is lost to the stream. Still open: a resume well inside 60 s (needs shorter retry delays, 3b).
    2026-12-06: after ~41 s also `resumed: false`, but with a complete replay (`window_exceeded: false`).
    `resumed: true` was never seen (seen on 2026-12-22, see "replay after a break"); with Wi-Fi off the socket drops at once, so the server may not hold the
    stream. Practical answer: outages up to ~1 min lose no account events; longer ones are covered by D26.
15. Answered 2026-12-19 (sandbox): on a market whose `symbol` differs from its `coin`, the fill carries both, `symbol`
    `BTC` and `coin` `BTCUSDT`, with `market_id` `binance|BTCUSDT`; orders and positions too. Ticks carry `BTCUSDT` as
    `symbol`. Prices are matched by `market_id` (D95). Fixture: `btc_2026-12-19.jsonl.gz`.
16. Trader Lockout: ~~what the account stream sends at its start and its end, and what becomes of an open position and a
    working order meanwhile, whether the firm cancels a working entry order when it closes the trades first, and whether
    the snapshot at connect says that an account is locked~~ — answered 2026-12-26 (sandbox), see "Seen in sandbox —
    Trader Lockout".
17. Entry orders that wait (2026-12-27). Seen on the sandbox: a limit entry order comes as `order/created` with `type` `limit`,
    `limit_price`, `reduce_only` false, `trigger_price` null, `requested_at` and `status` `resting`; one that filled at once
    had `pending`. A cancel is `order/canceled`. Answered 2026-12-28 (sandbox, fixture `entry_orders_2026-12-27.jsonl.gz`):
    - Moving a waiting order in the terminal is `order/edited`: the same `id` and `requested_at`, a new `limit_price`.
    - A stop set again on a waiting order changes only its `attached_stop_loss_price`, also as `edited`. There is no order
      for the stop before the entry fills. The terminal does not offer another size for a waiting order.
    - A waiting order is in the `snapshot` after a restart, with the same fields.
    - An entry stop has `type` `stop_market`, `reduce_only` false, `status` `resting`, its price in `trigger_price` and no
      `limit_price`; `attached_*` as with a limit order. A stop that protects a position has `reduce_only` true.
    - `cancel_reason` of an order canceled by hand is `user`.
    - Not yet seen: an entry stop that triggers and fills, and a stop with a limit price.
14. Size units (2026-12-11): fills and positions carry `size` in the asset and `notional` in USD; markets list
    `size_step`, `size_decimals`, `min_size`, `min_notional` and `contract_size`. Not yet seen: the values of
    `contract_size`, and how the web terminal's size in "contracts" maps to `size`. Needed for the size hint
    (roadmap 10a). Check on the next sandbox run: record `GET /v1/markets`, place one order sized in the
    terminal's contracts and compare with the fill's `size`.
    ~~ — closed 2026-12-11 (sandbox): `contract_size = 1` on every market; `size` is the amount of the asset.
    The terminal has no contracts: its size field is in USD and turns into `size` rounded down to `size_step`.
    See "Seen in sandbox — size units".
