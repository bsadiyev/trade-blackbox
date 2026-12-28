# Data schema

Files live in the data directory (default `Documents/TradeBlackbox`, override with `FP_DATA_DIR`).
`<day>` is the trading day: the date in `America/New_York`, rolling over at New York midnight.

| File | Written by | Status |
|---|---|---|
| `events_<day>.jsonl` | ingest (`record`): everything but the prices | implemented (stage 1) |
| `events_<day>.jsonl.gz` | `compress`, for a finished day, in place of the file above: the same lines | implemented (stage H2, D62) |
| `prices_<day>/<NN>.jsonl` | ingest (`record`): the prices, a file for each hour of the day | implemented (D128) |
| `prices_<day>/<NN>.jsonl.gz` | in place of the file above, the same lines: with `record --unattended` as soon as the hour is over, else `compress` | implemented (D128) |
| `check/events_<day>.jsonl` | `record --unattended` with `BLACKBOX_CHECK_LOG=1`: the whole log as one file, to compare with when the day is closed | implemented (D128) |
| `fills_<day>.csv` | recorder (`rebuild`) | implemented (stage 2) |
| `trades_<day>.csv` | recorder (`rebuild`) | implemented (stage 2) |
| `report_<day>.html` | `rebuild` (and `record` when it stops) | implemented (v0.2, stage 5) |
| `alerts_<day>.jsonl` | `record` (live), `alerts --replay` | implemented (v0.2, stages 6–7) |
| `presses_<day>.jsonl` | the session screen: "I'm back", "Urge to enter", "End the day" | implemented (stage 10a, D53) |
| `plan_<day>.jsonl` | the day plan | implemented (stage 10b, D55) |
| `checkout_<day>.jsonl` | the check-out | implemented (stage 10c, D56) |
| `view.json` | the worker of the hosted version, while a page of the trader is open | implemented (stage H4 part C1, D75) |
| `display.json` | the screen settings: `process_mode` (D79) on the website, `day_plan` (D79, D133; not there until the trader sets the switch: then it goes by the rules, D187) and `hide_accounts` (D114) on the website and in the program | implemented (stage H3 part C, D68; H4 part C1) |
| `first_rules.json` | since when the first question waits (`offered_ms`, D187), when the trader answered it (`chosen_ms`) and the `answers` to the three questions of "Quick setup", each with whether it was pressed or left as offered (D140); beside `alerts.toml`. With `offered_ms` alone no rule is on. A folder from before the question has no file or no `offered_ms` | implemented |
| `sounds_muted.json` | "Mute" on the session screen: the ids of the causes whose repeating sound is silenced (D134). Replaced whole; ids of causes that are gone are dropped | implemented |
| `session_<day>.jsonl` | the worker of the hosted version, at "Start session" | implemented (stage H4 part C3, D76) |
| `markets.json` | the worker of the hosted version, after each `GET /markets` and each read of the volumes | implemented (stage H4 part C3, D76, D144) |

CSV: UTF-8, header row, `,` separator. Times ISO 8601 UTC with milliseconds (`...Z`), taken from the
server, never from the PC clock. Numbers in plain decimal, at most 8 decimals. Empty cell = unknown.

The raw log and the CSV files contain your account ids. Do not commit or share them as they are.
`report_<day>.html` has no account, order or fill ids. It names an account by its environment and the last digits of its
number, `Live ··4821` (D114), or `Account 1` with "Hide account numbers" on, and it shows your trades and results.

## Raw log: `events_<day>.jsonl`

One JSON object per line, append-only, flushed after every line.

```json
{"recv_ms": 1795500000123, "src": "account", "frame": { ...exactly as received... }}
```

