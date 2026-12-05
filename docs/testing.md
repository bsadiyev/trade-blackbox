# Testing

## Automated tests

```
cd python
pytest
ruff check .
```

CI runs both on Ubuntu and Windows (Python 3.12, 3.13 and 3.14) for every push and pull request,
plus a secret scan of the whole history.

Tests never touch the network. Anything that needs API data runs against fixtures in `python/tests/fixtures/`.

## Fixtures policy

- Fixtures are recorded raw logs (`events_*.jsonl`) from the **sandbox** scenario below, stored gzip-compressed
  (`.jsonl.gz`: a tick-heavy log shrinks ~20x; `*.jsonl` stays git-ignored, so a raw log cannot slip in).
- Anonymization is done by `python -m blackbox anonymize <log> <fixture.jsonl.gz>` (`anonymize.py`).
  It replaces text inside each line and keeps every other byte as recorded. One id gets one fake
  everywhere it appears: a fill's `id` equals its `order_id` (api-notes), so both become the same `ord_N`.
- Before a fixture enters the repo it is anonymized: account ids, order ids, fill ids, position ids and
  stream ids are replaced with stable fakes (`acc_1`, `ord_1`, …). The account's `name`, `display_name`
  and `account_number` (in snapshots and in `GET /v1/accounts`) are replaced with fakes too
  (`Account 1`, `0000001`). The `costs` and `payouts_received` objects from `GET /v1/accounts` (what was paid
  for the account and what was paid out) keep their structure, with every number replaced by `0`.
  Prices, sizes and times stay real.
- Live-account logs never become fixtures.
- Each fixture has a short note in `python/tests/fixtures/README.md`: date, scenario steps, anything unusual.
- `examples/sample/` is not a fixture: it is synthetic (`examples/make_sample.py`), made for the README.
  `test_example.py` checks that the generator and `rebuild` still produce exactly the committed files.

## Sandbox scenario (stage 1)

Placed **manually** in the web terminal on the sandbox account, with the recorder running.
One liquid market (e.g. BTC on Binance), small size. Leave ~30 s between steps so events are easy to tell apart.

| # | Action | What it checks |
|---|---|---|
| 1 | Market entry with a stop attached, close manually | Stop at entry, `initial_risk_usd`, manual exit |
| 2 | Market entry without a stop, add a stop after ~60 s, close manually | `no_stop_sec`, stop appearing later |
| 3 | Entry with a stop, then add to the position with a second order | `adds`, average price, `risk_usd_max`, uncovered size |
| 4 | Entry, then close half, then close the rest | Partial exit inside one trade |
| 5 | Entry with a stop close to price; let the stop hit | `STOP` exit, `bracket_role` on the fill |
| 6 | Entry with a take profit close to price; let it hit | `TAKE` exit |
| 7 | Long, then sell twice the size in one order | Reversal: one trade closes, the next opens |
| 8 | Entry, move the stop once, close | Order `edited` events, risk after the move |

Disconnect tests (position open during each):

| # | Action | What it checks |
|---|---|---|
| D1 | Turn Wi-Fi off for ~60 s, back on | Resume of the same stream (`resumed: true`) |
| D2 | Turn Wi-Fi off for ~3 min, close the position on the phone meanwhile, back on | New stream, replay window, REST backfill, `incomplete=gap` |

Why ~60 s for D1: a short outage may go unnoticed. TCP keeps the connection open, and the recorder
detects a dead link through the `websockets` keepalive ping (sent every 20 s, 20 s to answer), so it
notices the loss 20-40 s after it starts. A 30 s outage can end before that and test nothing.
With ~60 s the loss is always detected, and the reconnect still falls inside the server's resume
window (it notices client silence after 60 s and holds the stream ~60 s more), so `resumed: true` is expected.
Scenario 2 showed that on Windows turning Wi-Fi off closes the sockets at once, so the detection delay above
did not apply there. Since stage 3 network errors retry within 5 s and a 45 s watchdog covers a silent link,
so a ~30 s outage now has a chance to resume the same stream (`resumed: true`, not seen yet).

After the session: stop the recorder (Ctrl+C) and start it once more for a few seconds, so the start-up
`GET /v1/fills` captures the scenario's fills (open question 2). Then send the day's `events_*.jsonl` file. It is anonymized before it becomes a fixture.

## Sandbox scenario 2

Run 2026-12-05, fixture `scenario_2026-12-05.jsonl.gz`; results in `api-notes.md` ("Seen in sandbox — scenario 2").
Covers what the 2026-12-02 run did not (`api-notes.md`, "Seen in sandbox — scenario"). Run it with a build
that writes account risk snapshots (roadmap, stage 3), so the same log also answers open question 10.
Same market as scenario 1: `record --market composite:XYZ100`, small size.

| # | Action | What it checks |
|---|---|---|
| 7 | Long, then **one** sell order of twice the size (not close + new entry) | `close_reason = reversal`, one fill or two (open question 11), `REVERSE` in the rebuild |
| H | Hold a position across a full hour in UTC (e.g. open at :55, close at :05) | Where the hourly swap shows up: position `fees` or `funding`, balance (open questions 3, 4) |
| D1 | Position open: Wi-Fi off for ~60 s, back on | `resumed: true` expected (open question 12) |
| D2 | Position open: Wi-Fi off for ~3 min, close the position on the phone meanwhile, back on | New stream, replay window, fills missed during the outage |

- Leave ~30 s between steps; for D1 and D2 note the local times when Wi-Fi went off and on.
- H can run alongside D1 or D2 to save time: one position, held over the hour, with the outages inside it.
- D2: close on the phone through mobile data, not Wi-Fi, so the PC stays offline.
- Finish as in scenario 1: stop, restart for a few seconds for the start-up REST calls, send the log.
