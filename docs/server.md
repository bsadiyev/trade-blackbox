# Server (Linux)

Recording around the clock on a Linux server, for one trader, with nobody at the screen (stage H2, D63, D64).
The program on the PC stays as it is; this is a second, independent recorder of the same account.
This page needs Python 3.12 in the system (Ubuntu 24.04 has it); without it, see [docker.md](docker.md).

The server runs `record --unattended` as a systemd service. Every day after New York midnight it closes the day
(tables, report, Telegram summary, compressed log) and tells by Telegram when recording breaks. Without the website
nothing on the server listens on the network; the website (section 9, stage H3 part D, D69) is served by Caddy on
ports 80 and 443.

## 1. What the server's administrator sets up

- Ubuntu 24.04 LTS (it has Python 3.12). With two disks: a mirror (RAID 1).
- A login for the trader with `sudo`, by SSH key only.
- The clock synchronized (`timedatectl` shows `System clock synchronized: yes`; Ubuntu does it by default).
- No open ports beyond SSH: the program only connects out, to the firm and to Telegram. With the website, ports 80
  and 443 too, reachable from the internet (behind a home router: forwarded to the server).

Whoever has `root` on the server can read the API key in `/etc/blackbox/blackbox.env`. With a sandbox key that is
acceptable; a live key belongs only on a server that only the trader administers.

## 2. Check that the firm answers from this server

Before anything else, from the server:

```bash
curl -s -o /dev/null -w '%{http_code}\n' https://sandbox.myfundedperpetuals.com/v1/accounts
curl -s -o /dev/null -w '%{http_code}\n' https://developers.myfundedperpetuals.com/v1/accounts
```

`401` on both: the firm answers, and refuses only because no key was sent. `403`, `000` or a timeout: the firm does
not serve this address, and the server will not do.

## 3. Install

```bash
sudo git clone https://github.com/bsadiyev/trade-blackbox.git /opt/blackbox/src
sudo /opt/blackbox/src/server/install.sh --owner "$USER"
```

It creates the user `blackbox` (no login), the program in `/opt/blackbox/venv`, the settings in `/etc/blackbox/` and
the data folder `/var/lib/blackbox`, runs the self-test and installs the service. `--owner` lets your login read the
recorded days (from the next login). Running it again repairs the installation and keeps the key, the settings and the
days.

Then the key, Telegram and the markets:

```bash
sudo nano /etc/blackbox/blackbox.env
sudo systemctl start blackbox
journalctl -u blackbox -f
```

The file is readable by root only. Use a **read-only** key. Without Telegram nobody is told when recording breaks.
The first lines of the journal show the key masked, the alert rules and Telegram; then the streams connect.

| Path | What |
|---|---|
| `/etc/blackbox/blackbox.env` | key, Telegram, `BLACKBOX_RECORD_ARGS` (markets). Root only |
| `/etc/blackbox/alerts.toml` | alert rules, as `alerts.toml` on the PC |
| `/var/lib/blackbox/` | raw logs, tables, reports, alerts |
| `/opt/blackbox/` | the code (`src`) and the program (`venv`) |

## 4. Every day

- The day summary comes to Telegram after 00:03 New York time (10:03 at UTC+5), with no trades too. If it does not
  come, look at the server.
- The state at any time:
  ```bash
  sudo -u blackbox FP_DATA_DIR=/var/lib/blackbox /opt/blackbox/venv/bin/blackbox status
  systemctl status blackbox
  journalctl -u blackbox --since today
  ```
  `status` reads local files only: today's log, how long ago the last account frame came (a heartbeat comes every
  15 s), open trades, days not closed yet.
- Alert rules: `sudo nano /etc/blackbox/alerts.toml`. Stricter settings apply at the next start
  (`sudo systemctl restart blackbox`), looser ones from the next New York day, as on the PC (D38).

## 5. Update

```bash
sudo /opt/blackbox/src/server/update.sh v0.4.19
```

A release tag (or a commit). It refuses while a trade is open, because a restart during a trade flags it; `--force`
restarts anyway. It fetches the code, reinstalls, restarts and shows the service state. Going back is the same
command with the earlier tag. Did you add a part `[sound]` to `/etc/blackbox/alerts.toml` (0.4.15 and later)? Delete it
before going back to a version before 0.4.15, which does not know its settings and does not start recording with them.

With the website (section 9): since 0.4.19 Caddy takes requests of up to 1 MB. `update.sh` leaves Caddy's file alone; run
`install.sh --domain` once more, as in section 9, to write it anew.

## 6. Logs to the PC

On the PC, in PowerShell (Windows has `scp`):

```powershell
scp "LOGIN@SERVER:/var/lib/blackbox/events_2026-12-14.jsonl.gz" "$HOME\Documents\TradeBlackbox\"
scp -r "LOGIN@SERVER:/var/lib/blackbox/prices_2026-12-14" "$HOME\Documents\TradeBlackbox\"
```

