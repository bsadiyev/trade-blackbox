# Vision

What Trade Blackbox is for, and the principles and words that every screen, alert and text follows. What is built and
what is planned is in [roadmap.md](roadmap.md), also the steps that bring the screens in line with this page.

## The problem

A trader is two people. The calm one, before the session, knows the risk, the weak spots and when to stop. The one
under pressure, after two losses or a good start that melts away, forgets it: enters again at once, moves the stop,
adds to a loser. In the evening memory tells the day differently from how it went. The author's own bad days came from
that gap far more often than from bad entries.

### What research shows

- **The plan is made calm and changed in a loss.** A broker asked for a stop and a target on every trade: 187,521
  traders, June 2013 to August 2015. The largest group, 46%, usually began with the stop closer than the target. The
  most common reaction to an open loss was to move the stop further away, and to an open profit to close the trade by
  hand before the target. [1]
- **Professionals do it too.** Among traders of Treasury bond futures on the Chicago floor in 1998, the chance of
  above-average risk in the afternoon was 31.2% after a losing morning and 27% after a winning one. [2]
- **A plan that can be changed on the spot rarely holds.** In an experiment people set their own limits. When one was
  reached, they were told so and could go on: 80.7% of 57 did. [1]
- **A reminder alone was not enough.** In a laboratory experiment with 72 people, a sale agreed in advance made them
  hold on to losers less. A mere reminder of their own plan did not. [3]

What follows for the tool: a quiet reminder is not enough, so it does more than remind.

- In the mode Steady, later in Strict too, a rule cannot be loosened in the middle of a loss.
- After two losses in a row the screen holds a pause until the trader comes back, and a limit that was reached stays
  reached until midnight in New York.
- A broken rule is loud and is written down, and the day report shows it at its time.

That is still less than in the experiment, where the sale happened by itself: the tool only reads and cannot stop an
order. The account lockout, planned as a part of Strict, goes that far, and the trader agrees to it in advance.
Whether Trade Blackbox changes how a trader trades, nobody has measured yet, so it promises nothing.

Sources:

1. Heimer, Iliewa, Imas, Weber, "Dynamic Inconsistency in Risky Choice: Evidence from the Lab and Field", [American
   Economic Review, 2025](https://www.aeaweb.org/doi/10.1257/aer.20210307). The numbers are from the [open working
   paper of 2021](https://epflicht.ulb.uni-bonn.de/download/pdf/698688), pages 9 to 13 and 27. The trades were
   contracts for difference, mostly on currencies.
2. Coval, Shumway, "Do Behavioral Biases Affect Prices?", [Journal of Finance,
   2005](https://ideas.repec.org/a/bla/jfinan/v60y2005i1p1-34.html). The numbers are from the [CFA Institute's
   summary](https://rpc.cfainstitute.org/research/cfa-digest/2005/11/do-behavioral-biases-affect-prices-digest-summary).
3. Fischbacher, Hoffmann, Schudy, "The Causal Effect of Stop-Loss and Take-Gain Orders on the Disposition Effect",
   [Review of Financial Studies, 2017](https://ideas.repec.org/a/oup/rfinst/v30y2017i6p2110-2129..html). The number of
   people is from the [open working
   paper](https://www.twi-kreuzlingen.ch/wp-content/uploads/2017/12/twi-rps-089-fischbacher-hoffmann-schudy.pdf).

## What it does

**Trade Blackbox brings the decisions you made while calm back to you when the pressure is on, and shows afterwards
what really happened.**

| Step | In flying | The trader's question | Where |
|---|---|---|---|
| 1. Decide | on the ground | Which limits do I set myself? | first rules, Rules, the day plan |
| 2. Hold | in the cockpit | Remind me of my decision when I forget it | session screen, sounds, the mode (planned) |
| 3. Record | the black box | What really happened? | the recording |
| 4. Review the day | after the flight | What did I keep, where did the day turn? | check-out, day report |
| 5. Know yourself | after many flights | What repeats, and how does it end? | "How you trade" (planned), later the weekly review; your own AI |

Step 5 leads back to step 1. A trader who does not know their rules yet starts with the recording.

Where it goes: discipline that can be seen and practiced, at any firm and in any terminal. It is proven on one firm's
data first (MyFundedPerps).

## Your record, your AI

The report shows what happened on a day. What it means for one person is a conversation, and many traders already have
someone for it: an AI they use every day. What that AI lacks is an honest record. It hears about the day from the
trader's memory, and memory tells the day differently.

**So Trade Blackbox supplies the data, and the trader chooses who reads it.** Nobody needs one more AI assistant for it.

- **The record can be taken along.** On the website a finished day is a file: the trades, the alerts, the rules of that
  day and the totals, with a description of every column.
- **The file has facts, not opinions.** Its numbers are those of the day report, and what is not known is called unknown.
- **The tool sends nothing to an AI by itself.** The trader downloads the file and decides whether to give it to one, and
  to which. The full account number is not in it.
- **The prompt is open, and only a start.** Anyone can read it, change it or write their own: the same record can be
  looked at in many ways, so the prompt is not in the file. It asks to judge the day by the trader's own rules and not by the
  money, and asks for no trade ideas, no forecasts and no new rules.
- **An AI can be wrong.** Its numbers are to be compared with the report, and what to change stays with the trader.

The trader's own AI is there already, keeps the days in one chat and stays when the trader leaves this tool. The author
works this way. Whether it helps others, nobody has measured.

An AI coach inside the tool is planned as an option, for a trader who wants everything in one place without copying and
pasting. It is off until the trader turns it on, shows beforehand what will be sent, and the file stays for everyone.

## Three modes

A mode answers one question: for how long do I give myself my word? It changes only step 2. Recording, counting and
review are the same in all three. Flexible and Steady are built, Strict is planned.

| Mode | The promise | For a trader who |
|---|---|---|
| **Flexible** | I change any rule when I want | wants to see first how they trade, or does not want to be held |
| **Steady** | I keep it until tomorrow: a rule can get stricter today, looser only from the next trading day | knows their rules and loosens them under pressure |
| **Strict** | I keep it for a week | has tested their rules and does not want to argue with themselves every day |

What the trader promised for today holds in all three (principle 4). Once the account lockout is built, it is a
required part of Strict and an option in the other two: at a limit the firm then closes the account to new trades
until the next day. It is a path, not a ranking. Staying in any mode for good is fine, and going back is not a
failure.

## Principles

1. **Record and count the same way in every mode.**
2. **Judge only by the rules that are on.** Without a rule there is no reproach and no praise.
3. **Say facts, with the number of cases behind them.** Money is named only when there are enough cases; until then
   the answer is "too few to say", or the cases themselves, one by one.
4. **What the trader promised holds until midnight in New York**, in every mode: a limit that was reached, a day that
   was ended.
5. **Nothing switches itself on**, not with an update and not by a recommendation. The trader does.
6. **Practice, not policing.** No streaks and no levels. A loss has a neutral color, a win makes no sound, and no
   result is promised.
7. **One word for one thing.**
8. **The record belongs to the trader.** They can read it, take it along and give it to whom they choose.

## Words

| Word | What it means |
|---|---|
| Mode | How firmly the rules hold: Flexible, Steady, Strict |
| Process mode | A toggle on the session screen, not one of the three modes. Process over profit: big focus on your state, small day result |
| Rule | What the trader switched on |
| Rule break | A rule that is on was broken. An entry after you ended the day always is one: ending it is your word |
| Habit | What the trader does again and again, with or without a rule |
| Usual risk | The number the trader entered |
| Typical risk | The median risk of the trader's own trades, measured from the recording |

The language of flying belongs where a reader meets the product: the start page, the README, the opening of the guide
and the sounds. Buttons and sections have plain names: Plan, Session, Reports.

## What it is not

- **Not a source of trade ideas.** It says nothing about what to buy or sell.
- **Not a game.** There are no points, streaks or rewards.
- **Not a promise.** It does not claim better results or a passed evaluation.
- **Not a guard.** It warns, and the decision stays with the trader. The one exception is planned: the account
  lockout, which comes with Strict or by choice, and never without the trader's word in advance.
- **Not the firm's software.** It is an independent project.