| Field | Meaning |
|---|---|
| `recv_ms` | Local receive time, epoch ms (UTC) |
| `src` | `account` (account stream), `market` (market data), `rest` (REST response), `meta` (recorder's own markers) |
| `frame` | The frame as received, untouched. REST: `{"method", "path", "status", "body"}` |

**The prices** (`src` = `market`) are in files of their own since D128, `prices_<day>/<NN>.jsonl`. `<NN>` counts the
hours since New York midnight: `00` to `23`, `24` on the autumn day with 25 hours. A price line has one more field:

```json
{"recv_ms": 1795500000123, "src": "market", "at": 48213, "frame": { ...exactly as received... }}
```

`at` is the length of `events_<day>.jsonl`, in bytes, when the line was written. Read together, a price comes after the
last line of the events file that ends at `at` or before it. That gives the exact order of writing, also for two lines
of the same millisecond and with the PC clock set back. `read_log` and `day_lines` read a day this way;
`events_<day>.jsonl` alone has everything but the prices. Blank lines in it are padding after a power cut and carry
nothing. Days recorded earlier have the prices in the events file and are read the same way.

An hour that is gone or cannot be read costs its prices only: the trades and their results stay, and a trade that was open
in that hour is flagged `tick_gap` or `no_ticks`.

Socket frames are embedded as their **original text** (not parsed and re-serialized), so numbers keep their
exact spelling; only line breaks are replaced by spaces. A frame that is not valid JSON is stored as a JSON
string; a binary frame that is not UTF-8 as `{"binary_base64": "..."}`.

REST frames: `path` is the request path with query (`/v1/fills?account_id=…&limit=100`,
`/v1/accounts/<account id>` for risk snapshots, D25; `/v1/markets?venues=all` at start and after each New
York midnight, the market list with size steps and minimums, D54), `body` is the
response body's original text (a JSON string if it is not JSON). On a network error there is no response:
`status` is `null` and `error` holds the error instead of `body`. Request headers are never logged.
`limits` (since 2026-12-13, D60) is there only when the firm sent rate limit headers: an object with those of
`X-RateLimit-Warning`, `X-RateLimit-Scope`, `X-RateLimit-Limit` and `Retry-After` that were present, as text.

`meta` frames mark what the program did. They make gaps visible when reading the log.

| `type` | Fields | Written when |
|---|---|---|
| `start` | `version`, `env`, `markets` (`provider:SYMBOL` list), `channel` | The recorder starts |
| `stop` | `reason` (`interrupted` for Ctrl+C, `key refused (...)`, `error: ...`) | The recorder stops normally. A killed process leaves no `stop` |
| `connect` | `stream` (`account` / `market`), `resume` (bool) | A socket is open |
| `disconnect` | `stream`, `code` (close code or null), `http_status` (upgrade refused, else null; on `market` since 2026-12-03), `reason` (for a refused market upgrade: `HTTP <status> <error.code>`), `next` (`resume` / `new` / `stop`; `stop` on `market` means no more ticks in this run), `delay_s` | A socket is lost |
| `resume` | `stream`, `resume` (stream id), `last_seq`, `since` (if known); for a new stream, also after a restart, `stream` and `since` alone (D120) | Right before the connect; the same values go into the URL. `since` = the last server time heard, less 2 s |
| `subscribe` | `stream`, `message` (the `sub` message sent); since D76 with markets changed while recording also `market` (`provider:COIN`) and `reason` (`session`, `position`, since D125 `traded`: why it was wanted when it was subscribed) | After each subscribe on the market socket. With `market`: one market per `sub`, so it can be dropped alone |
| `unsubscribe` | `stream`, `market`, `message` (the `unsub` sent), `until_ms` (server time of the newest account frame: the market was needed up to then, or null) | A market is dropped (D76). The firm sends no answer to an `unsub`, so it is logged when sent |
| `idle` | `stream` (`market`) | No market is wanted: the market socket is closed until one is (D76) |
| `market_stats` | `frame`: one frame of the `marketStats` channel, exactly as received | The worker of the hosted version reads the volumes of the markets (D144). Not a `market` line: those are prices |
| `market_volume` | `markets` (how many volumes came), `error` (why the read ended early, or null) | After each such read |
| `price_file` | `part` (the `<NN>` of the file) | A price file is opened, before its first price (D128). A reader that finds this line and no such file knows that the prices are gone |
| `rotate` | `from_day`, `to_day` | At New York midnight: last line of the old file and first line of the new one. The day view reads it as a running recorder, like `start` |
| `midnight` | `prices` (by `provider\|stream name`: `price` and its server `time`, the last one before midnight and at most 60 s old), `open` (list of [account id, market id]) | At the top of a day file opened at New York midnight, after the `rotate` and the lines repeated there (D168): the positions held into the day and the prices they are counted from. Not there when the recorder started after midnight or was of an older version |
| `accounts` | `env`, `numbers` (account id: account number, as the snapshots gave them), `carried: true` | At the top of a day file opened at New York midnight (D114): such a file has no `start` and may have no snapshot, so it would not say which environment and accounts it holds. A file made before this line existed is read together with the day before |
| `alert_settings` | `effective` (`source`, `outcome`, `rules`: per rule `template`, `params_id`, `params`; `telegram`: `summary`, `second_recipient` since stage 8; `lock`: `enabled` since D105; as the config line of `alerts_<day>.jsonl`), `first` (no earlier settings that day, or no trade recorded so far, D140), `changes` (list, below); `carried: true` on the copy after a `rotate` | `record` starts with alerts (settings lock, D38, D41); the copy repeats the settings in force at the top of the new day file. With `--unattended` also after midnight, `first: true`, with the settings read for the new day (D63) and `new_day: true` (D156) |
| `alerts_off` | — | `record` starts with `--no-alerts` |
| `day_plan` | `on` (bool); `carried: true` on the copy after a `rotate` | Whether the trader plans the day before the session (`day_plan` of `display.json`, D133): at a start with alerts and at every change. Not there when nothing says so: `record` started by hand in a folder the program never used. The rule `no_plan` goes by it, so a day without the line has no such alert |
| `unattended` | `carried: true` on the copy after a `rotate` | `record` starts with `--unattended`; the copy is at the top of every new day file (D63) |
| `telegram` | `trader` (TG_CHAT_ID set and a token), `summary`, `second_recipient` (the `[telegram]` settings in force), `second_reachable` (second recipient on, with a chat id and a token). Never a token or a chat id | Every `record` start (stage 8, D42) |
| `backfill` | — | Reserved for later stages |

A change in `alert_settings.changes`: `rule` (null for the outcome bands, `[telegram]` and `[lock]`; then
`section` is `"telegram"` or `"lock"`), `param` (null when a whole rule was
added or removed; `template` when an own rule changed its template), `old`, `new`, `direction` (`tighter` or
`looser`), `applied` (true: in force from this start; false: the locked value stays until the next trading day).
The settings lock reads the last `alert_settings` of the day's log. `alerts --replay` without `--config` reads all of
them (D105): the day starts with the first `effective` settings, and each record with an applied change begins a version
that applies from its `recv_ms`, stricter or looser (D156). A record with `first` or `new_day`, and one that changed only
sounds or `[telegram]`, replaces the settings of the version before it. A record without `lock` was made with the lock on.
The pages call the lock by the mode: on is Steady, off is Flexible (D179); what is stored is the same as before.

## Fills: `fills_<day>.csv`

One row per fill from the account stream, in log order. A fill seen twice (replay after a new stream)
is written once.

| Column | Meaning |
|---|---|
| `trading_day` | New York trading day of the fill time |
| `time_utc` | Fill time (`fill.time`, server clock) |
| `account_id` | Account |
| `market_id`, `provider`, `symbol` | Market |
| `order_id`, `fill_id` | Ids from the stream (equal so far: every order filled in one piece, api-notes) |
| `trade_no` | Row number of the trade in `trades_<day>.csv`; a `REVERSE` fill carries the trade it closes |
| `kind` | `ENTRY`, `ADD`, `REDUCE`, `EXIT`, `REVERSE`, from the position before and after the fill. The position before is derived from the fill: after − signed fill size |
| `order_fill_no` | 1, 2, 3… — fill number within its order |
| `side` | `buy` / `sell` |
| `size`, `price`, `notional` | Fill quantity, price, notional |
| `fee`, `realized_pnl` | As reported on the fill (`fee` is commission only; `realized_pnl` is before fees) |
| `position_side_after`, `position_size_after` | As reported on the fill |
| `bracket_role` | `stop_loss` / `take_profit` from the filled order, if it was a bracket |
| `source` | `stream`, or `rest` for a fill the stream never delivered, taken from `GET /v1/fills` to close a `gap` trade (D26). REST fill time = `settled_at` |

## Trades: `trades_<day>.csv`

One row per round trip: flat → flat. A reduction keeps the trade open; a reversal closes one trade and opens the next.

| Group | Columns |
|---|---|
| Identity | `trade_no`, `trading_day` (of the entry), `account_id`, `market_id`, `provider`, `symbol`, `side`, `entry_order_id`, `exit_order_id` |
| Time | `entry_time_utc`, `exit_time_utc`, `duration_sec` |
| Size | `entry_size` (whole first order), `max_size`, `adds` (by order), `partial_exits` (by order), `entry_fills`, `exit_fills` |
| Price | `first_entry_price`, `avg_entry`, `avg_exit`, `entry_notional_usd` |
| Result | `result_usd_gross`, `fees_usd`, `swap_usd`, `result_usd_net`, `firm_realized_pnl`, `result_bps` |
| Excursions | `mae_usd`, `mae_bps`, `mae_time_utc`, `size_at_mae`, `mfe_usd`, `mfe_bps`, `mfe_time_utc`, `price_source` |
| Risk | `stop_at_entry`, `initial_risk_usd`, `result_r`, `mae_r`, `mfe_r`, `risk_usd_max`, `size_at_max_risk`, `max_uncovered_size`, `no_stop_sec` |
| Exit | `exit_reason` (`STOP`, `TAKE`, `MANUAL`, `MANUAL_NO_STOP`, `LOCKOUT`, `LIQUIDATION`, `REVERSAL`, `SYSTEM`), `close_reason` (as sent by the firm) |
| Quality | `incomplete` (empty = trust the numbers; else a comma list), `sanity` (`ok` or a comma list of flags) |
| Environment | `env` (`sandbox` or `live`, from the `start` record before the trade; empty = unknown), the last column (D114) |

Definitions:
- `entry_size` = the whole first order; `adds` and `partial_exits` count orders, not fills.
- `entry_notional_usd` = Σ size × price over entry and add fills. `avg_exit` = size-weighted exit price.
- `result_usd_gross` = Σ fill `realized_pnl` (before fees). `fees_usd` = Σ fill `fee` (a reversal fill's fee is
  split by size between the two trades). `swap_usd` is empty until swaps are seen (api-notes, question 3).
  `result_usd_net` = gross − fees. `firm_realized_pnl` = `realized_pnl` of the firm's `position/closed`.
  `result_bps` = (avg exit − avg entry) / avg entry × 10 000, signed by direction.
- MAE/MFE: worst and best unrealized P&L of the open size, measured from the **average** entry at that moment,
  on `mark` ticks (D23) and fill prices (an exit fill counts with the size before it). Both are reported as
  non-negative amounts; `mae_bps` / `mfe_bps` likewise. MAE is never smaller than the loss of a single exit.
- Stops: working `reduce_only` stop orders on the closing side, bracket or plain. Several stops are applied
  farthest first, up to the position size (conservative). Evaluated at the end of each batch of frames that
  share one server `time` (D24).
- `stop_at_entry` = size-weighted trigger of the stops present at the end of the entry batch;
  `initial_risk_usd` = covered size × distance from average entry to it. Empty if there was no stop then.
  `result_r`, `mae_r`, `mfe_r` divide by it; `result_r` uses the **net** result, like the firm's journal.
  When `risk_usd_max` is more than 5% above `initial_risk_usd`, the screens put the dollars first and say how many times
  the risk grew (D103); the columns stay as defined here. When a loss is more than 5% above `initial_risk_usd` with the
  stop in place, they name what that risk leaves out: the loss past the stop and the fees (D118).
- `risk_usd_max` = maximum over the trade's life of the risk to the stops, `size_at_max_risk` its size.
  A stop moved past the entry gives negative risk.
- `max_uncovered_size` = maximum size not covered by any stop.
- `no_stop_sec` = total seconds the position was open with no stop at all. A bracket stop counts from its
  `requested_at` (the entry time), a stop edit from the frame time.
- `exit_reason`: from the firm's `close_reason` (`stop_loss` → `STOP`, `take_profit` → `TAKE`, `liquidation`,
  `reversal`, `system`); `user` → `MANUAL`, or `MANUAL_NO_STOP` if no stop was working at the exit.
  Without a `position/closed` frame: from the exit order type.
