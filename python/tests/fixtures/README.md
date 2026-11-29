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
| — | — | — | No fixtures yet (stage 1 records the first one). |
