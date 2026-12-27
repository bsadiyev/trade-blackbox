# Test fixtures

Recorded raw logs (`events_*.jsonl`) from the **sandbox** scenario in `docs/testing.md`.

Rules:
- Sandbox only. Live-account logs never come here.
- Anonymized before commit: account, order, fill, position and stream ids replaced with stable fakes
  (`acc_1`, `ord_1`, ...); account `name`, `display_name` and `account_number` replaced too;
  numbers in `costs` and `payouts_received` set to `0`.
  Prices, sizes and times stay real.
- One entry per fixture below: date recorded, scenario steps covered, anything unusual.

| File | Recorded | Covers | Notes |
|---|---|---|---|
| `scenario_2026-12-02.jsonl.gz` | 2026-12-02 (UTC 19:36–20:20) | Steps 1–6 and 8 on `composite:XYZ100`, one account; restart with start-up `GET /v1/fills` (20 items) | Gzip of the raw log, otherwise byte-for-byte as recorded, ids and names replaced. Three runs: an old build with a market data `401` loop and no `stop` line (window closed); the scenario with two server restarts (`reconnect` frame + close `1012`) and one market socket drop; a short restart. Step 7 was done as two orders, D1/D2 not done. PC clock ~13.9 s behind the server. Also the website demo (D67): a byte-for-byte copy is in `python/src/blackbox/demo/`, with `markets_2026-12-11.json`; a test keeps them equal. |
| `markets_2026-12-11.json` | 2026-12-11 (UTC 10:05) | One `rest` line: the answer to `GET /v1/markets?venues=all` at the start of `record` | Not gzipped; nothing to anonymize (no account data). The answer listed 107 markets; 5 are kept (`binance` BTCUSDT, SOLUSDT, DOGEUSDT, `composite|XYZ100`, `veranta|EURUSD`), the frame otherwise as recorded. |
| `scenario_2026-12-05.jsonl.gz` | 2026-12-05 (UTC 21:35–22:03) | Scenario 2 on `composite:XYZ100`, two accounts (trades on `acc_1`): step 7 as one order, D1 (~77 s), D2 (~4 min, position closed on the phone), H (position held across 22:00 UTC); risk snapshots every 15 s; restart with start-up REST | Recorded with the stage 3a build (D25). The fill that closed the position during D2 is only in the REST page of the restart. 18 risk reads failed with network errors during the outages (`status: null`). |
| `market_subs_2026-12-15.jsonl.gz` | 2026-12-15 (UTC 05:53–05:56) | The market socket alone: `sub` of `composite:XYZ100`, a second `sub` of `binance:BTCUSDT` on the open socket, `unsub` of it, `unsub` of an unknown id, `sub` of it again (D76) | Recorded by a probe script, not by `record`: what it sent is written here as the recorder's `connect`, `subscribe` and `unsubscribe` metas. Gzip; market frames only, nothing to anonymize. Between the actions only the two `events` frames before and the first six after are kept (1,963 lines recorded). PC clock ~13 s behind the server. |
| `btc_2026-12-19.jsonl.gz` | 2026-12-19 (UTC 08:34–08:51) | One short on `binance:BTCUSDT`, where the fill's `symbol` (`BTC`) differs from the ticks' (`BTCUSDT`): entry with a stop and a target, both moved, closed by the target (D95) | Cut from a longer log: the account frames without heartbeats, the `connect` and `subscribe` metas, and the `BTCUSDT` ticks from 7 s before the entry to 2 s after the exit. |
| `entry_orders_2026-12-27.jsonl.gz` | 2026-12-27 (UTC 19:19–19:33) | Orders for an entry that wait, `binance:BTCUSDT`, no fill: a limit order with a stop and a target, moved, its stop set again, a restart with it in the `snapshot`; an entry stop, moved; both canceled (D191) | Cut from a longer log: the account frames and the `start`, `connect`, `resume` and `stop` metas of two runs. |
| `market_stats_2026-12-24.jsonl.gz` | 2026-12-24 (UTC 00:05) | The market list, 79 markets, and the volumes of 24 hours: `sub_ok`, `events` and `snapshot_end` of `marketStats` for each subscription, as `market_stats` metas (D144) | Cut from a run of the recorder as a worker runs it: the `rest` line of the list, the 14 frames and the `market_volume` line, as recorded. No account data in them. Also the market list of `scripts/preview.py`. |