- `LOCKOUT` (D165) = closed by the firm as the trader turned on a Trader Lockout. The firm sends `user` for it too, so
  it is known only from what follows: back from the frame with `locked_out: true`, the closes at the market and the
  cancels with `user` that are each at most 2 s apart are the firm's. A trade whose close canceled a stop or another
  order itself (`reduce_only`) was closed by hand. A stop the firm canceled counts as working until the firm began:
  `no_stop_sec` and `max_uncovered_size` leave out what came after; time without a stop before that stays. Until the
  frame has come, a fraction of a second after the close, the trade reads `MANUAL_NO_STOP`, and it stays so when the
  frame was not recorded. A close by hand with nothing left to cancel, less than 2 s before a lockout, cannot be told
  from the firm's.
- `incomplete` values: `restart` (the recorder restarted while the trade was open and the firm did not replay
  everything since the last time heard, D120, or the entry is not in the recorded logs), `no_entry` (D119: opened
  while nothing was recorded, during a restart or an outage; the trade starts from the firm's position in the next
  snapshot: `entry_time_utc` = `opened_at`, `avg_entry` = `entry_price`, fees and gross result so far from the
  position; `entry_order_id`, `entry_size`, `first_entry_price`, `stop_at_entry`, R and MAE/MFE are empty,
  `no_stop_sec` and `risk_usd_max` count from the moment it was seen), `no_ticks` (no tick for the market during the
  trade), `open` (still open at the end of the log), `gap` (the stream missed part of the trade during an outage, D26:
  the position vanished from a later snapshot, changed size there, or a new entry arrived while it was open). A `gap`
  trade has its exit from a REST fill when one exists, otherwise empty exit columns; its excursions stop at the last
  stream frame before the gap. `tick_gap` (D27: the market data socket was down while the trade was open, from the
  last tick before a market `disconnect` or a restart to the first tick after it; MAE/MFE miss that stretch). Also, on
  a market subscribed and dropped while recording (D76): the trade is not inside one window of its market, from the
  first tick after a `subscribe` with `market` to the `until_ms` of its `unsubscribe` (or the market's last tick at a
  disconnect, an `idle` or a restart). So a position opened before its market was recorded is flagged. Logs without
  such metas are read as before. How long the trade had no price is on the screens, not in the CSV (D125).
