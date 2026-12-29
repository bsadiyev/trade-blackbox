# Hosted version: design

Status: approved on 2026-12-13 (D61, PR #55); registration, sign-in and the demo changed the same day (D65).
This is the design of the whole hosted version: what comes with a later stage names it, for example "(H4 part E)".
Stages are in [roadmap.md](roadmap.md), facts about the API and the firm's terms in [api-notes.md](api-notes.md).

## What it is

The same recorder, rules, alerts and reports as the Windows program, running on a server. Anyone registers on the
website with an email address and sees the program at work at once, on demo data. A trader who connects a read-only
key gets recording around the clock, alerts in the browser and, when linked, in Telegram (H4 part D). The Windows program stays
for traders who keep the key on their own PC.

Not in this version: payments, a mobile app, other firms, the review layers ([roadmap.md](roadmap.md)).

## Registration and the demo

- **Open registration** by email address and password (see "Sign-in"). Nothing else is asked.
- **The demo.** A new account starts on recorded sandbox days, anonymized as the test fixtures are, replayed at their
  own pace as a live session: the session screen, the rules firing, the alerts, the day plan, the check-out and the
  reports. The trader can change the rules and see the effect. No key is needed. The same demo opens without an
  account from the start page, with nothing saved. Built in H3 part B (D67): the sandbox day of 2026-12-02 on the
  session screen. Part C1 (D68): the tabs of the app on the demo, under `/demo/`: the rules, the day plan, the
  check-out and the report of the day. Saved rules apply when the day is replayed; a signed-in trader's rules are kept
  with the account (`users/<id>/`), a guest's go with the demo. A new demo joins the day right after its first loss; a
  replay starts at its beginning (D180). The day begins with a day plan saved, and the report of
  the whole recorded day is open from the first second; it is made once for each set of rules and shared (D157), at most 10
  times a minute for one address. Its Overview begins with ten invented sample days to download and a prompt for the
  visitor's own AI (D197); the website adds that block and the line on the session screen when it serves the demo.
  A part of the start page leads to them (D199).
- **Connecting a key.** Before the field for the key, a notice the trader must read and confirm with a tick box:
  - Trade Blackbox is an independent tool. It is in the MyFundedPerps Builders Program, but it is not the firm's
    software, and the firm does not answer for it.
  - Use a **Read Only** key. The tool only reads; it never places, changes or cancels orders.
  - The trader is responsible for using the key within the terms of the firm that issued it.
  - The key is stored encrypted and is in the server's memory while recording runs; whoever fully controls the server
    could read it. How to revoke the key at the firm, and that revoking it stops recording within a minute.
  - No promise of results: the tool records and warns; it does not trade and does not decide.

  The confirmation is stored with its time and the version of the notice. A new version is asked the next time a key is
  connected; a key connected before keeps recording (D123). A second tick box confirms that the key is Read Only.
- Which keys can be connected (sandbox, live) is a setting of the server, so either can be stopped at once if needed.

## Parts

```text
browser ── HTTPS ── Caddy ── web ──(local socket)── supervisor ──┬── worker, trader 1 ── MyFundedPerps (read-only)
                              │                        │         ├── worker, trader 2 ── ...
                           app.db                 private key    └── demo player, per open demo (no network)
mail service ── SMTP ─────── web                       └── Telegram sender
Telegram ── webhook ──────── web
```

| Part | Does | Never has |
|---|---|---|
| `web` | Registration, sign-in, pages, rules, plan, presses, reports, mail | The private key that opens stored API keys; write access to a trader's recording |
| `supervisor` | Opens the keys, starts and restarts workers, checks a new key; sends to Telegram (H4 part D) | An address reachable from outside |
| `worker` | One per trader: `record` with the alert engine, then `rebuild` at the end of the day | Another trader's key or folder |
| demo player | Replays a recorded day into the alert engine of one account, while its page is open | A key, or any connection out |

- One process per trader keeps `record`, `rebuild` and the rules as they are: one trader's crash or slow day does not
  touch another, and the Windows program shares the code.
- Data: one folder per trader with the files of [data-schema.md](data-schema.md), unchanged. `app.db` (SQLite) holds
  only what is about the service: users (email, password hash, encrypted second-factor secret), web sessions,
  one-time mail links, the highest account number given (D162), confirmations of the key notice, the environment and mask of a connected key, Telegram links (H4 part D).
  The sealed keys themselves are kept by `supervisor` in a folder of its own (D70).
- One Linux server, systemd units, Caddy for HTTPS. No queue or separate database server until a measurement asks
  for them. Where the system has no Python 3.12, the same parts run in Docker instead ([docker.md](docker.md), D71).

## API keys

- **Encrypted with a public key.** `web` encrypts a new key at once and cannot read it back; only `supervisor` holds
  the private key. A break-in through the website does not open the stored keys.
- The private key is a systemd credential, outside the database, the data folders and the backups. The trader's id is
  inside the encrypted text and checked on opening, so a record moved to another user does not open.
- Built in H4 part A (D70): `web` hands the sealed key to `supervisor` over a local socket; `supervisor` runs apart
  from the website, checks the key with the firm by one `GET /accounts` and keeps it only if the firm accepts it, sealed, one
  file per trader in a folder only it can read. No request to `supervisor` returns a key. A live key needs the second
  step; the second step cannot be turned off while a live key is connected, and a live key whose second step went
  during its check is removed again. One key per trader.
- A worker gets its key through a pipe at start: not in the command line, the environment or a file.
- Pages show a mask only, as now. Keys never reach URLs, logs or Telegram; the secret scan tests cover the new code.
- **Stored keys are not backed up.** After the loss of the server a trader pastes the key again.
- **Read-only cannot be verified.** The API has no call that tells a key's access level, and trying a trading request
  would break the rule that this tool never sends one. What is left: the setup page shows where to choose "Read Only"
  and asks the trader to confirm it, and the code keeps its fixed list of `GET` addresses. The firm is asked for a way
  to check.
- **The key in memory.** Recording around the clock holds the trader's key in memory while it runs. The notice
  before the key says so, and says how to revoke the key at the firm.

## Workers

Built in H4 part B (D73). The supervisor runs one worker per stored key, through a **launcher** with three
operations: start, stop, state. The first launcher starts a child process on the same server; later ones may start
it under another user, in a container or on another machine, without a change to the worker or the supervisor.

**The worker contract.** `blackbox worker --data-dir FOLDER [--inputs-dir INPUTS]` reads one JSON line on stdin,
`{"env", "key"}`, and records as `record --unattended` does into that folder; with INPUTS it also applies what the
trader did on the website and writes the day view (section "Screens on the trader's recording"). It inherits no setting of the supervisor. Exit codes: 0
stopped, 2 a setting it cannot run with, 3 the firm refused the key, anything else a crash. Its output lines are
status lines and go to the supervisor's log with the trader's number. Two of them the supervisor also reads:
`open positions: N`, to know when a worker may move to a new release (D82), and `account stream: up` or
`account stream: down since <ms>`, said at the first frame of the firm, after 5 minutes without one and at the return
(D132).

| Event | What the supervisor does |
|---|---|
| Supervisor starts | A worker for every stored key, 2 s apart (the firm's limit per address, D60) |
| A key is connected | The trader's worker starts, or starts again with the new key |
| A key is disconnected | The worker gets SIGTERM, closes its log, and is gone; the folder stays |
| A worker ends | Started again after 5 s, then 10, 20 … up to 5 minutes; after 10 minutes of work the next pause is 5 s again |
| Exit code 3 or 2 | Not started again; the website shows the trader why |
| Above its memory limit | Stopped and started again after the pause |
| Supervisor stops | Every worker gets SIGTERM and 15 s to close its log |

**When recording stopped** (D132) the trader gets a mail from the website, which asks the supervisor about every
connected key once a minute: after 5 minutes without the account stream, whatever the cause, and again when recording is
back. At most two interruptions within 24 hours are told, each with its return. A key the firm refused is told at once,
because recording waits for a new key then. The mail says the time in New York and what to do; it holds no key and no
trade data. The workers know nothing of mail. What was told is kept in `app.db` until a day after it is over, so a restart
of the website repeats nothing. On a server run without the website (`record --unattended`) the same is told by Telegram.

A worker records the account stream and the reads of `record`, with the trader's rules (the defaults until the
trader saves some). Prices are recorded during a session, while a position is open and, after a trade, in its market until New York midnight (D76, D125, section "Recording around the clock").

Every worker runs isolated from the others and from the keys at the level of the operating system (D81): under a user
and group of its trader's own, id 300000 + the trader's number, with no capability and no other group. Its folder
`traders/<id>/` is its own and the website's group reads it; `inputs/<id>/` belongs to the website and the trader's
group. It reaches neither the private key, nor the sealed keys, nor the supervisor's socket, nor another trader's
folders, nor another worker's process. The supervisor starts it as root with the capabilities this needs only, and
`blackbox supervisor --check-isolation` proves it on an installed server: a probe in a worker's place reports what it
reaches, and the kernel's link protections (`fs.protected_hardlinks`, `fs.protected_symlinks`) must be on. The website reads a trader's folder, and a worker its inputs, through one function that takes plain files
only and follows no link (`files.py`, D175). On several machines the same contract runs as a container per trader (section "Scaling").

## Screens on the trader's recording

Built in H4 part C1 (D75). The pages of the PC app work under `/my/` on the signed-in trader's own recording: the
tabs, the session screen, the day plan, the check-out and the reports. The trader always comes from the web session.

```text
browser ── web ──reads──────────── traders/<id>/   (raw log, alerts, day files, reports, view.json)
            └──writes── inputs/<id>/ ──applied by── worker ──writes── traders/<id>/
```

- The website reads the trader's folder and never writes into it. What the trader does is checked by the website as
  on the PC, then queued in `inputs/<id>/inbox/`; the worker applies it within half a second with the functions the
  PC uses and deletes it. An answer waits up to 3 s for it; an input for a stopped worker waits for its next start.
- The session screen's view is computed by the worker, once per trader, every 2 s while a page of the trader is open,
  into `view.json`. Once a page has asked for it, the worker keeps it for the rest of the trading day and reads
  the log every minute while no page is open, so a page opened again shows at once (D87).
- Rules saved on the website apply at once by the mode, as on the PC (D179). In Steady: stricter now, looser from the next
  trading day. That starts with the trader's first trade, so the first rules, chosen right after the key is connected,
  apply at once (D140); before they are chosen the worker records with every rule off (D187). In Flexible a looser rule applies at once too (D105). A changed rule counts
  from the moment of saving on, stricter or looser (D156). The worker replays the day with them without restarting the
  recording.
  What the page says before a save goes by the day so far: Rules and Plan ask the worker for the day view, as the
  session screen does, and wait up to 3 s for one that is at most 5 s old. When none comes, a limit gets the note that
  the day could not be read.
- A rule with a fixed time of day is saved with the name of the browser's time zone, for example `Europe/Berlin`: "local"
  in `alerts.toml` is the clock of the computer that runs the rules, here the server's (D137).
- The alert sounds (D134) are played by the open session screen, also in a background tab; the worker writes the view at
  once when an alert comes or a cause is gone. The card "Sounds" is on `/app#sounds` once a key is connected; its choices
  reach the worker as an input and replay nothing. The demo is silent.
- The public pages (start, demo, sign-in, registration, privacy) carry a title, a sentence and a picture for a link to them in a
  chat or a search (D181). The website adds them when it serves the page; the pages of a trader get none.
- Every route is tested with a second trader, who sees and changes nothing of the first.
- The website adds a bar of links under the casing and its stripes on every page under `/my/` and `/demo/`, and on
  the day reports: session screen, overview, plan, rules, reports, settings. A page opened from a tab marks
  that tab (the check-out marks Reports). The PC pages stay without it: the bar is added when the website serves
  them. For a trader with a key the Settings tab is the account page `/app`, with the same bar (D88). Its
  sections have addresses of their own, `/app#connection`, `#sounds`, `#account` and `#feedback`, which the sign-in
  keeps; the emails link to them (D135).
- Every page of the trader ends with a link to the feedback form (D164), in Settings a section without a place in the menu. The
  website adds it when it serves the page, as it adds the bar. On the day report and the check-out the address names the page and the day, `/app#feedback/report/2026-12-02`; the
  server checks both and makes them the first line of the message.
- The trader's own day reports have "Take this day to your AI" (D198), added the same way: `/my/reports/<report>/day.zip`
  makes the file from that report, for the signed-in trader only, with no id and no full number of an account.
- With a key the overview `/my/` is home (D88): the recording, the trading day (plan, session, alerts, check-out),
  the display switches and a line to the demo. The session and the alerts are those of the key in use; the other
  environment of the day has one line (D117).
- Every page has one casing (D86): the name links home, REC or OFF shows whether the recorder runs (D122), then the
  New York clock; on the website an account menu (the address, the key's environment and the version, Settings, the theme,
  "Sign out"), on the PC the theme button (D88). The casing, the menu and the strip under them have the same left edge on
  every page (D163).

## Threats

| Threat | Answer |
|---|---|
| The database or a backup leaks | Keys are encrypted and not in backups; backups are encrypted before they leave the server (H4 part E) |
| The website is broken into | It cannot open stored keys: they are sealed for the supervisor, which has no address reachable from outside |
| The whole server is taken over | Less to attack: SSH by key only, two open ports, security updates of the system (set up by the server's administrator), `supervisor` unreachable from outside; a plan for traders to revoke their keys (H5b) |
| One trader sees another's data | The trader comes from the web session only, never from an address or a form; every route has a test with a second user |
| Password guessing, passwords leaked elsewhere | Argon2id hashes; attempts limited per visitor and account, per visitor and per account (D101); an optional second factor; a sign-in from a new browser or system is told by mail |
| Someone signs up first with another person's address | Until the address is confirmed the latest sign-up sets the password, and the link works only with it (D84) |
| Finding out who is registered | Registration, sign-in and reset answer the same way whether the address exists or not; the details go by mail |
| Unwanted mail to someone's address | Confirmation links and notes limited per address, however they are asked for (D101) |
| Mass registration by bots | The address is confirmed before anything runs; registrations limited per address; a demo runs only while its page is open, with a cap on demos at a time and per address |
| A stolen web session | `__Host-` cookie, `HttpOnly`, `Secure`, `SameSite=Lax`; "sign out everywhere"; the key is write-only on the page |
| A foreign site sends requests | The checks of D43 stay: JSON body, own header, `Origin`; the strict CSP stays |
| A key that can trade is connected | See "Read-only cannot be verified" |
| One trader uses up the server | One key and at most three markets each, a memory limit per worker; pages that read a day's log limited per trader (D101); the operator is told in time when the disk fills up, and new keys then wait (D130); a disk quota per trader (H4 part E) |
| The operator reads a trader's log | Possible by design, and the privacy page says so. During the beta the author looks at totals only; single trades and a trader's own words are opened only at that trader's request (D127) |

## Sign-in

- **Email and password.** The password is stored as an Argon2id hash, at least 10 characters, checked against a list
  of common passwords. The address is confirmed by a one-time link before the account can do anything but the demo.
  The link of a new account also asks for the account's password (D84): until the address is confirmed, the latest
  sign-up with it sets the password, so someone who signs up first with another person's address cannot keep the
  account once that person signs up and confirms.
  A forgotten password is reset by a one-time link (30 minutes, single use); a reset signs out every other session.
  A new password, and turning on the second factor, also end what was begun before: a sign-in that waits for its code and
  a change of the address that was not confirmed yet.
- **Second factor, optional and recommended**: a code from an authenticator app (TOTP, RFC 6238), with ten one-time
  recovery codes. Required before a live key can be connected. Turning it on takes the password and a code, turning it
  off as well (D174).
- **The password is asked for again** by what changes the account: a new password, a new address, the second step and the
  request to delete everything (D174). Attempts are limited per account, and a refusal changes nothing.
- **Mail** goes through a transactional mail service over SMTP, from the site's own domain with SPF and DKIM. The
  service is a setting of the server. Mail carries links and notices only, never a key or trade data.
- **Telegram is optional** (H4 part D): linked from the settings with a one-time link to the bot, for alerts and the day summary.
  Without it, the browser and mail do the same.
- **Second recipient** (D38, H4 part D): the trader enters the person's address or sends a one-time Telegram link. The other
  person agrees by confirming and can leave at any time; the trader is told.

One bot for all replaces the trader's own bot (D42) on the server. The Windows program keeps its own.

## Recording around the clock

Start and Stop carry several meanings in the Windows program. On the server they come apart:

| Now tied to Start / Stop | On the server |
|---|---|
| Recording | Always on while a key is connected |
| Day plan at the first Start | The session screen or the app page, opened on a day with no plan, no session and no entry, opens the plan first, once per browser tab (D79); "Start session" is on the plan. An entry without a plan is recorded and checked against the rules; the first one of the day gets a reminder, the alert `no_plan`, which is not a rule break (D133) |
| A tighter rule applies at the next Start | Applies when saved. A looser one waits for the next trading day, as now |
| Day summary and report at Stop | At "End the day", and again after New York midnight if trades followed |
| `--no-alerts` | Does not exist |
| The console shows that recording broke | A mail after 5 minutes without the account stream, and another when it is back (D132, section "Workers"); the pages show the state of the recording |

**Prices.** Ticks are recorded while a session is on or a position is open, not around the clock. Measured on the
sandbox log of 2026-12-11 (one market, `composite:XYZ100`):

| | Measured | One market for 24 hours (estimate) |
|---|---|---|
| Log lines | about 50 700 per hour | 1.2 million |
| Raw log | about 310 bytes per price line | about 375 MB, about 22 MB with gzip (17 to 1) |
| Memory of the session screen | 59 MB for 31 300 records | about 2.3 GB for each open screen |

So before the server runs for long:

1. The session screen stops keeping every record of the day in memory (`LogTail`, `LiveView`). The worker already
   holds the state; the page gets it from there. This is part of H3: no page is open on the server in H2.
2. The log of a finished day is compressed, and every reader opens both forms (done in H2, D62; by itself after
   midnight with `record --unattended`, D63). The prices of an hour are compressed as soon as it is over (D128).
3. A trade open across New York midnight is joined from the two logs (done in H2, D62). With recording that never
   stops this is no longer rare.
4. A position opened between sessions has no price in the first moments, until the subscription starts. That stretch is
   flagged like any other gap in the ticks, never filled in.

In H2 there is no website and so no "Start session": prices of one market are recorded around the clock, which is also
the harder test. Recording them only during a session or an open position is built in H4 part C3 (D76):

- The day plan page offers **Start session** with up to three markets from the firm's list, as long as no session was
  started that day. It saves the plan and starts the session; the session screen says when none is on.
- While the session is on, the same page changes its markets ("Save markets", D78); the session goes on.
- Prices of the session's markets are recorded until "End the day" or New York midnight. The market of every open
  position is recorded too, in the list or not. After the trade it goes on until New York midnight, with or without a
  session and after "End the day", for the three markets traded last (D125): the next trade there has its prices from the
  first second.
- Each market is subscribed and dropped on its own, on one socket, and every change is in the raw log. With no market
  needed the socket is closed.
- A trade on a market that was not recorded for all of its life is flagged `tick_gap`, never filled in. The screens say
  how long it had no price, and the session screen recommends "Start session" when that is what was missing (D125).

Measured on the sandbox, 2026-12-15, a worker with a session on three markets (`composite:XYZ100`,
`binance:BTCUSDT`, `binance:ETHUSDT`):

| | Measured |
|---|---|
| Log lines | about 50 000 per hour for the three markets |
| Raw log | about 16 MiB per hour; under 1 MiB once the hour is compressed (D128) |
| Worker, no page open | about 50 MiB, flat over the run |
| Session screen's view, 2 hours of the three markets (101 000 lines), first build (2026-12-15) | about 220 MiB more, 1 s for the first view, 0.2 s for each next one |
| The same view computed step by step (D77): 2 hours | about 12 MiB more, under 0.1 s for each next view |
| The same view computed step by step (D77): 12 hours (612 000 lines, 200 MiB of log) | about 21 MiB more, 5 s for the first view, under 0.1 s for each next one |
| The first view with the prices read in runs (D146), on a PC, 2026-12-24: 10 hours, 23 hours | 1.8 s and 3.9 s, before it 5.8 s and 13.1 s; the same memory |

The view is computed step by step (D77): the worker reads each new line of the day's log once and keeps the rebuild, not
the lines; prices are kept as two flat arrays per market, about 16 bytes a tick. Once a page of the trader has asked for
it, the view is kept until the trading day ends and keeps up with the log every minute while no page is open (D87); only
the first page of a day reads the day from its start. The check-out of a day reads the log without its market data: its
facts need no prices (on a test log of 311 000 lines, 2.4 s down to 0.2 s). MAE and MFE of a trade are kept while its
fills and prices are the same, so closed trades cost nothing at the next view.

**Updates.** A restart during a trade flags the trade, so an update does not stop the recording of open positions
(D82). The code runs from releases, one folder per version; an update installs the new release and the supervisor
moves to it in place, keeping its workers. Each worker moves when its trader has no open position, all of them by the
next midnight in New York; an urgent fix moves them at once. The website restarts on its own and the workers do not
notice. On several machines the same rule holds per worker: the launcher starts the new one when the old one is flat.

## Limits at the firm

- One account stream and one market data socket per trader, with the trader's own key.
- `GET`: D60 keeps each worker below the trader's own hourly limit. All workers share about 300 requests a minute for
  the server's address: start-ups are spread out. The partner key, sent with every `GET`, lifts that limit (H4 part E).
- Whether the partner key matters for the WebSockets is not documented.

## Data and deletion

Disconnecting a key works now. During the small beta (H5a, D111) a trader asks for the deletion of everything on the
website ("Request deletion" in Settings, D113, with the password, D174) and the operator carries it out within 7 days with `blackbox users delete`;
until then the trader can cancel. The download, a "Delete everything" button and
the backups come with H4 part E, before the beta with a wide circle of traders (H5b).

- Kept: the files of the data schema, the email address, the password hash, the Telegram id when linked, the
  sealed key (with `supervisor`). No analytics services, no third-party
  scripts, no server log of addresses with ids in them.
- Terms on the page since D129, not built yet: the recorded prices of a day may be deleted after 90 days, while the
  trades, alerts and reports stay; an account without a trade for 30 days may be paused, with an email 7 days before.
- **Disconnect the key**: deleted at once, recording stops, the data stays.
- **Download my data**: a zip of the trader's folder.
- **Delete everything**: key, folder and user at once; backups roll over within 14 days. The page says so.
- Backups: daily, encrypted, off the server, kept 14 days.
- The privacy and beta terms page, `/privacy`, opens the small beta (H5a, D113). Before H5b it is checked against the law on personal data where the owner and the
  traders live; some countries require such data to be stored inside the country, and that can decide where the server
  stands. This needs a person who knows that law.

## New dependencies

An optional extra, `trade-blackbox[server]`; the Windows program does not get them.

| Package | For | Instead of |
|---|---|---|
| `starlette`, `uvicorn` | The website | `http.server`, whose own documentation advises against production use; FastAPI (validation layer not needed) |
| `PyNaCl` | Sealed boxes: encrypting with a public key | Own construction from primitives |
| `argon2-cffi` | Password hashes | `hashlib.scrypt` (fewer safe defaults); own scheme |
| `segno` | The QR code of the second-factor key (D66) | `qrcode` (Pillow for SVG); drawing it in the browser |

The second factor (HMAC, RFC 6238) and mail (`smtplib`) come from the standard library. `PyNaCl` also encrypts the
second-factor secret in `app.db` with a key file of the website (D66).

## Scaling

What changes as the number of traders grows, and where the parts can be replaced without touching the rest.

| Traders | Shape |
|---|---|
| 10–50 | One server, as now. How many workers it holds follows from the memory of one worker (below) |
| Hundreds | Workers on several machines; raw logs of closed days moved to S3-compatible storage; derived tables in Postgres; several copies of the website |
| Thousands | An orchestrator (Kubernetes, Nomad or a managed platform) starts a container per trader; keys opened through a key management service |

The seams that make this possible, kept explicit from now on:

1. **The worker contract** (section "Workers"): the worker does not know who started it or where.
2. **The launcher**: a child process under its trader's own user now (D81); a container, or a job on another machine
   later. The supervisor keeps the same requests.
3. **The keys**: sealing and opening are one module (`site/keys.py`); a key management service replaces it there.
4. **The raw log**: a folder per trader now; every reader opens a day through one function, so a copy in object
   storage can be added behind it. The prices are files of their own (D128): they can be stored elsewhere, or kept for a
   shorter time, without touching the record of the account.
5. **The data of the website and the derived tables**: SQLite behind a thin layer, so Postgres can replace it
   without a change to the screens.

**Measured** (2026-12-15, Linux server, Docker, one sandbox trader): the supervisor about 31 MB, a worker about
40 MB with the account stream, at under 1% of one CPU. The day view adds memory only while a page of the trader is
open: about 30 MB for a day of 15 000 frames (4.6 MB of raw log), computed in about 40 ms. Prices (part C3) add to
both; they are measured there.

**Measured for the small beta** (2026-12-23, a Windows PC, the workers held to 4 cores, a stand-in for the firm on the
same PC): every worker started with a day of 588 000 records, recorded 3 markets at the rate of the sandbox with a page
open, and closed that day: all at the same moment, and in turn (D131; one every 6 s here, to keep the run short, and
every 20 s in the program).

| | 20 at once | 50 at once | 50 in turn |
|---|---|---|---|
| Memory while recording, a page open for each | about 1.0 GB | about 3.1 GB | about 3.0 GB |
| Most memory while the days are closed | 1.9 GB | 5.6 GB | 3.6 GB |
| The last day closed after | 77 s | 389 s | 372 s |
| Delay of a recorded price during the closing, 99% | 0.08 s | 0.4 s | 0.06 s |
| The same while all start at once and each page is computed first, 99% | 0.6 s | 7 s | 4.6 s |

No worker ended or was started again. A run with 20 workers held to one core and every price numbered: none missing
while a market was subscribed. So 20 workers fit the 4 GB of the service with room to spare. With the days closed in
turn 50 fit too; the memory of the service is looked at on the server before the limit of 20 is raised.

The raw log stays the source of truth throughout: the derived tables can be dropped and rebuilt from it. Nothing
depends on one provider; the formats are JSONL and SQLite, the installs systemd or Docker Compose.

## Stages

| Stage | Result | Done when |
|---|---|---|
| H0 | This design | Merged |
| H1 | `GET` requests within the hourly limit (D60) | Done: PR #54 |
| H2 | Recording around the clock on a server, for the owner's sandbox key, without a website | Done (2026-12-20): installed; a New York midnight closed the day by itself and a restart closed the log cleanly (D69, was seven days). The same log gives the same trades on the server and in the Windows program |
| H3 | The website: open registration by email, the demo, sign-in, the four tabs, session screen, reports | Done: anyone can register and run the demo on the website over HTTPS (D69); the owner's own session in the browser comes with the keys of H4 |
| H4 | Keys for every trader: the notice, workers per trader, shared bot, deletion, download, backups, partner key | Tests with two users on every route; a restore from backup tried; a security review passed |
| H5a | Small beta (D111): up to 20 traders with their own keys | The privacy and beta terms page, feedback and a deletion request on the website, a waiting list, `blackbox users` on the server |
| H5b | Ready for many users | H4 done; the terms checked against the law on personal data; the plan for a leak |

The author's beta on the Windows program goes on beside H2 and H3; what it finds goes into the shared code.

## Open

| Question | Who | Needed by |
|---|---|---|
| Law on personal data | owner, with a specialist | H5b |
