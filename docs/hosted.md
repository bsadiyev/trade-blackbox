# Hosted version: design

Status: approved on 2026-12-13 (D61, PR #55). Stages are in
[roadmap.md](roadmap.md), facts about the API and the firm's terms in [api-notes.md](api-notes.md).

## What it is

The same recorder, rules, alerts and reports as the Windows program, running on a server: the trader signs in on a
website, connects a read-only key and sets the rules. Recording goes on around the clock, alerts come by Telegram and
in the browser. The Windows program stays for traders who keep the key on their own PC.

Not in this version: payments, a mobile app, other firms, the review layers of v0.3 onwards.

## The gate: the firm's approval

The firm's terms allow a trader to give an API key only to a platform it has approved in writing through its partner
program, and ask for written consent for commercial use. So:

- **No other trader's key is accepted before the written approval**, not even for a free test. Until then the server
  runs with the owner's own sandbox key only.
- Sign-in is limited to a list of allowed Telegram ids from the first day. Opening it is a setting changed after the
  approval, not a default.
- If the firm says no, H2 and H3 still give the owner a recorder that does not depend on the PC, and other traders
  keep the Windows program.

## Parts

```text
browser ── HTTPS ── Caddy ── web ──(local socket)── supervisor ──┬── worker, trader 1 ── MyFundedPerps (read-only)
                              │                        │         └── worker, trader 2 ── ...
                           app.db                 private key
Telegram ── webhook ──────── web                       └── Telegram sender
```

| Part | Does | Never has |
|---|---|---|
| `web` | Sign-in, pages, rules, plan, presses, reports | The private key that opens stored API keys |
| `supervisor` | Opens the keys, starts and restarts workers, checks a new key, sends to Telegram | An address reachable from outside |
| `worker` | One per trader: `record` with the alert engine, then `rebuild` at the end of the day | Another trader's key or folder |

- One process per trader keeps `record`, `rebuild` and the rules as they are: one trader's crash or slow day does not
  touch another, and the Windows program shares the code.
- Data: one folder per trader with the files of [data-schema.md](data-schema.md), unchanged. `app.db` (SQLite) holds
  only what is about the service: users, web sessions, encrypted keys, Telegram links.
- One Linux server, systemd units, Caddy for HTTPS. No containers, queue or separate database server until a
  measurement asks for them.

## API keys

- **Encrypted with a public key.** `web` encrypts a new key at once and cannot read it back; only `supervisor` holds
  the private key. A break-in through the website does not open the stored keys.
- The private key is a systemd credential, outside the database, the data folders and the backups. The trader's id is
  inside the encrypted text and checked on opening, so a record moved to another user does not open.
- A worker gets its key through a pipe at start: not in the command line, the environment or a file.
- Pages show a mask only, as now. Keys never reach URLs, logs or Telegram; the secret scan tests cover the new code.
- **Stored keys are not backed up.** After the loss of the server a trader pastes the key again.
- **Read-only cannot be verified.** The API has no call that tells a key's access level, and trying a trading request
  would break the rule that this tool never sends one. What is left: the setup page shows where to choose "Read Only"
  and asks the trader to confirm it, and the code keeps its fixed list of `GET` addresses. The firm is asked for a way
  to check.
- Honest limit: recording around the clock needs the key in memory. Someone with full control of the running server
  can get it. The page where a key is pasted says so, and says how to revoke the key at the firm.

## Threats

| Threat | Answer |
|---|---|
| The database or a backup leaks | Keys are encrypted and not in backups; backups are encrypted before they leave the server |
| The website is broken into | It cannot open stored keys; a key pasted during the break-in is exposed, so is the data the site can read |
| The whole server is taken over | Keys in memory are exposed. Less to attack: SSH by key only, two open ports, automatic security updates, `supervisor` unreachable from outside. A plan to tell traders to revoke their keys is written before H5 |
| One trader sees another's data | The trader comes from the web session only, never from an address or a form; every route has a test with a second user |
| A stolen web session | `__Host-` cookie, `HttpOnly`, `Secure`, `SameSite=Lax`; "sign out everywhere"; the key is write-only on the page |
| A foreign site sends requests | The checks of D43 stay: JSON body, own header, `Origin`; the strict CSP stays |
| A key that can trade is connected | See "Read-only cannot be verified" |
| One trader uses up the server | One key and at most three markets each, a memory limit per worker, a disk quota |
| The operator reads a trader's log | Possible by design, and the privacy page says so. No one opens a trader's data without that trader's request |

## Sign-in

Telegram, through its OpenID Connect sign-in (code flow with PKCE, `state` and `nonce`). The server checks the token's
signature, issuer, audience and expiry, and keeps the Telegram id and name; the phone number is not requested. The same
sign-in can ask for permission for the bot to write to the trader.

No passwords and no mail service to run. The cost: a trader needs Telegram, and losing the Telegram account loses the
access. The key can then still be revoked at the firm.

**Second recipient** (D38): the trader gets a one-time link to the bot. The other person agrees by pressing Start and
can leave with `/stop`; the trader is told.

One bot for all replaces the trader's own bot (D42) on the server. The Windows program keeps its own.

## Recording around the clock

Start and Stop carry several meanings in the Windows program. On the server they come apart:

| Now tied to Start / Stop | On the server |
|---|---|
| Recording | Always on while a key is connected |
| Day plan at the first Start | At "Start session". An entry without a plan is recorded and checked against the rules, with one `info` alert |
| A tighter rule applies at the next Start | Applies when saved. A looser one waits for the next trading day, as now |
| Day summary and report at Stop | At "End the day", and again after New York midnight if trades followed |
| `--no-alerts` | Does not exist |
| The console shows that recording broke | A Telegram message after 5 minutes without the account stream, and another when it is back |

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
   midnight with `record --unattended`, D63).