- `sanity` flags: `firm_pnl_mismatch` (gross ≠ firm realized P&L), `mae_lt_loss` (MAE below the loss of a trade
  without partial exits).
- **A trade open across New York midnight** (D62), when the recorder ran through it (the new log opens with
  `rotate`): the day of the entry lists it as `open`. The day it closes lists it whole, entry, fees, MAE/MFE and risk
  included, with `trading_day` of its entry; its result counts on that day. A day in between lists it as `open` too.
  `fills_<day>.csv` holds the fills of its own day only. `trade_no` starts from 1 every day: first the trades held into
  the day, in the order of their entries, then those of the day by their first fill. In a log without the `midnight` line
  a held trade is numbered by its first fill of the day, or last when it had none. `rebuild` needs the logs back to the entry in the same folder, however many days that is; at most 14 logs without a `midnight` line are searched (D177).
- Known limits: if the recorder was stopped at midnight, nothing is joined and the new day's part is flagged
  `restart`.
- **The rules on such a trade** (D168): its stop, its size and its adds are judged by the rules and the plan of the day it
  was opened on until it is closed, and an alert stands in the file of the day it happens. To the new day it brings no
  trade, no loss and no entry, only money: the part of its result made since midnight, `net result − (net result of what
  was closed before midnight + the open part at the price of midnight)`, counts towards the day's limits in USD and R when
  the trade closes. Without a price in the `midnight` line, or with a part of the trade not recorded, that part is not
  counted and the screens say that it is not known. A trade in a log without the line is not judged.

## Alerts: `alerts_<day>.jsonl`

Written live by `record` (stage 7, D34) and by `alerts --replay` from the raw log and the alert settings
(`alerts.toml`, D33). A pure recomputation: rerunning it with the same settings gives the same file. `record`
rewrites the file when it starts, from the day's log so far, then appends each alert as it happens, also one of the day
before that comes after midnight. While it runs, a new day has its file from midnight on, so a day without one is a day the
alerts did not run. A live alert
can differ from the replay only in the rare case D34 describes. The file holds every alert, whatever the rule's
`channels`; the dashboard shows those of rules with `"dashboard"` in `channels`. No account, order or fill ids; accounts are numbered
in the order of their first trade, and `message` says `account 1`: the screens put the account's name there (D114).

The first line holds the settings the alerts were made with:

```json
{"type": "config", "source": "alerts.toml", "outcome": {"r_band": 0.1, "scratch_mode": "fees", ...},
 "rules": {"fast_reentry": {"template": "fast_reentry", "params_id": "add56479", "params": {...}}, ...},
 "telegram": {"summary": true, "second_recipient": false}, "lock": {"enabled": true}}
```

When rules changed during the day (D105, D156), a `settings` line stands where the change took effect: `recv_ms`,
`trading_day`, the fields of the config line as they apply from then on (a limit already reached and a session that ran
out as they were), and `loosened`. The alerts before it were made with the settings before it. After it an alert may
still have the `params_id` of the settings before: an entry in a pause that had begun, and something from before the
change that was learned after it.

When a day plan (stage 10b, D55) takes effect, a `plan` line follows, with the values that took effect (the ones
stricter than the settings, and with a start time the session start of `session_deadline`, `scheduled_break` and
`warmup`), by rule name, and `loosened`. Without the settings lock the values may also be looser (D105). `record` and
`alerts --replay` write it where the plan applies, and again after a `settings` line. The dashboard reads the last one
over the settings.

`loosened` lists what became looser: `rule`, `template`, `count` (of a `daily_limit`, else null), `param` (null: the rule
was turned off), `old`, `new`. For a plan: looser than the settings, or after the first entry than the plan before.

On a marked day (stage 10c, D57) `record` writes one `marked` line when `after_violations` is on: `day` and `weekday`
of the day before, `violations`, `after_limit` (an entry after a daily limit was among them), `last_ms` (the last
violation; `violations` is the number of rule breaks, D100), `action`, and `message` (true when the second recipient can be reached). The session screen reads it. A
replay does not write it. Whether a day is marked comes from the day before's `alerts_<day>.jsonl`, so a replay with
`after_violations` on needs that file beside the log to give the same alerts.

```json
{"type": "plan", "recv_ms": 1796977945558, "trading_day": "2026-12-11", "start": "09:30",
 "rules": {"max_trades": {"max": 3.0},
           "session_deadline": {"mode": "time", "start": "09:30", "timezone": "America/New_York"}},
 "loosened": []}
```

When a session of the day before may still go on (D93), a `session` line follows: `trading_day`, `account` (null before
the account's first trade of the day; written again with the number then), `start_ms`, `last_exit_ms` (null: no trade
closed yet) and `open` (a position was open). The session screen reads it; `alerts --replay` does not write it.

Then one line per alert, in time order:

| Field | Meaning |
|---|---|
| `type` | `alert` |
| `time_utc` | server time of the alert. A timed alert (no stop, deadline, stop late) carries the moment it became due; a limit the day had already passed when it was set, the moment it was saved (D156) |
| `trading_day` | New York trading day of `time_utc` |
| `account` | the account's place in the day (1, 2, ...), never the id or the firm's number; null for a `resting_order` on accounts without a trade that day |
| `env` | `sandbox` or `live`: the environment whose limits, pauses and rule breaks the alert counts in (D114). Absent in older files |
| `rule` | the rule's name in `alerts.toml` (`[rules.<name>]`) |
| `template` | the kind of rule: a behavior pattern or an own-rule template |
| `code` | what happened (table below) |
| `severity` | `info`, `pause`, `violation` or `limit` (D35); the screens call them quiet note, amber alert, red alert and limit (D138) |
| `message` | one short English line. A time of a minute or more is in minutes, "6 min 10 s" (D182); in older files every time is in seconds. The exact number is in `data` |
| `trade_no` | the trade's `trade_no` in `trades_<day>.csv`; empty for day-level alerts, and for a trade that the firm sent only after midnight: it stands in the log of the next day |
| `symbol` | market symbol of that trade |
| `side` | `long` or `short`: the side of that trade (D169). Absent in older files |
| `params_id` | 8-character id of the rule's effective settings; changes when they change |
| `data` | numbers behind the alert (seconds, sizes, streak, limit value) |

