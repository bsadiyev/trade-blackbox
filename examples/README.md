# Sample output (synthetic)

`sample/` shows what Trade Blackbox writes for one short session. **The data is synthetic**:
`make_sample.py` invents the price path, the account (`acc_demo`) and four trades. The frame shapes are
the ones recorded on the MyFundedPerps sandbox, so `rebuild` reads the file exactly as it reads a real log.
The account stream sends a heartbeat every 15 s, as the real one does.
No real account, order or price data is in this folder.

| File | What it is |
|---|---|
| `sample/events_2026-11-16.jsonl` | Raw event log, as `record` writes it: account stream frames, price ticks, recorder markers |
| `sample/fills_2026-11-16.csv` | One row per fill, classified (`ENTRY`, `ADD`, `REDUCE`, `EXIT`) |
| `sample/trades_2026-11-16.csv` | One row per trade, flat to flat: result, MAE/MFE in USD and R, real risk, time without a stop |
| `sample/alerts_2026-11-16.jsonl` | Alerts of the day with the default rules, as `alerts --replay` (or `record`, live) writes them |
| `sample/report_2026-11-16.html` | The dashboard page as one file: summary, alerts, charts, trades table. Open it in a browser. Also published next to the demo: [bsadiyev.github.io/trade-blackbox/demo/report.html](https://bsadiyev.github.io/trade-blackbox/demo/report.html) (`docs/demo/report.html`) |
| `make_demo.py` → `docs/demo/index.html` | The live screen 815 s into the session (09:43), while trade 3 is open without a stop: the log up to that moment, the live alert loop and the dashboard page in live mode, one file. Published as the demo: [bsadiyev.github.io/trade-blackbox/demo/](https://bsadiyev.github.io/trade-blackbox/demo/) |

The four trades:

| # | What happened | What the trades table shows |
|---|---|---|
| 1 | Long with a stop and a target at entry; the target fills | `TAKE`, risk at entry 27.68 USD, +3.82 R, MAE 0.53 R |
| 2 | Long without a stop for 80 s, one add, then a stop that fills below its trigger | `STOP`, `no_stop_sec` 80, `max_uncovered_size` 3, no R (no stop at entry) |
| 3 | Short with a bracket; the stop is canceled 40 s later; closed by hand at a loss | `MANUAL_NO_STOP`, −0.95 R, `no_stop_sec` 85 |
| 4 | Short 20 s after that loss, stop right after entry, half closed, the rest by hand | `MANUAL`, `partial_exits` 1, `no_stop_sec` 3 |

Day summary printed by `rebuild` (and by `record` when it stops):

```text
day 2026-11-16 (New York): 4 trades closed
  net        +35.53 USD  (2 won, 2 lost; +2.87 R over 2 trades with a stop at entry)
  worst move against you: 73.20 USD (trade 2)
  no stop    3 trades, 2 min 48 s in total
```

Column definitions: [docs/data-schema.md](../docs/data-schema.md).

## Ten sample days for an AI (synthetic)

`make_trading_days.py` writes the archive that the demo of the website offers for download,
`python/src/blackbox/web/site/trading-days.zip`: ten invented trading days of one made-up account, 51 trades. Each day
becomes a raw log in a temporary folder, `alerts --replay` and `rebuild` count it, and the tables go into the archive
with `trading-days/columns.md`, the rules of `trading-days/rules.toml` and the prompt
`python/src/blackbox/web/site/ask-prompt.txt`. After a change of one of them run it again:

```powershell
python examples\make_trading_days.py
```

## Regenerate

With no `alerts.toml` in the current folder: `alerts --replay` would read it, and the sample holds the default rules.

```powershell
python examples\make_sample.py
python -m blackbox alerts --replay --file examples\sample\events_2026-11-16.jsonl --out examples\sample
python -m blackbox rebuild --file examples\sample\events_2026-11-16.jsonl --out examples\sample
Copy-Item examples\sample\report_2026-11-16.html docs\demo\report.html
python examples\make_demo.py
```

A test (`python/tests/test_example.py`) fails when the files here no longer match the code.