3. A trade open across New York midnight is joined from the two logs (done in H2, D62). With recording that never
   stops this is no longer rare.
4. A position opened between sessions has no price in the first moments, until the subscription starts. That stretch is
   flagged like any other gap in the ticks, never filled in.

In H2 there is no website and so no "Start session": prices of one market are recorded around the clock, which is also
the harder test. Recording them only during a session or an open position comes with H3.

**Updates.** A restart during a trade flags the trade. A new version therefore restarts each worker when its trader
has no open position.

## Limits at the firm

- One account stream and one market data socket per trader, with the trader's own key.
- `GET`: D60 keeps each worker below the trader's own hourly limit. All workers share about 300 requests a minute for
  the server's address: start-ups are spread out, and the partner key, sent with every `GET`, lifts that limit.
- Whether the partner key matters for the WebSockets is not documented: asked in the letter.

## Data and deletion

- Kept: the files of the data schema, the Telegram id and name, the encrypted key. No analytics, no third-party
  scripts, no server log of addresses with ids in them.
- **Disconnect the key**: deleted at once, recording stops, the data stays.
- **Download my data**: a zip of the trader's folder.
- **Delete everything**: key, folder and user at once; backups roll over within 14 days. The page says so.
- Backups: daily, encrypted, off the server, kept 14 days.
- A privacy page and terms of use before H5. They are checked against the law on personal data where the owner and the
  traders live; some countries require such data to be stored inside the country, and that can decide where the server
  stands. This needs a person who knows that law.

## New dependencies

An optional extra, `trade-blackbox[server]`; the Windows program does not get them.

| Package | For | Instead of |
|---|---|---|
| `starlette`, `uvicorn` | The website | `http.server`, whose own documentation advises against production use; FastAPI (validation layer not needed) |
| `PyNaCl` | Sealed boxes: encrypting with a public key | Own construction from primitives |
| `PyJWT` with `cryptography` | The signature of the Telegram token | Own token checks |

## Stages

| Stage | Result | Done when |
|---|---|---|
| H0 | This design | Merged |
| H1 | `GET` requests within the hourly limit (D60) | Done: PR #54 |
| H2 | Recording around the clock on a server, for the owner's sandbox key, without a website | Seven days in a row recorded: every disconnect recovered by itself, no day lost, memory flat. The same log gives the same trades on the server and in the Windows program |
| H3 | The website for one allowed user: sign-in, the four tabs, session screen, reports | A whole session run from the browser and the phone, with the PC off |
| H4 | Many traders: workers per trader, shared bot, deletion, download, backups, partner key | Tests with two users on every route; a restore from backup tried; `/security-review` findings closed |
| H5 | Closed beta, up to 5 traders | **Starts only with the firm's written approval**, the privacy page and the plan for a leak |

The author's beta on the Windows program goes on beside H2 and H3; what it finds goes into the shared code.

## Open

| Question | Who | Needed by |
|---|---|---|
| Partner approval, and the questions of the letter | owner asks the firm | H5; the answer can change H4 |
| Server: provider, country, monthly price. About 2 CPU cores, 4 GB of memory, 80 GB of disk to start | owner chooses and pays, Claude compares | H2 |
| Does the firm's API answer from that server's address | checked on the server ([server.md](server.md), section 2) | H2, before paying for a long term |
| A domain name, without the firm's name in it | owner | H3 |
| Law on personal data | owner, with a specialist | H5 |