Default levels (D35): `pause` for `fast_reentry` and `loss_streak` (think before the next entry); `violation` for
`no_stop`, `stop_widened`, `size_increase`, the own-rule templates `stop_within`, `no_add_to_loser`, `trading_hours`, for an
entry or an add after a deadline or a limit, and for an entry during the pause of a losing streak (D133; `info` when the
rule is set to `info`); `limit` for `state_counter`, `session_deadline` and `daily_limit` (the session is
over); `info` for `no_stop_short`. Stage 7b (D37, D40): `pause` for `size_vs_base`, `peak_giveback`, `tilt_burst`,
`same_side_chain`; `violation` for `cross_account`; `info` for `warmup` (off by default). Stage 10b (D55): `info` for
`risk_zone`, `pause` for `scheduled_break` (both off by default) and for an entry during the break's countdown (D133;
`info` when the rule is set to `info`, D169). `pause` for `no_plan` (D133), which takes only `info` and `pause` (D169). A rule's `severity` in `alerts.toml` overrides its main level.

| Code | Rule | When |
|---|---|---|
| `fast_reentry` | `fast_reentry` | entry `min_sec`…`window_sec` after a losing trade closed; never for a reversal in one order |
| `loss_streak` | `loss_streak` | the `losses`-th loss in a row (and every loss after it); starts a countdown |
| `entry_in_countdown` | `loss_streak`, `size_vs_base` | entry before the countdown ended; with a pause of each on one account, only the rule whose pause ends later reports it (D104) |
| `no_stop` | `no_stop` | position without a stop for `alert_sec` |
| `no_stop_short` | `no_stop` | (info) a stretch without a stop that ended after `quiet_sec` but before `alert_sec` |
| `stop_widened` | `stop_widened` | the stop is further from the entry than the trade's first one by more than `tolerance_pct` of its distance (once per trade, D98). Moves within `window_sec` of the entry still set the first stop. Of several stops the farthest counts. `data`: `first_stop`, `stop`, `times` (the distance against the first), `after_sec` |
| `size_increase` | `size_increase` | an add more than `entry_window_sec` after the entry; one alert per order, at its first fill (D89) |
| `state_limit` | `state_counter` | the counted alerts of the day reached `threshold` (once) |
| `entry_after_state_limit`, `add_after_state_limit` | `state_counter` | an entry, or an order that adds to a position, after that (D133); none when the rule's level is not `limit` |
| `session_deadline` | `session_deadline` | `minutes` after the session start (once): the day's first fill, or a fixed `start` (the day plan's start time). A session past New York midnight keeps its deadline while the account trades on (D93): `data` then has `carried`, `start_ms` and, with no position open, `new_session_ms`. Any other deadline from the first fill has `next_session_ms`, when the next session can start (null with a position open) |
| `entry_after_deadline` | `session_deadline` | entry after the deadline; in a session past midnight `data` has `carried` and, with no other position open, `since_exit_sec`, the rest since the last trade closed (a new session needs 4 hours) |
| `add_after_deadline` | `session_deadline` | an order that adds to a position after the deadline (D133) |
| `daily_limit` | template `daily_limit` | the limit on trades, losses, USD loss, R loss or rule breaks reached (once). Rule breaks (`count` = `breaks`, D99) are counted over all accounts, as "Rule breaks today" on the session screen. `data` has the rule's `count` (before D133 only for rule breaks) |
| `entry_over_limit` | template `daily_limit` | entry after the limit was reached; for rule breaks on any account, but not the entry that reached the limit, nor its copy within 5 s |
| `add_over_limit` | template `daily_limit` | an order that adds to a position after the limit was reached (D133), except to the trade that reached a limit on trades: it is the last one allowed. After a limit on rule breaks it is `add_after_close` |
| `stop_late` | template `stop_within` | no stop `seconds` after the entry |
| `add_to_loser` | template `no_add_to_loser` | an add (not a fill of the entry order) worse than the average entry |
| `outside_hours` | template `trading_hours` | entry outside `start`…`end` |
| `size_vs_base` | `size_vs_base` | risk at the stop above `base_usd` × `k`, checked whenever the risk grows: at the entry, at the first stop, after an add, when the stop moves away (once per trade, D98; silent while `base_usd` = 0) |
| `risk_pause` | `size_vs_base` | a trade with a `size_vs_base` alert closed, won or lost: a countdown of `pause_sec` starts (D104; level `pause`; none with `pause_sec` = 0 or the rule's level set to `info`). `data`: `countdown_sec`, `risk_usd` (the largest at the stop), `base_usd`. A trade closed on a later trading day than its alert starts none |
| `peak_giveback` | `peak_giveback` | the day's closed result `giveback_pct` or more below its peak, once the peak reached `min_peak` (once a day) |
| `tilt_burst` | `tilt_burst` | `entries` entries or a loss of `loss_r` R within `window_min` (once per burst) |
| `same_side_chain` | `same_side_chain` | the `reentries`-th re-entry after a loss on the same symbol and side, each at a worse price, each within `window_min` of the previous exit |
| `warmup` | `warmup` | entry within `minutes` of the session start: the first fill (not the first entry itself) or a fixed `start` |
| `cross_account` | `cross_account` | entry while another account is in a pause (a running countdown, at every level but `info`, D178) or reached a `limit` today |
| `risk_zone` | `risk_zone` | the account's closed result for the day reached `threshold` USD, the trader's good-day mark (once a day; off by default) |
| `scheduled_break` | `scheduled_break` | `after_min` after the session start (the first fill or a fixed `start`): a break of `minutes` begins, with a countdown, held until "I'm back" (once a day, counted across New York midnight like the deadline, D93; off by default) |
| `entry_in_break` | `scheduled_break` | entry during the break's countdown |
| `no_plan` | `no_plan` | the first entry of the trading day, on any account, before a day plan was saved (D133): once a day, also after "No session today". Only with the day plan turned on (`day_plan` in the raw log). A reminder: no rule break, whatever its level |
| `firm_limit` | `firm_limit` | the firm's new daily loss limit reached the stream while a position held over midnight was open (D176): once a day per account, without a trade number. `floor`, `allowance` (from the equity at midnight down to the floor) and, when every position has a stop for its whole size, `left_at_stop`, in USD. `info`, or `pause` when `left_at_stop` is 0 or less; never a rule break; always on |
| `resting_order` | `resting_order` | a limit or stop order that can open or enlarge a position, placed after the day was over or during a pause, and still working 5 s after the first one placed (D186, D191). One alert for all accounts, timed by the first order; the next one in the same state at the earliest 5 min later. `state` (`ended`, `limit`, `session`, `alerts`, `pause`, `break`), `orders` (copies included), `accounts` (their numbers; an account without a trade that day has none yet) and `env`. `account` is the first of `accounts`, or null. `pause`, never a rule break; always on |
| `entry_after_close` | `day_closed` | entry on any account after the trader ended the day (the `close` press); after a close by the limit on rule breaks it is `entry_over_limit` |
| `add_after_close` | `day_closed` | an order that adds to a position after the close, the trader's or the limit's (once per order; not the rest of the entry order, nor the add that reached the limit) |
| `entry_on_marked_day` | `after_violations` | entry on any account on the day after a day of violations (D57; `action` `alert` or `message`) |

Rules changed during the day (D156). A limit (`daily_limit`, `state_limit`, `session_deadline`) that the day has already
passed when the rule is turned on or made stricter comes at that moment, without a trade; the entries and adds after it are
reported, those before are not. `entry_in_countdown` and `entry_in_break` come for every pause and break that has begun,
also after its rule changed or was turned off, with the level it had when it began. A `scheduled_break` turned on in the
middle of its time has what is left of it as `countdown_sec`. The time of `no_stop` and `stop_late` counts from the save
when the rule is turned on or made stricter, and never later than by the settings before; `no_stop` counts a position that
was open then, `stop_late` only later entries.

The codes `add_…` of a limit come once per order. The rest of an order that began before the limit, the entry order
included, is not reported.

One day context across accounts (D37): every alert with a countdown (`loss_streak`, `risk_pause`,
`scheduled_break`) but a quiet note, whatever its level (D178), and every other `limit` alert is noted per trading day for all accounts; `cross_account` reads it. Every other piece of rule
state stays per account. `data` of the 7b alerts: `size_vs_base` — `risk_usd`, `base_usd`, `ratio`, `at_entry`
(false: above it only later, by a late stop, an add or a moved stop), `day_net_usd`, `below_peak_usd`; `peak_giveback` — `unit`, `peak`,
`result`, `giveback_pct`; `tilt_burst` — `kind` (`entries` or `loss_r`), `entries`, `loss_r`, `window_min`;
`same_side_chain` — `reentries`, `price`, `previous_price`; `warmup` — `after_min`, `minutes`;
`cross_account` — `other_account`, `state` (`pause` or `limit`), `other_rule`, `left_sec` (pause only).
Stage 10b: `risk_zone` — `result`, `threshold`; `scheduled_break` — `countdown_sec`, `after_min`;
`entry_in_break` — `left_sec`. A `scheduled_break` alert is a pause with a countdown, so it is noted in the day
context like a losing streak's. Stage 10c (D56): `day_closed` is a `violation` (D168; a day recorded before may have a `pause`); it is always
on (D161), and a file with `enabled = false` or `info` is read as `pause`. Both its codes carry `after_sec`, the time since the
close. `after_violations` (D57) is a `violation`, off by default:
`violations_before`, `after_limit`.

Loss, scratch and win (D30, D33): with a stop at entry, net result within ±`r_band` R is a scratch. Without one,
by default the gross result within ±`fee_multiple` × the trade's own fees is a scratch, so the band follows the
instrument and the position size; `scratch_mode = "usd"` uses a fixed `usd_band` on the net result instead.
A trade flagged `gap` or `restart` has an unknown outcome and does not change the streak. One flagged `no_entry` alone
has a known result (D119) and counts.

An alert about an entry found after a restart (D119) carries the time of the entry in `time_utc`, so it can be older than
the line before it.

## Day report: `report_<day>.html`

Written by `rebuild` and when `record` stops: one self-contained page with the day view as JSON inside. Nothing reads
it back. Stage 10d (D58) added the chronology and the past days, D150 gave them to every account.

Each item of `accounts` has `short` (its name inside a row), `chronology`, `breaks` (its rule breaks, null when the alerts
did not run), `days` (how its recorded days ended, up to this one) and `days_elsewhere` (how many more recorded days had
closed trades on other accounts only). With several accounts the view has a `chronology` too: the moments of the trader,
each with `on`, the accounts it was on ("" for all of them). It has no result, no peak, no path and no limit;
`elsewhere` has the entries after the first limit on accounts that had not reached theirs. `flags` says for each flag of
a trade how many trades it is on and where, and `partly` of a row in `session.trades` which copies are closed while others
are still open. `limit_set` is whether a daily limit was on, null when the alerts did not run. No account id is in the page.

`fact` of an account, and of the view with several accounts, is the sentence at the top (D183), or null: `key`
(`after_loss`, `risk`, `held`, `peak`, `stop`, `looser`), `text`, `note` with the number of cases ("" for none) and `time_ms`,
which the page puts in place of `{t}`. `first_stop_sec` of a trade is how long after the entry its first stop came, null
without one. The times in `settings` are by the server clock.

How the values are defined:

| Value | Definition |
|---|---|
| Closed result over time | sum of `result_usd_net` of the trades of one account closed so far. The peak is its first maximum, shown when above zero |
| Minutes | from the first entry of the day |
| First sign | the earliest `fast_reentry`, `size_increase` or `size_vs_base` alert |
| First rule break | the earliest violation, as counted by the check-out |
| Daily limit reached | the earliest `daily_limit` alert on the account. The limit on rule breaks is one for all accounts (D99): its alert counts on each of them |
| Result at the limit | trades of the account closed by then, or within 5 s after it |
| Entries after the limit | entries on the account after that moment; after a limit of all accounts, a copy of an earlier entry is not a new one |
| Urge followed by an entry | an entry within 10 minutes after the press |

Categories of a past day: `plus` (zero or more, limit not reached), `loss` (a loss, limit not reached), `kept` (limit
reached, no entry after it), `after` (limit reached, entries after it), `unknown` (no `alerts_<day>.jsonl`, or no
daily limit was on that day). A limit that was reached decides the category whatever the result. Days without a
closed trade of the account are left out; days with a raw log but no trades table are named. A day is marked `*` when a trade is
flagged `gap` or `restart`.

`chronology.counted` (D161; null when the alerts did not run) has `of`, the trades that count under the rules of the day,
`clean`, those of them without a rule break, `late`, the rule breaks after the end of the day in trades that do not count,
and `breaks`, all others. `breaks` of an account is null also when nothing could be broken that day and nothing was.

## The time of the rules in the view

`rules.watch` (D161) says when the day had something to break, from the `config` and `settings` lines of its alert file; null
when the file is missing or names no rules. A report written before has no such field.

| Field | Meaning |
|---|---|
| `spans` | from when until when, epoch ms by the server clock; null is the start of the day, or no end |
| `now`, `ever` | something can be broken now; it could at some time of the day |
| `when` | the time beside a count of a part of the day ("since 10:30"), null for a whole day and for none |
| `head`, `where` | the same as a sentence, and what is outside of it ("before that") |
| `day` | why the day had nothing to break; null when it had |
| `reason` | why nothing can be broken now; null when something can |
| `signs` | which of the three signs of the day a rule watched for |
| `unset` | the risk rule is on and the usual risk is not set |

The facts of the check-out have the words of it as `watch`, with `outside`: how many trades are not in the count. `urges_calm` and
`urges_over` there are the urge presses without an entry in the 10 minutes after them, and those whose 10 minutes are over.
`GET api/sounds` has `off`, a sentence for each sound without a rule that is on, and `top`, the two parts of the sentence above
the list or null.

## Sounds in the view

`sound` of the session screen's view (D134) is there only where sounds are played: `page` (true: this page plays them,
false: the program does), `on`, `volume`, `told` (the alerts of the last minute that have a sound: `id`, growing,
`sound`, `rank`, 0 the most urgent) and `repeat`, null or the cause that repeats: `id`
(`<row>:<account>:<trade>:<since, epoch ms>`), `kind`, `sound`, `gap_sec`, `until` (words), `muted`.