The second line brings the prices of that day, for MAE and MFE. Days recorded by an older version have no such folder:
their prices are in the first file.

Every command on the PC reads the compressed form: `python -m blackbox rebuild --day 2026-12-14` gives the same trades
as the server. Raw logs stay out of the repository, as on the PC.

## 7. Trouble

| Telegram or journal | Cause | Fix |
|---|---|---|
| `The firm refused the API key` | key revoked or expired | New read-only key in `blackbox.env`, `sudo systemctl start blackbox`. The service does not retry by itself |
| `Config error: ...` in the journal, service `failed` | a wrong value in `blackbox.env` or `alerts.toml` | Fix it, `sudo systemctl start blackbox` |
| `No connection to the account stream since ...` | network of the server or of the firm | Nothing: it reconnects by itself and reports when it is back |
| `prices are no longer recorded` | the firm refused the market data socket | `sudo systemctl restart blackbox`; if it repeats, see `api-notes.md` |
| `Day ... could not be closed` | see `journalctl -u blackbox` | It is tried again after the next midnight; the raw log is intact |
| `the clock is not synchronized` at install | no time sync | Ask the administrator; days are closed by this clock |

## 8. Moving to another server, removing

To move: install on the new server (sections 2 and 3), stop the old one, copy `/var/lib/blackbox/` and
`/etc/blackbox/alerts.toml`, start the new one. Two recorders of one key at the same time are harmless, but they
share the firm's hourly limit of `GET` requests (D60).

To remove:

```bash
sudo systemctl disable --now blackbox
sudo systemctl disable --now blackbox-site blackbox-supervisor 2>/dev/null; sudo apt-get remove -y caddy   # website
sudo rm -f /etc/systemd/system/blackbox.service /etc/systemd/system/blackbox-site.service \
    /etc/systemd/system/blackbox-supervisor.service
sudo systemctl daemon-reload
sudo rm -r /opt/blackbox /etc/blackbox   # the key goes with it
sudo rm -rf /var/lib/blackbox-keys       # traders' sealed keys
sudo rm -r /var/lib/blackbox             # the recorded days: copy them first if you want them
sudo userdel blackbox-keys 2>/dev/null; sudo userdel blackbox
```

## 9. The website

The website of the hosted version (stage H3, D69): registration, sign-in, the demo and the screens. It runs as a
second service, `blackbox-site`, as the same user `blackbox`, on `127.0.0.1:8770` only; Caddy in front of it gets
and renews the HTTPS certificate by itself and passes the requests on. Caddy keeps no access log.

Before installing:

1. **A domain name** without the firm's name in it, and a DNS `A` record of it (or of a subdomain) pointing to the
   server's public address. Check from the PC: `nslookup blackbox.example.com` gives the server's address.
2. **Ports 80 and 443** reach the server from the internet (behind a home router: forwarded to it). Caddy needs
   port 80 for the certificate.
3. **A mail service** with SMTP on the same domain (the service verifies the domain by DNS records). Without it,
   mail is only written to `/var/lib/blackbox/site/mail` and nobody outside can confirm an address.

Install, with the name people will open:

```bash
sudo /opt/blackbox/src/server/install.sh --domain blackbox.example.com
sudo nano /etc/blackbox/site.env          # the mail service: BLACKBOX_SMTP_*
sudo systemctl restart blackbox-site
journalctl -u blackbox-site -f
```

`install.sh` installs Caddy, writes `/etc/caddy/Caddyfile` (only if it is empty, Ubuntu's placeholder or written by
this script before), creates `/etc/blackbox/site.env` (root only) and starts the website. The recorder of sections
3 and 4 is not needed for the website. Running `install.sh` or `update.sh` again keeps the website and restarts it.

Check from the PC: `https://blackbox.example.com` opens the start page, "Try the demo" plays the recorded day,
"Create account" sends the confirmation mail.

| Path | What |
|---|---|
| `/etc/blackbox/site.env` | the address, the mail service, the demo limit. Root only |
| `/var/lib/blackbox/site/` | `app.db` (accounts), `secret.key` (opens the second-step secrets), `users/`, `demo/` |
| `/etc/caddy/Caddyfile` | the domain and the proxy to `127.0.0.1:8770` |

`app.db` and `secret.key` belong together: a copy of one without the other is of no use. Backups come with H4 part E.

