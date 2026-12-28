# What is in these files

One trading day of one trader. The results, the risk, the times without a stop and the alerts were counted by Trade
Blackbox. All times are New York time, and the trading day runs from midnight to midnight there. `account` is the name of
the account as Trade Blackbox shows it; the full number is not in these files. An empty cell means unknown or not there.

## trades.csv: one row per trade, from flat to flat
- `trade_no`: counts the trades of the day over all accounts.
- `carried`: `yes` means that the position came over midnight from the day before.
- `entry_size`, `max_size`: size of the first order, and the largest size held. `adds`: orders that made the position bigger.
- `outcome`: `win`, `loss` or `scratch`, closed near zero. `result_usd_net`: result after fees. `mae_usd`, `mfe_usd`: the worst and the best open result during the trade.
- `initial_risk_usd`: the loss at the stop there was at the entry, 1 R. `result_r`, `mae_r`, `mfe_r` are in R, empty
  without a stop at the entry.
- `risk_usd_max`: the largest risk during the trade. `risk_grew`: how many times the risk at the entry that was.
- `no_stop_sec`: seconds the position was open with no stop at all.
- `exit_reason`: STOP, TAKE (target), MANUAL (closed by hand), others as the exchange names them.
- `incomplete`: empty means the numbers can be trusted; a word says that a part of the trade was not recorded.

## days.csv: the day of each account, already counted
- `won`, `lost` and `scratch` are the outcomes of the closed trades. `open`: still open at the end of the recording.
- `net_r`: the sum in R of the trades with a stop at the entry; the others are not in it.
- `rule_breaks`: `unknown` means that nobody counted, for example because the alerts did not run.
- `daily_limit_reached`: when a limit the trader had set ended the day; empty means it was not reached.

## rules.csv: the trader's own rules that were on this day
- `rule` is the name alerts.csv uses, `what` says what it is about, `settings` are the trader's numbers.
- `from_new_york`: empty means from the beginning; a time means that the rule was set, changed or turned off then.
- An alert can name a rule that is not here: a few are always on and are not the trader's choice.

## alerts.csv: the alerts of the day
- `level`: `violation`, `pause` and `limit` are the serious ones; `info` is a quiet note. A `limit` line says that a limit
  was reached, which breaks nothing by itself; an entry after it does. Several alerts can belong to one trade.
- The account `all accounts` stands for a limit that counts every account together and ends the day on each of them.
