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
| `scenario_2026-12-02.jsonl.gz` | 2026-12-02 (UTC 19:36–20:20) | Steps 1–6 and 8 on `composite:XYZ100`, one account; restart with start-up `GET /v1/fills` (20 items) | Gzip of the raw log, otherwise byte-for-byte as recorded, ids and names replaced. Three runs: an old build with a market data `401` loop and no `stop` line (window closed); the scenario with two server restarts (`reconnect` frame + close `1012`) and one market socket drop; a short restart. Step 7 was done as two orders, D1/D2 not done. PC clock ~13.9 s behind the server. |