## Results of several accounts in the view

The results of two accounts are never summed (D147). `results` of the signal and of the check-out's facts has one item
per account: `name`, `usd` and `note` (its R and what the R covers, or why there is none), all in words. It is empty with
one account and before the first closed trade; `day` and `result` then say the day in one line. `each` of a row in
`positions` or `trades` has the same for an entry copied to several accounts: `name`, `usd`, `note` (the fees of an open
position, the R of a closed trade) and `more` (the part already taken, or what explains the R). The row's own `result` is
empty then.

With more than three accounts (D149) `each` goes from the lowest result up, and the row has `folded`, the few lines the
screen shows first: `who` ("9 accounts" or up to two names), `usd` (a number or a range), `each` (true when that number
is of each of several accounts), `note` and `more`. `folded` is empty with fewer accounts. Beside `results` stands
`summary`, null with fewer accounts and before the first closed trade: `counts` (`n` and `text`: up, down, at zero, with
no closed trades) and `ends` (`text` and `usd`: the lowest and the highest). An item of `accounts` has `short`, its name
without the environment, and with more than three accounts `row`: `usd` and `r` of its day, `risk` (USD at the stops,
"no stop" or "flat") and `more`. `sizes` of a position says how many accounts have which size, when more than three
differ. `key` of a row in `positions` and `trades` names its entry and stays the same while the day goes on.

