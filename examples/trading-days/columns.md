# What is in these files

Ten trading days of one trader, on one account. `XYZ100` is the Nasdaq 100 perpetual. The results, the risk, the times without a stop and the alerts were counted by
Trade Blackbox. All times are New York time. `trade_no` starts again at 1 every day, so
a trade is named by its day and its number. An empty cell means unknown or not there.

## trades.csv: one row per trade, from flat to flat
- `sec_since_last_exit`: seconds from the close of the trade before to this entry; empty for the first trade of a day.
- `entry_size`, `max_size`: size of the first order, and the largest size held. `adds`: orders that made the position bigger.
- `result_usd_net`: result after fees. `mae_usd`, `mfe_usd`: the worst and the best open result during the trade.
- `stop_at_entry`: the stop there was at the entry; empty means there was none.
- `initial_risk_usd`: the loss at that stop, 1 R. `result_r`, `mae_r`, `mfe_r` are in R, empty without a stop at the entry.
- `risk_usd_max`: the largest risk during the trade. Above `initial_risk_usd` means that the risk grew.
- `no_stop_sec`: seconds the position was open with no stop at all.
- `exit_reason`: STOP, TAKE (target), MANUAL (closed by hand).
- `incomplete`: empty means the numbers can be trusted.

## days.csv: totals of each day, already counted

## rules.csv: the trader's own rules, the same on all days
- `max_trades`, `max_loss_usd`: the most trades and the largest loss of a day. After either, the day is over.
- `session_deadline`: the day is over this many minutes after the first entry.
- `size_vs_base`: the risk of a trade stays below the usual risk `base_usd` times `k`.
- `fast_reentry`: no new entry within `window_sec` after a losing trade.
- `loss_streak`: after this many losses in a row, no entry for `countdown_sec`.
- `no_stop`: a position is not left without a stop for `alert_sec`; a shorter time gives a quiet note.
- `stop_widened`: the stop is not moved further away. `no_add_to_loser`: nothing is added to a losing position.
- `peak_giveback`: a warning, not a rule that can be broken: a large part of the day's profit was given back.

## alerts.csv: every alert
`level`: `violation`, `pause` and `limit` are the serious ones; `info` is a quiet note. A `limit` line says that a limit
was reached, which breaks nothing by itself; an entry after it does. Several alerts can belong to one trade.