| Journal | Cause | Fix |
|---|---|---|
| `Config error: BLACKBOX_SITE_URL ...`, service `failed` | a wrong value in `site.env` | Fix it, `sudo systemctl restart blackbox-site` |
| `site: no mail service set` | no `BLACKBOX_SMTP_HOST` | Fill in the mail service in `site.env` |
| `SSL` or `STARTTLS extension not supported by server` when mail is sent | the mail service has no encryption | `BLACKBOX_SMTP_SECURITY=none` in `site.env`, only for a mail service on this server or in a private network |
| `install.sh` stops with `Ports 80/443 are in use by another program` | a web server such as nginx or Apache runs here | Stop it or move it to other ports, then run `install.sh --domain` again. To keep it in front of the website, use the Docker install with `--behind-proxy` ([docker.md](docker.md)) |
| Caddy: `obtaining certificate` errors (`journalctl -u caddy`) | DNS not pointing here yet, or port 80 closed | Fix DNS or the router; Caddy tries again by itself |

## 10. API keys of traders (supervisor)

Stage H4 (D70). A trader connects a read-only key on the website, after a notice to read and confirm. The website
seals the key with the public key of the **supervisor**, a third service, `blackbox-supervisor`, and cannot open it
again. The supervisor checks a new key with the firm by one `GET /accounts` and keeps it, still sealed, in
`/var/lib/blackbox-keys` (mode 700). It runs as root with seven capabilities only (`CapabilityBoundingSet` in
`blackbox-supervisor.service`), to start each trader's worker under that trader's own user and group, id 300000 + the
trader's number, which keeps none of them (D81). The website reaches it only through the socket
`/run/blackbox-keys/supervisor.sock` (group `blackbox`).

**Recording** (part B, D73). For every stored key the supervisor runs a **worker**, `blackbox worker`: the same
recording as `record --unattended` (section 3), into the trader's own folder `/var/lib/blackbox/traders/<id>`, with
the trader's own rules (the defaults until some are saved). Prices are recorded during a session started on the website,
while a position is open and in the markets traded that day (part C3, D76, D125). Workers start with the supervisor, a few seconds apart; a new key restarts the
trader's worker, a disconnected key stops it, and the recorded data stays. A worker that ends is started again after
5 s, then after longer pauses up to 5 minutes; a key the firm refuses stops it until the trader connects a new one.
The trader sees on the website whether the recording is on, and gets a mail when nothing was recorded for 5 minutes and
when it is back (D132). The `site` log names the trader's number for each such mail.

**Screens** (part C1, D75). Under `/my/` the trader has the pages of the app on that recording. The website reads
`/var/lib/blackbox/traders/<id>` and never writes there; what the trader does on the pages goes into
`/var/lib/blackbox/inputs/<id>`, and the trader's worker applies it to the recording's folder within a second.

`install.sh` sets it up with the website: the key pair `/etc/blackbox/supervisor.key` (root only, given to
the service as a systemd credential) and `supervisor.pub`, and `/etc/blackbox/keys.env`. Connecting keys is **off**
until it is opened there:

```bash
sudo nano /etc/blackbox/keys.env          # BLACKBOX_KEYS=sandbox  (or sandbox,live; empty = none)
sudo systemctl restart blackbox-supervisor blackbox-site
journalctl -u blackbox-supervisor -f
```

A live key also needs the second step at sign-in on the trader's account. Emptying `BLACKBOX_KEYS` stops new keys
of both kinds at once; keys already stored go on recording until the traders disconnect them.

**Accounts** (D112). `blackbox users` runs as the website's user with its settings: the accounts and their state, the
feedback of the traders, an invitation for the first of the waiting list, a block, a deletion. It never shows a key or a trader's trades. `delete`
needs the account's own address, so a wrong number deletes nothing; it drops the key and the account, and the
trader's folders are then removed by hand:

```bash
sudo systemd-run --wait --pipe --quiet -p User=blackbox -p Group=blackbox \
  -p EnvironmentFile=/etc/blackbox/site.env -p EnvironmentFile=-/etc/blackbox/keys.env \
  -p Environment=BLACKBOX_SITE_HOME=/var/lib/blackbox/site -p Environment=FP_DATA_DIR=/var/lib/blackbox \
  -p Environment=BLACKBOX_SUPERVISOR=/run/blackbox-keys/supervisor.sock \
  /opt/blackbox/venv/bin/blackbox users list
# in place of `list`: feedback | admit 2 | block 7 | unblock 7 | delete 7 trader@example.com
sudo rm -rf /var/lib/blackbox/traders/7 /var/lib/blackbox/inputs/7   # after a delete
```

A trader joins the waiting list when every place is taken, and an invited trader keeps the place. With
`BLACKBOX_OWNER_EMAIL` in `site.env` the operator is told by mail of each new account, each trader joining
the waiting list, each message sent as feedback and each request to delete an account (D113). The privacy page promises
that such a request is carried out within 7 days.

The same address is told when the disk of the recordings fills up (D130): below `BLACKBOX_DISK_WARN_GB` (default 10) by a
mail, once a day while it lasts; below `BLACKBOX_DISK_STOP_GB` (default 5) new keys are not taken either and their
traders join the waiting list. Both are optional lines of `site.env`, 0 turns a limit off, and the website reads them
when it starts. Do not invite from the waiting list before there is room.

