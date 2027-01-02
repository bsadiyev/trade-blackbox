# User guide

**You decide while calm. It reminds you under pressure and shows afterwards what really happened.**

Trade Blackbox is a flight recorder for your trading day on MyFundedPerps. It records every fill of your account and
speaks up at a re-entry right after a loss, a position without a stop, size added to a loser, a day past its own limit.
It only reads: it never places, changes or cancels an order, and the decision stays yours.

**New here?** Connect a read-only key, press **Just record for now**, trade one day as usual and read the report. You
need no rules for that.

- [Three ways to start](#three-ways-to-start): the demo, the website, the Windows program
- [Once, before your first day](#once-before-your-first-day): how firmly your rules hold, your first rules, the sounds
- [A trading day, step by step](#a-trading-day-step-by-step): the plan, the session, the end of the day, the report,
  your record and your AI
- [Questions](#questions): those of a new trader first
- [In detail](#in-detail): the alerts, what holds in every mode, waiting orders, a position over midnight, several
  accounts
- [Limits](#limits)

This guide is for version 0.4.27. The page **Guide** of the program and the website is its short form. Setup details and
troubleshooting for the Windows program are in [runbook.md](runbook.md). The screens are in English; the names of
buttons below are as they appear on them.

## Three ways to start

| Way | What you get now | Good for |
|---|---|---|
| [Demo](https://tradeblackbox.app/demo/dashboard/) | A recorded sandbox day on the real screens. No account, no key, nothing saved | A first look, on a PC or a phone |
| [Account on the website](https://tradeblackbox.app/) | The same demo, with your rules kept in your account. With a read-only key also the recording of your own account, around the clock: a small beta with a limited number of places | Trading with it on any computer or phone, nothing to install |
| [Windows program](https://github.com/bsadiyev/trade-blackbox/releases/latest) | Everything: recording your account, live alerts, the day plan, the check-out and the report | Trading with it every day; the key stays on your PC |

### The demo

1. Open the [session screen of the demo](https://tradeblackbox.app/demo/dashboard/), or press **Try the demo** on the
   start page.
2. Watch the recorded day play: trades, alerts and pauses as they happened. You join it at 15:08 New York, right after a
   loss, and the first alert comes about 15 seconds later. **Replay from the start** on that screen shows the day from
   its beginning. Its plan is saved already, with the numbers of your rules, and you can look at it under **Plan**.
3. The report of the same day, complete, is on **Reports** from the start. When the replay is over, the report of your
   own replay is there, with the check-out.
4. Change a rule or the mode on **Rules**, then press **Replay the day** on **Overview**: the day starts from its
   beginning, and you see what your rule would have said. In the demo no rule change waits.
5. See what a record is good for: **Overview** has ten sample days of a made-up account to download and a prompt to copy.
   Give both to an AI you already use, such as ChatGPT, Claude or Gemini, and read what it finds.

If the website is down, the same screen runs as a [static demo](https://bsadiyev.github.io/trade-blackbox/demo/).

### An account on the website

1. On [tradeblackbox.app](https://tradeblackbox.app/) press **Create account**: an email address and a password of
   at least 10 characters.
2. Open the confirmation link in the email. It works once, for 24 hours.
3. Enter the same password and press **Confirm and sign in**.
4. In **Settings** press **Open the session screen**: the demo day, with your rules kept in your account.
5. Optional, and needed for a live key: under **Settings → Account & Security** turn on **Second step**, a code from an
   authenticator app. It asks for your password and the first code. Save the recovery codes; they are shown once.

#### Record your own account on the website

1. At the firm, open **API Key Settings** and create a key with the access level **Read Only**. Copy it: you paste it
   once. To try things out first, take a sandbox key.
2. Under **Settings → Connection** find **API key** and read the notice. Tick **I have read this notice
   and accept it** and **My key is Read Only**.
3. Choose **Sandbox** or **Live**. A live key needs the second step at sign-in: turn it on first, under
   **Account & Security**.
4. Paste the key and press **Connect the key**. The key is checked with the firm by one read request.
5. The header shows **REC**: from now on every trade is recorded, day and night, also with the browser closed.
6. With the first key **Two ways to start** opens: see [Once, before your first day](#once-before-your-first-day). Then
   comes the session screen. With a later key your rules are there already, and the plan of the day or **Overview**
   opens at once.

If the recording stops for more than 5 minutes, you get an email, and another one when it is back; trades that closed or
changed in between are flagged. No more than two interruptions within 24 hours are told this way. If the firm refuses
your key, the email comes at once: connect a new key then. When the whole server is down, it cannot send an email, so
look for **REC** in the header before you trade.

When every place is taken, you join a waiting list: the page shows your number, and an email tells you when a place is
ready.

### The Windows program

You need Windows 10 or 11 and a MyFundedPerps API key with the access level **Read Only**: at the firm, open **API Key
Settings** and create one. A sandbox key or a live key both work.

1. Download `TradeBlackbox-<version>-windows-x64.zip` from
   [Releases](https://github.com/bsadiyev/trade-blackbox/releases/latest) and unzip it, for example into
   `Documents`. Not into `Documents\TradeBlackbox`: that is where your recordings go.
2. Double-click `TradeBlackbox.exe`. If Windows says "Windows protected your PC", choose **More info → Run anyway**:
   the program is not code-signed yet.
3. A console window opens, and the app page opens in the browser. Choose **Sandbox** or **Live**, paste the key, tick
   your markets with **Pick from the MyFundedPerps list**, press **Save connection**.
4. Press **Check the saved key** to see that the firm accepts it.
5. Open **Rules**: see [Once, before your first day](#once-before-your-first-day). If you like, set up Telegram in
   **Settings → Notifications**.

Keep the console window open while you trade: closing it stops the recording. To update, close the program, unzip
the new version beside the old one, start it and delete the old folder. Settings, the key, the rules and the recorded
days stay.

## Once, before your first day

With a new account **Two ways to start** comes first, on the website right after the key, in the program on the tab
**Rules**. No rule is on until you answer. You can record and trade before that: nothing stops you, and the question
waits as a card on the session screen.

### How firmly your rules hold: the mode

The first question is when a looser rule takes effect. Your rules and their numbers are the same in both modes.

- **Show me how I trade** is **Flexible**: a stricter and a looser rule apply at once, even at your worst moment.
- **Hold me to what I set** is **Steady**: a stricter rule applies at once. A looser one waits until tomorrow, so a
  limit cannot be lifted in the middle of a bad session.

An example: after a trade you raise your max loss per day from $300 to $400. In Flexible it is $400 from now on. In
Steady it is $400 from tomorrow, and today it stays $300; the rule shows both until then.

A mode is a way to work and not a rank. Both record and count the same way, and the day report lists every change you
make. You can stay in either for good.

- **When it begins.** Before your first trade every change applies at once in both.
- **How to change it.** The first section of **Rules** is **Mode**. From Steady to Flexible the change waits until
  tomorrow, as a looser rule does; back to Steady applies at once.
- **"At once"** is right away on the website, and at the next **Start recording** in the program. **"Tomorrow"** begins
  at midnight in New York; the page says when that is by your own clock.
- **Where you see it.** **Plan** and the session screen name your mode beside a small lock, open or closed, when a rule
  is on.

What no mode changes is [below](#what-holds-in-every-mode).

### Your first rules

1. After the mode, give the numbers you know already: your usual risk, the most you want to lose in a day, the most
   trades and the length of a session. Any of them can stay empty: then there is no such rule. Tick what else you want
   to be warned about.
2. Press **Start with these rules**. If your day has passed one of the limits already, the page says so first, and the
   button says **Save and end the day**.

**Just record for now** is an answer too: everything is recorded and no rule is on. Later the four numbers are in
**Rules → Quick setup**, with three questions about your habits: "It happens" lets the rule warn you, "Rarely" makes it
a quiet note.

To set the rules one by one:

1. Open **Rules**.
2. Under **Daily limits**, switch on the ones you want: trades, losing trades, the loss in USD or R, rule breaks. A
   click on a rule opens its numbers. Reaching a limit ends the day.
3. Under **Risk & stops**, open **Risk per trade** and set your **Usual risk** in USD; without it the rule stays silent.
   Alerts start above 1.5× that: for $100, above $150. You can change the multiplier in **Alert above**.
   **Stop after the entry** and **Adding to a losing position** are there too.
4. **Hours & plan** has your trading hours, by your own clock and not New York's. **Tilt** has what comes after a loss
   and after a good start.
5. Most rules outside the daily limits have a **Level**: a quiet note, an amber alert or a red one. A quiet pause is a
   line in the list: no countdown on the screen, and an entry during it is no rule break. In the program a rule also
   says where its alerts go: the screen, sound, Telegram.
6. A box beside the rules, on a phone at the bottom, says how many changes there are and which wait for tomorrow. Press
   **Review & save**, read the list, then **Save**. **Undo** takes back everything not saved.

Before you save, the page says what the change does today: which part applies now, which waits, and whether a new limit
is one your day has already passed. In that case the button says **Save and end the day**.

### The sounds

Alerts also sound, each in its own way; [what every sound means](sounds.md). The card **Sounds** is under **Settings**,
in the program and, once a key is connected, on the website.

- Each sound is **Off** or **Once**. For what can still be fixed there is **Repeat**: it sounds until you set the stop,
  put it back, close the position or save the plan.
- **Mute** on the session screen silences a repeat for this position. A new alert sounds again.
- **Volume** and the switch **All sounds** are at the top of the card. Every choice is saved at once.
- A sound whose rule is off says so in its row, and is there for the day you turn the rule on.
- In the program the sounds play while recording runs, also with the browser closed. Your own `.wav` files can be set
  at the bottom of the card.
- On the website the session screen plays them, so keep its page open; it may be in the background. A browser allows
  sound only after a click or a tap: turning a sound on in **Settings** is one, and so is the menu. The sound stays
  after F5 and Ctrl+R. After the browser's own reload button, or a page pulled down on a phone, press the page once. If
  an alert comes before that, a line at the top says that it had no sound.
- A phone stops the page when its screen is off, and the sounds with it.

## A trading day, step by step

The website has its pages in a bar under the header: **Session screen · Overview · Plan · Rules · Reports · Settings ·
Guide**. The program has five tabs: **Session**, **Rules**, **Reports**, **Settings**, **Guide**.

All times are New York time. The trading day changes at midnight in New York, when the firm resets its daily loss.

### 1. Before: the day plan

![Today's plan: the usual risk, the daily limits, session length, session start and the pause after losses, each with a line that says whether it is as in the rules or stricter](images/screen-day-plan.png)

1. On the website recording runs by itself: open **Plan**. In the program, press **Start recording** on **Session**:
   when your rules have a number for the day, **Today's plan** opens first. If the firm refuses your key, the program
   says so and starts nothing.
2. Check today's **Numbers**. In Steady each one can equal your rule or be stricter, not looser; in Flexible it can be
   either. The line under a number says which it is. **Session start** is by your own clock, with the time in New York
   beside it.
3. If you like, answer the three questions under **State**, before you open the chart.
4. On the website choose up to three **Markets**: yours come first, then the most traded ones.
5. Press **Start session**, in the program **Start recording**; the button is at the foot of every section. On the
   website prices are recorded from then on. Do it before the first entry, or that trade misses its first seconds. If
   you will not trade, press **No session today**; your answers under **State** are kept.

**When there is nothing to confirm.** With no daily limit and no usual risk in your rules, the plan on the website has
only the state and the markets, and it does not open by itself. Nor does it on the day you chose your first rules. The
switch **Show the day plan first** on **Overview**, in the program **Show the day plan at the first Start** on
**Session**, decides once you set it yourself.

**How long it holds.** A plan is for one trading day, which ends at midnight in New York; the page says when that is by
your own clock. A plan saved in the evening may end the next morning, and the new day needs its own. Until the first
entry the plan can be changed, from the card **Today** on the session screen. After it the plan can only be made
stricter, unless you are in Flexible. Once the day is ended, by you or by a limit, the plan is read only and shows what
held.

**A first entry without a plan** gets a reminder, **Entry without a day plan**. It is not a rule break and counts
towards no limit. It does not come when the switch for the day plan is off.

### 2. During: the session screen

![Session screen: the signal "Size raised 6 min 10 s after entry: 2.5 → 3.5" over the open position with its scale in R, and "Rule breaks today 2 of 3" with both of them named](images/session-violation.png)

Open it with **Session screen** on the website, or **Open the session screen** in the program. Trade as usual in the
firm's terminal.

- **The signal on top:** what is happening now, why, and what to do: calm, a pause after two losses in a row or after
  a trade above your usual risk, a position without a stop, a daily limit. With no rule on it says **Recording your
  day**: everything is recorded, and only an entry after you end the day counts as a rule break.
- **I'm back:** a pause counts down and holds until you press it. An entry before that is recorded as an entry during
  a pause.
- **Urge to enter:** one press, logged with the time. Nothing else happens.
- **Open positions:** each open position in R, the distance from the entry in units of the distance to the first
  stop. 1 R is the risk of a trade at its first stop. **?** explains the scale.
  With a stop on a part of the size it says "stop 105.00 on 1 of 2" and "risk not bounded". When the rest stays without
  a stop for the time of your stop rule, the signal on top turns amber. That makes no sound and is no rule break.
  It does the same when you remove the stop and only **Stop after the entry** is on, which looks at the time after the
  entry. With **Position without a stop** on you get its alert instead.
- **Today:** the day's result, what was kept, the rule breaks and the plan. **Kept** says how often you kept a rule,
  "4 of 6". **Rule breaks** names every rule break with the color and the shape of its alert, the gravest first, and
  the numbers add up to **Rule breaks today**. In the plan the numbers you set are blue, and a link opens all the
  rules that are on. After a loss the time since then runs there, with your own rule beside it, "your rule: no new
  entry for 1 min", for as long as the rule asks. It is a reminder and holds nothing back. If you turned your rules on
  or off during the day, the count of trades says for which time it stands, "3 of 4 until 11:05", and has only the
  trades of that time.
- **Trades today:** each trade with its result in dollars after fees, and in R of the risk at the entry. A loss of more
  than 1 R says why, for example "$80 past the stop · $30 fees": the exit was filled worse than the stop, and the fees
  come on top.
- **Alerts today:** every alert of the day, with a word for what it is and a color and a shape for how loud:
  [the alerts](#the-alerts).

At a daily limit, at the end of the session and at the number of rule breaks you chose, the screen says **Day over**.
The program cannot block an order: every new entry that day is reported as a rule break, and so is every order that adds
to a position. Only the last trade that your limit on trades allows may still be added to. If your session ran past
midnight, the screen says **Session over** until 4 hours after your last trade closed.

### 3. After: end the day and the check-out

![Check-out: what was kept, and what was counted: 5 trades, 3 rule breaks, one entry during a pause](images/screen-check-out.png)

1. To end the day early, press **End the day**, and once more to confirm. There is no undo that day. Recording goes on,
   an open position stays yours to manage, and a new entry is reported as a rule break. That holds with every other rule
   off too: in **Rules** this one has no switch and is always red. An add to a position you still hold after midnight is
   reported as well.
   The ended day stays amber while an open position has no stop, or one on a part of it, for longer than your stop rule
   allows.
2. Look for entry orders that still wait: they can fill after that. The question before the second press names them.
   Cancel them in the terminal; more under [an entry order that waits](#an-entry-order-that-waits).
3. Open the **Check-out**, from the ended day or beside the day's report: the facts from the recording and two optional
   answers, your irritation from 0 to 10 and one line for the next session. That line shows in the next plan. **Kept**
   has only rules that are on. On a day without any it says "No rule was on this day" and lists the facts.
4. On the website there is nothing to stop: the report is ready a few minutes after midnight in New York, and until then
   **Reports** says that it is being prepared. In the program, press **Stop** on **Session**: the day is rebuilt, its
   report appears on **Reports**, and the day summary goes to Telegram if it is set up.

### 4. The day report

![Day report: the sentence "After a loss you entered again twice", the closed result over time with the peak, the first rule break, the last entry and the daily limit numbered](images/screen-day-report.png)

Open a day on **Reports**. It begins with one sentence about how you traded that day, for example "After a loss you
entered again twice: in 41 s and in 31 s." From three cases on it is the median, with the number of cases under it. It
is a fact and no rule break, it needs no rule, and each day answers another question: the entries after a loss, the
risk after a loss, the time in winning and losing trades, the trades after the peak, the stops within a minute. If you
made a rule looser soon after a loss, or tried to, the sentence says that. A day with too little to count has none.

Under it is the result over time with its moments numbered: the peak, the first rule break,
the last entry, the limit. Below are every trade and every alert, and links to the day before and after.

On the PC the report is one file, `report_<day>.html`, in the data folder. It has no account ids, only the last
digits of the account number unless you hide them. Look it over before you send it to anyone.

### 5. Your record, your AI (website, optional)

The report shows what happened on one day. An AI you already use, such as ChatGPT, Claude or Gemini, can help you see what
you repeat from day to day.

1. Open the report of a finished day. With several accounts, open one first if you want that one alone.
2. Under **Take this day to your AI** press **Download this day** and **Copy prompt**. Upload the file and paste the prompt, or
   write your own.
3. Keep one chat for all your days and add each new day to it. When the week is over, ask there: "What did I repeat this
   week, and what changed?" If the chat gets too long, start a new one.

The file is a ZIP with what the report shows: the trades, the alerts, the day totals, your rules of that day with every
change, and a description of the columns. It is only data, and it can be looked at in many ways.

The prompt is on the report, not in the file. It does not ask for the report again but for what lies between its lines:
where your trading changed and what came right before, what held and what gave way, how good the trades were, and the one
moment that mattered most. It asks for the story of the day in plain words with few numbers, judged by your own rules and
not by the money, and for no trade ideas. Change it as you like, or write your own.

An AI can be wrong: compare its numbers with the report. What you upload goes to the AI's service. The file never has your
full account number: accounts are named as in the report.

## Questions

### New here

**I don't know my rules yet.** You need none to start. Press **Just record for now**: every trade is recorded and no
rule is on. The day report shows how you traded. Once you know which limit you want, turn it on in **Rules**.

**Which mode is for me?** Flexible, if you want to see first how you trade, or do not want to be held. Steady, if you
know your rules and loosen them under pressure. Neither is better: both record and count the same way. You can stay in
either for good, and going back is not a failure.

**Can it close a trade or block an entry?** No. It only reads, with a read-only key: it records and warns. The firm's
terminal keeps accepting orders, and the decision stays yours.

**Why is nothing alerting me?** An alert comes only from a rule that is on, and only while recording runs: the header
shows **REC**. With no rule on, the session screen says **Recording your day**. If you see an alert but hear nothing,
look at **All sounds** and **Volume** under **Settings → Sounds**; quiet notes stay silent until you turn them on there.
On the website the session screen has to be open and pressed once: see [the sounds](#the-sounds).

**Why does my change wait until tomorrow?** You are in Steady: a looser rule applies from tomorrow, and so does the
change to Flexible. A few things wait in both modes: see [what holds in every mode](#what-holds-in-every-mode). The
report lists every change of the day under **Settings changed**, and a limit that was made looser during the day under
**Limits loosened** as well.

### The key and the account

**Where is my key?** In the Windows program, on your PC only, encrypted by Windows for your Windows user; on a new PC
enter it again. On the website it is stored encrypted, and you can revoke it at the firm (API Key Settings) at any
time.

**The website does not take my key.** Look at the line above the button: it says why. The usual reasons: the other
environment is chosen (a sandbox key starts with `fp_test_`), a part of the key is missing, or a live key without the
second step at sign-in. If **Overview** says that the firm refused the key, it was revoked or replaced there: connect a
new one in **Settings**.

**Can I change to another account, or from sandbox to live?** On the website press **Disconnect the key** in
**Settings** and connect the other one. In the program press **Stop**, then save the other key in **Settings** over the
first. Your recorded days, your rules and their mode stay. If the new account is a different size, check the four
numbers in **Rules → Quick setup**.

**How do I stop the recording on the website?** **Disconnect the key** in **Settings** stops it and removes the key from
the website; your recorded days and your rules stay. To end the key itself, revoke it at the firm.

**The confirmation email did not come.** Check the spam folder, then press **Send the link again**. A forgotten
password: **Forgot password?** on the sign-in page. A new password signs out every device. If you were changing your
address and have not opened its link yet, ask for that change again.

### The recording and its marks

**The recording has stopped. What now?** On the website the header shows **OFF** instead of **REC**, and **Overview**
says why. Usually it starts again by itself. In the program press **Start recording** again. A trade that fell into the
gap is marked, not guessed: the marks are explained here.

**Which market code do I enter?** Pick it from the list with **Pick from the MyFundedPerps list**. The code is the
API's, not the terminal's name: NAS100 on Composite is `composite:XYZ100`, BTC on Binance is `binance:BTCUSDT`.
Without a market there are no prices, and the trades say "max move unknown".

**A trade says "no prices for the first 3 s".** On the website the prices of a market start with your session. Without
one, or in a market you did not choose, they start a few seconds after your first entry there and go on until midnight
in New York. Start the day with **Plan**, **Start session** and your markets. Your result, R and the rules do not depend
on these prices, but the trade may have moved further against you or your way than it shows.

**A trade says "no prices for 38 s", or `tick_gap` in the CSV.** Part of the trade fell into a lost connection or a
restart. The program does not guess what it missed; it marks the trade, which may have moved
further against you or your way than it shows.

**A trade says "entry not recorded".** You opened it while nothing was recorded, and the firm no longer had those
events: it keeps about a minute and a half. Its time, price and costs come from the firm, and your rules apply to it.
The stop you had at the entry is not known, so it has no R. After a shorter break the trade is whole.

### The Windows program on your PC

**My antivirus removed TradeBlackbox.exe.** A common false alarm on programs without a signature. Check the SHA-256
and the VirusTotal scan in the release notes, then restore the file and allow the folder.

**The program's window closes at once.** Open a console in the program's folder and run `TradeBlackbox.exe self-test`:
its `FAIL` line says why.

**How do I set up Telegram?** In the program: create a bot with @BotFather (`/newbot`), paste its token in
**Settings → Notifications**, send `/start` to the bot, press **Find chats**, then **Send a test message**. Keep the
token to yourself. A second recipient, such as a mentor, gets only limit alerts and the day summary.

**How do I remove the program?** Close it and delete its folder. To remove the settings and the key too, delete
`%APPDATA%\TradeBlackbox`. Recorded days stay in `Documents\TradeBlackbox` until you delete them.

## In detail

### The alerts

The word before an alert says what it is:

- **Rule break**: what the day counts.
- **Pause**: a countdown runs. Step away, and press **I'm back** when it is over.
- **Limit**: the day is over.
- **Reminder**: no rule is broken, but there is something to see to, such as an entry order that still waits or a
  missing day plan.

Any other alert has the name of its level. The color and the shape say how loud it is:

| Level | Color and shape | By default, for example |
|---|---|---|
| Quiet note | gray circle | a short time without a stop |
| Amber alert | amber triangle | the pause after two losses in a row, a fast re-entry |
| Red alert | red diamond | no stop, size added, an entry after the limit |
| Limit | magenta square | a daily limit, the end of the session |

### What holds in every mode

A rule judges while it is on, in Flexible and in Steady:

- A rule you turn on or make stricter during the day judges from then on. Trades from before are no rule breaks under
  it.
- A limit counts the whole day. If you set a limit the day has already passed, the day is over from that moment, and the
  next entry is a rule break. The same goes for the session length.
- A pause or a break that has begun runs to its end as it began, also when you change its rule or turn it off. An entry
  inside it is a rule break. The change counts from the next pause on.
- A limit you reached and a session length that ran out hold until midnight in New York, whatever you change.
- Once you have traded, the **Result bands** and a looser **The day after a day of rule breaks** always wait until
  tomorrow, so that one day is measured with one measure. In the program so does turning off the second recipient in
  Telegram.

### An entry order that waits

An entry order that is still working can fill after you ended the day. The question before the second press of **End the
day** names such limit and stop orders, and the ended day stays amber, "1 order waiting", until they are filled or
canceled. Cancel them in the terminal: Trade Blackbox only reads. The same line stands on the screen after a daily limit
and during a pause.

Place one then, and you get one "Reminder" with a sound and, in the program, a message in Telegram. The order is no rule
break, an entry is. Orders that only close a position are not named. A stop order with a limit price of its own
(stop-limit) is not recognized: check those in the terminal.

### A position held over midnight

It stays under the plan of the day you opened it on until you close it: its stop, its size and every add. Closing it is
not an entry of the new day. Every new entry, in any market and on any account, goes by the new day.

Of the held trade the new day's limits count only the money made or lost since midnight, as the firm's daily loss does;
the trade shows that part beside its whole result. Your limit goes by closed trades. The firm's daily loss counts an
open loss too, so it can be reached first. When the firm sends its new limit after midnight, a note says how much room
there is and what is left of it at your stop. The note is always on and is never a rule break.

### Several accounts

Results of accounts are never added up, on any screen.

**On the session screen.** `Live ··4821` is the environment and the last digits of the account number. The switch **Hide
account numbers**, on **Overview** or in the program on **Session**, turns them into "Account 1", for a screenshot.

- The block **Accounts** is there with two or more. Press one to see that account alone: its positions, trades, alerts
  and figures. A blue line says which account is shown and what is open on the others. Press the block again or **Show
  all accounts** to go back; a reload also shows all.
- The big signal and the sounds stay for all accounts, and so do the pause and the limit on rule breaks, under **All
  accounts together**.
- In **Today** each account has its own result, on a line of its own. With more than three the card says how many are up
  and down, the lowest and the highest, and the block is a table: the ones that need attention on top, then the lowest
  results of the day.
- One entry on more than three accounts: those with the same result share a line, "9 accounts −$41.66 each". Many
  different results are a range, from the lowest to the highest. **Each of 9 accounts** opens the list.

**In the day report.** It opens on all of them, each with its own result. Press an account to see its day alone, and
"All accounts" or the browser's "Back" to return. The chart has a line for each. With more than three it opens with the
account your day began on and the one of your last entry. Press a name over the chart to take its line off, and **Add an
account** to put another one beside it, up to four at once. The rest stay as faint lines.

**Sandbox and live on one day.** The day has two results at the top; press one to see its trades. Limits, pauses and
rule breaks are counted for each on its own, so a practice trade never uses up a live limit.

## Limits

- Only for MyFundedPerps accounts. An independent project in the firm's [Builders
  Program](https://myfundedperpetuals.com/builders), not the firm's official software.
- The program is for Windows 10 and 11 and is not code-signed yet.
- On the website, recording your own account is a small beta with a limited number of places: see [Privacy and beta
  terms](https://tradeblackbox.app/privacy). "Send feedback" is at the bottom of every page, also of the session screen,
  the day report and the check-out; from there the message says which page and day it is about. "Request deletion" is
  under Settings → Account & Security and asks for your password. Telegram and a download of your data come with a later
  stage.
- No trading advice and no promise of results. Check the numbers against the firm's statements.
- The recording files (`events_*.jsonl`, `trades_*.csv`) contain your account ids. Do not share them as they are.