## One account in the view

`by_account` of the session screen's view (D143) is null with fewer than two accounts. `accounts` has one part per
account: `no`, `name`, `day` (its result in words), `positions`, `trades` and `alerts` (the rows of the whole screen, for
this account only), `facts` and `kept` (its own figures) and `open`: `count` (open positions), `no_stop` (those without a
stop now), `alerted` (those of them already reported) and `risk` (USD at the stops, in words, or what they bring after fees once they are past the entry; null when one has no
stop). `common` has the `facts` and `kept` that count over all accounts. A line that closed the day is in the alerts of
every account.

## What was not kept in the view

`today.kept` and the `kept` of an account have `key`, `label`, `value` and `missed`; the risk item has `why` when some of its
misses had no stop. `breaks` beside `kept` has every rule break of the day (D203), one item for each thing that was broken:
`text` ("Fast re-entry"), `count` and `level`, the gravest of its alerts: `limit`, `violation` or `pause`. The counts add up
to "Rule breaks today". Up to 0.4.25 there was `others`, only the breaks that no missed item was about. The items of
`plan` have a `label` and a `value`, and every number the trader set is in the value.

## The rule after a loss in the view

`today.facts` of the session screen's view has the item "Since the last loss" with `since_ms`. While the trader's rule
against a fast re-entry runs (D160) that item also has `rule`: `text` and `value` ("your rule: no new entry for", "1 min") and
`until_ms`, the server time at which it ends for the last account. Without `rule` only the time is shown. `rules.reentry_sec`
is the length in seconds, null when the rule is off or not on the screen.

## Hosted version: `view.json` and `inputs/<id>/`

On the server (D75) the trader's folder is `traders/<id>/`, written only by the trader's worker. `view.json` there is
the session screen's view of the day (the same object the PC's `api/view` answers) with `written_ms`, the server
clock when it was written; it is replaced whole every 2 s while a page of the trader is open, and the website does
not serve one older than 10 s.

What the trader does on the website waits in `inputs/<id>/inbox/`, one JSON object per file named
`<recv_ms>-<random>.json`, applied in name order and then deleted (`rules` leaves the sounds of `alerts.toml` as they
are):

| `kind` | Fields | Applied as |
|---|---|---|
| `press` | `press` (`back`, `urge`, `close`), `server_ms` | a line of `presses_<day>.jsonl` |
| `plan` | `plan` (`rules`, `start`, `state`) | a line of `plan_<day>.jsonl` |
| `no_session` | — | a `no_session` line of `plan_<day>.jsonl` |
| `checkout` | `day`, `answers` (`irritation`, `note`) | a line of `checkout_<day>.jsonl` |
| `rules` | `toml`: the text of `alerts.toml` | `alerts.toml`, then the rules in force under the settings lock |
| `first_rules` | `answers`: `{question: {"answer": "rarely" or "happens", "chosen": bool}}`, empty for the first step and "Just record" | `first_rules.json` (D140, D187) |
| `sounds` | `values`: the settings of `[sound]` that change, without file paths | `[sound]` of `alerts.toml`, at once |
| `mute` | `id` of the cause, `on` | `sounds_muted.json` (D134) |
| `display` | `process_mode`, `day_plan` and/or `hide_accounts` | `display.json` |
| `session` | `markets` (up to 3, `provider:COIN`) | a line of `session_<day>.jsonl` (D76) |