`BLACKBOX_CHECK_LOG=1` in `keys.env` makes every worker keep the whole log of the day also as one file and compare it
with the price files when the day is closed (D128). The supervisor's log then has one line a day for each trader:
`price files hold the same N lines as the full log`, or `DIFFER`, and then the copy stays in the trader's folder
`check/`. Off by default; it costs the disk a day of uncompressed prices for each trader. A day begun without it is
not compared, so the first line comes after the second midnight in New York.

In `keys.env` too: `BLACKBOX_WORKERS_MAX` (default 20) is how many traders' keys the server takes (20 fit into the 4 GB
below with room to spare, measured in [hosted.md](hosted.md); look at the memory in use before raising it), and
`BLACKBOX_WORKER_MEMORY_MB` (default 1024) the memory above which a worker is restarted. The service as a whole is
capped at 4 GB (`MemoryMax` in `blackbox-supervisor.service`).

Check that each worker is isolated (D81), after an install or an update: a probe starts in a worker's place, with
the service's settings, and reports what it reaches. The last line must be `isolation: ok`:

```bash
sudo systemd-run --wait --pipe --quiet -p Group=blackbox -p EnvironmentFile=/etc/blackbox/keys.env \
  -p Environment=BLACKBOX_SUPERVISOR=/run/blackbox-keys/supervisor.sock \
  -p "CapabilityBoundingSet=CAP_SETUID CAP_SETGID CAP_CHOWN CAP_FOWNER CAP_FSETID CAP_DAC_OVERRIDE CAP_KILL" \
  /opt/blackbox/venv/bin/blackbox supervisor --check-isolation --worker-uid-base 300000 \
  --keys-dir /var/lib/blackbox-keys --private-key /etc/blackbox/supervisor.key \
  --traders-dir /var/lib/blackbox/traders --inputs-dir /var/lib/blackbox/inputs
```

The check also needs `fs.protected_hardlinks = 1` and `fs.protected_symlinks = 1`, the default of current
distributions (`sysctl fs.protected_hardlinks fs.protected_symlinks`).

No login of the server may have an id from 300000 to 399999, the workers' users: `install.sh` warns when one has.

| Path | What |
|---|---|
| `/etc/blackbox/supervisor.key` | the private key: opens every stored key. Root only, **never in a backup** |
| `/etc/blackbox/supervisor.pub` | the public key the website seals with |
| `/etc/blackbox/keys.env` | `BLACKBOX_KEYS`: which keys may be connected. Root only |
| `/var/lib/blackbox-keys/` | one sealed key per trader, `<id>.sealed`. Not in backups |
| `/var/lib/blackbox/traders/<id>/` | the trader's recording, written by the trader's worker under its own user, id 300000 + `<id>` (mode 2750, group `blackbox`): the files of [data-schema.md](data-schema.md) |
| `/var/lib/blackbox/inputs/<id>/` | what the trader did on the website, waiting for the worker in its `inbox/` (owner `blackbox`, the trader's group; mode 2750, `inbox/` 2770: the worker removes what it has applied) |

`install.sh` never replaces an existing key pair. If `supervisor.key` is lost, the stored keys cannot be opened:
delete `/var/lib/blackbox-keys/*.sealed` and the pair, run `install.sh` again, and every trader connects the key
again. A sealed key opens only for the trader it was connected by.

| Journal | Cause | Fix |
|---|---|---|
| Website: "The recording service does not answer" | `blackbox-supervisor` stopped | `systemctl status blackbox-supervisor`, then start it |
| `Config error: ... private key` | `supervisor.key` missing or damaged | See above: a new pair, keys connected again |
| `key of trader N (sandbox) checked with the firm: unreachable` | the firm did not answer from this server | Section 2 |
| `trader N: the firm refused the key; recording stopped` | the key was revoked or has expired | The trader disconnects it and connects a new one |
| `trader N: the worker ended (code 1); again in ... s` | the worker stopped by an error; the lines above it say which | Kept trying by itself; send the lines to the developers if it repeats |
| `trader N: the worker uses ... MB, over ... MB; restarted` | more memory than `BLACKBOX_WORKER_MEMORY_MB` | Raise the limit if it repeats |
| `trader N: an input from the website was skipped (...)` | an input the worker could not apply | Nothing to do: the trader sees the old value and tries again |
| Session screen: "Not ready" for longer than a few seconds | the trader's worker is not running | The key page says why; `journalctl -u blackbox-supervisor` |
| Website: "This server takes no more keys for now" | `BLACKBOX_WORKERS_MAX` keys are stored | Raise it in `keys.env` if the server has the memory, restart the supervisor |
