# Changelog

All notable changes to this project. Format based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/);
the Python package follows [Semantic Versioning](https://semver.org/) (`0.x` while in development).
Every entry carries the date the change was made.

## [Unreleased]

### 2027-01-02 — A new icon (D212)
- The icon is an orange flight recorder box with white slanted stripes and a dark slot. The one before was half black, and
  its rivets and bar looked like a face.
- It is the same drawing in the browser tab of every page, on the website, in the Windows program and in the
  demo, and on `TradeBlackbox.exe`. A day report written before keeps its own icon.
- The first page of GitHub Pages and the page that says a demo report cannot be made now have the icon too.

### 2027-01-02 — The beta can be by invitation (D211)
- `users.sh invite-only on` lets only invited accounts connect an API key; `off` ends it, and alone it tells the state. It is
  off by default and needs no restart. Who is connected stays connected.
- `users.sh invite ID` keeps a place for an account, whether or not it asked for one, and tells it by mail. `uninvite ID`
  withdraws it. `admit N` invites the first of the waiting list as before.
- An invitation belongs to the account: it stays when the trader disconnects or changes the key.
- `users.sh list` shows who is invited, who asked for a place, how many places are promised and whether the setting is on.
- A mail of an invitation that could not be sent is reported, and `invite ID` sends it again.
- The place of a trader is asked for once more at the moment the key is stored.

### 2027-01-02 — A stop on a part of the position, and an ended day with an open risk (D209)
- Session screen: with a stop on a part of the size the position says "stop 105.00 on 1 of 2" and "risk not bounded", and
  never "locked". "Open risk at stop", the block of the account, the table of many accounts and the day report say the same.
- Once the rest has been without a stop for the time of your rule "Position without a stop" (or "Stop after the entry"), the
  large signal is amber: "The stop is on 1 of 2 only." It has no sound and no message, and is no rule break. With both rules
  off there is no signal, and the position still says it.
- The same signal, "No stop on 1 position.", comes when the stop was removed and only "Stop after the entry" is on: that rule
  speaks of the time after the entry only. With "Position without a stop" on, its alert reports it as before.
- The block of an account without a stop is amber whenever the large signal is amber for it.
- "Day ended" and "Ready for a new session" are no longer green over a position that has no stop and no alert to come, one
  with a stop on a part of it, or one that is not followed: "Day ended · no stop on 1 position", in amber.
- A position with a full stop looks as before. No rule, count or alert changes.
- With several accounts: "Ready for a new session" no longer takes the place of "This trade broke your rules." while such a
  trade is open on another account. The block of that account says "Rule break", and the new session is the last line
  (D210).

### 2026-12-30 — The website has a new address
- The website is at [tradeblackbox.app](https://tradeblackbox.app/). The links in the README, the guide and the roadmap lead
  there.

## [0.4.27] — 2026-12-29

### 2026-12-29 — The guides and the pictures for 0.4.27
- `docs/docker.md`: what the update to 0.4.27 needs. Going back to 0.4.26 needs no step on the server. `docs/runbook.md` says
  what holds for the Windows program.
- The pictures of the README, the guide and the start page show the new screens. `docs/testing.md` has the steps for D208.

### 2026-12-29 — The screens: layout and words (D208)
- Day report: the sides are 56 px, 24 px up to 1180 px and 16 px on a phone, as on the other pages. The table of the trades
  is no longer cut on a narrow window: closer columns from 1024 px, one block for each trade below that.
- Day report on a phone: the name in the header has the size it has elsewhere, and the time from the first sign to the last
  entry begins at the left edge.
- The second line of a long tag begins under its text, and the two sizes of an add stay on one line.
- The session screen keeps the place of its first card until the figures arrive and shows no empty cards.
- The session screen and new day reports end with the line of every other page: the version, the privacy page and "Send
  feedback". A report written before keeps its own line.
- The first question on a phone has no empty space in the card "Flexible". "Settings" has one style of headings.
- "Both accounts" in place of "all 2 accounts". With one account its name is no longer on every alert and trade.
- A large loss in R is named so, "Loss of 3.3 R in 10 min", and not "Burst of entries", in the alert, "Rule breaks", the
  check-out, the report and Telegram.
- The limit on rule breaks ended the day after another limit was reached: the large card says it with the time, and does not
  mention a next session. Its line in the alerts is marked "Limit", not "Quiet note".
- "Stop within 1 min, also if removed" in place of "not removed", and "2 trades" in place of "2 times" for breaks in trades.
- After the end of the day "Check-out" is the main button. The plus and minus of a trade have no disc around them, which
  looked like a button. No count and no alert changes.

### 2026-12-29 — A test of the messages no longer depends on the speed of the machine
- `test_unattended.py`: the test of two recipients waits until the delivered message has left the list. It failed once in CI
  on a slow machine. The program is the same.

### 2026-12-29 — Beta terms: prices for 90 days, accounts without trades (D129)
- "Privacy and beta terms" says that the recorded prices of a day may be deleted after 90 days, while trades, alerts and
  reports stay, and that the recording of an account without a trade for 30 days may be paused, with an email at least
  7 days before. Nothing is deleted or paused yet: both are in the roadmap, H4 part E.
- The same page names every kind of email, what the author is told by email, and what the browser keeps; after a deletion
  the author's emails about the account are deleted too. The roadmap has a command that mails every trader, before the
  small beta opens.
- `CLAUDE.md`: a text that promises something not built yet comes with its line in the roadmap.

### 2026-12-29 — The comparison of the price files is removed (D207)
- `BLACKBOX_CHECK_LOG` and the second copy of the log in `check/` are gone: the setting did its work in the first days of
  the hourly price files (D128). The recording itself is the same. A line with this setting in `keys.env` has no effect.

### 2026-12-29 — The checks of a pull request run in six processes (D206)
- `scripts/check.sh` runs up to six test processes at a time instead of four, still at most half of the processors: 80 s
  instead of 99 s on a PC with 12 threads. The tests are the same.

## [0.4.26] — 2026-12-29

### 2026-12-29 — The guides and the pictures for 0.4.26
- `docs/docker.md`: what the update to 0.4.26 needs. Going back to 0.4.25 needs no step on the server. `docs/runbook.md` says
  what holds for the Windows program.
- The pictures of the README and the guide show the new card "Today".

### 2026-12-29 — The prompt for a finished day asks for a story with few numbers (D205)
- The answer to the first detailed prompt was hard to read on a day with several accounts. The new one asks the AI to look at
  everything and to write only what matters: in plain words, at most two numbers in a paragraph, no prices, sizes or tables,
  and accounts without their numbers.
- The file of a day and the ten sample days hold data only, the prompt is no longer in them. You copy it from the page, or
  write your own: the page says so after the download.

### 2026-12-29 — A stop past the entry: its result after fees, and a scale (D204)
- "Locked at stop" was counted by the price alone, so a stop a little past the entry could read as a profit where the fees
  make it a loss. The position now says "+$20.25 locked at stop after fees", for what is still open, with the commission of
  its entry and of its exit. When the fees are not paid yet it says "−$2.70 at stop after fees", without "locked".
- "Open risk at stop" and the line of an account say the same, "+$20.25 locked", where a locked profit read as "−$27.00".
- A position whose first stop was at the entry or past it has no R, and its scale was almost empty. It now shows the entry,
  the stop, the price, the range since the entry and the partial exits as a distance in price; + is in your favor.
- The scale in R is drawn by the same code: a text near the edge stays inside the card, "entry" and "stop" stand under their
  marks, and three or more partial exits close together no longer overlap.
- Your risk at a stop on the loss side, R and every rule count as before.
- Coming back to the tab of the session screen asks for new figures at once when they are overdue. A browser slows down the
  timers of a hidden tab, so the figures could be up to a minute old for a moment.

### 2026-12-29 — The rule breaks on the card "Today" add up to their number (D203)
- A trade without a stop was a miss in two marks, the stop and the risk, so 8 rule breaks could read as 10. The card now has
  two groups: "Kept" with what you kept, without the color of an alert, and "Rule breaks" with every rule break of the day.
  Their numbers add up to "Rule breaks today". The number itself was right and has not changed.
- The gravest rule breaks come first. They look like labels now, not like buttons.
- "Risk within $300" says how many of the trades it misses had no stop. "Risk above $300" names the threshold, and an entry on
  another account says whether a pause, a limit or the session deadline held there.
- When your limit on rule breaks ends the day, the card, the check-out and the day report say "Day ended · no entry since
  15:38" in place of "Limit kept", and an entry after it is "Entry after the day ended" on the card.
- "Stop within 1 min and kept" is now "Stop within 1 min, not removed", also in the check-out and the day report: a stop that
  was moved away is a rule break of its own.

## [0.4.25] — 2026-12-29

### 2026-12-29 — The guides for 0.4.25
- `docs/docker.md`: what the update to 0.4.25 needs. Going back to 0.4.24 needs no step on the server. `docs/runbook.md` says
  what holds for the Windows program.

### 2026-12-29 — The prompt for a finished day asks for a detailed review (D201)
- "Copy prompt" on your day report no longer asks for one short answer. It asks where your trading changed and what came
  right before, what held and what gave way, how good the trades were in R, and the one moment that mattered most. It does
  not retell the report, and a quiet day gets a short answer.
- The AI compares its own count with the day total at the end. The prompt of the ten sample days stays short.

### 2026-12-29 — Written down: the tool supplies the data, the trader chooses the AI (D202)
- `docs/vision.md` has a part "Your record, your AI", and the README shows it, with a picture from the demo.
- The AI coach stays planned, as an option for those who want everything in one place without copying and pasting.

### 2026-12-29 — The Guide says how to go through your days with your AI (D200)
- On the website "Trading day" has a card "Your record. Your AI.": open the report of a finished day, give your AI the file
  and the prompt, keep one chat for all your days and ask it about the week. It also says that an AI can be wrong.
- The Guide of the demo has a step for the ten sample days.
- The full guide has a section on it: the steps, what is in the file and what the prompt asks for.

### 2026-12-28 — The start page says what the record is for: your record, your AI (D199)
- After the trading day a new part: every finished day is a file for the AI you already use. Beside it two of the ten sample
  days: two losses in a row on both, a pause broken on the first and waited out on the second.
- "Try ten sample days" opens the sample and its prompt in the demo, without an account.
- Fixed: the Overview of the demo, opened from a link, started two demos for one visitor, and with several visitors from one
  address the last could be told that too many are open. It starts one.

### 2026-12-28 — Website: take a finished day to your own AI, from its report (D198)
- Your day reports have a line "Take this day to your AI": download the day as a ZIP, copy a prompt, give both to an AI you
  already use. Reports written before have it too. Keep one chat for all your days, and it can compare them.
- The file is what the report shows. With one account open it has that account alone; with all of them open every trade names
  its account, and each account has its own day total. Accounts are named as on the screen, never by the full number.
- In it: trades, alerts, day totals, your rules of that day with every change and its time, and a description of the columns.
  When the alerts did not run, it says so.
- The demo says that with an account you download your own days.

### 2026-12-28 — The demo shows what the record is for: ten sample days for your own AI (D197)
- Overview of the demo begins with "Your record. Your AI.": download ten sample days (trades, alerts, rules and day totals of one
  made-up account), copy a prompt, give both to an AI you already use. The prompt can be read first. It asks for the one
  thing that matters most, judges the days by the trader's own rules, and asks for no trade ideas.
- Beside it: why the author built the tool.
- The session screen of the demo has one line that leads there.
- In the demo "Download ZIP" is the one filled button of Overview; "Open the session screen" and "Replay the day" are quieter.
- `examples/make_trading_days.py` writes the sample days again.

### 2026-12-28 — The Guide begins with what the tool is for, and shows both modes (D196)
- The page Guide opens with the sentence of the start page: you decide while calm, it reminds you under pressure and shows
  afterwards what really happened.
- "How firmly your rules hold" shows Flexible and Steady side by side, each with the same example: what a higher loss limit
  does today. A tag says which mode is yours, also when the other one begins tomorrow. The demo has this card too.
- "Questions" begins with those of a new trader: "I don't know my rules yet", "Which mode is for me?", "Why is nothing
  alerting me?". It also says what to do when the recording has stopped.
- The Guide opens on "Getting started" until you have answered the first question about your rules, also after a trade.
- "Trading day" says what a day without rules looks like, and to cancel an entry order that still waits. "Signals" explains
  "Recording your day" and "Reminder".
- The text is narrower and easier to read on a wide screen.
- The full guide is in a new order: how to start, what is done once, a trading day, questions, and the details at the end.
  Corrected in it: where the firm keeps its keys, "Reminder" beside the other words of an alert, what waits until tomorrow
  in both modes, and that an entry after "End the day" is a rule break with every other rule off.
- Program: the greeting before the first key says what the tool is for in the same words.
- The first page of [bsadiyev.github.io/trade-blackbox](https://bsadiyev.github.io/trade-blackbox/) says what the tool is and
  leads to the session screen and the day report. Before, it led straight to the session screen.

### 2026-12-28 — The README plays a film of one trading day
- Under the first picture: 30 seconds on the real screens with an invented day, in a wide format, with music (D195).

## [0.4.24] — 2026-12-28

### 2026-12-28 — New pictures, and the guides for 0.4.24
- The pictures of the README and the guide show the plan and the day's result in one typeface (D193).
- `docs/docker.md`: what the update to 0.4.24 needs. Going back to 0.4.23 needs no step on the server. `docs/runbook.md` says
  what holds for the Windows program.

### 2026-12-28 — The start page plays a film of one trading day
- 30 seconds on the real screens with an invented day: the plan, the pause after two losses, the signal while the trade is
  open, the limit after the third rule break, the report in the evening. With the sound on, the pause, the rule break and
  the limit sound as in the program (D194).
- The picture that stands there before the film has the time as the film has it, "10:38 NY".

### 2026-12-28 — The plan and the day's result are easier to read
- Session screen: a value of the plan, such as "2 min after 2 losses", is in one typeface, so its spaces are equal and a
  number stays with its unit. The trader's numbers stay blue, the words between them are quiet (D193).
- "Day result" is set the same way: quiet words, bright numbers, also as the large line and in the lines of several
  accounts, there and in the check-out. In the large line the sum has the size of the line; it was small.

### 2026-12-28 — The website's start page shows one trading day
- A visitor sees what the tool is, the demo and a picture on the first screen. Below it stands one invented day on the real
  screens: the limits at 09:20, the pause after two losses, the signal while the trade is open, the report in the evening
  (D192).
- "Two ways to start" are the two doors a new trader meets first, in the same words, each with one example: what a higher
  loss limit does today. Strict is named as planned.
- New on the page: what the tool does not do, three steps to start, and seven questions. One of them says what is planned
  about a lockout and orders.
- The page has room for a film of 30 seconds. It plays without sound while it is on the screen, not for a visitor who asked
  for less motion or less data, and a pause holds. While there is no film, its picture stands there.
- The page names the released version with its date and links to its notes.
- On a tablet and a phone "Sign in" in the header has a larger area for a finger, as the theme switch beside it.
- README: the tool is also for a trader who has no rules yet.

### 2026-12-28 — A stop order that can still open a trade is named too
- An entry stop is named wherever a waiting limit order is (D191): "BTC buy stop at 50 380.84 can still fill." It stands in
  "End the day now?", on an ended day, during a pause and in the Telegram message, and one placed then is a "Reminder". It is
  no rule break. Until now only limit orders were named.
- With a position open, limit and stop orders against it are counted apart: a target and a stop, each for the whole
  position, close it and are not named. If one of them fills and the other stays, that one is named.
- A stop order with a limit price of its own is still not recognized.

## [0.4.23] — 2026-12-27

### 2026-12-27 — New pictures, and the guides for 0.4.23
- The pictures of the README, the guide, the website's start page and the links show the new session screen (D184) and the
  day report that begins with how you traded (D183).
- README: the first step of a new trader is the question how the rules hold (D187), no longer four numbers and three
  questions, and Steady is no longer called the mode everybody starts in.
- `docs/docker.md`: what the update to 0.4.23 needs. Going back to 0.4.22 needs no step on the server. `docs/runbook.md` says
  what holds for the Windows program.

### 2026-12-27 — A removed key leaves everywhere
- A key whose connecting did not come to an end, because an answer was lost or the website stopped, is removed from the
  recording service by itself: the website asks once a minute until that is confirmed (D190).
- `blackbox users block` and `delete` block the account first and drop the key after it. When the drop is not confirmed, the
  account stays blocked and the command says to run it again; `block` on a blocked account drops a key that is still there.
- After an update or a restart of the supervisor a worker starts only when its key is still stored, and never while that key
  is being removed.
- A worker stopped in the middle of its start ends with it.

### 2026-12-27 — Accounts of the website: numbers, limits, a reset link, large files
- New accounts are numbered after the accounts there are, never after the folders of `--check-isolation`. A count that
  followed those folders goes back at the next start of the website.
- The limit of codes for the second step holds however many other addresses are tried in the meantime, and a visitor over
  the limit of confirmation mails adds nothing to what is counted (D188).
- A link to reset the password still works when the server was too busy to take the new password.
- The website reads a trader's file whole only up to 16 MB, and a log only up to a line longer than 32 MB; a larger file
  counts as missing and is named once in the log (D188).
- With a `secret.key` that is not the one of `app.db` the website does not start and says why, as with a missing one. When
  only some accounts do not open with it, it starts and names their numbers; such a trader is asked for a recovery code.
- After 10 wrong codes of the second step within a day the trader gets a mail, at most one a day (D189): the code is asked
  only after the right password, so somebody else may know it. The mail leads to a new password.

### 2026-12-27 — A new trader starts with one question
- After the first key the page "Two ways to start" opens (D187): "Show me how I trade" is the mode Flexible, "Hold me to what
  I set" is Steady. Both cards say plainly what the mode does and what it does not. Then come the same four numbers in both,
  any of which may stay empty, and five things to be warned about, none of them ticked. "Just record for now" is an answer
  too. After it the session screen opens.
- Until the answer no rule is on, and the screens say so. Recording starts with the key. Before, a trader who had not
  chosen was judged by the default rules.
- A trader who trades first is not led away: the question waits as a card on the session screen, and Overview says "Not
  chosen yet". A limit the day has passed already is named before the save, and the button says "Save and end the day".
- Two tabs or two devices: the first answer stands, the other tab says so and shows the rules that hold.
- The day plan comes first only when a rule has a number for it or its reminder is on, and not on the day of the first
  choice. The switch in Settings wins once it is set. Without such a number the plan has only the state and the markets.
- After an entry without a plan the button on Plan is "Start session", as the blue line on the session screen says; it was
  "Save the plan".
- The note about a limit that ends the day says that an open position can still be closed.
- A button that cannot be pressed is readable in the light theme on Rules and Plan.
- An account that had rules or recorded days before this version keeps its rules and its mode and is asked nothing.

### 2026-12-27 — An entry order that can still fill when no entry is allowed
- "End the day now?" names the limit orders that can still open or enlarge a position (D186): "XYZ100 buy limit at
  26 780.00 can still fill. Blackbox does not cancel orders. A fill today counts as an entry after you ended the day."
- After the day is over, by you, by a limit or by the session deadline, and during a pause or a break, the large signal
  shows the orders whose fill would be a rule break. An ended day with such an order is amber, "Day ended · 1 order
  waiting", and looks as before once the order is gone.
- An order placed then, and still there 5 seconds later, is one "Reminder" in "Alerts today", with one sound and one
  message in Telegram. Several orders placed together are one alert, and the next one comes after 5 minutes at the
  earliest. The order is no rule break and does not count; only an entry does.
- The Telegram message about a limit or a pause says it when an order that can still fill is waiting.
- Copies of an order on several accounts are one order. Orders that only close a position are left out, and so are entry
  orders with a trigger price, which the recorder has not seen yet.

### 2026-12-27 — The day result in the report begins with the dollars
- The large figure of "Day result" in the day report is the result in dollars in every case, as on the session screen
  (D185). R follows in the small line: "+2.87 R", or "+3.42 R of entry risk · risk grew ×8". It was the large figure
  before, unless the risk had grown after an entry.
- A report written before keeps its look until its day is rebuilt.

### 2026-12-27 — The session screen is easier to read
- "Today" says what every rule break of the day was (D184). What was not kept has the color and the shape of its alert, and
  the new line "Other rule breaks" names the rest: "Fast re-entry 2 times", "Size raised". Together they are all of "Rule
  breaks today". That number itself is plain, and has the color and the square of a limit once your limit is reached.
- The plan is a list with your numbers in blue. "Usual risk" says above which risk an alert comes, and a link opens all
  the rules that are on.
- The day's result begins with the dollars, R follows. "R of the entry risk" is now "R of entry risk".
- With one account the block "Accounts" is not shown: the result, the position and the alerts say the same.
- A won trade has a neutral plus, no longer a green one, and an open trade has three dots, on this screen and in the day
  report. An entry reported during a pause has one tag for it, not two.
- "End the day" is outlined, quieter than "Urge to enter". The theme button is outlined on every page.
- On a phone: the text of the large signal is smaller and has its time beside the account, the result of a trade stands
  under its name, an alert has the whole width, the range of an open position is a line under the scale, and a line no
  longer begins or ends with a dot.

### 2026-12-27 — The day report begins with how you traded
- At the top of the day report stands one sentence about how you traded that day, with the number of cases under it (D183):
  "After a loss you entered again twice: in 41 s and in 31 s." It is there in every mode, with and without rules. It is no
  rule break and no judgement, and it is about that day alone.
- Each day answers another of five questions: how soon you entered after a loss, how much you risked after one, how long you
  held winning and losing trades, how many trades came after the peak, and how many had a stop within a minute. A rule made
  looser within 10 minutes after a loss, or an attempt to, comes first. A day without an answer has no line.
- With several accounts each has its own sentence, and "All accounts" has one that counts a copied entry once.
- "Settings changed" in the report gives the times by the server clock, as the limits loosened, the alerts and the trades
  have them. It had those of the PC, so one change could stand there with two times when the clock of the PC was off. The
  starts without alerts and the second recipient beside it are corrected too.
- A report written before keeps its look until its day is rebuilt.

### 2026-12-27 — A time in an alert stays on one line
- "6 min 10 s", "1 min 24–27 s" and a size change such as "2.5 → 3.5" no longer break across lines in the large signal and in
  "Alerts today" on the session screen, nor in the alerts and the trade tags of the day report. A size change wider than the
  line of the large signal still breaks at the arrow. The texts in the alert file, in Telegram and on the console are the
  same as before.
- The two pictures of this signal, in the README, the guide and on the start page, are taken again.

## [0.4.22] — 2026-12-27

### 2026-12-27 — New pictures, and the guides for 0.4.22
- The pictures of the README, the guide, the website's start page and the links are taken again: the alerts on them say
  "6 min 10 s", not 370 s (D182).
- `docs/docker.md`: what the update to 0.4.22 needs. Going back to 0.4.21 needs no step. `docs/runbook.md` says the same for
  the Windows program.
- `docs/testing.md`: a row for the links to the website (D181), which had none.

### 2026-12-27 — The firm's new hourly request limits
- The firm allows 600 `GET` requests an hour live and 300 on the sandbox, five times as many as before. `docs/api-notes.md`,
  the runbook and the architecture page say so. The program works as before and stays far below these limits.

### 2026-12-27 — An alert says a long time in minutes
- An alert says a time of a minute or more in minutes, as the day report and the check-out do: "Size raised 6 min 10 s
  after entry" and "Pause 5 min", not 370 s and 300 s (D182). Shorter times stay in seconds. The same holds in Telegram and
  on the console.
- One entry on several accounts is still one line, also where one account is just below a minute and another just above:
  "59 s to 1 min 1 s". Several adds of one trade say "37 s to 4 min 6 s after entry".
- Days recorded before keep their texts, also in a report opened again. The day of the update has the new texts from its
  start, and no alert is told twice.

### 2026-12-27 — The first look says what it is and what works
- A link to the website in a chat or in a search has a title, a sentence and a picture (D181): the start page, the demo, the
  sign-in, the registration and the privacy page. The pages of a trader have none.
- `docs/images/social-preview.png` is a new picture: the pause after two losses, large enough to read in a chat.
- The start page begins with what the tool is for, "You decide while calm. It reminds you under pressure and shows
  afterwards what really happened.", and names the two modes, Flexible and Steady. The text under the buttons is shorter.
- README: the picture stands right under the links. A short table says what is useful in the trading day, what works today,
  that the code is open and that it goes on, each with a link to see it.
- README and guide: every link to the demo opens its session screen.

## [0.4.21] — 2026-12-27

### 2026-12-27 — New pictures, and the guides for 0.4.21
- The pictures of the README, the guide and the website's start page are taken again: the plan and the session screen name
  the mode (D179).
- `docs/docker.md`: what the update to 0.4.21 needs, and what the day of the update counts after it. Going back to 0.4.20
  needs no step. `docs/runbook.md` says the same for the Windows program.
- `docs/testing.md`: a row for the pause on every account (D178), which had none.

### 2026-12-27 — The demo opens right after a loss
- The demo of the website joins its recorded day at 15:08 New York, 25 seconds after the first loss, not a minute before the
  first trade. The first alert that speaks up, a fast re-entry, comes after about 15 seconds and the first red one within a
  minute; it took more than 5 minutes. The trades, the day result and the alerts from before that moment are on the screen.
- The banner of the session screen says when you joined. "Replay from the start" beside it shows the day from its beginning,
  as "Replay the day" on Overview does.
- "Try it online" in the README opens the session screen of the demo.

### 2026-12-27 — Nothing stays in the Temp folder
- `scripts/preview.py` closes its files when it stops, so its temporary folder is deleted at once. The folder is named by
  the port: what a killed preview left is deleted by the next one, not a day later. A folder that cannot be deleted is named.
- The folders of passed tests are deleted when the tests end.

### 2026-12-27 — The pages keep up with the day and say what they do not know
- Plan: a page left open over midnight in New York goes on to the new day by the server's clock, also when the clock of your
  device is ahead, and asks again until the new day is there. It could stay on the plan of the day before.
- The session screen opens also when the plan page does not load. The plan is still offered first, once per tab and day.
- Overview: "Alerts: Did not run today" on a day without an alert file. It said "None". A new day has its alert file from
  midnight on, also before its first alert.
- Overview leads to the sign-in page when you are signed out, as the session screen does. With unsaved changes on the page it
  stays and says so. It showed NO LINK.
- Plan and Check-out: the lamp in the header asks for the state of the recording at once, not after 10 seconds, so it is true
  also when the page itself did not load.
- Sounds: a second press on "Listen" right after the first one stops the sound before it begins.
- What the server sends is written into the session screen and the check-out as text in every place, numbers and levels too.

### 2026-12-27 — The preview cleans up after itself
- `scripts/preview.py` deletes the temporary folders of earlier previews that were killed, once they are a day old. They
  stayed in the system's Temp folder for good.

### 2026-12-27 — Two modes in place of the switch "Settings lock"
- Rules: a new first section, Mode, with two equal cards (D179). In Flexible a stricter and a looser rule apply at once. In
  Steady a looser rule waits until tomorrow. Whoever had the lock on is in Steady, whoever had it off in Flexible; no rule and
  no number changes, and the page says so once.
- Rules, Plan, the session screen and the Guide name the mode beside a small lock, open or closed, and say until when it holds.
- Before a save the page says what the change does today: which part applies now, which from tomorrow, which after the pause
  or the session that is running. If the day has already passed a new limit, it says so with the numbers, and the button is
  "Save and end the day".
- A change of the mode alone is saved with one press. "Stay in Steady" takes back a change to Flexible that is waiting.
- The console and the day report name the change as "Steady → Flexible". Recorded days keep the words of their time.
- `alerts.toml` stays as it is (`[lock] enabled`), so an earlier version reads it as before.

### 2026-12-27 — A pause holds on every account at every level
- "Entry on another account" sees a pause at every level but the quiet note (D178). While a red pause, or a red break on
  schedule, ran on one account, an entry on another one was not reported.
- A pause with the level `limit`, which only a file edited by hand can have, holds until its countdown ends. An entry on
  another account was reported until the end of the day.
- When two pauses run on one account at once, an entry is told once, by the one that ends later, at every level.

### 2026-12-27 — A note about the firm's daily loss limit after midnight
- The firm counts its daily loss limit anew from the equity at midnight in New York, with open positions in it. When you hold
  one over midnight, a quiet note says so for each account: "New trading day, position still open. Room to the firm's daily
  loss limit at midnight: $4 000. At your stop: about $3 724 left" (D176).
- It is amber when your stop is past the firm's limit, and says when a position has no stop. It is never a rule break and
  counts towards nothing.
- It comes when the firm sends the new limit, a minute and a half after midnight in the one night recorded so far. A plan
  without a daily loss limit has no note.
- Rules has a line for it under "Hours & plan", always on.

### 2026-12-27 — A position held for many days
- A position stays on the session screen and under its rules however many days it is held. After two weeks it was gone from
  the screen, which then said "No open positions" (D177). One that was open before recording began no longer disappears at
  midnight either.
- When the log with its entry is not there, the screen says in amber that the position is not followed, and is not calm.
- An add, a partial close or a moved stop on an old position does not make the session of that day longer. The first entry of
  the next day was reported as one after the deadline.

### 2026-12-27 — The alerts of the day before stay in their file
- When recording starts after midnight in New York and the firm then sends trades of the day before, the alert file of that
  day keeps its alerts and gets the new ones after them. It was written anew with the late ones only. A restart, or rules
  saved on the website, adds nothing twice.
- An alert about such a late trade names no trade number: the trade stands in the log of the new day, and the number belonged
  to another trade of the day before.

### 2026-12-26 — A position held over midnight in New York is watched on
- A position that is open at midnight in New York stays on the session screen from the first second of the new day. It came
  back only with its next fill, and until then the screen was calm, also without a stop (D168).
- Its stop, its size and its adds are judged by the rules and the plan of the day it was opened on, until it is closed. Every
  new entry, in any market and on any account, goes by the new day. Adding to it after a day you had ended is a rule break.
- The new day's limits in dollars and R count only what the held trade made or lost since midnight, as the firm's daily loss
  does. The trade stays whole in the lists, with that part beside it: "−$5.47 since midnight NY". When there is no price of
  midnight the part is not counted, and the screens say so.
- The session screen, the check-out and the day report count the same trades: a held one is named apart, "1 held over
  midnight".
- When recording began only after midnight, no rule can watch a position from before: without a stop the screen says so in
  amber and no longer "In order".
- After a restart the alerts of a day with a held trade, and a session that began two days before, are what they were live.
- "Entry after you ended the day" is always red. The choice of amber is gone from Rules; recorded days keep their color.
- Plan says that a position held past the end of the day stays under the plan of the day it was opened on.
- The log has a `midnight` line with the open positions and the last prices.

## [0.4.20] — 2026-12-27

### 2026-12-27 — New pictures, and the guides for 0.4.20
- The pictures of the day plan, the check-out, the day report, the pause and the phone in the README and the guide are taken
  again: two columns (D164), the dark theme (D172) and "Usual risk" (D171).
- `docs/docker.md`: what the update to 0.4.20 needs, and what the day of the update counts after it. Going back to 0.4.19
  needs no step. `docs/runbook.md` says the same for the Windows program.
- `docs/testing.md`: a row for the changes to the website, the supervisor and the updates (D162), which had none.

### 2026-12-27 — The website and the workers read plain files only
- Hosted version: in the folders of the traders and in the queues between the website and the workers, only plain files are
  read, whichever name they have (D175). Any other kind of entry counts as a file that is not there: the page goes on, and
  the log of the website or of the worker names the entry once.
- The supervisor sets the owner of a trader's files through the open folder they are in.
- A day report that is not text is answered "Not found".
- The pages and the program on a PC work as before. The update needs no step by root and no closed position.

### 2026-12-27 — The second step and the deletion ask for the password
- Website, Settings, Account & Security: turning on the second step takes the password of the account and the code from the
  app (D174). Turning it off, a new password and a new address ask for the password as before.
- "Request deletion" asks for the password before "Yes, delete everything". Cancelling the request takes one click, as before.
- A wrong password changes nothing and sends no mail. Each of the two takes 10 tries in 15 minutes.

### 2026-12-27 — Reports show which days had rule breaks and an empty check-out
- Reports: each day has its number of rule breaks, with the shape and the color of the gravest one, or says why there is
  none: "No rule breaks", "No trades", "No rule was on", "Only notes and reminders", "Usual risk was not set", "Alerts did
  not run" (D173). A day traded in Live and in Sandbox has a line for each.
- The number is the one of the day's check-out. The report of an older day is a file written once, and can show the count of
  its time.
- Beside "Check-out" it says "Not filled in" or "✓ Saved". A day without trades does not ask for a check-out; its link stays.
- Overview: "Earlier day" asks for the check-out of the last day with a trade, and leaves days without trades out.
- "Show all" has the same marks for every day, and reads the older days again when you come back to the page.

### 2026-12-27 — Every page is dark until a theme is chosen
- Overview, Rules, Reports, Check-out, Settings, Guide and the day report open in the dark theme, as the session screen, the
  day plan and the sign-in did already (D172). Moving between the pages no longer goes from dark to light and back.
- A theme chosen with the button in the header stays as it is, on every page.
- Reports written before open dark as well when the program or the website shows them; their files are not changed.
- A day report is printed with dark text on white, whichever theme it is shown in.

### 2026-12-26 — Risk per trade and Session length say what they do
- Plan: the first number is called "Usual risk", as in Rules, and the line under it says from which risk the alert comes:
  "Alert above $150 · as in your rules" (D171). It follows the number while you type.
- Rules: "Risk per trade" shows "alert above $150" in place of "1.5×". Its text says that the alert comes above the
  threshold and not above the usual risk, and that a quiet note starts no pause.
- Rules: "Session length" says that there is one session a day, and that the next one starts after midnight in New York, at
  least 4 hours after your last trade closes. It sounded as if 4 hours of rest opened a second one on the same day.
- No rule works differently.

### 2026-12-26 — A page says so when recording, the connection or a save has failed
- Session screen: "In order" is said only while the day is recorded and the figures are fresh (D170). When recording has
  stopped, the firm sends nothing for 45 s, or the page has had nothing new for 10 s, the large signal says "Your day so
  far". A rule break, a pause, a limit and the end of the day stay as they were.
- The lamp in the header: an amber `REC` when the recorder runs and the page gets nothing new from it, `OFF` when it does not
  run, `NO LINK` when the page gets no answer (it was `NO CONNECTION`). The strip under the header says which of them it is and
  what time the figures are from.
- Plan, Check-out, Settings and the day report ask for the state of the recorder every 10 s. The lamp showed what was true
  when the page was opened.
- A save that did not work always says why, and its button can be pressed again. A trader who was signed out in the
  meantime is told so.
- Rules: when the rules do not load, the page says so, tries again by itself and has a "Try again" button. It was empty.
- Rules: "1,000" is a thousand and "1,5" is one and a half. "1,000" was read as 1.
- Rules: a double click on "Review & save" opens the review and saves nothing until the next press.
- Rules, on the website: the time zone of the server is called "Server time", no longer "Your time". The time left until the
  next trading day goes by the server's clock.
- The Rules page opens in older versions of Safari too.
- Settings on the website: the state of the recording is kept up to date, and a failure to read it is said.
- Sounds: a repeated sound keeps its 5 or 15 s in every browser, and an alert sounds also after the recorder's clock was set
  back.
- Program: a second copy started on Windows takes the next free port. `dashboard` on a port in use says that it did not
  start. Both answered on one port before.

### 2026-12-26 — What counts as a rule break
- Two trades are two rule breaks. The same rule broken within 5 s in two markets, or on two sides, on two accounts counted
  as one; only copies of one entry, the same market and side, are one break now, and one line in the list (D169). A day
  counted again can show more breaks than before.
- "A good day" is a mark and never a rule break, also as an amber or a red alert. It could use up the limit on rule breaks.
- A losing streak or a break on schedule that you made a quiet note stays a line in the list: no pause on the large signal,
  no "I'm back", no "Pause kept". An entry during a quiet break is a quiet note too, as it was for the losing streak.
- "Entry without a day plan" is a reminder and can be a quiet note or an amber alert. A red one you had saved is amber now.
- A day with hundreds of alerts records as fast as a calm one: rule breaks are counted as they come.
- The settings lock holds after an update also when the new version cannot read one of the day's earlier rules: every rule
  it can read stays locked, and the morning keeps the rules it was judged by.
- Every alert in `alerts_<day>.jsonl` names the side of its trade (`side`).

### 2026-12-26 — Program: the key is checked before recording starts
- **Start recording** first asks the firm whether it accepts the key (D167). A refused key starts nothing and asks for no day
  plan: the Session tab says at once that the firm refused the key and that a new one goes into Settings. The plan came
  first, and the refusal only after it.
- The same holds for the start from the plan page; the plan is kept.
- A firm that does not answer within a few seconds holds up nothing: recording starts and connects when it can, as before.

### 2026-12-26 — The day plan says until when it holds
- Plan: the line under the title says when the trading day ends, by the trader's own clock: "This plan ends with the trading
  day, Sat, Dec 26 at 10:00 your time." (D166). It names the first time the plan was saved and the last change; it had only
  the last one.
- Closing a trade held over midnight in New York, or adding to it, no longer counts as the first entry of the new day. Until
  an entry of its own the plan is free: its numbers can be changed both ways, the website offers "Start session" and opens
  the plan first.
- Website, session screen: in a new trading day without a plan the blue line says that yesterday's plan and session have
  ended, and when the new day began.
- Website, session screen: the advice to start a session names the button the plan page has, "Save the plan" after an entry
  without a plan. Under "Trades today" it is not given while the session is on or after the day is ended.

### 2026-12-26 — A trade closed for a Trader Lockout says "lockout"
- A trade the firm closed itself as the trader turned on a Trader Lockout has the exit reason "lockout" in the day report, on
  the session screen and in `trades_<day>.csv` (`LOCKOUT`). It said "manual, no stop", with a fraction of a second without a
  stop, as if the trader had taken the stop off. The time and the size without a stop that the firm causes are left out; time
  without a stop before that stays (D165).
- The trade of a day already recorded gets the new reason with `rebuild`. A close by hand before a lockout keeps its reason.
  Money, R, alerts and rule breaks do not change.
- `docs/api-notes.md`: the seventh lockout on the sandbox. The firm cancels a working entry order too, and the snapshot at
  connect says that an account is locked and until when.
- `docs/roadmap.md`, "Account lockout": the screen can say "Locked until 19:26" also when the program is started later.

### 2026-12-26 — The header stands over the cards on a wide screen
- On every page of the website and of the Windows program, in a window wider than 1440 px, the name, the menu, the strip under
  them and the clock stand over the edges of the session screen's cards, no longer at the edges of the window (D163). They
  keep their place from page to page.
- The menu over the day report has the same left edge as on the other pages in every window from 761 px on. A report written
  before gets the header in this place when the website or the program shows it; the file on the disk stays as it is.
- In a narrower window and on a phone the header is as before.

### 2026-12-26 — The trader's pages are as wide as the header
- Overview, Plan, Rules and Check-out use the width: from 1280 px they have two columns, in a narrower window one that is
  easy to read. The list of Reports and the cards of Settings are at most 760 px wide. The sides are the same on every page (D164).
- Every page has its title, also in the browser's tab, and the same line at its foot, on the website with "Privacy and beta
  terms" and "Send feedback".
- Overview: "Plan today" is the main button until the day has a plan. The alerts of the day are counted by their level.
- Plan: before the first entry the note of the last check-out and the warnings stand beside the numbers. Rules: the lock and
  the saving stand beside the rules, a wrong number is an unsaved change also in a rule that is off, and a dot in the
  website's menu marks unsaved rules.
- Reports: a row opens the report, and "Show all days" lists those before the last 14. While a day is being prepared the page
  says when to expect it, by the trader's clock.
- Check-out: the answers stand beside the facts, the scale is one line wherever it fits, and "Saved" is said only of what was
  sent. A day the alerts did not run has no "0" for entries during a pause or a break. A link opens the report of the day.
- Settings: the volume and "All sounds" stand in one line under the title of Sounds. A second press on a speaker stops the
  sound, of two quick ones the later is heard, and a settings file with an error closes the card and says why.
  "Disconnect the key" and "Request deletion" can be cancelled.
- Windows program: when the firm refuses the key, the page says so and what to do, in place of "Recording started." and "code
  3". A "Save" in Settings is filled only while its card has something to save.
- On a phone: links of the menu are high enough for a finger, and the menu fades where it goes on. A button that cannot be
  pressed can be read, in both themes.

### 2026-12-26 — What a Trader Lockout does, seen on the sandbox
- `docs/api-notes.md`: six lockouts turned on by hand and recorded. What the account stream sends at the start and at the
  end, what becomes of a stop, of a working entry order and of a position the firm closes first, and what is not seen yet.
  Open question 16 is down to two points.
- `docs/roadmap.md`, "Account lockout": the study on the sandbox is done. The program does not change.

### 2026-12-26 — Recording, the website and the updates hold when something fails around them
- Recorder: a server that closes every connection after its first message is asked again with growing pauses. A trading day
  that is closed and compressed is not opened again when the PC clock goes back over midnight. A recording of many days
  keeps in memory only the trades of the current day and the open ones.
- An API key with a space or a character no key has is refused with a message that does not show it. Errors of the network
  libraries reach the log and the console without the key, and the address of the PC program's page with its access token
  is printed to the terminal only, not to the console on the page.
- Alerts: the alert file of a day goes on when a late event of that day comes after midnight, in place of starting anew. A
  limit that is not a finite number is refused. An unreadable line in the alert file of the day before no longer ends "the
  day after violations", and an impossible path of a sound file is a wrong setting like any other.
- Trades: the live view keeps a trade held over midnight in the table of its day when it closes. A fill of size zero
  changes nothing. Fills read by REST count whether the firm serves them with `/v1` or without.
- Settings files are written through a temporary file of their own name each, so two writers cannot mix (`files.py`).
- `blackbox dashboard` sends the same protective headers as the PC program. `blackbox anonymize` takes only a log that
  says it is from the sandbox.
- Website: an account number is given once and never again. The second step can be turned on by one request only, wrong
  codes are counted for each account, and a blocked account gets no mail links. A key is connected or removed by one
  request at a time, and one whose answer was lost is dropped. The last free places are kept for invited traders (D162).
  At most four passwords are checked at once; more wait, then get "busy". The site does not start without its
  `secret.key` when accounts need it.
- Supervisor: a very long line of a worker is cut and the reading goes on, a worker that does not stop over its memory
  limit is killed, and a move to a new release waits for a key that is being changed.
- `blackbox users` asks the supervisor also when connecting keys is turned off, and deletes what the demo kept of a
  deleted account.
- Updates: `docker/update.sh` tells the supervisor of the release also after its container was replaced. A release that
  was copied in part is copied again, and two installs of a release at once run one after the other. Both update scripts
  fetch the branches and the tags, and `server/update.sh` looks at the open trades of the website's traders too.

### 2026-12-26 — A day is judged only by the rules that are on
- With no rule on, the session screen says "Recording your day" in place of "In order", and there is no "Trades within your
  rules", "Rule breaks today" or "First rule break" (D161). The check-out and the day report say "No rule was on this day".
  Quiet notes and the reminder of the day plan are nothing to break. The guide's "Signals" explains the state.
- Rules turned on or off during the day: the count of trades says for which time it stands, "3 of 4 until 11:05", and has
  only the trades made in it. The check-out says how many trades are outside it.
- "Kept" names only rules that are on: "Stop at entry" is no longer there when no rule asks for a stop. "No fast re-entry,
  size increase or trade above your usual risk" in the day report names only those that were on. An urge that passed
  without an entry is a fact beside the urge presses, no longer something kept.
- With the rule on risk on and the usual risk empty, the session screen and the day report say that the usual risk is not
  set.
- "Entry after you ended the day", and an order that adds to a position then, are reported in every setting. The rule has
  no switch in Rules, only the choice between amber and red. Where it was off or a quiet note it is amber now; nothing has
  to be saved again. On the session screen it has the color chosen in Rules.
- Settings, Sounds: a sound whose rule is off says so, and with no rule on a sentence stands above the list.
- Alerts and rule breaks already recorded do not change, and a past day goes by the rules written down on that day. A
  report written before keeps its words until `rebuild` writes it again.

## [0.4.19] — 2026-12-25

### 2026-12-25 — New pictures, and the guides for 0.4.19
- The pictures of the session screen, the check-out and the day report in the README and the guide are taken again, and with
  them the two of the website's start page: they show the words of today (D158) and the new chart (D155). Today's plan
  looks the same, its picture stays.
- `docs/docker.md`: what the update to 0.4.19 needs, and what a day on which a rule was made stricter counts after it. Going
  back to 0.4.18 needs no step; an open session screen is reloaded once. `docs/runbook.md` says the same for the Windows
  program, `docs/server.md` how Caddy gets the limit on the size of a request in the install without Docker.
- `docs/testing.md`: rows for the changes of this release that had none.

### 2026-12-25 — Your own rule after a loss
- Session screen, card "Today": while the rule "Fast re-entry after a loss" would report a new entry, it stands beside the
  time since the last loss: "0:24 | your rule: no new entry for 1 min". When its time is over the line leaves by itself and
  the time goes on alone (D160). It is a reminder: no sound, no alert and no rule break come with it, and it holds nothing
  back.
- With several accounts it names those where the rule still runs, "no new entry on Sandbox ··9150 for 1 min", and more than
  three as a number. An account that has entered since its loss is no longer among them.
- It is not there with the rule off, during a pause or a break, on a day that is over or marked, and while nothing is
  recorded.

### 2026-12-25 — The demo's reports and a live key's second step
- The demo's report of the whole recorded day (D157) is made at most 10 times a minute for one address; above that the page
  asks to try again in a minute. A report that was made before is given at once, also while another one is being made.
- A live key stays connected only with the second step on, also when the second step is turned off while the firm checks
  the key: the key is removed again and Settings says why. Turning the second step off asks for a live key once more at
  the end.

### 2026-12-25 — A password change holds up nobody else
- The hash of a new password is made before the database is taken, so the other visitors do not wait for it. The same
  when a sign-in brings an older hash up to date.
- Both write only over the password they have checked. One that was set meanwhile, by a reset or on another device,
  stays, and a change that came second says so.
- A new password, changed or reset, ends what was begun with the old one: a sign-in, also one that is at the step with the
  code, and a change of the address whose link was not opened yet. Turning on the second step does the same.

### 2026-12-25 — The website and its workers under load
- The supervisor notices the end of a trader's worker at once however many there are, also after an update it went through
  without stopping them (D159). One request at a time changes a trader's key, worker or folders, in the order they were
  asked, and two keys checked at the same moment cannot take one last place. A connection that asks nothing is closed.
- A page or a request that waits for the database holds up its own visitor only.
- "Turn off the second step" with a live key connected says so before it takes the code, so a recovery code is not spent
  for nothing. One code lets one request in, also when two come together.
- A password reset checks its link first: a used or old link says so whatever the new password is, and a password that is
  refused leaves the link for the next try.
- The limits on attempts hold also when very many addresses come at once: a key at its limit stays closed.
- In `inputs/<id>/` only `inbox/` is the worker's to change (2750 and 2770), and the website writes there only files it
  makes itself. A worker's start sets the modes, so an update needs no step by hand. `blackbox supervisor
  --check-isolation` looks at it too.
- Caddy takes requests of up to 1 MB in both installs, and in Docker it runs with the one capability it needs.

### 2026-12-25 — One word for one thing
- The words of the program are the same everywhere: on the pages, in the alerts, in Telegram, in the emails and in the
  guide (D158). Only words change. The rules, their counts, levels and sounds are the same, and so are the names in
  `alerts.toml` and `display.json`, the CSV columns and the codes of the alerts.
- "Base risk" is "usual risk": "Risk $450, 3.0x your usual $150".
- The trader ends the day, and only positions are closed: "End the day", "Day ended", "Entry after you ended the day".
- "Clean trades" are "Trades within your rules", in the report and on the session screen alike.
- The "state counter" and its "warnings" are "Too many alerts" and "alerts".
- "Your typical good day" is "your good-day mark".
- MAE and MFE have words of their own: "Went against you (MAE)" and "Went your way (MFE)". On a phone each has its own line
  in the day report.
- The guide says what 1 R is, and `docs/vision.md` that Process mode is not one of the three modes.
- Alerts of earlier days keep the text they were written with. An alert the trader was already told is no longer known by its
  text, so an update in the middle of a day does not tell it a second time.
- A test keeps the old words out of the pages, the alerts, the README and the guide.

### 2026-12-25 — Settings show what was saved last
- Sounds: when one setting is changed again before the change before it is saved, the last choice is the one that is kept,
  in whatever order the two are saved. A choice that was saved is shown also when a later one was refused.
- Connection: an older answer about the key that comes late does not replace a newer one.

### 2026-12-25 — A page says when it gets no answer
- The session screen shows "NO CONNECTION" also when an error comes instead of the day, for example while the website is
  updated. Before, "REC" and the last numbers stayed as if they were live. When the sign-in has ended, for example after
  a new password on another device, it opens the sign-in page.
- The alert sounds of the session screen are loaded again when they did not come the first time.
- Settings, Devices: "Sign out" says when it did not work, and the button waits for the answer. The forms of the website
  say so too when the server gives no reason.
- Rules: when a save worked but the page could not be read again, it says so, and no button stays dead. An answer about
  a draft that is gone is not shown any more.

### 2026-12-25 — A long open trade costs the session screen nothing
- The session screen goes on from the prices it has read, for the worst and the best move of an open trade and for its
  line in R. Before, every view, one in 2 s, read them all again from the entry: 0.45 s for 860,000 prices, about a day.
  The numbers are the same: 1347 views, 157 trades and 307 lines of alerts of recorded and made-up days were compared.
- A session start by the clock of the PC is right on the day the clocks change; it was an hour off before the change.
- A choice on the card "Sounds" that could not be saved goes back to what the settings file has, also when two were on
  their way at once.
- Unattended, the summary of a day goes out once, also when the day's log could not be compressed and is tried again the
  next night.
- Telegram keeps one second between two messages to a chat also when a notice and an alert come together, and the
  connection is not closed under a message on its way.
- A stop that comes while the markets of a session change always ends the price stream.
- A second start of the program finds the running one also behind a proxy of the system.
- A replay of the alerts and the summary of a day no longer read the prices, which no rule looks at.

### 2026-12-25 — The demo begins with a day plan, and its report is open at once
- The replay of the website's demo begins with a day plan already saved (D157). Its numbers are those of the rules the
  replay runs with, so "Entry without a day plan" no longer comes to a visitor who has done nothing. The plan can be
  opened and changed as before, and "Replay the day" makes it anew.
- The day report is on Reports from the first second: "The same recorded day, complete", by the rules as they are set at
  that moment. When the replay is over, the report of the visitor's own replay takes its place, and the link to the
  check-out comes with it.
- The report of the whole day is made once for each set of rules and shared by all demos. It has no press, plan or
  check-out of anybody.
- The guide has a step for it: "Try the demo", "Read the report".

### 2026-12-25 — A rule judges while it is on
- A rule turned on or made stricter during the day counts from the moment it was saved, not from the morning (D156): a
  trade from before is no rule break under it. A limit still counts the whole day. One that the day has already passed is
  reached at the save, and the day is over from then on. The same goes for the day plan, the session length and the count
  of warnings.
- A pause and a scheduled break that have begun run to their end with their own numbers, whatever becomes of the rule
  meanwhile, and an entry inside is a rule break. A change of the rule counts from the next pause on.
- A session length that has run out holds until midnight in New York, as a daily limit does, also when the rule is loosened
  or turned off.
- Rules saved right after a trade: the trade is judged first, by the rules it was made under, then the new ones apply. The
  same after a break in the recording, once the trades made meanwhile are known.
- "Stop within" and "Risk within" in the check-out and the reports count the trades since their rule was on or as strict
  as now.
- Turned on in the middle of its time, a scheduled break holds what is left of it.
- On a day without changed rules nothing is different. The alerts of a recorded day stay as they were written until its
  alerts are replayed.

### 2026-12-25 — The accounts of a day on one chart
- With two or more accounts the trader chooses whose lines "The day, minute by minute" shows by name (D155). Up to three
  accounts are all there, and a press on a name takes its line off or puts it back. With more the chart opens with the
  account the day began on and the one of the last entry; "Add an account" has the others, up to four lines at once. The
  accounts without a name stay as faint lines. Before, the names were those of the lowest and the highest day.
- Every line begins at its account's own first entry, and under the chart each has a row with its entries. Accounts with
  the same results no longer hide each other: their lines run side by side.
- A daily limit on rule breaks, which is of all accounts, is a band over the chart, as on the page of one account.
- The colors of a pause are explained under the chart. The strip of a pause after the limit was too pale on the light
  theme.
- The words of the chart have their size on every screen. On a phone and on a window of about 1000 px they were smaller
  than the text around them.
- Fixed: on the page of an account that was first traded after a daily limit of all accounts, the band of the limit
  covered the numbers of the scale, and the first moment was missing.
- Fixed: the numbers of moments close in time could hide each other on the page of one account.
- Reports written before keep their look until their day is rebuilt.

### 2026-12-25 — A short lockout is on the roadmap
- `docs/roadmap.md`, "Account lockout": a lockout of 15 minutes after losses in a row, a part of Strict and an option in
  Steady. Planned together with the lockout after a limit, after the beta and a study on the sandbox.

### 2026-12-24 — A page always gets the scripts of its own version
- On the website the address of every script, style, sound and picture now has a mark of their content (D154). After an
  update a page can no longer run with a script that the browser kept from the version before. Nobody has to press
  Ctrl+F5.
- Seen after the update to 0.4.18: for up to an hour the session screen said "An alert came without its sound" after each
  reload, on a day without alerts. The text was new, the script that showed it was the old one.
- `docs/docker.md` said that one Ctrl+F5 on Settings brings the new scripts for every page. For the sound it does not: its
  script is loaded after the page has opened. The paragraph on 0.4.18 is corrected.

## [0.4.18] — 2026-12-24

### 2026-12-24 — The guides for 0.4.18
- `docs/docker.md`: what the update to 0.4.18 needs. A browser keeps the website's scripts for up to an hour, so Settings
  is reloaded once with Ctrl+F5, also after going back to 0.4.17. `docs/runbook.md` says what going back needs for the
  Windows program: no step.
- `docs/testing.md`: what to check in 0.4.18, and the older row about the sounds of the website says when the notice comes
  now. The pictures of 0.4.17 stay: the screens look the same.

### 2026-12-24 — The middle mode is called Steady
- The three planned modes are Flexible, Steady and Strict (D153): `docs/vision.md`, `docs/roadmap.md` and the README have
  the new name. What the mode does is the same: a looser rule waits for the next trading day.

### 2026-12-24 — The sound stays after a reload
- The session screen of the website keeps its sound after F5 and Ctrl+R (D152). Before, each reload silenced it until the
  next click, and a large notice said so.
- The notice now comes only when an alert came without its sound, for example after the browser's own reload button. Any
  click, tap or key on the page turns the sound on, and the notice goes.

### 2026-12-24 — A page opens in one step
- Going from one section to another no longer jumps (D151). The header, the menu and the clock stand still, and the page
  below shows itself complete with its first data; before, empty cards came first and moved when the numbers arrived.
- The stripes under the header run only when the data takes longer than half a second. The page then shows what it has,
  as before.
- The scroll bar is always there, so the header no longer moves when a page is longer than the window. On the website's
  Settings the menu is in the page from the start. On a phone the header has the same height on every page, and the clock
  of Settings is on the right, as elsewhere.
- On a phone the menu of the website opens with the current section in sight; Settings stood past the right edge. Rules,
  Reports and Guide are marked at once, without Overview lighting up first.
- The clock of the session screen also runs while nothing is recorded; it showed dashes.
- On a day without a plan the website goes on to the plan without showing an empty screen first.

## [0.4.17] — 2026-12-24

### 2026-12-24 — New pictures, and the guides for 0.4.17
- The day report, the signal and the pause in the README, and the picture of the website's start page, are taken again. In
  the report a duration is in words, "6 min 10 s after the entry". The other pictures show the same as before.
- `docs/docker.md`: what the update to 0.4.17 needs. A session screen that stayed open over the update is reloaded once.
  Going back to 0.4.16 needs no step; `docs/runbook.md` says the same for the Windows program.

### 2026-12-24 — "Limit elsewhere" and "Pause elsewhere"
- An entry on an account while another one has reached a limit or is in a pause: the state of that account on the session
  screen says which of the two it was, "Limit elsewhere" or "Pause elsewhere". It was "Other account" for both.

### 2026-12-24 — The day report of each account
- With two or more accounts the report no longer adds their results up (D150). It opens on "All accounts": a row for each
  with its day, R, trades, rule breaks, time without a stop and what came after its daily limit; the chart has a line per
  account. A press on a row opens that account alone, with the full report as one account has always had it. The
  browser's "Back" returns.
- "After the daily limit" says for each account when it was reached, what followed on it, and the entries made on other
  accounts after the first limit.
- "Where your days end" has a row for each account. The days before are those of the same account, also when it had
  another place in the list on that day; the page says how many more days were on other accounts only.
- A copied entry is one line under "Trades" with the result of each account. If it is still open on some of them, the
  line says who is out and on how many accounts it is open.
- With many accounts the page stays short: eight rows and the rest on a press, few lines for many results, "1 trade on 30
  accounts" for a gap in the recording.
- A duration is in words everywhere in the report: "11 min 53 s", not "11:53", which reads as a time of the day.
- With one account the report has the same cards in the same order.

### 2026-12-24 — A pause of copied trades is one pause
- Two losses in a row on a trade copied to several accounts start a pause on each of them within seconds. "Pause kept"
  counts them as one, on the session screen, in the report and in the check-out (D150).
- An entry on many accounts after a limit or a pause of others is called "Entry on another account after a limit" in the
  lists. It was "Other account".

### 2026-12-24 — The session screen with many accounts
- From the fourth account on, the session screen stays short (D149): on a day with 60 accounts two screens of a computer
  instead of eight. Up to three accounts look as before.
- A copied entry takes a few lines instead of one per account. Accounts with the same result share a line, "9 accounts
  −$41.66 each"; many different results are ranges, for those in profit, in loss and with a grown risk. "Each of 9
  accounts" opens the list with every account, the lowest result first, and it stays open while the screen goes on.
- "Accounts" is a table with the day, the R and the risk at the stop of each. First the accounts that need attention, then
  the lowest days: eight rows, and the rest on a press. If one that is not shown needs attention, the button says so. A
  press on a row still shows that account alone.
- "Today" says how many accounts are up and down, the lowest and the highest. The results are still never summed.
- More than three account numbers in a sentence are a number: "34 accounts".
- The check-out has the same line under "Day result", and each account on a press.
- With any number of copies: an alert that came a second later on one of them is one tag with both times, "Size raised
  84–87 s after entry". The big signal says every size it speaks of, "3 to 6", not only that of the first account.

### 2026-12-24 — What the tool is for, in one page (D148)
- New `docs/vision.md`: the problem and what research shows about it, one cycle of five steps, seven principles and the
  words of the screens.
- The three modes are named Flexible, Balanced and Strict. The roadmap says what each one promises, in which steps they
  come, and that the small beta opens after the first four.
- The README and the guide open with the same thought: your limits, set while calm, come back when the pressure is on.
  They no longer say that the tool shows what each habit cost, nor that many accounts are lost to habits. In its place
  are two findings with their sources.
- `docs/api-notes.md`: the account snapshot of the stream carries the firm's loss limits, seen on the sandbox.

### 2026-12-24 — Profit and loss of each account by itself
- With two or more accounts the session screen no longer adds their results up (D147). "Today" has a line for every
  account: its result in dollars, its R and how many trades the R covers. An account that closed nothing says so.
- An open position copied to several accounts shows the result and the fees of each. So does a closed trade, with the R of
  each account and, under its line, what explains it: a grown risk, a fill past the stop, the fees.
- The check-out shows the day result in the same lines.
- With one account nothing changes. The risk at the stops and the size of a copied entry still have their total, and the
  rule breaks are still counted over all accounts, as the limit on them is.

### 2026-12-24 — A day of prices is read about three times faster
- After a restart the session screen reads the day from its beginning before it shows anything. The prices are now read
  many lines at a time instead of one by one (D146): on a test day of 10 hours with three markets the first view takes
  1.8 s instead of 5.8 s, on one of 23 hours 3.9 s instead of 13.1 s. The day report, `rebuild` and the closing of a day
  at midnight are faster in the same way.
- The numbers are the same, and so are the files: nothing is recorded in another form. A price line in a form the program
  does not know is read as before.

### 2026-12-24 — A start no longer reads the prices of the day
- Before it records anything, a start reads the day so far for the alerts and the settings lock. It read every price
  twice, although no rule uses them: late on a day with many prices the recording began half a minute after the
  start. Now the prices are left out and this takes well under a second. The alerts and the settings are the same.
- Rules saved on the website during a session read the day in the same way, and the recording waited for it. That wait
  is gone too.

## [0.4.16] — 2026-12-24

### 2026-12-24 — New pictures, and the guides for 0.4.16
- Four pictures of the README and the picture of the website's start page are taken again: they say "Stop within 1 min and
  kept" (D142). The day report and the phone were taken again too and show the same.
- `docs/docker.md`: what the update to 0.4.16 needs. Going back to 0.4.15 needs no step. The step with the card "Sounds" is
  for a version before 0.4.15; `docs/runbook.md` and `docs/server.md` say the same.

### 2026-12-24 — Today's plan in sections (D145)
- The page has the look of Rules, Settings and the Guide: a menu with **Numbers**, **State** and, on the website,
  **Markets**. The button that starts the session is at the lower edge of every section. The page is the same in the
  program, on the website and in the demo.
- Under each number one line says whether it is as in your rules, stricter or looser, and against what. The menu and the
  bar count the same. A number that is looser than allowed can be set back with one press.
- The session start is typed by your own clock. The time in New York stands beside it, and so does the end of the session
  and the time of the break.
- Once the day is ended the plan is read only and shows what held. Before, a plan could still be saved then and changed
  nothing.
- The answers about your state are kept when you press **No session today** (a new optional field in
  `plan_<day>.jsonl`).
- On the website a number and the markets are saved in one press while the session is on.
- A page left open past midnight in New York goes on to the new trading day.
- What a plan may set, the settings lock and the reminder without a plan have not changed.

### 2026-12-24 — The market list starts with your markets and the most traded ones (D144)
- On the website the markets on the day plan are no longer listed by name. First come the markets of your last sessions,
  then the others by what was traded in them in 24 hours: BTC, ETH and so on. A market the firm sends no volume for
  stands at the end, by name.
- The volumes come from the firm's market data stream. The recording on the server reads them once after the market
  list, on a connection of its own, so the recording of prices is not touched. When they cannot be read, the list stays
  as it was.
- `docs/api-notes.md` has the channel `marketStats` as it was seen on the sandbox. New fields of `markets.json` and two
  new `meta` lines are in `docs/data-schema.md`. The Windows program does not change.

### 2026-12-24 — Roadmap: three modes, and where the account lockout belongs
- `docs/roadmap.md` has the plan for three modes, strict, balanced and free. A mode changes how firm the rules are, not
  which rules are on. Free only watches and then recommends rules.
- The account lockout is planned as a required part of the strict mode and an option in the others, after an active
  beta. It is studied on the sandbox first. The roadmap now says that open trades have to be closed before an account
  is locked.
- `docs/api-notes.md` has what the firm documents of its Trader Lockout. The program does not change.

### 2026-12-24 — One account alone on the session screen (D143)
- With two or more accounts the blocks under "Accounts" are buttons. A press shows that account alone: its open
  positions, trades, alerts, day result and figures. A second press, "Show all accounts" or a reload shows all again.
- A blue line under the signal names the account that is shown and says what is open on the others, with the risk at the
  stop or how many positions have no stop. With one other account a press on it goes there.
- The signal, the sounds and the count of accounts that need attention stay for all accounts, whatever is shown.
- "Today" shows the account's own figures first, "Rule breaks here" among them, and then "All accounts together": the
  rule breaks with their limit, the pauses and the time since the last loss, which count over all accounts.
- The blocks keep the keyboard focus and a press under way while the screen refreshes.
- `view.session` has a new field `by_account` (`docs/data-schema.md`). With one account the screen is as it was.

### 2026-12-24 — Pauses, risk and stop counted right on a day that went on (D142)
- "Entry during a pause, before I'm back" no longer marks entries after the day was over. From a daily limit or the close
  of the day on, the screen has no "I'm back", so a pause now ends with its countdown, or at that moment when it was
  already waiting for the press. The check-out and the bands of the day report follow. An entry inside the countdown is a
  rule break as before, and a pause with no entry inside its countdown counts as kept.
- "Risk within $300" no longer counts a trade that was reported without a stop as kept: without a stop its loss had no
  limit.
- "Stop within 1 min" is now "Stop within 1 min and kept". The count is the same: a stop that came in time and then went
  missing for a minute was always a miss, only the label did not say so.
- The rules, the alerts and the number of rule breaks do not change.

### 2026-12-24 — The block of an account with several positions says the risk of all of them
- On the session screen the block of an account with two or more open positions showed the first one and its risk only.
  Now it says how many are open, "2 positions", and their risk at the stops together, counted as in "Open risk at stop".
  With a stop missing it says "1 without a stop" in place of a sum. With one position nothing changes.
- With several of them without a stop the time beside "No stop" in the block is the longest one, as in the large signal.
  It was the time of one of them, which could be shorter.
- The same for the tag "No stop" in "Open positions" on an entry copied to several accounts: it had the time of the first
  account.

## [0.4.15] — 2026-12-23

### 2026-12-23 — New pictures, and the guides for 0.4.15
- The pictures of the README, of the website's start page and of the social preview show the words and shapes of D138.
  The day report is taken again and shows the same.
- `docs/docker.md`: what the update to 0.4.15 needs, and what to do before going back: an earlier version does not know
  the choices of the card "Sounds" and does not start a recording with them. `docs/runbook.md` and `docs/server.md` say
  the same for the program and the single recorder.
- Roadmap: the first part of "Rules from a questionnaire" is done.
- CI: the check of the server install waits until the supervisor has opened its socket. The Docker check also runs the
  command for going back from `docs/docker.md` and compares the rules file after it.

### 2026-12-23 — The Guide in sections (D141)
- The page Guide has a menu: Getting started, Trading day, Signals, Questions, and the link to the full guide. It
  looks and works like Rules and Settings, and each section has its own address.
- "Getting started" has what is done once: the key, the first rules, the sounds, in the program also Telegram. A step
  that is done has a tick, the next one a filled button. A card says when the settings lock starts, or that it is on.
- "Trading day" has the four steps of every day, each with a button to its page. "Signals" says for each shape what it
  means and what to do. "Questions" has short answers, for example why there was no sound and why a rule cannot be
  loosened now.
- The Guide opens on "Getting started" until the first trade and on "Trading day" after it. The demo starts with "Try
  the demo".
- Program: a link can lead to a card of Settings, such as `#settings/sounds`.
- Rules, on a phone: the menu moves only when the section you choose is cut off, and it fades where it goes on. In the
  light theme an item of the menu shows that the pointer is over it.
- The user guide describes the steps after a new key in the order in which they come.

### 2026-12-23 — First rules, Quick setup, and a lock that starts with the first trade (D140)
- A new trader first sees "Your first rules": four numbers they know already (usual risk, max loss per day, max trades,
  session length) and three questions about habits. A list below shows which rules this turns on, nine without any number.
  "Start with these rules" saves them; "I'll set them myself" leads to the Rules page as it is.
- Website: with a new key this page comes before the first day plan, and the plan then has the numbers. A trader who has
  already traded is not led there. In the program the page is on the Rules tab. The demo has no first rules.
- "Quick setup", the last item in the menu of Rules, has the same numbers and questions for the saved rules. It changes only
  what you touch, marks it with the value before, and saves through the same bar.
- An answer "Rarely" makes its rules a quiet note, "It happens" gives them their usual level. The answers are kept beside
  the rules; the privacy page names them.
- The settings lock starts with the first recorded trade. Before it every change of the rules applies at once and is not
  listed as made during the day. From the first trade on the lock works as before, also for the first rules.
- Website: the key form says that rules and lock stay with another key.

### 2026-12-23 — The Rules page in sections (D139)
- Rules has a menu: Daily limits, Risk & stops, Hours & plan, Tilt, and Result bands. The number beside a section says how
  many of its rules are on. A rule is one line with its value and its switch; a click opens its settings.
- A bar at the bottom counts the changes and says which apply now and which from tomorrow. "Review & save" shows the list,
  "Undo" takes back what is not saved. A rule that waits for tomorrow shows the value that holds today beside it.
- A wrong number is marked while it is typed, and the bar leads to it. In a rule that is off it does not stop the saving.
- Several rules have plainer names, for example "Risk per trade" for "Risk above the base", "Session length" for "Session
  deadline", "Too many warnings" for "State counter". The lists of changes use the names and units of the page.
- Lengths of time read "2 min" or "90 s" on the day plan, the session screen and in the report, not `2:00`.
- Website: "Where it goes" is no longer shown; the program keeps it.
- A limit switched on for the first time starts at 10 trades, 5 losing trades, $300, 3 R or 3 rule breaks. The rules
  themselves, `alerts.toml` and the settings lock work as before.

### 2026-12-23 — The same words and shapes for alerts on every screen (D138)
- A **Rule break** is a rule you broke, the thing "Rule breaks today" counts. A **Pause** has a countdown. At a **Limit**
  the day is over. The session screen, the day report, the guide and the Telegram messages use these words alike.
- How loud an alert is shows in its color and its shape: a red diamond for a red alert, an amber triangle for an amber
  one, a magenta square for a limit, a gray circle for a quiet note. The words "Violation" and "Info" are gone.
- The day report had shapes of its own, a triangle for red among them. It now has the shapes of the session screen.
- Sounds: "Rule broken" is "Other red alerts", "Pause" is "Other amber alerts", "Info" is "Quiet notes".
- Rules: "How loud" is "Level", with the same names. "After a day of violations" is "The day after a day of rule breaks".
- Nothing else changes: the rules, what counts and `alerts.toml` stay as they were. Reports of earlier days keep their
  words.

### 2026-12-23 — Trading hours on the website go by the trader's clock (D137)
- Website and demo: a rule with a fixed time of day (Trading hours, and the session deadline, the warm-up and the planned
  break when their session starts at a fixed time) uses the time zone of the trader's browser. Before, "local" meant the
  clock of the server. The page shows the name of the zone, for example `Europe/Berlin`, and another one can be typed.
- Such a rule saved earlier shows the browser's zone as an unsaved edit when the page opens. With the settings lock on it
  applies from the next trading day, as every change of a time does.
- The Windows program is unchanged: there "local" is the clock of the PC.

### 2026-12-23 — "Send feedback" at the bottom of three pages (D136)
- Website: the session screen, the day report and the check-out end with "Something unclear or wrong on this page? Send
  feedback". The link opens the form in Settings in a new tab, so the session screen stays open and its sounds go on.
  Reports of earlier days have it too. The demo and the program do not.
- The form says which page and day the message is about, for example "About: Day report, 2026-12-02"; the cross takes it
  away. The sign-in keeps it. The operator reads it as the first line, in the mail and in `blackbox users feedback`.

### 2026-12-23 — Settings of the website in sections (D135)
- Settings has a menu: Connection, Sounds, Account & Security, Send feedback. Each section has an address of its own, for
  example `/app#sounds`, and the emails lead to the right one, also through the sign-in.
- Email, password and the second step are rows of one card, "Sign-in". A row opens its form with "Change", one at a time;
  "Cancel" or Esc closes and empties it.
- The button of every form in Settings waits until its fields are filled. "Sign out everywhere else" shows with two or
  more other devices.
- When the sounds cannot be loaded, the page says so.
- Website and program: a filled button that waits is quieter, the outline of buttons in the light theme is softer, and in
  the card "Sounds" the loudspeaker is lit while its sound plays.

### 2026-12-23 — Alert sounds modeled on an airplane, also on the website (D134)
- Six sounds of its own in place of the Windows sounds: a pause, a broken rule, the day's limit, an entry after the
  limit, an entry without a day plan, and information, which is off by default. A position without a stop has the sound
  of a pause. `docs/sounds.md` says why an airplane.
- New card "Sounds" in Settings: the volume, a switch for all sounds, and each sound off or once. What can still be fixed
  may repeat: no stop, a stop moved away, an entry after the limit, an entry without a plan. A repeat ends when its cause
  is gone, and the alert stays on the session screen as long. Every choice is saved at once and is not held by the
  settings lock.
- "Mute" on the session screen silences the repeat for this position. A new alert sounds again.
- Website: the session screen plays the sounds while its page is open, also in the background. When the browser waits for
  a click first, the page says so.
- Of several alerts at once one sounds, the most urgent.
- Program: own `.wav` files are set in the same card, one for each of the six sounds; the ones set before keep working.
  Without one the program's sound plays, no longer the Windows sound.
- README: what a pilot and a trader have in common.

### 2026-12-23 — A reminder to plan the day, and adds after a limit (D133)
- The first entry of a day without a day plan gives one yellow reminder. It is not a rule break and counts towards no
  limit. It does not come when the day plan is turned off in the screen settings.
- After a daily limit, the session deadline or the state counter's limit every order that adds to a position is reported
  as a violation, as every entry is. Adding to the last trade that a limit on trades allows is not.
- After the state counter's limit new entries are reported too.
- An entry during the pause of a losing streak is now a violation; an entry during the scheduled break is a pause.
- "Limit kept" and the days "after the limit" in the reports take adds into account, not only entries.

### 2026-12-23 — An email when recording stopped, and when it is back (D132)
- Website: when nothing was recorded for 5 minutes the trader gets an email with the time it stopped, and another when
  recording is back, with how long it took. No more than two interruptions within 24 hours are told this way.
- A key that the firm refused is told by email at once, with where to connect a new one.
- The privacy page names these emails.

## [0.4.14] — 2026-12-23

### 2026-12-23 — New pictures, and the guides for 0.4.14
- The README's pictures of a pause and of a closed day show the signs and the words of D126. The other five were taken
  again and show the same.
- `docs/docker.md`: what the update to 0.4.14 needs, its optional settings, and what an earlier version does not read
  after going back.
- README and guide: the note that the confirmation email may land in spam is gone; the guide's help for an email that
  did not come stays.

### 2026-12-23 — Reports: the page says that a report is being prepared
- Website: from New York midnight until the report of the day is written, Reports says so and the tape of the casing
  runs. The report appears in the list by itself. One that is not there an hour later is called late, without the tape.
- The address of Reports opens that page at once, not Overview first, and says that the list is loading.

### 2026-12-23 — An open page costs less on a long day
- The day view no longer computes MAE and MFE of every closed trade again each 2 seconds: a result is kept while the
  fills and prices it came from are the same. On a day of 588 000 records with three trades one refresh takes about
  1 ms instead of 125 ms. The numbers are the same, also when a price comes in late.

### 2026-12-23 — The traders of one server close their days in turn (D131)
- After New York midnight each worker closes its day 20 seconds after the one before it, instead of all at the same
  moment, so the server needs much less memory then. The first trader's day is closed as before; with 20 traders the last
  report comes about 10 minutes after midnight. A recorder of one trader, on a PC or a server, is not changed.

### 2026-12-23 — Room on the disk of the recordings (D130)
- Website: the operator gets a mail when less than 10 GB are free on the disk of the recordings, once a day while it
  lasts, and when there is room again. Below 5 GB a new key is not taken: its trader joins the waiting list. The traders
  connected already are recorded as before.
- Two optional settings in `site.env`: `BLACKBOX_DISK_WARN_GB` and `BLACKBOX_DISK_STOP_GB`; 0 turns a limit off.
- Measured with 20 and 50 workers at once: 20 fit into the 4 GB of the service, also when all close the day at the same
  moment (`docs/hosted.md`).

### 2026-12-23 — The prices in files of an hour (D128)
- The prices of a day are recorded beside the events file, in `prices_<day>/`, a file for each hour, and are read back in
  the exact order of writing. The rules, the numbers and the screens are the same, and older days open as before.
- `record --unattended` and the website compress the prices of an hour a minute after it is over, checked byte for byte.
  Before, a whole day of prices waited for midnight uncompressed, about 16 MB for each hour of three markets.
- An hour of prices that is lost or damaged costs its prices only. The trades of that hour keep their results and are
  flagged. Before, a damaged compressed log made the whole day unreadable.
- The first view of the session screen takes less memory on a long day: 40 MB instead of 405 MB for 588 000 lines.
- `BLACKBOX_CHECK_LOG=1` keeps the whole log also as one file and compares the two when the day is closed.

### 2026-12-23 — The guide: connect a key on the website
- `docs/guide.md`: the steps from a read-only key to the first recorded trade on the website, the waiting list, how to
  disconnect the key, and what to check when a key is not taken. The part about the website ended at the demo.

### 2026-12-23 — Session screen: a sign of money, and tags that fit (D126)
- The sign of a trade's result is a plus, a minus or an equals sign, on the session screen and in the day report. A green
  triangle on a won short read as "long", and the triangle and the diamond are the signs of a pause and a violation.
- A trade on the session screen has its tags under the row, on a phone over the whole width, the gravest first as in the
  day report. A doubt about the data ("no prices for the first 3 s") is a quiet line instead of the brightest tag.
- "Trades today" past its limit says "11, limit 10" in the colour of a limit, not "11 of 10" in white.
- "Day over." has the time in the line of the limit: "120 min since the first fill: session deadline on account 1,
  reached at 14:31:36."
- Words: "manual, no stop", "Loss of 2.1 R within 10 min", "Reports" as the tab is called; a number no longer parts from
  its unit at the end of a line. The alert file and Telegram keep the old words.

### 2026-12-23 — Prices from the first second of the next trade (D125)
- Website: after a trade the prices of its market are recorded until midnight in New York, also without "Start session"
  and after "End the day", for the three markets traded last. Before, they stopped with every trade, so each trade
  outside a session missed its first seconds.
- A trade says how long it had no price: "no prices for the first 3 s · MAE and MFE may be low" in place of "some prices
  missed". Three seconds and a lost connection of ten minutes looked the same. The day report says it too.
- The session screen says why the first seconds are missing and what helps: start the day with "Start session" and pick
  the markets there. It says so when no session was started and also when the session has no market. The Overview
  recommends it as well.

### 2026-12-23 — Privacy page: totals of the beta (D127)
- "Privacy and beta terms" says that during the beta the author looks at totals counted from the recorded days, such as
  days, trades, alerts and rule breaks, and may compare them with a trader's own answers. Single trades and what a trader
  writes are opened only when that trader asks. Before, the page said that no data is opened without a request.

### 2026-12-22 — Keeping the working rules current
- `CLAUDE.md`: a correction that comes a second time becomes a test, a check or a rule; a release also compares the
  roadmap and the testing steps with what is released.

### 2026-12-22 — Faster checks and one preview of the screens (D124)
- `scripts/check.sh` runs the test files side by side: about 40 s in place of 105 s on the author's PC, the same tests.
- `scripts/preview.py` starts the website on recorded days, with a link to every entry, exit and alert, and with a test
  account whose recording goes on. No key and no network. A test opens every alert link.
- `CLAUDE.md`: how much to test while working; what does not agree between a mock-up, a screenshot and the code is named
  first; other work found on the way is listed, not done. The `verify` skill uses the preview and compares with the
  mock-up.

## [0.4.13] — 2026-12-22

### 2026-12-22 — New pictures, and earlier reports on a server
- The README's pictures of the day plan, the check-out and the day report show 0.4.13. The four pictures of the session
  screen were taken again and did not change.
- `docs/docker.md` has the command that writes a trader's earlier reports again after an update. CI runs it.

### 2026-12-22 — The notice before a key names the Builders Program (D123)
- The notice before a key and "Privacy and beta terms" say that Trade Blackbox is in the MyFundedPerps Builders Program,
  is not the firm's software, and that the firm does not answer for it. Before, they said the firm does not support it.
- The notice is version 2: it is asked the next time a key is connected. A key connected before keeps recording.

### 2026-12-22 — One bar at the top of the report, and the real state of the recorder (D122)
- The day report on the website and in the app shows whether the recorder runs, as every other page: "REC" with a red
  lamp, or "OFF" with a grey one. It is asked again every 10 s while the page is in view, and the clock runs. Before, the
  report always had a grey lamp with "REPORT", also during a recording. A report opened from the disk says "DAY REPORT"
  and has no lamp: a file cannot know.
- One bar in place of three rows: the day with the days beside it on the left, the environment on the right. The switch
  between sandbox and live now has the account's last digits. The bar stays in sight while the page scrolls; on a phone
  the switch does.
- "All reports" is gone on the website, where the tab "Reports" leads to the same list; the app keeps it.
- On the website the tabs over a report begin where its cards do and stand under the stripes, as on the other pages.
- The word beside the lamp is the same on every page: "REC", "OFF", "NO CONNECTION" when the page gets no answer, "DEMO"
  in the demo. Before, the plan, the check-out and the session screen said "REC" with a grey lamp while nothing was
  recorded, and the app page said "IDLE".

### 2026-12-22 — Limits reached exactly, and tests on random days
- A daily loss of exactly the limit reaches it. Results added up are off by a rounding error in the last digit, so a loss
  of $25.00 against a limit of $25 could be reported one trade later. The same holds for the limit in R.
- So do the other limits on a result: the giveback from the day's peak, the loss in R within some minutes and the risk
  zone after a good day.
- The stop of a reversal made during a restart (D120) counts for the size of the new position, not for the whole order.
  With an add after it, the largest risk and the size without a stop were wrong.
- `docs/api-notes.md`: a closed position carries the time it was closed.
- Tests: random days of a made-up firm are compared with a second calculation that shares no code with the program: the
  trades, the alerts of the rules that count, the session screen, two accounts at once and breaks in the recording. New
  tests of their own for the daily loss limit in USD, the two `sanity` flags and the timers during a lost connection.

### 2026-12-22 — What was missed during a restart is asked for (D120)
- A recorder that starts again within about a minute and a half asks the firm for the events since the last time it heard
  from it. A trade opened, closed or both in that time is whole: its fills, the stop at its entry, R and its alerts.
- A trade that was open at the restart is no longer flagged `restart` when the firm sent everything. The prices of those
  seconds are still missing, and the trade still says so (`tick_gap`).
- After a lost connection the same question starts from the last heartbeat. Before, it started from the last trade or
  order, and after two quiet minutes the firm had nothing to send, even for an outage of a few seconds.
- The rules judge the missed events in the order they happened, and their alerts are told at the restart. "No stop" and
  the other timers wait for them, up to 30 seconds. An alert told before the restart is not told again.
- Not known: where a stop was in between, when it was moved during the break. The new place is known.

### 2026-12-22 — The day report with two environments and many adds (D121)
- A day with a sandbox and a live key has a switch "Sandbox | Live" with both results at the top of the report. It says
  which one is shown and stays in sight while the page scrolls. Before, two cards did this and did not look like buttons.
- The tags of a trade are on a line under it, over the whole width: nothing is cut off and the table does not scroll
  sideways. Every second trade is on a tint together with its tags.
- A rule that fired more than once in a trade is one tag: "3 adds: 1 → 4 (×4.0)", "Added to a position after the
  day was closed ×3". The gravest come first; with more than five the rest is behind "+4 more". What explains or doubts
  the numbers is always shown. "All alerts" keeps every alert. The session screen counts repeated alerts the same way.
- Dollars in the table: a gain is green, a loss in full contrast. Red stays for a broken rule.
- On a phone a trade is a block with a header, "#2 · XYZ100 Long" and its dollars, and every figure has one place.
- "The day, minute by minute": after a daily limit the band is the limit's, a pause that goes on is a strip at its foot.
  Before, the pause covered it.
- "Where your days end": ranges in thousands are short ("−$1–2k") and no longer run into each other.
- "Flagged trades" names each flag once, with its trades.
- Check-out: "Day closed by your limit of …" names the limit on rule breaks, the only one that closes the day. Before, it
  named the first limit reached that day. The entries after the limit and after the close are counted apart.

### 2026-12-22 — An entry made while nothing was recorded (D119)
- A position opened during a restart or an outage is on the session screen as soon as the recording is back. Its time,
  price, size and costs come from the firm's own position. Before, it appeared with its next fill, at that fill's time.
- The rules judge it: an entry after the day was closed, over a limit or during a pause is reported at its own time and
  told when it is found. The time without a stop and the risk count from the moment the position was seen.
- What nobody saw stays empty: the stop at the entry, R, MAE and MFE. The trade says "entry not recorded" in place of "no
  stop at entry", and `incomplete` is `no_entry`. Its result is known, so it counts in a losing streak.
- "Trades by your rules", "Stop within" and "Risk within" leave such a trade out unless a rule reported it: nobody knows
  how it was opened.
- A position closed and opened again in one outage is two trades, and events the firm sends again after an outage no
  longer end a trade twice.
- The flags `restart` and `gap` are said in words, and a trade without any price no longer says "some prices missed" too.

### 2026-12-22 — In the MyFundedPerps Builders Program, and the README read anew
- Trade Blackbox was accepted into the MyFundedPerps Builders Program. The README says so at the top and thanks the team;
  the roadmap no longer waits for it before the beta with a wide circle of traders. The project stays independent and is
  not the firm's official software.
- README: the first lines say what the tool is for instead of what it does not do. A quick start for the website stands
  before the one for the Windows program. The alerts are a list.
- README, corrected: the key stays on your PC only with the Windows program or from source, the website stores it
  encrypted; sound and Telegram come from the Windows program; the screens show the last digits of an account number.

## [0.4.12] — 2026-12-22

### 2026-12-22 — New picture
- The README's picture of a pause shows a loss of more than 1 R with its parts.

### 2026-12-22 — A loss of more than 1 R says why (D118)
- A trade that lost more than its risk at the entry, with the stop in place, says where the rest went: "$80 past the stop ·
  $30 fees". It stands under the R on the session screen and in the last column of the day report.
- The risk at the entry is the distance to the stop, without the fees and without a fill worse than the stop, so such a
  trade read as a mistake in the figures. R, the rules and the CSV files are unchanged.

### 2026-12-22 — The Overview shows the key in use (D117)
- "Today" on the website's Overview names the environment of the key in use and counts only its alerts. Before, a day with
  a live and a sandbox key showed the alerts of both as one number.
- The other environment of the day has a line of its own, "Live today: Closed at 17:50 · 5 alerts". The check-out is
  offered once either of the two is closed, because it covers the whole day.
- Alerts are counted as the session screen lists them, where the close of the day is a line too.
- The foot of the session screen says "Updating from events_…" in place of "Live from events_…": "Live" is the name of an
  environment now.

## [0.4.11] — 2026-12-22

### 2026-12-22 — New pictures
- The pictures of the README, the guide and the website's start page show the session screen without the position size
  card and an account by its name, `Sandbox ··0377` (an invented number).

### 2026-12-22 — No position size card, more alerts (D116)
- The session screen has no "Position size" card any more, in the Windows program, on the website and in the demo. "Urge
  to enter" and "End the day" move up; on a phone "Urge to enter" stands right after the open position.
- "Alerts today" shows the latest 8 in place of 4; the rest open with "Show all".
- The base risk stays in the rules and the day plan, and "Risk above the base" works as before. `record` still reads the
  market list, for the website's market picker and the raw log.

### 2026-12-22 — "Pause kept" counts every broken pause (D115)
- An entry during a pause counts against "Pause kept" at once, also when "I'm back" was never pressed. Before, only
  pauses ended by the press were counted, so the ones broken without it were missing from the figure.
- A pause that still runs or waits for "I'm back", with no entry, is not counted yet. Reports made before keep their
  figure until the day is rebuilt.

### 2026-12-22 — Sandbox and live counted apart, accounts named (D114)
- A day with a sandbox and a live key: each has its own limits, pauses, rule breaks, session deadline, "End the day" and
  result, and a day of violations in one does not mark the next day of the other. Accounts of one environment stay
  connected as before. The rules and the day plan are common; their limits count from zero in each environment.
- The session screen shows the environment of the key in use. The report has a result for each environment, and pressing
  one shows its trades; the check-out has a block for each.
- An account is called `Live ··4821`, the environment and the last digits of its number, in place of "Account 1": on the
  screens, in the console and in Telegram. More digits when two end alike. The second Telegram recipient gets no digits.
  "Hide account numbers" in the screen settings turns them off.
- A position open when the key changes no longer stays open on the screens: its trade says "exit not seen" and is marked
  incomplete.
- New in the files: the `env` column in `trades_<day>.csv`, `env` in alerts and presses, and one `accounts` line at the
  top of a log opened at midnight. Recorded days can be rebuilt as before.

## [0.4.10] — 2026-12-22

### 2026-12-22 — A new picture of the day report
- The README and the guide show the calmer day report. The other screens of the pictures did not change since 0.4.9.

### 2026-12-22 — Privacy and beta terms, feedback and a deletion request (D113)
- A page "Privacy and beta terms" on the website (`/privacy`): what is kept, what is not done, who can see your data, your
  key, deletion. Linked from the footer, the registration and beside the notice before a key; the notice is unchanged.
- "Send feedback" on the account page: kept on the server and mailed to the operator. `blackbox users feedback` shows the
  latest messages.
- "Request deletion" on the account page: your account, key and recorded data are deleted within 7 days, with an email
  when it is done; until then you can cancel. The operator is told by mail, and `blackbox users list` shows it.
- The start page and the guides call recording on the website a small beta with a limited number of places.

### 2026-12-21 — A calmer day report
- The day report's date line starts where the cards do. Rule breaks and limits have outlined tags on a light wash, as on
  the session screen, and use its words: "Rule break · Risk $850, 4.3× your base of $200 · pause 120 s" is one tag.
- MAE and MFE are in dollars for every trade, with R under them where the trade has one ("no R: risk grew" where the
  risk grew after the entry). A size with an add reads "2 → 3" with an arrow that no longer looks like a plus.
- One numbered moment when the limit on rule breaks closes the day. The seconds after the limit are counted as the clocks
  on the page show them. A trade with a gap in its prices says "incomplete price data".
- Kept in two columns on a wide screen. Session: "First entry to last exit", and the changes of the settings under the
  rows, read from the left; a waiting change written again at a later start of the same day is listed once.

### 2026-12-21 — esbuild 0.25 for the Web Awesome build
- The build recipe of the vendored Web Awesome (`python/packaging/webawesome`) pins esbuild 0.25.12 instead of 0.24.2
  (GHSA-67mh-4wv8-2f99, which concerns esbuild's development server; the recipe only bundles). The vendored files are
  rebuilt with it, and so is their copy in the GitHub Pages demo; Web Awesome stays 3.16.0.

### 2026-12-21 — A waiting list and account tools for the small beta
- When the server takes no more keys, connecting one puts the trader on a waiting list; the account page shows the
  place, and an invited trader keeps it (D112).
- `blackbox users` on the server, and `docker/users.sh` in Docker: list the accounts, invite the first of the waiting
  list by mail, block and unblock an account, delete an account with its key and recorded folders.
- `BLACKBOX_OWNER_EMAIL`: the operator is told by mail of each new confirmed account and of each trader joining the
  waiting list.

### 2026-12-21 — A small beta first
- The roadmap, the README and the hosted design split H5: a small beta of up to 20 traders with their own keys comes
  next (H5a, D111), and the shared bot, backups and the rest of H4 come before a beta with a wide circle of traders
  (H5b).

### 2026-12-21 — A shorter roadmap
- `docs/roadmap.md` starts with what is happening now and what is next: the author's tests, then H5 (ready for many
  users), which opens a beta with a wide circle of traders. Done stages are one line each, H4 has a table of its parts,
  and the list of releases is a short table. The later stages carry names only (D107).
- New planned stages: rules suggested from a questionnaire, recommendations from the trader's own behavior, and an
  opt-in account lockout through the firm's Trader Lockout, with read-only kept as the default.
- The README roadmap says the same.

## [0.4.9] — 2026-12-21

### 2026-12-21 — New pictures
- The pictures of the README, the guide and the start page show 0.4.9, on the same synthetic day. The picture for links to
  the repository says "Works with a read-only key".

### 2026-12-21 — The server install names a busy port instead of waiting
- `server/install.sh --domain` checks ports 80 and 443 before it installs anything and names the program that holds
  them, as the Docker install does. Before, Caddy refused its settings and the install waited without end.
- It waits for Caddy a minute at most, then shows Caddy's last messages.
- CI: every job has a time limit, and the server install is checked with a busy port too. The machines of GitHub
  sometimes have a program on port 443; that check hung on them for up to six hours.

### 2026-12-21 — The start page of the website says what the tool does today (D110)
- New text: a plan before, a clear signal during, a report after, in a trader's words. A picture of the session screen,
  with its own one on a phone. Links to the Windows program, the code and the user guide.
- It says before the registration that recording your own account on the website is in a closed beta. It no longer
  names Telegram, which only the Windows program has.
- The footer of the website's pages says "Works with a read-only key".

### 2026-12-21 — A user guide, and a Guide tab with a quick start (D109)
- [docs/guide.md](docs/guide.md): the ways to start, a trading day step by step, questions and limits. Linked at the top
  of the README.
- New last tab "Guide" in the Windows program and on the website: a trading day in six steps, each with a link to its
  page, and what the colors mean. The program, the trader's own recording and the demo each show their own steps.
- The Welcome card of the first start and the account page without a key lead to it.
- On a phone the website's bar scrolls to the link of the open page.

### 2026-12-21 — Plain words on the screens, and the open risk stays at "Day over" (D108)
- "Today" on the session screen keeps the open risk at the stop and the number of trades when a limit ends the day with a
  position still open. Before, both figures left the screen until the next entry.
- An alert about a broken rule says so and names the rule: "Rule break · risk above the base" in place of "Pause · size vs
  base". The alert reads "Risk $450, 3.0x your base of $150", also in the alert file and in Telegram.
- "Day closed" stands above the alerts of the same second that led to it.
- The result of an open position names the fees in it ("after $2.20 fees"): the dollars are net, R is of the price.
- Alerts have a colored line at the left for their level. Tags in one row have one height, and a long one
  wraps on a phone. The R scale has no empty row above it without a partial exit. The lock beside the base risk shows only
  while the settings lock is on.
- The Rules page has names in words for every setting, its choices and the changes that wait for the next day ("Close the
  day after N rule breaks: 3 → 4"). The names of `alerts.toml` stay in the Windows program, inside an opened rule. On the
  website a rule offers only the places its alerts can go there.
- The check-out has one line for a limit that closed the day, with the limit itself and the entries after it. Its
  sections stand further apart, and on the website the link back is called "Overview", as in the bar.

### 2026-12-20 — Docs brought up to date
- The roadmap in the README and `docs/roadmap.md` say what works now and what is next. The later stages (daily review,
  behavior profile, AI coach) have names and no version numbers (D107).
- Stage H2 (recording around the clock on a server) is done: midnights and restarts checked on the server.
- `docs/architecture.md` describes the hosted version beside the PC program. Outdated lines corrected in the hosted
  design, the server guide, the data schema, the API notes and the runbook.

## [0.4.8] — 2026-12-20

A session screen in two columns, a day report that says what was at stake, a pause after too much risk, and the settings
lock as your own choice.

### 2026-12-20 — Release 0.4.8
- Package version 0.4.8. Release text in `.github/release-notes/v0.4.8.md`; README, roadmap, runbook, server and
  Docker update examples updated.

### 2026-12-20 — New pictures in the README
- Seven pictures of one synthetic day, from the plan to the report, the last on a phone, with the habit each is about.
  The picture for links to the repository shows the new session screen.

### 2026-12-20 — The hosted design names the stage of each part
- `docs/hosted.md` says which parts come with a later stage: Telegram (H4 part D); the download, deletion, backups, the
  disk quota and the partner key (H4 part E). A mail about a new sign-in goes by browser and system.

### 2026-12-20 — Locked versions of every package (D106)
- The Windows program, the server installs and CI take exact versions of all packages from `python/requirements/` and
  check each file against its SHA-256. An install stops when a file differs. Before, each build took the newest versions
  of the day.
- `python scripts/lock.py` writes the files; `--upgrade` before a release. `pip install -e` works as before.
- GitHub actions are pinned to a commit.

### 2026-12-20 — The settings lock is the trader's option (D105)
- One switch for every rule at the top of the Rules page, `[lock] enabled` in `alerts.toml`. On by default, so nothing
  changes until you turn it off. Turned on, it holds at once; turned off, it ends on the next trading day.
- Without the lock a looser rule applies at once, but only from then on: what was broken before stays broken, a limit
  already reached and a closed day hold until midnight in New York.
- Without the lock the day plan may be looser than the rules, before and after the first entry.
- "Limits loosened" on the session screen, in the day report and in the check-out: the time, the rule, what it was and
  what it became. It is a fact of the day and not a rule break.
- These wait for the next trading day with or without the lock: turning off the second recipient, a looser rule after a
  day of violations, and the bands of loss, scratch and win.

### 2026-12-20 — A pause after a trade above the base risk (D104)
- When a trade whose risk went above `base_usd` x `k` closes, won or lost, the session screen shows a pause with a
  countdown, held until "I'm back", as after a losing streak. Before, the signal went away with the trade.
- New setting `pause_sec` of the rule "Risk above the base": 120 s by default, up to 900, 0 = no pause. A longer pause is
  stricter. Nothing changes while `base_usd` is 0.
- An entry during the countdown, on any account, is reported; one after it and before "I'm back" is tagged in the report.
  The pause itself does not count as a second rule break.
- Of several pauses at once the one that ends last holds the screen, one press ends them all, and an entry is reported
  once.

### 2026-12-20 — Day report: what was at stake, and the days beside it (D103)
- When the risk of a trade grew after its entry by more than 5%, the dollars come first: "+$29.42 · +3.42 R of the entry
  risk · risk grew ×8". The same on the session screen, in the check-out, the report and the day summary. R itself, the
  limits in R, wins and losses and the CSV files are unchanged.
- The report of a finished day starts with "Max risk at stop" in place of an empty "Open risk at stop"; a position still
  open says "open at the end". The tiles no longer say "today".
- The chart "MAE vs result, R" is gone from the day report. The trades table gives MAE and MFE in dollars for a trade
  whose risk grew.
- "Where your days end" names the range of each block and says which end to aim for on a losing day. With no daily limit
  on any recorded day it says so in one line in place of a grey chart.
- A report opened from the program or the website has links to the day before, the day after and the list of reports.

### 2026-12-20 — The session screen in two columns (D102)
- Two independent columns: the signal, the open positions, the day and the trades on the left; the position size, the
  buttons, the accounts and the alerts on the right. On a phone the position size comes right after the positions.
- The signal says only what is now, why, and what to do. The day's figures, what was kept and the plan are in the new card
  "Today", in the same place in every state. Rule breaks are in the colour of a pause, at their limit in the limit's.
- "Open positions" is hidden while there are none. The R scale has the card's full width, its labels no longer overlap,
  a partial exit says what was left ("50% left"), and the explanation opens with "?".
- "Alerts today" shows the latest 4 when there are more than 5, with "Show all".
- "Position size" starts on the market of the open position and says "BTC · Binance"; on a day that is over the fields are
  hidden.
- Texts: "4 adds: 0.6625 → 4.3121 (×6.5), 102–405 s after entry" in place of "Size raised ×4: ...", "some prices missed ·
  MAE and MFE may be low" in place of "data: tick_gap", and a short name of the alert on an account's tile.
- Overview: an empty check-out of an earlier day has a card of its own, with the day's date. The check-out page says when it
  is open for an earlier day.

### 2026-12-19 — A clearer name for the limit on rule breaks
- The own rule "Max rule breaks per day" is now "Close the day after N rule breaks", the day plan's line and the session
  screen's chip "Close the day after": the name says what the limit does. The rule itself and its name in `alerts.toml`,
  `max_rule_breaks`, stay as they were.

### 2026-12-19 — Limits of the website (D101)
- Sign-in: wrong passwords are counted per visitor and account, 10 in 15 minutes, so a visitor's mistakes do not close the
  account to its owner. Over all visitors an account takes 100 tries in 15 minutes.
- Mail: an address gets at most 5 confirmation links an hour and one note an hour that it already has an account. The
  website's answer stays the same, and the link sent last still works.
- The check-out page of a trader's own recording: at most 30 requests a minute for each trader.
- A visitor with an IPv6 address is counted by the /64 network in every limit per visitor.

## [0.4.7] — 2026-12-19

The stop and the risk watched through the whole trade, a limit on rule breaks that closes the day, and one count of them.

### 2026-12-19 — Release 0.4.7
- Package version 0.4.7. Release text in `.github/release-notes/v0.4.7.md`; README, roadmap, runbook, server and
  Docker update examples and the sandbox checklist updated.

### 2026-12-19 — One count of rule breaks (D100)
- The check-out, the day report and "After a day of violations" count rule breaks as the session screen and the daily
  limit do: one rule in one trade is one break. The check-out keeps the repeats: "size increase: 1 (4 times)". At the same
  number `after_violations` marks fewer days; a fast re-entry now counts there too.
- Day report: "First sign to the last entry or add" with the number of entries and adds after the sign, the event
  "Last add", and "Adds after it" after a daily limit. It used to say "no entry after the sign" when only adds followed.

### 2026-12-19 — A limit on rule breaks per day (D99)
- New own rule "Max rule breaks per day" (`daily_limit` with `count = "breaks"`), off until switched on. It counts what
  "Rule breaks today" shows, over all accounts. At the limit the session screen says "Day over.", and every entry after
  that, on any account, is a violation.
- The limit also closes the day, as "End the day" does: adding to an open position after it is a violation, prices of the
  session stop, and the check-out opens. The screens say "Day closed by your limit on rule breaks". There is no undo.
- Session screen: "Rule breaks today 2 of 3" while the limit is on. The day plan can lower the limit for the day.

### 2026-12-19 — The stop and the risk through the whole trade (D98)
- New rule `stop_widened`, on by default: a violation when the stop is moved further from the entry than the trade's first
  one, by more than 5% of its distance and later than 5 seconds after the entry. Once per trade.
- `size_vs_base` is checked again after every add and when the stop moves away, not only at the entry. Once per trade.
- "Kept": "Stop within 1:00" counts by the trader's own time for a stop, so a stop placed before it is kept, and a trade
  closed earlier without a stop is not counted. "Risk within $300" (the base × k) replaces "Size within base".
- Alerts of past days change only when they are replayed (`alerts --replay`).

### 2026-12-19 — A closed day shows its rule breaks (D97)
- Session screen: after "End the day" a day with rule breaks is no longer green: "Day closed · 2 rule breaks". "Trades by
  your rules" and "Rule breaks today" stay on a closed day, and are also on "Day over.", "Session over." and "Ready for a
  new session".
- "Kept": a rule missed at least once ("Stop at entry 2 of 3") has its own colour, also in the check-out and the report.
- Day result: one trade without a stop at entry no longer hides the R of the others: "+0.57 R on 2 of 3 trades".
- Open position with a stop set after the entry: the bar is in R of the first stop and says when it came. The R of the
  trade still counts from the stop at entry.

### 2026-12-19 — Rules of the repository as checks (D96)
- `scripts/check.sh` runs every check of a pull request: ruff, pytest and `scripts/check_pr.py` (a changelog entry with
  the date of its commits, older dates unchanged, a new dependency with its decision). CI runs the pull request rules as
  a job of their own.
- Tests: raw logs and CSV output only as fixtures and samples; the read-only guard reads every module of the package.
- `CLAUDE.md` is shorter and gives the reason of a rule; `REVIEW.md` says what a review looks for; the `verify` skill
  starts the website on recorded sandbox data. `.claude/settings.json` refuses commands that cannot be undone.

### 2026-12-19 — Prices of markets with two names (D95)
- MAE, MFE and the price now work for markets whose short name differs from the name of their prices (`BTC` /
  `BTCUSDT`): such trades were flagged `no_ticks`. The raw logs hold the prices, so earlier days are right after a rebuild.
- Session screen: "Market data down" counts from the entry of the open position at the earliest. It used to appear for a
  few seconds after an entry without a session, with the time since the previous prices.
- Test fixture: a sandbox trade on `binance|BTCUSDT`.

## [0.4.6] — 2026-12-19

One session across New York midnight, and a signal that holds while a rule break is still open.

### 2026-12-19 — Release 0.4.6
- Package version 0.4.6. Release text in `.github/release-notes/v0.4.6.md`; README, roadmap, runbook, server and
  Docker update examples and the sandbox checklist updated.

### 2026-12-19 — The large signal while a rule break is still open (D94)
- Session screen: an open trade that broke a rule holds the signal until it is closed: "This trade broke your rules."
  with what was broken, the size and the risk at the stop now. It used to turn to "In order" a minute after the alert.
- Session screen: an entry after a limit, after the session deadline or, with a limit reached, after "End the day" is
  the signal while its position is open and for at least a minute. "Day over." and "Day closed" then count the entries
  made after that and give the time of the last one.
- Alert list: two alerts of one rule on one account within 5 seconds are two lines. Only copies on several accounts
  are one line.
- Open positions: the distance to the stop and the size are named apart, "stop moved away 1.15× · size ×7.0", in place
  of one ratio of the risk. When only the average entry moved, the line says so.

### 2026-12-19 — One session across midnight (D93)
- Alerts: a session that runs past New York midnight keeps its start and its deadline: started at 23:30 with 120
  minutes, it ends at 01:30. A new session starts with the first entry 4 hours or more after the last trade closed; an
  entry before that is "after the session deadline". The scheduled break and the warm-up count from the same start.
  A fixed start time (the day plan's) works as before, and so does one session within a trading day.
- Session screen: "Session over." in place of "Day over." for such a session, with the New York time from which a new
  session can start and a countdown to it, then "Ready for a new session". An early entry says how long the rest was and
  how long it has to be. After a deadline of today's own session the screen says when the next session can start.
- Telegram: the message of a session deadline says from when the next session can start. The rule's description and the day plan
  say the 4 hours too.
- A restart and `alerts --replay` read the session from the log of the day before.

### 2026-12-19 — The session deadline ends at midnight (D92)
- Alerts: a session deadline or a scheduled break counted from a session of the day before no longer fires after New
  York midnight. It used to show the new day as "Day over" before its first trade, and the day got a second deadline
  later. The new day counts from its own first fill or start time. A position without a stop is still reported across
  midnight.

## [0.4.5] — 2026-12-18

The session screen in price R and dollars, and what was kept today beside what was broken.

### 2026-12-18 — Release 0.4.5
- Package version 0.4.5. Release text in `.github/release-notes/v0.4.5.md`; README, roadmap, runbook, server and
  Docker update examples and the sandbox checklist updated.

### 2026-12-18 — Kept today; one rule break (D91)
- Session screen, check-out and day report: what was kept, as facts beside what was broken. "Trades by your rules",
  "Stop at entry" (or "Stop within 0:30"), "Pause kept", "Urge passed", "Size within base", "Limit kept" and "Day ended";
  each only once its occasion arose. The session screen shows them under the day's figures in the calm state, the
  check-out lists them first, the report has a "Kept" card.
- One rule break everywhere: a fast re-entry, a burst of entries or a risk above the base counts as broken on the
  check-out too, as on the session screen and in the report. The day's state signals (a loss streak, a limit) do not;
  an entry during them does. "After a day of violations" keeps its own count.
- Session screen: "Trades by your rules" counts copies of one entry on several accounts as one trade.

### 2026-12-18 — Session screen figures (D90)
- Open positions: the bar is in price R, the distance from the entry in units of the distance to the stop at entry,
  so a partial exit no longer moves it. The scale grows to hold a stop moved away, the price range and the price;
  every whole R has a tick, the range ends are labelled, and partial exits are marked (½, ¼).
- Open positions: the net result so far comes first in dollars, as "taken · open" after a partial exit. A stop past
  the entry reads "+$13 locked at stop"; a stop moved further than the entry risk is named with the ratio.
- Trades today: every trade shows its net dollars first and its R second, or "no stop at entry".
- Calm state: "Trades by your rules 2 of 4" comes first, then "Rule breaks today", in place of "Without a rule
  break". One rule in one trade counts once; the day's state signals (a loss streak, a limit) are not breaks.

### 2026-12-18 — Folded "Size raised" tags (D89)
- Session screen: a trade with several "Size raised" alerts shows them as one tag:
  "Size raised ×10: 22.4 -> 32.97, 37-246 s after entry". The alert list and the alert file keep each alert.
- Alerts: should an add order ever fill in parts, "Size raised" counts it once, at its first fill, as the trades
  table counts adds by order. Partial fills have not been seen on the sandbox yet; every add so far was its own
  order and keeps its own alert.

### 2026-12-18 — The day plan offers its ceiling
- Day plan: a value above its ceiling says what today allows ("Today up to $50: your settings. A looser setting
  applies from the next trading day.") and offers a button that sets it there: "Use $50", "Use 120 min", or
  "Use the ceiling" for a row of several values such as the pause. It no longer sends the trader to the settings,
  which cannot loosen today. After the first entry the same holds against the plan saved then.

### 2026-12-17 — Day plan and account menu layout
- Day plan: at the common page width of 0.4.4 (D88) the rows had no room for their note, which stood one word per
  line at the right. The plan has three columns now (rule, today, ceiling); a row's note stands under its value.
- Website: "Light theme" / "Dark theme" in the account menu has the height of the other items; the account button
  keeps its outline while its menu is open.

## [0.4.4] — 2026-12-17

One casing on every page, faster pages on days with prices, and on the website one home for a trader with a key.

### 2026-12-17 — Release 0.4.4
- Package version 0.4.4. Release text in `.github/release-notes/v0.4.4.md`; README, roadmap, runbook, server and
  Docker update examples and the sandbox checklist updated.

### 2026-12-17 — One home for a trader with a key (D88)
- Website: with a key connected, the overview `/my/` is home. Signing in leads there, and its first card is the
  recording: its state, the key (environment, mask, date), "Open the session screen" and, while the day has no
  plan, "Plan today". A new "Today" card shows the trading day at a glance: the plan, the session, the alerts and
  the check-out. The check-out opens with "End the day", and the trading day runs to midnight in New York; an
  earlier day with a recording and an empty check-out gets its own line with a link. The demo is one line below.
- Website: the Account tab is gone. Its key, email, password, second step and devices are the Settings tab (`/app`);
  without a key `/app` stays the account page with the demo.
- Website: the right side of the casing is the New York clock and an account button. Its menu holds the address,
  the key's environment and the version, Settings, the theme and "Sign out". REC shows only whether the recorder
  runs. The environment and the version are also at the foot of the page.
- The PC pages keep the clock and the theme button on the right; the app page shows the environment and the
  version at its foot.
- Every page but the session screen has the same content width (1100 px).

### 2026-12-17 — Faster pages on days with prices (D87)
- The check-out of a day with prices opens in a fraction of the time: its facts are read from the log without the
  market data (on a test log of 311 000 lines, 2.4 s down to 0.2 s). On the PC and on the website.
- Website: the session screen opens at once when it is opened again the same trading day. The worker keeps the
  day's view from the first open page to the end of the trading day and keeps up with the log every minute while no
  page is open; before, it let the view go 10 s after the page closed and read the whole day again on the next open.
- Website: while the first view of the day is being read, the session screen says so ("Reading today's recording")
  and the stripes under the casing run.

### 2026-12-17 — One casing on every page (D86)
- Every page has the same orange casing: the name links home (the app page; on the website `/my/` for a trader
  with a key, `/app` without one, `/` for a guest), REC, then the environment and version, the New York clock and
  the theme. On the website the pages under `/my/` also show the address signed in and "Sign out"; the account
  page shows REC and the environment once a key is connected. On a phone the address and the environment are
  left out of the casing.
- REC on the day plan shows whether the recorder runs, as on the other pages; on the website it showed whether
  the session had started.
- The website's tabs come below the hazard stripes, which sit right under the casing again, and line up with the
  casing's left edge. A tab keeps no focus ring after a click; the keyboard still shows one.
- The check-out marks the Reports tab and has a "Reports › Check-out" link back.
- The stripes under the casing run while a page waits for what it shows (the session screen, the plan, the
  check-out, the app page); they stand still when the system asks for reduced motion.

## [0.4.3] — 2026-12-17

The session screen no longer shows "Not recording" for a recording that runs through New York midnight, and
hardening of the website and the worker isolation.

### 2026-12-17 — Release 0.4.3
- Package version 0.4.3. Release text in `.github/release-notes/v0.4.3.md`; README, roadmap, runbook, server and
  Docker update examples and the sandbox checklist updated.

### 2026-12-17 — Recording status after New York midnight
- Session screen: a recording that runs through New York midnight (`record --unattended`, the website's workers,
  or `record` left on overnight) no longer shows "Not recording" and a grey REC for the whole new day. The new day
  file opens with `rotate` instead of `start`, and the day view now reads `rotate` as a running recorder.
- Website: the "Not recording" strip of the session screen links to the Account page, where the recording's state
  and its reason are shown.

### 2026-12-17 — Website and isolation hardening (D85)
- Website: at most 3 demos open at once from one address; the site holds 30 (was 10).
- Website: a request body is checked against its size limit before it is read; the Docker install's Caddy also
  refuses bodies over 1 MB.
- Website: a new email address must be a plain address (no quotes, commas, semicolons or angle brackets).
  Accounts made before sign in as they did.
- Workers: the supervisor sets a trader folder's mode on the folder it opened without following links;
  `--check-isolation` also checks that the kernel's link protections are on.

## [0.4.2] — 2026-12-15

Security fixes from a review: a new account on the website can no longer be taken by someone who signed up
first with another person's address, and the live dashboard of the command line answers its own address only.

### 2026-12-15 — Release 0.4.2
- Package version 0.4.2. Release text in `.github/release-notes/v0.4.2.md`; README, roadmap, runbook, server and
  Docker update examples and the sandbox checklist updated.

### 2026-12-15 — Security review fixes (D84)
- Hosted version: a new account's confirmation link now asks for the account's password, and a sign-up with an
  address that is not confirmed yet replaces the stored password. Before, someone who signed up first with another
  person's address kept a password of their own and got into the account once that person confirmed it.
- Live dashboard (`dashboard`, `record --dashboard`): a request with a `Host` other than 127.0.0.1 or localhost on its
  port is refused, so a page using DNS rebinding cannot read the day's trades.

## [0.4.1] — 2026-12-15

The trader folders of the hosted version keep their set-group-id bit on every file system, so the website reads
what a worker writes and the worker what the website queues. Nothing changes in the Windows program.

### 2026-12-15 — Release 0.4.1
- Package version 0.4.1. Release text in `.github/release-notes/v0.4.1.md`; README, roadmap, runbook, server and
  Docker update examples and the sandbox checklist updated.

### 2026-12-15 — Trader folders keep their set-group-id bit (D83)
- On some file systems (XFS on Linux 3.10) the trader folders lost their set-group-id bit when the supervisor gave
  them to the trader, so a new file of a worker had the worker's group and the website could not read it (the
  session screen, the market list, a new day's files), nor the worker a press queued by the website. The supervisor
  now has the capability `FSETID` and sets a folder's mode after its owner; before each worker starts, files with
  another group get the website's group back.
- `--check-isolation` fails when a trader folder or inbox has lost the bit, or a worker's new file is not the
  website's group.
- `docker/update.sh` sees a change to the supervisor's settings in `compose.yaml`, not only to its image: that
  replaces its container, so the update waits for no open position, as for a new image.

## [0.4.0] — 2026-12-15

The hosted version: each worker runs under its trader's own user, isolated from the other
workers and from the keys, and an update in Docker no longer stops the recording. Nothing changes in the Windows
program.

### 2026-12-15 — Release 0.4.0
- Package version 0.4.0. Release text in `.github/release-notes/v0.4.0.md`; README, roadmap, runbook, server and
  Docker update examples and the sandbox checklist updated.

### 2026-12-15 — Updates that do not stop recording (D82)
- In Docker the code runs from releases in the volume `releases`; the supervisor has its own small container that an
  update keeps. `docker/update.sh` installs the new release and the supervisor moves to it in place, its workers still
  recording. Each trader's worker moves to the new release when that trader has no open position, at the next
  midnight in New York at the latest; `--now` moves them all at once for an urgent fix.
- Workers report their number of open positions. `blackbox-keeper ctl '{"op": "state"}'` in the supervisor's
  container shows each worker's release and positions.
- `docker/update.sh` is read whole before its checkout. `docs/docker.md`: the update to 0.4.0 by hand, once.
- CI: an update to a new commit keeps the supervisor's container and process, and the supervisor reports the new
  release.

### 2026-12-15 — Each worker under its trader's own user (D81)
- On a server the supervisor starts every trader's worker under a user and group of that trader's own
  (id 300000 + the trader's number), with no capability: a worker reaches neither the keys nor another trader's
  recording, inputs or process. The trader's folders are made the worker's before it starts; a folder recorded
  earlier moves to its trader by itself.
- The supervisor runs as root with six capabilities only, in Docker and under systemd (`--worker-uid-base`).
- `blackbox supervisor --check-isolation`: a probe in a worker's place reports what it reaches; both CI installs run
  it. `docs/docker.md` and `docs/server.md` give the command to run after an update.
- `setup.sh`, `update.sh` and `install.sh` warn about a login of the host with an id of the workers' range.

## [0.3.2] — 2026-12-15

The day plan on the website: offered before the screens, a rule that is off may be turned on in it, the session's
markets can be changed while it runs. Docker updates without root. In the Windows program: the same fix of the day
plan for a rule that is off.

### 2026-12-15 — Release 0.3.2
- Package version 0.3.2. Release text in `.github/release-notes/v0.3.2.md`; README, roadmap, runbook, server update
  example and the sandbox checklist updated.

### 2026-12-15 — Docker updates without root (D80)
- `docker/update.sh` runs as a member of the group `docker`, without sudo: git as the owner of the code folder, then
  the image is built and the containers restarted. When a release needs root setup (a new folder or setting), it
  restarts nothing and asks for `sudo docker/setup.sh` once.
- `docker/setup.sh` lets the group `docker` read the settings in `/etc/blackbox` (not the supervisor's private key),
  so `docker compose ps`, `logs` and `up` work without sudo; it records its setup level in `docker/.env`.
- `docs/docker.md`: the commands without sudo, the first update from 0.3.1 by hand, three new rows in "Trouble".

### 2026-12-15 — The website offers the day plan (D79)
- On a trading day with no plan, no session and no entry, the session screen and the app page open the day plan
  first, once per browser tab. "Look at the session screen first" leads on without saving anything; a day with an
  entry or an open position opens the screen as usual.
- New setting on the website, "Show the day plan first each trading day", on by default.
- The account page leads with "Plan today" while the day has no plan.
- One navigation on the website: the bar of pages switches the app page's tabs; the tabs' own strip is hidden.
- The session screen on a day with no plan offers "Set today's plan" instead of "Tighten today's plan"; the plan
  page says when it was opened because the day has none. The demo's rules note points to Overview.

### 2026-12-15 — Day plan fixes on the website (D78)
- The day plan accepts a base risk when the rule is off in the settings (`base_usd = 0`, the default): any value turns
  it on for the day, as the server already allowed. The page had marked it "above your rule" and kept Start disabled.
- While a session is on, the day plan page shows its markets and changes them with "Save markets"; the session goes
  on and the prices switch. Before the start, the markets picked survive a reload of the page; with none picked the
  button reads "Start without markets".
- The worker's log names each market it subscribes or drops.
- The account page shows the time the day plan was saved in New York time, as the other pages do.

## [0.3.1] — 2026-12-15

The hosted version records with each connected key: a worker per trader, the app's pages on the trader's own
recording, "Start session" with prices, and a session screen that stays small in memory. In the Windows program: the
live session screen reads the day step by step and shows a trade open across midnight with its entry.

### 2026-12-15 — Release 0.3.1
- Package version 0.3.1. Release text in `.github/release-notes/v0.3.1.md`; README, roadmap, runbook, server and
  Docker update examples and the sandbox checklist updated.
- The start line of a worker says its markets come from the session and the open positions, not "none".

### 2026-12-15 — The session screen's view computed step by step
- The live view (the worker's `view.json` and `blackbox dashboard` on the PC) reads each new line of the day's log
  once and keeps the rebuild, not the lines (D77). Two hours of prices of three markets now take about 12 MiB instead
  of 220 MiB, twelve hours about 21 MiB; each next view takes under 0.1 s.
- Prices are kept per market in two flat arrays, about 16 bytes a tick. Reports and tables are unchanged.
- The live view now shows a trade open across New York midnight with its entry, as the report does (D62).

### 2026-12-15 — "Start session" and prices on the server (stage H4, part C3)
- The day plan page on the website offers "Start session" with up to three markets from the firm's list (D76).
  Prices of those markets are recorded until "End the day" or New York midnight, and the market of every open
  position until it is closed, also one outside the list. With no session and no open position no price is recorded.
- The worker subscribes and drops each market on its own on one market data socket and logs every change
  (`subscribe` and `unsubscribe` with the market, `idle` when the socket is closed for want of a market).
- `rebuild`: a trade on a market recorded only for part of its life gets `tick_gap`. Logs without the new markers
  read as before; `record --market` on the PC is unchanged.
- The session screen says when no session is started. `docs/api-notes.md`: subscriptions on one socket, seen on the
  sandbox (an `unsub` has no answer); a fixture of those frames. `docs/hosted.md`: memory measured with prices.

### 2026-12-15 — Navigation of the website
- Every page of the app on the website (`/my/`, `/demo/` and the day reports) has a bar of links under the casing:
  session screen, overview, plan, rules, reports, settings and the account. Before, the session screen had no way
  back. The PC pages are unchanged: the website adds the bar when it serves them.
- The account page leads with "Your recording" when a key is connected, with the links to the trader's own pages
  and the same bar; the demo comes after it.
- README: pictures of the website, the first one now the session screen at a pause on a recorded sandbox day (it
  replaces the picture of the synthetic session); recording with a key on the server is described as a closed beta.

### 2026-12-15 — The screens on the trader's own recording (stage H4, part C1)
- Under `/my/` a signed-in trader with a key has the pages of the app on the recording of the server: the session
  screen, the presses, the day plan, the check-out, the rules, the process mode and the reports (D75). The account
  page links to them.
- The website only reads the trader's folder. What the trader does is checked as on the PC and handed to the trader's
  worker through `/var/lib/blackbox/inputs/<id>`; the worker applies it within a second. Rules saved on the website
  apply at once under the settings lock, without restarting the recording.
- The session screen's view is computed by the worker, once per trader, while a page of the trader is open.
- `install.sh` and `docker/setup.sh` create the inputs folder; the supervisor gets it (`--inputs-dir`) in systemd and
  Docker. `docs/hosted.md`: the screens and the measured memory of a worker.

### 2026-12-15 — The pages fit a phone
- On a phone the casing keeps the name on one line and moves the clock and the theme switch to a second row; before,
  the theme switch went past the right edge. The buttons under the day plan wrap instead of widening the page.
  The static demo carries the same `theme.css`.

### 2026-12-15 — Lighter recorder on a server
- `record --unattended` and the hosted version's workers close a day in a plain child process that ends with the
  work. The process pool used before left a helper process of about 15 MB running beside every recorder (D74).
- The start line of `record --unattended` no longer says "Stop with Ctrl+C": the service stops it.

### 2026-12-14 — A worker per trader (stage H4, part B)
- The supervisor records with every stored key: one `blackbox worker` per trader, into that trader's own folder
  (`/var/lib/blackbox/traders/<id>`), the same recording as `record --unattended` with the default rules. The key
  reaches the worker on stdin only (D73).
- Workers start with the supervisor, a few seconds apart; a new key restarts the trader's worker, a disconnected key
  stops it and the data stays. A worker that ends starts again after a growing pause; a key the firm refuses stops it.
- The key page on the website shows whether the recording is on, interrupted, or stopped and why.
- `BLACKBOX_WORKERS_MAX` (20) and `BLACKBOX_WORKER_MEMORY_MB` (1024) in `keys.env`; the supervisor service may use
  4 GB. `install.sh` and `docker/setup.sh` create the traders' folder; Docker mounts it into the supervisor.
- `docs/hosted.md`: the worker contract and the scaling model.

### 2026-12-14 — Hosted design wording
- `docs/hosted.md`, `docs/roadmap.md` and decisions D66, D69: shorter wording of the threats table, the H4 plan and
  the sign-in limits.

### 2026-12-13 — Docker setup with an old bash
- `docker/setup.sh` stopped before its last messages with `profiles[*]: unbound variable` on bash older than 4.4,
  when no optional part (Caddy, recorder) runs. The containers were already up and `docker/.env` was right; the
  script now finishes.

### 2026-12-13 — Updates with an old git
- `server/update.sh` and `docker/update.sh` stopped at `Unknown option: -C` with git older than 1.8.5 (still shipped by
  some long-term server systems). They no longer use `git -C`; the same in `docs/docker.md`.

### 2026-12-13 — README links the hosted version
- The first link of the README opens the demo on the hosted website. The status block names the website, says what
  works there today and that the confirmation email may land in spam for now; the static demo stays as a fallback.

## [0.3.0] — 2026-12-13

The hosted version's server side (website, accounts, demo, API keys, server and Docker install); in the Windows
program: trades across midnight, compressed logs and less memory for live alerts.

### 2026-12-13 — Release 0.3.0
- Package version 0.3.0. Release text in `.github/release-notes/v0.3.0.md`; README, roadmap, runbook, server and
  Docker update examples and the sandbox checklist updated.
- Dates on the website and on the app page are written in English ("13 Dec 2026") whatever the browser's language;
  they followed the browser's language before.

### 2026-12-13 — Mail to a mail service without encryption
- `BLACKBOX_SMTP_SECURITY` in `site.env`: `tls`, `starttls` or `none`. Without it nothing changes (465 = TLS,
  other ports = STARTTLS). `none` sends without encryption and is accepted only for a mail service on this server
  or in a private network (`localhost`, `host.docker.internal`, 127.x, 10.x, 172.16-31.x, 192.168.x); for any
  other host the website does not start and says why.

### 2026-12-13 — Docker behind the server's own nginx
- `docker/setup.sh --behind-proxy PORT`: when nginx or Apache already holds ports 80 and 443, it stays in front and
  Caddy does not run; the website answers on `127.0.0.1:PORT` and gets the visitor's address from nginx (D72).
  `--behind-proxy off` goes back to Caddy. `docs/docker.md` has the nginx block.
- `docker/.env` now says which compose files and parts run: `cd docker && docker compose ps` works as is, and
  `update.sh` keeps the choice. Nothing in `compose.yaml` or `Caddyfile` needs editing on the server.
- The website can reach a mail service on the server itself as `host.docker.internal`.
- CI runs the Docker install behind nginx and checks that the website sees the visitor, not nginx.

### 2026-12-13 — Docker setup: busy ports
- `docker/setup.sh` stops with a clear message, naming the program, when ports 80/443 are held by another
  program, instead of failing inside Docker. CI checks it (its runner had a program on port 443).

### 2026-12-13 — Server in Docker
- A second way to install on a server, for systems without Python 3.12: `docker/` with one image, `compose.yaml`
  (website, supervisor of API keys, Caddy, optional recorder), `setup.sh --domain NAME` and `update.sh <tag>` (D71).
- The containers run without rights, on a read-only file system; only Caddy has ports; the supervisor's private key
  reaches its container only. A wrong setting or a refused key stops a container instead of restarting it in a loop.
- `docs/docker.md`: what the server needs, install, daily commands, update, files, trouble, removal.
- CI builds and runs it on Ubuntu 24.04: HTTPS, the supervisor, a wrong key, a Docker restart, an update.

### 2026-12-13 — Website header
- The right side of the website's header is one row of equal chips: the address, "Sign out" (or "Sign in") and the
  theme switch have one height, one shape and an even gap; the theme switch no longer sticks to its neighbour.
- On a phone the header stays on one line; the address is left out there (it is on the account page).

### 2026-12-13 — API keys on the website (stage H4, part A)
- The account page has an "API key" section: a notice to read and accept, a tick box that the key is Read Only, the
  environment and the key. After connecting, the page shows only the mask (D70).
- `blackbox supervisor`: a separate service that keeps traders' keys. The website seals each key for it and cannot
  open it again; the supervisor checks the key with the firm by one read request and keeps it only if the firm
  accepts it. `blackbox supervisor --keygen FOLDER` creates its key pair.
- A live key needs the second step at sign-in; one key per trader; a mail on every connect and disconnect.
- `server/install.sh` installs the supervisor with the website: its own user, the key pair, `/etc/blackbox/keys.env`.
  Connecting keys stays off until `BLACKBOX_KEYS` is set there. CI checks the install on Ubuntu 24.04.
- `docs/server.md`, section 10. Recording with a connected key comes in the next part.

### 2026-12-13 — Website on the server (stage H3, part D)
- `server/install.sh --domain NAME` installs the website too: the service `blackbox-site` on this computer only, and
  Caddy in front of it with HTTPS (D69). `update.sh` updates and restarts it with the recorder.
- `/etc/blackbox/site.env` (root only) holds the address and the mail service; the server now installs the `server`
  extra.
- CI installs the website behind Caddy on Ubuntu 24.04 and checks it over HTTPS; checks in the server job that
  `set -e` ignored now fail as they should.
- `docs/server.md`, section 9: domain, ports, mail service, install and trouble.

### 2026-12-13 — Website screens on the demo (stage H3, part C1)
- The demo has the tabs of the app (D68): Session, Rules, Reports, Settings under `/demo/`, with the day plan, the
  check-out and the report of the recorded day.
- Rules changed in the demo apply when the day is replayed. A signed-in account keeps its demo rules and the process
  mode; a guest's go when the demo ends.
- The day plan and the check-out work in the demo as on the PC; the report opens when the recorded day is over.
- "Try the demo" opens the session screen; its banner links to the rules and reports. The pages fit a phone.
- The pages of the PC app link by relative paths; the PC program behaves as before.

### 2026-12-13 — Website demo (stage H3, part B)
- `/demo/` on the website: a recorded sandbox day replayed at its own pace on the session screen of the PC: trades,
  alerts, pauses and the size hint as they happen, with the default rules (D67). No account and no key needed.
- Presses on the demo screen ("Urge to enter", "I'm back", "End the day") work and the rules see them; nothing is kept.
  When the recorded day is over, "Replay the day" starts it again.
- A demo runs only while its page asks for it; at most 10 at once (`BLACKBOX_DEMO_MAX`), starts limited per address.
- "Try the demo" on the start page; the account page links to it.
- The session screen shows a demo banner when it plays a demo; the PC program is unchanged otherwise.

### 2026-12-13 — Website accounts (stage H3, part A)
- New command `blackbox site`: the website of the hosted version, with the optional `server` extra (D66). The Windows
  program does not include it.
- Registration by email and password, the address confirmed by a one-time link, sign-in with "Keep me signed in",
  password reset and change, change of address, a list of devices with sign-out.
- Optional second step at sign-in: a code from an authenticator app, with ten recovery codes.
- Registration, sign-in and reset answer the same whether an address is registered or not; attempts are limited.
- Mail through an SMTP service; without one, each message is written to a folder.
- `self-test` checks the website modules where the `server` extra is installed. CI installs it.

### 2026-12-13 — Hosted version: registration by email and a demo
- `docs/hosted.md` (D65): open registration and sign-in by email and password, with an optional second factor;
  Telegram only for alerts. Every account starts on a demo of recorded sandbox days, with no key. A key is connected
  only after the trader confirms a notice; which keys can be connected is a server setting.
- Roadmap stages H3–H5 follow it.

### 2026-12-13 — Server install (stage H2, part C)
- `server/`: a systemd service for `record --unattended`, `install.sh` and `update.sh` for Ubuntu 24.04 (D64). The key
  stays in a file only root reads. A refused key or a wrong setting is not restarted in a loop.
- `update.sh <tag>` waits until no trade is open, so an update never flags a trade; `--force` restarts anyway.
- New command `status`: today's log, the last account frame, open trades and days not closed; local files only.
- `docs/server.md`: what the administrator sets up, checking that the firm answers, install, every day, update, logs
  to the PC, trouble, moving.
- CI installs the service on Ubuntu 24.04 with systemd at every pull request.

### 2026-12-13 — Recording unattended (stage H2, part B)
- New option `record --unattended` for a computer that records around the clock (D63). Plain `record` and the app work
  as before.
- A few minutes after New York midnight the finished day gets its tables, report and Telegram summary, and its log is
  compressed. A day missed because the computer was off is closed at the next start.
- Telegram messages when the account stream is silent for 5 minutes, when it is back, when prices or the key are
  refused and when a day could not be closed. With the whole connection down, one message comes afterwards.
- `alerts.toml` is read again at New York midnight, so a looser rule no longer waits for a restart in this mode.
- No account risk snapshots in this mode: a server and a PC share the firm's hourly request limit.
- A PC clock set back by a moment over midnight no longer starts the new day's table twice.

### 2026-12-13 — Trades across midnight, compressed logs (stage H2, part A)
- A trade held across New York midnight is whole on the day it closed: entry, fees, MAE/MFE and risk from both logs. It
  was split in two flagged parts. Only when recording ran through midnight; otherwise the flag stays (D62).
- New command `compress`: raw logs of finished days become `.jsonl.gz`, about 17 times smaller. Every command and the
  app read both forms. The plain file is deleted only after the compressed copy was read back and compared.
- When `record` runs past midnight, alerts number trades and accounts as the new day's table does.
- The report marks a trade opened on an earlier day and leaves it out of the day's entries.
- The day summary for Telegram no longer loads the whole log into memory. `events_*.jsonl.gz` is ignored by git.
- Tests: waiting for the recorder no longer fails when the CI machine freezes for longer than the timeout.

### 2026-12-13 — Live alerts no longer keep prices in memory
- The alert engine stored every price tick from the start of recording and never used one: about 175 MB a day for one
  market, without end. It now skips them. Alerts are the same; MAE/MFE come from `rebuild`, which still reads every
  tick. Found while sizing the server of stage H2.

### 2026-12-13 — Design of the hosted version
- `docs/hosted.md` (D61): parts, stored keys, threats, sign-in, recording around the clock, deletion, stages H0–H5.
- api-notes: the firm's terms on API keys and partners, the partner key, no way to read a key's access level.

## [0.2.6] — 2026-12-13

`GET` requests within the firm's new hourly limit.

### 2026-12-13 — Release 0.2.6
- Package version 0.2.6. Release text in `.github/release-notes/v0.2.6.md`; README, roadmap, runbook and the sandbox
  checklist updated.

### 2026-12-13 — GET requests within the firm's hourly limit
- The firm enforces an hourly limit on `GET` requests since 2026-12-10: 60 on the sandbox, 120 live, for all default
  keys of a user together. The risk snapshot every 15 s of an open position (up to 240 an hour per account) is gone;
  snapshots after each position change and each new stream stay (D60). Trades, MAE/MFE and alerts are unaffected.
- `record` counts its `GET` requests over the rolling hour; risk snapshots stop at 40 (sandbox) or 80 (live), so the
  rest stays free for the fills pages that repair an outage.
- A fills page refused with HTTP `429` is read again after the pause. Before, the exits missed during an outage could
  be lost.
- The firm's rate limit headers are written to the raw log as `limits`, and its warning is shown in the console.
- The app page explains an HTTP `429` when it checks the key or loads the markets.

### 2026-12-13 — README for a first visit
- The README opens with the status (a working product on the MyFundedPerps API), links to the demo, the report and the
  download, one session in pictures, and a table of what is used from the API. Screenshots of v0.2.5 on demo data.
- Corrected: a tighter rule applies at the next start of recording; the beta is the author's own; thresholds from the
  account's risk rules are planned for v0.4.
- The Quantower modules are described in `docs/quantower.md`. `docs/images/social-preview.png` is the picture for links
  to the repository.

### 2026-12-12 — Roadmap: status lines redesign
- A redesign of the small status lines under the buttons of the app page, the day plan and the check-out planned for
  v0.3.

## [0.2.5] — 2026-12-12

Stage 10e, the app page in tabs and the light / dark switch on every screen.

### 2026-12-12 — Release 0.2.5
- Package version 0.2.5. Release text in `.github/release-notes/v0.2.5.md`; README, roadmap and runbook updated.

### 2026-12-12 — Stage 10e: the app page in tabs, in the base style
- The app page is split into tabs by how often they are needed (D59): **Session** (start and stop, day plan, screen
  switches), **Rules**, **Reports**, **Settings**. Each tab has its own address (`#rules`), so a reload or "back" keeps
  it. The first start shows only the connection.
- Settings has three cards, each saved on its own: Connection, Notifications, This PC. Everything that exists only
  because the program runs on this PC (data folder, `.env` import, program messages, closing the app) is in the last.
- Telegram messages and sounds moved from the rules to Notifications. They stay in `alerts.toml` and under the
  settings lock; a change the lock holds back is shown where it was made.
- Review and Save stay in view while the rules scroll; a dot on the tab marks unsaved rule edits.
- The light / dark switch is back, on the header of every screen: the app page, the session screen, the day plan and
  the check-out. One choice for all of them, kept in the browser. It was missing from the live screen since 0.2.1.
- The day report has the same header as the other screens: the clock (a press switches New York / local time) and the
  theme switch on the bar, the day and the account in a line under it. Opened from the app, it follows the same theme
  choice. Reports written earlier keep the old header until the day is rebuilt.
- The page uses the base style of the other screens, `theme.css` and the vendored Web Awesome. A rule is one line:
  the switch, then the name that opens its settings. The page fits a phone-wide window.
- Docs: D59, `architecture.md`, `runbook.md`, `testing.md`, roadmap. The demo is regenerated.

## [0.2.4] — 2026-12-12

Stage 10d, the day chronology in the report.

### 2026-12-12 — Release 0.2.4
- Package version 0.2.4. Release text in `.github/release-notes/v0.2.4.md`; README, roadmap and runbook updated.

### 2026-12-12 — Stage 10d: the day chronology in the report
- `report_<day>.html` shows the day minute by minute (D58), built to the approved mock-ups: the closed result over
  time with the day's moments numbered on it and listed beside it: the peak, the first sign (fast re-entry, size
  increase, risk above the base), the first rule break, the daily limit, the last entry and the day's close; pauses
  and the time after the limit as bands. One figure on top: from the first sign to the last entry.
- "After the daily limit", only on a day that reached it: when, the result at that moment, the entries after it and
  what they made. Facts, no judgement.
- "Pauses and urges": entries during a pause and a break, urge presses and how many were followed by an entry within
  10 minutes.
- "Where your days end": the recorded days up to this one by result, with days closed on a loss before the limit as
  their own category. Days without alerts or without a daily limit are "unknown"; days never rebuilt are named.
- The chronology covers all accounts, copies of one entry counted once. What was not recorded is shown as unknown.
- The report no longer repeats the trades table: the cards "Result per trade" and "Alerts" are gone, every alert of
  the day is in a folded list below the table. "Open position" shows only when a position was open at the end.
- The report uses the colours of the base style, light and dark.
- Docs: D58, `data-schema.md`, `architecture.md`, `runbook.md`, `testing.md`, roadmap. The sample report and the demo
  are regenerated.

## [0.2.3] — 2026-12-12

Stage 10c, after the session: closing the day, the check-out and the day after a day of violations.

### 2026-12-12 — Release 0.2.3
- Package version 0.2.3. Release text in `.github/release-notes/v0.2.3.md`; README, roadmap and runbook updated.
- The 0.2.3 scenario was checked on the sandbox, except two points seen only in tests: the check-out line in the next
  day plan (also checked in a browser) and the message with `TG_YOUR_NAME` set.

### 2026-12-12 — Stage 10c part B: after a day of violations
- New behavior pattern `after_violations` (D57), off by default. A trading day is marked when the day before it had
  an entry after a daily limit, or at least `violations` violations (3 by default). A limit that was kept marks
  nothing. Every broken rule counts, each time; copies of one action on several accounts count once.
- The trader picks the step, `action`: `reminder` (the day plan says why today is marked and "No session today" is
  the main button), `alert` (every entry that day, on any account, is a violation, `entry_on_marked_day`), `message`
  (the same, plus one Telegram message to the second recipient at the first entry).
- Turning it off or down waits until the marked day is over, also when recording has not started yet that day; a
  stricter setting applies at once. With `message`, turning the second recipient off waits too.
- Session screen: the calm state says the day is marked; the violation is held while its position is open.
- "Your name for the message" in the app's Telegram settings (`TG_YOUR_NAME` in `.env`), optional; without it the
  message says "the trader". The message has no account, amount or pronoun.
- Docs: D57, `data-schema.md` (`marked` line), `architecture.md`, `runbook.md`, `testing.md`, roadmap,
  `alerts.example.toml`, `.env.example`. The sample alert file and the demo are regenerated.

### 2026-12-12 — Stage 10c part A: closing the day and the check-out
- "End the day" on the session screen (D56), two presses and no undo that trading day. Recording goes on, an open
  position can be managed and closed, the size hint and "Tighten today's plan" are hidden. The press is a line of kind
  `close` in `presses_<day>.jsonl`; nothing is sent to the firm.
- New behavior pattern `day_closed` (`violation`, on by default): an entry on any account after the close
  (`entry_after_close`) and an order that adds to a position (`add_after_close`). `record` picks the close up within
  a second; `alerts --replay` reads it too. The session screen holds the violation while its position is open.
- Check-out screen (`/checkout/`, light style), from the closed day or beside a day report: trades, rules broken,
  entries during a pause and a break, urge presses and time without a stop, computed from the recording; irritation
  0–10 and one line for the next session, both optional, saved to `checkout_<day>.jsonl`. The next day plan shows the
  line.
- Fixed in the day plan: on a Monday the prefill looked at Friday's settings. The market has no weekend, so it is
  always the previous day.
- Docs: D56, `data-schema.md`, `architecture.md`, `runbook.md`, `testing.md` (0.2.3 scenario), roadmap,
  `alerts.example.toml`. The sample alert file and the demo are regenerated.

## [0.2.2] — 2026-12-12

Stage 10b, before the session: the day plan, the risk zone and the break on schedule.

### 2026-12-12 — Release 0.2.2
- Package version 0.2.2. Release text in `.github/release-notes/v0.2.2.md`; README, roadmap and runbook updated.
- The 0.2.2 scenario was checked on the sandbox; the risk zone by replaying three recorded sandbox days, since the
  session of the day closed at a loss.

### 2026-12-12 — Stage 10b: day plan, risk zone, break on schedule
- Day plan (D55), built to the approved mock-ups: the first "Start recording" of a trading day opens a "Today's
  plan" screen (`/plan/`, base style). Rows: base risk, daily limits, risk zone, pause after losses, session
  (optional start, New York time, and length), break; three optional state scales (sleep, outside pressure,
  composure) with a described line per step. Prefilled from yesterday's plan within today's rules, else the rules.
  The rules are a ceiling: a value above it keeps Start off, the server refuses it and the engine ignores it. Free
  until the day's first fill; after it, tighten only and the start stays ("Tighten today's plan" on the session
  screen). "No session today" is noted in the plan file and starts nothing. Saved to `plan_<day>.jsonl` beside the
  raw log; `record` applies a new version within a second, to the rules already running; `alerts --replay` reads it
  too. `alerts_<day>.jsonl` gets a `plan` line, and the chips "Set before the session" show the plan. A switch on
  the app page turns the plan off (`/api/display` takes `day_plan`).
- One session start for the deadline, the break and the warm-up: the plan's start time, else the first fill.
  `session_deadline` gains `mode`, `start` and `timezone`, as `warmup`.
- New behavior pattern `risk_zone` (`info`, off by default): once a day per account, when the closed result reaches
  the trader's typical good day in USD; worded as a risk. On the session screen it stays as a line for the rest of
  the day.
- New behavior pattern `scheduled_break` (`pause`, off by default): a break of `minutes`, `after_min` after the
  session start. The session screen shows "Break · on schedule" with its countdown, held until "I'm back"; an entry
  during the countdown is a violation (`entry_in_break`), one after it and before the press is tagged "entry during
  a break".
- Plan chips follow the mock-ups' order and wording (Session 09:30–11:30, Break 10:30–10:40, Risk zone, Trade
  limit). Roadmap: 10b before the session, 10c after it ("End the day", check-out, "after a limit"), 10d the
  chronology, 10e the style for the other pages.
- Fixed on the session screen: the "Not recording" strip stayed visible after recording had started (its style
  overrode `hidden`; since 0.2.1). Found in the 0.2.2 sandbox check.
- Fixed on the session screen: until the first press of the day, a pause ended with its countdown instead of
  waiting for "I'm back", and entries after it were not tagged (since 0.2.1). The live screen now starts the day's
  presses file at the first pause. Found in the 0.2.2 sandbox check.
- Docs: D55, `data-schema.md` (plan file, `no_session` line, `plan` line, new codes), `architecture.md`,
  `testing.md` (0.2.2 scenario), runbook, `alerts.example.toml`. The sample alert file, report and demo are
  regenerated.

### 2026-12-11 — README screenshot
- The README shows the v0.2.1 session screen (`docs/images/session-screen-sandbox.png`), taken from the 2026-12-11
  sandbox session at 04:43:48 New York: the log up to that moment, the alert settings in force then, the live page
  on a fixed clock. Replaces the stage 7 dashboard screenshot.

## [0.2.1] — 2026-12-11

The session screen (stage 10a): one large signal in process mode, the pause screen with "I'm back", the urge
button, every account at once with entries copied across accounts as one row, and a position size card for the
base risk. The recorder logs the market list for it. Built in a base style on Web Awesome. Still read-only. The
whole 0.2.1 scenario was checked on the sandbox.

### 2026-12-11 — Release v0.2.1
- Package version `0.2.1` (was `0.2.0`).
- Release text in `.github/release-notes/v0.2.1.md`. README, roadmap and runbook for v0.2.1.
- Changelog links: `[0.2.0]` and `[0.2.1]` added, `[Unreleased]` compares against `v0.2.1`.

### 2026-12-11 — Stage 10a part C: size hint
- The session screen has a size hint (D54): type the stop price from the chart; it shows the distance from the
  price now and the side, the dollar amount to enter in the terminal's size field, and one line with the size in
  the asset and the loss if the stop is hit, for the base risk (`base_usd` of `size_vs_base`). Rounded down to the market's `size_step`, checked against `min_size` and `min_notional`. The
  risk cannot be changed on the screen and the hint sends nothing. After the daily limit it says the day is over.
- `record` reads `GET /v1/markets?venues=all` after the accounts read and after each New York midnight into the
  raw log (`/markets` added to the read-only allowlist). A failed read is retried every 5 minutes.
- The day view keeps the newest market list; the alert settings give the base risk.
- Sandbox fixture `markets_2026-12-11.json`; the GitHub Pages demo shows the hint working on it.
- The market picker appears only for two markets or more, and the stop field has no steppers, so the demo page
  loads no icons from an absolute path.

### 2026-12-11 — Stage 10a part B: session screen
- New live page `web/session.html` for `blackbox dashboard` and the app's dashboard, in the base style (D52) with
  Web Awesome: the casing with REC and the New York clock, one large signal, the plan chips set before the session,
  the urge button, the accounts grid (attention first), open positions with a range bar in R, alerts and trades
  side by side. The day report keeps its self-contained page.
- One large signal (D53), ranked: a stop violation still open, with its timer; the daily limit ("Day over."); an
  active pause; any other pause or violation alert, held for 60 s; calm, with open risk, the trades and the time
  since the last loss; the trades against the daily limit and the trades without a rule break are two separate
  figures.
- Pause screen: the countdown in a ring, "Pause. Step away from the desk.", one "I'm back" button, active only after
  the countdown. The pause holds until the press. An entry after the countdown and before the press is tagged in
  the report as an entry during a pause.
- Presses ("I'm back", urge to enter) are written to `presses_<day>.jsonl` beside the raw log
  (`docs/data-schema.md`). The press route accepts only a same-origin JSON POST with the `X-Blackbox` header; it
  writes a local file and calls nothing at the firm.
- Entries of one market and side within 5 s on different accounts are shown as one row, with what differs named.
- Process mode: on by default, the day result small; a switch on the app page shows it large. Saved at once, not
  under the settings lock.
- The GitHub Pages demo is the new screen, with the theme and the kit copied beside it into `docs/demo/assets/`.
- The alert feed in the day view carries each alert's `data`; the alert settings give the plan chips.
- Tests in `test_session.py`.

### 2026-12-11 — Size units confirmed
- Open question 14 closed on the sandbox (`docs/api-notes.md`, "Seen in sandbox — size units"): `contract_size = 1`
  on all 107 markets, `size` is the amount of the asset, and the web terminal takes the size in USD, converted to
  the asset and rounded down to `size_step`. Roadmap 10a and `docs/testing.md` updated.

### 2026-12-11 — Stage 10a part A: base style and Web Awesome
- The session screen mock-ups are approved (four states, 8 and 16 accounts). Base style and UI kit chosen (D52):
  Web Awesome 3.16 (MIT, free components) with our theme, after the same screens were drawn with Carbon web
  components as well.
- Web Awesome is vendored as a built file in `web/vendor/webawesome/`: one script (341 KB, 80 KB compressed), one
  stylesheet (91 KB, 14 KB compressed), 12 system icons, the licenses of the bundled packages and a manifest with
  SHA-256. The recipe in `python/packaging/webawesome` (pinned versions, esbuild) rebuilds it byte for byte.
- `web/theme.css`: the base style over the kit's tokens, dark and light; alert levels as tints with a coloured
  frame, never a solid fill on a large area.
- `assets.py`: the app page server and `blackbox dashboard` serve `/assets/` from a fixed table; the app page's CSP
  allows scripts and styles from `'self'`. The kit's icon libraries point at the local icon files: no outside
  requests.
- The self-test checks the vendored files against their manifest; the package data and the Windows program carry
  them. `.gitattributes` keeps them byte for byte on a Windows checkout. Tests in `test_assets.py`.
- No page uses the kit yet: the session screen follows in part B. The day report stays self-contained, without it.

### 2026-12-11 — Beta plan
- The beta is the author's own until the Builders Program brings other traders (D51). Roadmap stage 10 rewritten;
  new stages 10a–10d: the session screen (base style, process mode, one large signal, the pause screen, the urge
  button), day rules (risk zone, break on schedule, "after a limit" setting), the day chronology in the report, the
  style for the other pages. Each ships as a 0.2.x release.
- v0.3 in the roadmap: the in-session parts moved to stage 10, the thesis field dropped, the scales during a
  session removed (D51 supersedes those parts of D39).
- `docs/testing.md`: the author's beta, the sandbox checks per release and the measures counted from the logs.
- Stage 10a gets a size hint: risk per trade from the settings / stop distance -> size in the market's steps.
  Open question 14 in `docs/api-notes.md` (size units, `contract_size`), checked on the next sandbox run.

## [0.2.0] — 2026-12-10

Dashboard and behavior alerts. A live local dashboard and a day report; behavior patterns from the Quantower
BehaviorAlerter and the trader's own rules, in `alerts.toml` under a settings lock; sound, dashboard and Telegram
alerts; the app page for setup, recording and rules; the Windows program `TradeBlackbox.exe`, no Python needed.
Still read-only. Live alerts were checked on the sandbox; the patterns beyond the loss branch (stage 7b) and
Telegram are checked during the beta, which runs on this release (D48).

### 2026-12-10 — Release v0.2.0
- Package version `0.2.0` (was `0.1.0`). The release is made before the beta (D48): roadmap stages 10 and 11
  updated.
- README for v0.2.0: what works today, a quick start with the Windows program (download, SmartScreen, setup on the
  page) before the one from source, the settings lock among the reasons to use it, the key's storage, a release
  badge, the roadmap item marked released.
- The release build compiles PyInstaller's bootloader from source on the CI runner (D50): the first build was
  flagged by 2 of 60 VirusTotal engines with generic labels, a known false positive for the shared prebuilt
  bootloader; the rebuilt zip by 1 of 66 (a generic ML label). The release text says so.
- Roadmap (D49): the hosted version comes right after the beta, before the review layers; the Windows program is
  where the bugs and the interface are worked out. README roadmap and release text say the same.
- Release text in `.github/release-notes/v0.2.0.md`, reviewed here; the "Windows program" workflow uses
  `.github/release-notes/<tag>.md` for the draft release when it exists and fills in the zip name, the SHA-256 and
  the VirusTotal link built from it.

### 2026-12-10 — Stage 9c: the Windows program
- `TradeBlackbox.exe` (D47): the app as a Windows program, no Python needed. A folder in a zip, built with
  PyInstaller (pinned, build only); a double click opens the app page, any arguments run the usual commands, a
  failed double-clicked start waits for Enter. The zip's top folder is `TradeBlackbox-<version>`, never the data
  folder's name.
- `blackbox self-test`: modules, pages, time zone data, TLS certificates, the Windows key protection and the sound,
  no network calls. Every build runs it before the zip.
- CI workflow "Windows program" (`release.yml`): builds and self-tests on pull requests that touch the build; a
  manual run or a `v*` tag adds the SHA-256 and a build provenance attestation; a tag opens a draft release.
- The program icon: a dark plate under the orange casing with two rivets and a bar, drawn by
  `packaging/icon.py` into `icon.svg`, `blackbox.ico` and the favicon of the app page, the dashboard and the
  reports (the demo pages are regenerated).
- Runbook: "Windows program" (download, hash and provenance check, SmartScreen, update, removal, own build) and
  three troubleshooting rows.
- Checked by the owner on a PC without Python, with the zip from the CI build: SmartScreen "Run anyway", the
  app page, setup, one sandbox trade recorded and shown on the dashboard.

### 2026-12-10 — Stage 9b: alert rules on the app page
- "Alert rules" on the app page (D45): every behavior pattern (switch, level, channels, settings), the trader's
  own limits and rules as fixed lines in the same list (D46: max trades, max losing trades, max loss in USD or R
  per day, stop within N seconds, no adding to a losing position, trading hours; off until switched on, no names
  to invent), rules with other names from a hand-edited file listed as they are, bands, sounds and Telegram.
  `alerts.example.toml` uses the same names.
- "Review changes" shows the settings lock before saving: against the rules in force today, each change applies
  at the next start (tighter) or from the next trading day (looser), the same decision `record` makes. The page
  says when that is in the trader's own clock ("from 10:00 today your time": New York midnight seen from UTC+5),
  and `record` prints the same after its `settings lock:` lines. The section shows how long the trading day still
  runs and the saved changes the lock holds back until then. "Save rules"
  is enabled only after a review. A running recording keeps its rules until it starts again.
- `alerts.toml` is written with a header and only the values that differ from the defaults (own rules spelled out),
  read back before it replaces the old file. A hand-edited file is kept as `alerts.toml.bak`. A broken file shows the
  defaults with its error and can be replaced from the page.
- Tests: the writer round trip for every template and value kind, quoting, the backup, form checks, the lock
  preview against a day log (same result as `lock_for_day`), the page routes.

### 2026-12-10 — Stage 9a: alert rules in the import
- "Import from .env" also copies `alerts.toml` from the same folder when the app has no rules file yet. An existing
  app file is never overwritten, a file that does not load is not copied, and the settings lock applies as usual.
  Found on the owner's sandbox run: the app ran on the default rules while the trader's own rules sat beside `.env`.

### 2026-12-09 — Stage 9a: the app page
- New command `app`: the recorder with a local page in the browser (D43). The first start opens the setup page
  (environment, API key, markets, data folder, Telegram); after that the page starts and stops recording, opens the
  live dashboard and lists the day reports. "Check the saved key" makes one read-only call (`GET /accounts`) and
  shows only the HTTP status. Telegram chat ids are found and tested from the page.
- The app keeps its own settings in `%APPDATA%\TradeBlackbox` (`settings.json`, `secrets.json`, `alerts.toml`).
  The API key and the bot token are encrypted with Windows DPAPI for the current Windows user and never sent back to
  the page, only masks. `.env` and the other commands work as before.
- The page is served on 127.0.0.1 only and needs a random per-run token (passed once in the start link, then an
  HttpOnly SameSite=Strict cookie), a local `Host`, and for every action a JSON body with the `X-Blackbox` header
  and no foreign `Origin`. A second start opens the running instance instead of starting another.
- Market picker on the setup page (D44): "Pick from the MyFundedPerps list" loads `GET /markets` with the saved
  key; search by symbol, default venues or all venues, several markets at once. Markets whose coin carries a colon
  (Hyperliquid `xyz:` markets) are shown as not supported yet. The app's calls to the firm are limited to
  `GET /accounts` and `GET /markets`.
- "Import from .env" on the setup page when a `.env` is found (this folder or a parent): key, data folder and
  Telegram settings move over through the form's checks; the page shows only which settings were taken.
  The Telegram hint says an existing bot works; a bot per trader stays the rule (D42), a shared bot needs a server.
- `record` can now run inside the app: settings from the app store, its `alerts.toml`, a stop from the page that
  works like Ctrl+C (`interrupted`, rebuild and day summary as usual).
- Tests: the store and DPAPI round trip, the page guards (token, cookie, host, origin, header), setup validation
  that writes nothing on an error, start and stop, the reports route, the key check; the read-only guard checks that
  the app calls the firm only with `GET /accounts`.
- Docs: decision D43, runbook "App", architecture, roadmap.

### 2026-12-09 — Stage 8: Telegram
- Alerts and the day summary in Telegram through the trader's own bot (D42). `TG_BOT_TOKEN`, `TG_CHAT_ID`,
  `TG_SECOND_CHAT_ID` in `.env`, optional; the token is masked like the API key and never printed or logged.
- Alerts of rules with `"telegram"` in `channels` go to the trader as they happen (not again after a restart);
  one message per second, a short queue, one retry after a 429, two more tries after a network error or a 5xx
  (1 s and 3 s apart; on the owner's sandbox run about 1 call in 12 failed with `ConnectError`). Errors never stop
  recording. After the day summary the console says, per recipient, whether it was sent and why not.
- When `record` stops, the day summary goes to Telegram with settings changes during the day and starts without
  alerts. `[telegram]` in `alerts.toml`: `summary`, `second_recipient`.
- Optional second recipient (D38): `limit` alerts and the day summary only, off by default; turning it off waits
  for the next trading day (settings lock). An unreachable second recipient is logged and shown in the report.
- New commands: `telegram chat-id` (find chat ids after `/start`) and `telegram test`. `check` shows the masked
  bot token. New raw log `meta` record `telegram` (booleans only); the alert file's config line gains `telegram`.
- Tests: a fake Bot API, the outbox, routing, the lock, and that no token or chat id reaches any output; the
  secret scan also looks for bot tokens; the read-only guard checks that Telegram posts only to the Bot API.
- Docs: runbook "Telegram", `.env.example`, `alerts.example.toml`, `docs/data-schema.md`, `docs/architecture.md`,
  roadmap, README. Sample alert file, sample report and demo regenerated (config line, Session card).

### 2026-12-09 — Stage 7b, part B: settings lock
- Settings lock (D38, D41): after a restart on the same trading day, a rule whose changes are all stricter takes
  them at once; a rule with any looser change keeps the settings in force until the next trading day. Outcome bands
  wait; sounds apply. `record` prints each change.
- Raw log: `meta` records `alert_settings` (settings in force and the changes, at every start with alerts; repeated
  at the top of a new day file) and `alerts_off` (a start with `--no-alerts`).
- `alerts --replay` without `--config` uses the settings `record` logged that day.
- Report and dashboard: the Session card lists settings changes and starts without alerts. Sample report and demo
  regenerated (the page data gains an empty `settings` block).
- Every rule parameter declares which way is stricter (`tighter`, `off`).

### 2026-12-09 — Stage 7b, part A: patterns beyond the loss branch
- Six new builtin alert rules (D37, D40): `size_vs_base` (risk at the first known stop above the trader's base ×
  `k`, silent until `base_usd` is set), `peak_giveback` (closed result of the day given back from its peak),
  `tilt_burst` (many entries or a large loss in R within a rolling window), `same_side_chain` (re-entries on the
  same side at worse prices after a loss), `warmup` (entries in the first minutes of the session, off by default),
  `cross_account` (an entry on one account during a pause or after a limit on another).
- Alert engine: one context per trading day across accounts for the `pause` and `limit` states; the day's peak of
  the closed result in USD and R; rules can be builtin and off by default.
- `state_counter` can count the new codes. `alerts.example.toml`, `docs/data-schema.md` updated.
- Default alerts on the 2026-12-02 sandbox fixture gain one `tilt_burst` (4 entries in 6.8 min). The synthetic
  sample's alerts are unchanged (its alert file's settings line lists the new rules).

### 2026-12-09 — Roadmap: patterns beyond the loss branch, settings lock, process-first review
- Roadmap: new stage 7b before Telegram (D37): `size_vs_base` on any side of the day (A5b returns as a live rule),
  `peak_giveback`, `tilt_burst`, `same_side_chain`, `warmup`, and one day context across accounts for `pause`
  and `limit`.
- Roadmap: settings lock (D38): loosening takes effect on the next trading day, tightening at once; changes and
  `--no-alerts` during a day are logged and shown in the report. Stage 8 gains an optional second Telegram
  recipient for `limit` alerts and the day summary.
- Roadmap v0.3 (D39): check-in with base risk, planned first trade size, irritation 0–10 and red flags from
  history; process mode, pause screen, urge button, thesis field; chain review after a `limit` day; days closed on
  a small loss as the main metric; no streak counters. v0.4: minute of the first rule break, path after the
  intraday peak, payout zone once the threshold is confirmed in recorded frames.
- Decisions D37–D39. README: "What works today", status and roadmap summary follow the new order.
- Documentation only; no code changes.

### 2026-12-09 — Demo from the code; README for v0.2 so far
- GitHub Pages demo (`docs/demo/index.html`) is now generated: the live screen 815 s into the synthetic sample
  session, with trade 3 open without a stop and the no-stop alert just fired. `examples/make_demo.py` builds it with
  the live page's code (log up to that moment, live alert loop, day view in live mode); a test keeps it equal.
  The hand-made design preview is gone (D36). The day report stays at `docs/demo/report.html`.
- Dashboard page: a report that embeds a live view (the demo) opens in the dark theme, like the live page.
- Synthetic sample: the account stream sends a heartbeat every 15 s, as the real one does. Trades, fills and alerts
  are unchanged.
- README: a screenshot of the live dashboard from a sandbox session at the top, links to the live screen and the
  day report, "What works today"; status, "Who it's for", Dashboard and Alerts sections follow stage 7.
- Docs: decision D36, roadmap (GitHub Pages), `examples/README.md`.

### 2026-12-09 — Live alerts (v0.2, stage 7)
- `record` runs the alert engine on every line it writes: one console line per alert, a Windows sound per
  severity (system sounds, or `.wav` files from a new `[sound]` table in `alerts.toml`), and an Alerts panel in
  the dashboard. A rule's `channels` decides which it uses; `alerts_<day>.jsonl` is written live with every alert.
- Live timing: an entry is judged 0.5 s after its fills, and timers run on the PC clock between account frames
  (1 s behind server time), instead of waiting for the next 15 s heartbeat.
- A restart on the same day replays the day's log first: streaks and counters continue, nothing sounds twice.
- An error in the alert engine stops the alerts, never the recording. New flags: `record --no-alerts`,
  `record --config PATH`. A broken `alerts.toml` stops `record` before it starts.
- `rebuild` reports show the day's alert feed when `alerts_<day>.jsonl` exists; the sample in `examples/` has one.
- Alert accounts are numbered by first trade, as in the dashboard, also when the first trade began before the log.
- Dashboard and report redesigned in the glass cockpit style (D35): dark live screen and light report with a switch,
  five figures (open risk at the stop, time without a stop, day result in R, clean trades, trades against your
  limit), open positions as a tape in R, rule-break marks under the result bars, alert feed, rule tags in the
  trades table. Losses stay neutral (hollow markers); colour means an alert level or a value you set.
- Alert levels are now `info`, `pause`, `violation`, `limit` (was `info`, `warning`, `limit`); the `[sound]` table
  follows. An `alerts.toml` with `severity = "warning"` must be changed.
- Result chart: a trade without R is drawn as a dashed outline below zero when it lost, above when it won.
  Day result says when R covers only some of the closed trades ("R over 1 of 2 trades").
- Checked on the sandbox by the owner: no stop, fast re-entry, short stretch without a stop, losing streak,
  restart catch-up, Windows sounds.
- Decisions D34, D35; docs: architecture, data schema, runbook, roadmap, examples.

### 2026-12-09 — Alert engine (v0.2, stage 6)
- New `blackbox.alerts` package: an alert engine over the trade events of the rebuild model. Behavior patterns
  ported from BehaviorAlerter build 15 with its defaults: fast re-entry after a loss, losing streak with countdown
  and entry inside it, position without a stop, size increase after the entry window, state counter, session
  deadline. Own-rule templates: `daily_limit` (trades, losses, USD loss, R loss), `stop_within`,
  `no_add_to_loser`, `trading_hours`.
- Loss / scratch / win: ±0.1 R with a stop at entry; without one, gross within 1 × the trade's fees by default,
  or a fixed USD band.
- `alerts.toml` (template `alerts.example.toml`): every rule's settings declared once with type, default and
  limits; every error reported with its path. `python -m blackbox alerts --replay` writes `alerts_<day>.jsonl`
  (no ids); `--list-rules` prints the rules and their settings.
- `rebuild`: the builder can emit trade events to a listener; CSV output is unchanged.
- Decision D33; docs: architecture, data schema (`alerts_<day>.jsonl`), runbook, roadmap, README.

### 2026-12-09 — Demo page: orange casing from the updated mockup
- Demo page follows the updated glass cockpit mockup: an orange casing bar with hazard stripes on top (brand,
  REC chip, clock, account, 1 R) in place of the thin orange line; the theme switch sits on the casing.

### 2026-12-09 — Demo page in the glass cockpit style
- `docs/demo/index.html` is now a hand-made design preview of the live screen in the new "glass cockpit" style
  (dark, light on a toggle), on synthetic data, with the v0.2 alerts and the trader's own rules shown as planned.
  The page says so at the top (D32).
- The report the current code writes moved to `docs/demo/report.html`; the test that keeps it equal to `rebuild`
  output now checks that path. README and `examples/README.md` link both.

### 2026-12-08 — Roadmap: from recorder to practice with feedback
- Roadmap: direction record, warn, review. v0.2 gains the trader's own rules in `alerts.toml`, an install without
  Python (stage 9) and a beta (stage 10); release moves to stage 11. New v0.3 daily review, v0.4 behavior profile
  (with the rules-aware thresholds that were v0.3), v0.5 opt-in AI coach; hosted service and other platforms later.
- Decision D31. README: "Good for traders, good for the firm" and the roadmap summary.
- API notes: price alerts (doc) and why swaps and funding matter for the multi-day review.

### 2026-12-08 — Dashboard on narrow screens, demo link
- Dashboard and report: the page no longer spills past the right edge on narrow windows and phones; the trades
  table scrolls inside its panel, the summary and position panels use two columns below 640 px.
- GitHub Pages is on: demo at https://bsadiyev.github.io/trade-blackbox/demo/. The site root redirects there (`docs/index.html`).
- README, `examples/README.md` and the roadmap link the demo for reviewers.

### 2026-12-08 — Dashboard and HTML report (v0.2, stage 5)
- `python -m blackbox dashboard`: live page on `127.0.0.1:8750` while `record` runs (or `record --dashboard`).
  Day summary, open position with the time without a stop, session state, result per trade in R, MAE against
  result, trades table. Updates every 2 s from the raw log; local files only, no key, no network (D29).
- `rebuild` (and `record` when it stops) also writes `report_<day>.html`: the same page as one self-contained file.
  Accounts are numbered; account, order and fill ids are not in it.
- Design: flight data recorder style (orange casing, stencil labels); orange is used for the brand only, never for data.
- Demo page on synthetic data: `docs/demo/index.html` (for GitHub Pages) and `examples/sample/report_2026-11-16.html`;
  a test keeps both equal to what the code writes.
- Roadmap: v0.2 reordered into stages 5–9, dashboard first (D30).
- Docs: decisions D29–D30, roadmap, architecture, data schema, runbook, README, examples.

## [0.1.0] — 2026-12-06

First release of the Python recorder for MyFundedPerps: `record`, `rebuild` and the day summary,
tested on sandbox sessions. Behavior alerts follow in v0.2.

### 2026-12-06 — Release v0.1.0
- Package version `0.1.0` (was `0.1.0.dev0`); a test keeps `blackbox --version` equal to `pyproject.toml`.
- README: quick start for the Python version (install, `check`, `record`, Ctrl+C, day summary), what a trade row
  holds, status and roadmap updated.
- `examples/`: synthetic sample session (raw log, fills and trades CSV) and the script that generates it.
  Four invented trades on an invented account; a test fails when the sample no longer matches the code.
  `.gitignore` allows `*.csv` / `*.jsonl` only in `examples/sample/`.
- Docs: roadmap (v0.1 done), testing (synthetic sample).

### 2026-12-06 — Day summary when recording stops
- `record` now rebuilds `fills_<day>.csv` and `trades_<day>.csv` when it stops and prints a short day summary:
  trades closed and still open, net result (and R where a stop was set at entry), worst MAE, time without a stop,
  rows flagged `incomplete` (D28). One command per session instead of two; `--no-rebuild` keeps the old behavior.
- `rebuild` prints the same summary. It is computed from the CSV rows, per account; account ids are never shown.
- A rebuild failure after recording is reported and leaves the raw log untouched.
- Docs: decisions D28, runbook, architecture, roadmap, README quick start.

### 2026-12-06 — Fix: flag trades with a tick gap
- `rebuild` adds `incomplete=tick_gap` when the market data socket was down while the trade was open (D27).
  Before, MAE/MFE silently skipped those seconds (seen in the D1 repeat: 38 s without ticks, no flag).
  The scenario 2 trade lost in D2 is now `gap,tick_gap`; scenario 1 trades are unchanged.
- api-notes: D1 repeat (~41 s outage: new stream with a complete replay; the replay repeats the last batch).
  Question 12 narrowed. data-schema, decisions D27, runbook.

### 2026-12-06 — Stage 3: outages
- `rebuild` closes a trade the stream lost during an outage with `incomplete=gap` (D26): its position is missing
  from a later snapshot, or a new entry arrives while it is still open. A snapshot position of another size flags
  `gap` too. A `GET /v1/fills` item the stream never delivered, settled inside the gap, supplies the exit;
  excursions stop at the last stream frame before the gap. Before this, such a trade was dropped without a flag
  and its MAE/MFE ran to the end of the log (seen in scenario 2).
- fills CSV: new column `source` (`stream` / `rest`).
- `record` reads the first fills page per account after every new stream, not only at start-up
  (a read requested while one is running is queued).
- Account stream: 45 s watchdog (no frame at all → close and resume). Both sockets: network errors retry within
  5 s, server refusals keep the 30 s cap.
- Tests: the scenario 2 `xfail` is now a regular test with the REST exit; synthetic gap cases; fills read after a
  new stream; watchdog; retry caps.
- Docs: decisions D26, data-schema (`source`, `gap`), architecture, runbook, testing, roadmap.

### 2026-12-06 — Scenario 2 fixture
- Second fixture: `python/tests/fixtures/scenario_2026-12-05.jsonl.gz`, the sandbox scenario 2 log
  (step 7 as one order, D1, D2, a position held across the hour, risk snapshots), anonymized.
- New tests on it: one-fill reversal and its frame order, new streams after both outages, the fill missed during
  D2 found only in REST, risk snapshots valued at the `mark` tick, no swap across the hour, the reversal trade in
  `rebuild`. One strict `xfail`: the trade closed during the outage is not flagged `gap` yet (stage 3).
- api-notes: new section "Seen in sandbox — scenario 2". Questions 10 (Composite valued at `mark`) and 11
  (reversal is one fill) closed; 3, 4 and 12 narrowed.
- roadmap: stage 1 done; stage 3 next part defined. testing, fixtures README.

### 2026-12-06 — Stage 3: account risk snapshots
- `record` now reads `GET /v1/accounts/{id}` into the raw log (new `risk_poll.py`, D25):
  once per account after each `snapshot_end`, about 1 s after a `position` event, every 15 s while a
  position is open. At most one read per account per 6 s and 20 per minute; after a `429` it waits `Retry-After`.
- REST allowlist: `/accounts/{id}` added, the id restricted to one plain path segment. Still GET only.
  The console never shows account ids; periodic reads print only on failure.
- The account stream passes each frame to an observer after logging it (`on_frame`).
- `anonymize` handles `GET /v1/accounts/{id}` responses (names, number, `costs`, `payouts_received`).
- Checked on the sandbox: two accounts, `200`, `risk` fields as documented (api-notes).
- Docs: decisions D25, api-notes (risk read seen in sandbox), architecture, data-schema, runbook, roadmap.

### 2026-12-06 — Docs: next steps and scenario 2
- roadmap: stage 2 done for scenario 1 (PR #9); stage 3 starts with account risk snapshots
  (`GET /v1/accounts/{id}`) in the raw log, before sandbox scenario 2.
- api-notes: new doc section on the `AccountRisk` fields (`observed_at`, `margin_used`, `available_balance`,
  `gross_exposure` are new), positions endpoints, the execution quote and the request budgets
  (per-key `GET` limit 30/min sandbox, 60/min live). Question 10: two read-only ways to check it.
- testing: sandbox scenario 2 checklist (reversal in one order, a position held across the hour, D1, D2).
- runbook: troubleshooting for the per-key `GET` limit, GitHub unreachable without a VPN, and the PC clock offset.

### 2026-12-03 — README: why the project exists
- README: new sections "Why this exists" (origin as a personal C# tool in Quantower; the Python port
  to MyFundedPerps, built with Claude, as a service for any trader), "Why MyFundedPerps"
  (read-only keys, live account stream, account rules in the API, sandbox) and "Who it's for".
- README: status row and quick start updated (`py -m venv`, `record`, `rebuild`); roadmap items 1–2
  aligned with what was built (ticks from `--market`, MAE/MFE in USD and R).

### 2026-12-03 — Stage 2: rebuild fills and trades
- New command `python -m blackbox rebuild [--day YYYY-MM-DD | --file PATH] [--out DIR]`. It reads a raw log
  (`.jsonl` or `.jsonl.gz`) and writes `fills_<day>.csv` and `trades_<day>.csv`. Offline: no key, no network.
- Trades are flat → flat. Fill kinds (`ENTRY` / `ADD` / `REDUCE` / `EXIT` / `REVERSE`) come from each fill's
  position after. Replayed fills count once.
- Stops and risk are evaluated per batch of frames that share one server `time`. The output columns are:
  stop at entry, initial risk, risk after adds and stop moves, uncovered size, time without a stop.
- MAE/MFE come from `mark` ticks plus fill prices, measured from the average entry. Exit reason comes from the
  firm's `close_reason`, with `MANUAL_NO_STOP`. The `incomplete` flags are `restart`, `no_ticks` and `open`;
  the `sanity` flags are `firm_pnl_mismatch` and `mae_lt_loss`.
- New command `python -m blackbox anonymize <log> <fixture.jsonl.gz>` (fixture policy in code; refuses live logs).
  It reproduces the 2026-12-02 fixture byte for byte.
- Tests: hand-checked values for the 9 scenario trades, synthetic reversal, unknown entry, replay, restart
  and multi-stop cases, the CLI, and the anonymizer.
- Docs: data-schema (fills and trades final, with definitions), decisions D23 (mark, supersedes D5) and D24
  (time base, batches, stops, net R), architecture, runbook (`rebuild`, `anonymize`), testing, roadmap.

### 2026-12-03 — Stage 1 scenario fixture
- First fixture: `python/tests/fixtures/scenario_2026-12-02.jsonl.gz`. It is the sandbox scenario log
  (steps 1–6 and 8 on `composite:XYZ100`), anonymized and gzip-compressed. New tests check the anonymization,
  the clean `stop` line, the fill/REST id relation and the tick kinds.
- api-notes: what the scenario showed, in a new section. Payloads are nested, times are floats,
  and brackets and stop moves appear as order events. Position P&L is gross, and balance arithmetic is checked.
  The log has an undocumented `reconnect` frame before `1012`, and the PC clock was ~13.9 s behind the server.
- Questions 2, 5, 6, 7 and 8 are closed (8: only `mark` ticks, never `mid`). 3 and 4 are narrowed.
  10 stays open. New questions: 11 (reversal) and 12 (D1/D2).
- testing.md: fixtures are stored as `.jsonl.gz`; one id gets one fake everywhere. Roadmap: stage 1 status.

### 2026-12-03 — NAS100 on Composite
- api-notes: markets list (`GET /v1/markets`), providers, and NAS100-USD / Composite = `composite|XYZ100`.
  A 40 s sandbox run of `record --market composite:XYZ100` got `mark` ticks only, about 13 per second.
  Also from the docs: Composite valuation for the loss rules is not stated (new question 10),
  NAS100 trades 24/7, and indices fees.
- Runbook: `--market` takes the market's `coin`; the NAS100 example.

### 2026-12-03 — Market data requires the API key
- MyFundedPerps requires an API key on the market data socket since 2026-12-01; without it the upgrade
  returns HTTP `401 api_key_required` (probe 2026-12-02 UTC). `record` got no ticks.
- `record` now sends the same read-only key to market data, in the `Authorization` header only.
  A refused key there (HTTP `400`/`401`/`403`, close `4001`/`4002`) stops the market stream without retry;
  the account stream keeps recording. The `disconnect` meta now carries `http_status` for market too,
  and the API's `error.code` in `reason`.
- Tests: the market socket gets the key only in the header (not in the URL or messages); a refusal stops
  market data only. The source guard now allows the key in `market_stream.py` only in the auth header.
- Sandbox run (25 s, `binance:BTCUSDT`): key accepted (`x-developer-feed-auth: authenticated`), ticks recorded,
  key absent from the log.
- `CLAUDE.md` safety rule on the market data key updated. Docs: api-notes (market data authentication,
  question 9), decision D22, architecture, data-schema, runbook.

### 2026-12-02 — Private Claude Code context
- `.gitignore`: ignores `CLAUDE.local.md`, the owner's personal instructions for Claude Code.
- Runbook: how `CLAUDE.local.md` works, that `CLAUDE.md` rules still apply, and the worktree caveat
  (import from `~/.claude/`). The file's content is not documented.
- Decision D21.

### 2026-11-30 — Stage 1: record
- New command `python -m blackbox record --market provider:SYMBOL`, runs until Ctrl+C.
  Writes every account stream and market data frame, as received, to `events_<trading-day>.jsonl`
  (original text, flushed per line). The file rotates at New York midnight with a `rotate` meta line.
- Start-up REST reads (GET only, allowlisted paths): `/v1/accounts` and the first `/v1/fills` page
  per account from the snapshots; responses go into the log.
- Meta frames: `start`, `stop`, `connect`, `disconnect` (code, reason, next step), `resume`, `subscribe`, `rotate`.
- Account stream reconnects with `resume`/`last_seq`/`since`. Close codes: `1012` reconnect at once,
  `1011`/`4013` back off, `4008` new stream, `4001` and HTTP `401`/`403` stop (exit code 3).
  The `websockets` keepalive ping stays on with its defaults to detect dead links.
- Market data: `ticks` only, one subscription per provider, re-subscribed after reconnect; no key is ever sent.
- Tests on local fake servers (no new dependencies), including checks that the key reaches neither the log,
  the console nor the market data socket, and a source guard against write calls.
- Docs: api-notes (sandbox findings of 2026-11-30, open question 1 closed), data-schema (meta frames, REST frame),
  decisions D16–D20, roadmap (resume moved to stage 1), architecture, runbook (`record`),
  testing (D1 outage ~60 s and why; account name, display name and number anonymized in fixtures,
  `costs` and `payouts_received` zeroed).

### 2026-11-30 — Claude Code setup and Windows runbook
- Added `.claude/settings.json`: Read and Edit denied for `.env`, `.env.local`, `.env.*.local`
  (`.env.example` stays accessible); `"defaultMode": "default"`, so every action asks for approval.
- `.gitignore`: ignores `.env.*` except `.env.example`, and `.claude/settings.local.json`.
- `CLAUDE.md`: Claude Code on the owner's PC may run the program against the sandbox;
  raw logs and CSV are still never committed, fixtures stay anonymized.
- Runbook: virtual environment created with `py -m venv`; `Set-ExecutionPolicy` as a separate command;
  new Claude Code section.
- Roadmap: stage 0 (Setup) done; stage 1 (Record) is next.
- CI: Python 3.14 added to the test matrix (`docs/testing.md` updated).

### 2026-11-24 — Repository presentation
- README: CI status badge.
- README: settings screenshots of both Quantower modules (`docs/images/`). The BehaviorAlerter screenshot
  was captured on build 14 and is labeled as such.
- README: disclaimer states the project is independent and not affiliated with MyFundedPerps or Quantower.

### 2026-11-24 — Project foundation
- Added `CLAUDE.md` with working rules: plan before action, one stage per PR, definition of done,
  dating rules, safety rules (read-only, key handling, anonymized fixtures).
- Added docs: roadmap, architecture, decision log, API notes (documented vs verified facts and open questions),
  data schema (raw log defined, trades/fills draft), testing (sandbox scenario, fixtures policy), Windows runbook.
- Added Python skeleton `python/` (package `blackbox` 0.1.0.dev0): configuration from `.env`
  with key-prefix validation and key masking, trading-day boundary at New York midnight,
  `python -m blackbox check` (no network calls).
- Added tests (config, trading day across DST, CLI, guard against API-key-shaped strings in tracked files).
- Added CI: ruff and pytest on Ubuntu and Windows (Python 3.12, 3.13), gitleaks secret scan.
- Added `.gitignore`, `.env.example`, pull request template.

### 2026-11-24 — Quantower modules published
- `quantower/TradeLogger.cs` v19 (code dated 2026-09-12), comments cleaned for publication.
- `quantower/BehaviorAlerter.cs` build 15 (2026-11-24): local time now follows the Windows time zone
  instead of a fixed offset parameter; comments cleaned for publication.
- README and MIT license.

[Unreleased]: https://github.com/bsadiyev/trade-blackbox/compare/v0.4.17...HEAD
[0.4.17]: https://github.com/bsadiyev/trade-blackbox/releases/tag/v0.4.17
[0.4.16]: https://github.com/bsadiyev/trade-blackbox/releases/tag/v0.4.16
[0.4.15]: https://github.com/bsadiyev/trade-blackbox/releases/tag/v0.4.15
[0.4.14]: https://github.com/bsadiyev/trade-blackbox/releases/tag/v0.4.14
[0.4.13]: https://github.com/bsadiyev/trade-blackbox/releases/tag/v0.4.13
[0.4.12]: https://github.com/bsadiyev/trade-blackbox/releases/tag/v0.4.12
[0.4.11]: https://github.com/bsadiyev/trade-blackbox/releases/tag/v0.4.11
[0.4.10]: https://github.com/bsadiyev/trade-blackbox/releases/tag/v0.4.10
[0.4.9]: https://github.com/bsadiyev/trade-blackbox/releases/tag/v0.4.9
[0.4.8]: https://github.com/bsadiyev/trade-blackbox/releases/tag/v0.4.8
[0.4.7]: https://github.com/bsadiyev/trade-blackbox/releases/tag/v0.4.7
[0.4.6]: https://github.com/bsadiyev/trade-blackbox/releases/tag/v0.4.6
[0.4.5]: https://github.com/bsadiyev/trade-blackbox/releases/tag/v0.4.5
[0.4.4]: https://github.com/bsadiyev/trade-blackbox/releases/tag/v0.4.4
[0.4.3]: https://github.com/bsadiyev/trade-blackbox/releases/tag/v0.4.3
[0.4.2]: https://github.com/bsadiyev/trade-blackbox/releases/tag/v0.4.2
[0.4.1]: https://github.com/bsadiyev/trade-blackbox/releases/tag/v0.4.1
[0.4.0]: https://github.com/bsadiyev/trade-blackbox/releases/tag/v0.4.0
[0.3.2]: https://github.com/bsadiyev/trade-blackbox/releases/tag/v0.3.2
[0.3.1]: https://github.com/bsadiyev/trade-blackbox/releases/tag/v0.3.1
[0.3.0]: https://github.com/bsadiyev/trade-blackbox/releases/tag/v0.3.0
[0.2.6]: https://github.com/bsadiyev/trade-blackbox/releases/tag/v0.2.6
[0.2.5]: https://github.com/bsadiyev/trade-blackbox/releases/tag/v0.2.5
[0.2.4]: https://github.com/bsadiyev/trade-blackbox/releases/tag/v0.2.4
[0.2.3]: https://github.com/bsadiyev/trade-blackbox/releases/tag/v0.2.3
[0.2.2]: https://github.com/bsadiyev/trade-blackbox/releases/tag/v0.2.2
[0.2.1]: https://github.com/bsadiyev/trade-blackbox/releases/tag/v0.2.1
[0.2.0]: https://github.com/bsadiyev/trade-blackbox/releases/tag/v0.2.0
[0.1.0]: https://github.com/bsadiyev/trade-blackbox/releases/tag/v0.1.0