Every input has `recv_ms`, the time of the action, epoch ms. `inputs/<id>/watching` is touched by the website while a
page is open; its time is all it carries.

`session_<day>.jsonl` (D76): "Start session", one JSON object per line, appended.

```json
{"type": "session", "kind": "start", "markets": ["composite:XYZ100"], "recv_ms": 1797310000000}
```

A session is on from the first start of the day to the first `close` press; the markets are those of the newest start
before it, so a later start while it is on changes its markets ("Save markets", D78). A start after the
`close` is kept and starts nothing. While a session is on, the worker records the prices of
its markets; with or without it, the market of every open position and the three markets traded last that day (D125).

`markets.json` (D76): `recv_ms` and `markets`, the list the website's picker offers, from the newest `GET /markets`:
per market `market` (`provider:coin`), `provider`, `symbol` (the short name), `coin` (the stream name),
`default_venue`, `supported` (false for a coin `provider:coin` cannot carry) and `day_volume_usd` (D144: what was traded
in 24 hours, null when the firm sends none). `volume_ms` is the time the volumes were read, null before the first read.
Replaced whole.

## Presses: `presses_<day>.jsonl`

Written by the session screen (stage 10a, D53) when the trader presses a button; not part of the raw log and not
rebuilt from it. One JSON object per line, appended; the day is the New York trading day of the PC time.

```json
{"type": "press", "kind": "back", "recv_ms": 1794840200000, "server_ms": 1794840199920.0}
```

| Field | Meaning |
|---|---|
| `kind` | `back`: "I'm back" on the pause screen. `urge`: the urge-to-enter button. `close`: "End the day" (stage 10c, D56); the first one of a day counts, there is no undo |
| `by` | only on a `close` line: `limit` when the limit on rule breaks closed the day (D99). Absent on a press |
| `env` | `sandbox` or `live`: the environment the press belongs to (D114). Absent in older files: then the one recorded at `recv_ms` |
| `recv_ms` | PC time of the press, epoch ms |
| `server_ms` | Server time the screen showed at the press (the PC time mapped by the newest frame's offset, D24); `null` if unknown |

Readers skip lines that do not parse or have an unknown `kind`. When `server_ms` is `null`, the offset of the
newest frame in the raw log maps `recv_ms` to server time; the alert rule for a closed day takes `recv_ms` as it is.

A pause from `loss_streak`, `risk_pause` or `scheduled_break` ends at the first `back` press no earlier than 2 s before the countdown's end (counted
from the end), or when the day is over: at its first limit or its close, at the countdown's end at the earliest (D142).
An entry from the end of the countdown to that moment gets `pause_entry` in the report view: `"streak"` or `"risk"`
("Entry during the pause, before I'm back") or `"break"` ("Entry during the break, before I'm back"), else `false`. The
screens leave this tag out on a trade that has `entry_in_countdown` or `entry_in_break` (D184). The live session screen creates the file, empty, at the first
pause of the day, so a pause waits for the press even when nothing was pressed before it. With no presses file for
the day (recorded before stage 10a, or the live screen was not open) no entry is tagged: the countdown alone ends
the pause, as in `alerts`. Urge presses are counted and shown with the time of the last one.

## Day plan: `plan_<day>.jsonl`

Written by the plan page (stage 10b, D55) when the trader saves the day plan; not part of the raw log and not
rebuilt from it. Each save appends the whole plan as one line; the day is the New York trading day of the PC time.

```json
{"type": "plan", "recv_ms": 1796977945558,
 "rules": {"size_vs_base": {"base_usd": 40.0}, "max_trades": {"max": 3.0}},
 "start": "09:30",
 "state": {"sleep": 4, "pressure": 3, "composure": null}}
```

| Field | Meaning |
|---|---|
| `recv_ms` | PC time of the save, epoch ms. The engine applies the version from this moment on |
| `rules` | by rule name (`[rules.<name>]`), the plannable settings that differ from `alerts.toml`: `base_usd` of `size_vs_base`, `max` of a `daily_limit`, `threshold` of `risk_zone`, `losses` and `countdown_sec` of `loss_streak`, `minutes` of `session_deadline`, `after_min` and `minutes` of `scheduled_break` |
| `start` | the session start, `HH:MM` New York time, or `null` (the session starts at the first fill). One start for `session_deadline`, `scheduled_break` and `warmup` |
| `state` | `sleep`, `pressure` (outside pressure), `composure`: 1 to 5, 5 the best, each described on the screen, or `null`. Stored, never judged |

A value must be equal to or stricter than the setting in force (the settings lock's order, D38); the screen keeps
Start off while one is looser, the server refuses it, and a reader ignores it. After the day's first fill the
screen accepts only values equal to or stricter than the latest version, and the start stays as it was. With the
settings lock off (D105) any value in the rule's range is accepted, before and after the first fill. Once the day is
ended, by the trader or by a limit, no plan is saved any more (D145).

"No session today" is a line of its own, `{"type": "no_session", "recv_ms": ...}`: not a plan, so a later Start
that day opens the plan again. With answers about the trader's state it has them under `state`, as a plan does (from
0.4.16, D145); without any the field is left out. The page shows the answers of the later line of the two. Readers skip
lines that do not parse.

## Check-out: `checkout_<day>.jsonl`

Written by the check-out screen (stage 10c, D56) when the trader saves; not part of the raw log and not rebuilt from
it. One JSON object per save, appended; the last one counts. `<day>` is the day the check-out is about, which may be
earlier than the day it was saved.

```json
{"type": "checkout", "recv_ms": 1796977945558, "irritation": 3, "note": "Stop after two trades."}
```

| Field | Meaning |
|---|---|
| `recv_ms` | PC time of the save, epoch ms |
| `irritation` | irritation over the day, 0 to 10, described on the screen, or `null`. Stored, never judged |
| `note` | one line for the next session, at most 200 characters, or `null`. The next day plan shows it |

The facts on the screen are not stored: they are computed from the raw log, the alerts and the presses each time.
"Rule breaks" is the count of the session screen (D100): one rule in one trade is one, and copies of one entry, the same
market and side on several accounts within 5 s, are one (D169). Readers skip lines that do not parse.
