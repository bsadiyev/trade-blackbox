# Server in Docker

For a Linux server whose system has no Python 3.12 (D71). The program, Python 3.12 included, runs in containers;
the server needs only Docker. Without Docker, follow [server.md](server.md): both ways run the same program with
the same settings files.

| Container | Runs | Reaches |
|---|---|---|
| `site` | The website (`blackbox site`) | Caddy only, inside Docker's network; the mail service |
| `supervisor` | Traders' API keys (`blackbox supervisor`, D70) and a worker per key that records with it (D73) | The website through a socket; the firm's API |
| `caddy` | HTTPS for the domain, gets and renews the certificate. Not run behind the server's own web server (section 3) | Ports 80 and 443 of the server |
| `recorder` | Optional: the recorder of stage H2 with one key from a file | The firm's API |

Every program container runs on a read-only file system. The website and the recorder run as a user without rights
(`blackbox`, id 10001) and without capabilities. The supervisor runs as root of its container with seven capabilities
only (`SETUID`, `SETGID`, `CHOWN`, `FOWNER`, `FSETID`, `DAC_OVERRIDE`, `KILL`), to start each trader's worker under
that trader's own user, id 300000 + the trader's number, with none of them (D81, D83). Caddy has one,
`NET_BIND_SERVICE`, for its two ports. Only Caddy publishes ports; behind the
server's own web server, the website publishes one port to the server itself and nothing else.

## 1. What the server needs

- **Docker Engine with the compose plugin** (`docker compose version` answers 2.20 or newer). On Ubuntu or Debian:
  [docs.docker.com/engine/install](https://docs.docker.com/engine/install/).
- `git`, and sudo for the person who installs it. Updates need no sudo: a member of the group `docker` runs them
  (section 5).
- **A domain name** without the firm's name in it, its DNS `A` record pointing to the server, ports **80 and 443**
  reaching the server from the internet (Caddy needs 80 for the certificate). When nginx or Apache already holds
  80 and 443 on this server, it stays in front instead of Caddy: section 3, "Behind the server's own web server".
- **A mail service** with SMTP on the same domain, for registration mail (it can be added later).
- About 2 GB of free memory and 10 GB of disk to start.
- No login of the host with the ids 10001 or 10002 (`getent passwd 10001 10002` prints nothing), nor with an id from
  300000 to 399999, the workers' users; such a user could read the files of the containers. `setup.sh` and
  `update.sh` warn when there is one.

## 2. Check that the firm answers from this server

```bash
curl -s -o /dev/null -w '%{http_code}\n' https://developers.myfundedperpetuals.com/v1/accounts
```

`401` is right: the firm answers, it only wants a key. `403`, a timeout or no answer: the server's address is
blocked or the network does not reach the firm; the program cannot work from here.

## 3. Install

```bash
sudo git clone https://github.com/bsadiyev/trade-blackbox.git /opt/blackbox/src
sudo /opt/blackbox/src/docker/setup.sh --domain blackbox.example.com
```

`setup.sh` creates the settings in `/etc/blackbox` (root only), the folders, the supervisor's key pair, builds the
image (a few minutes the first time) and starts `site`, `supervisor` and `caddy`. Then fill in the mail service and
run it again:

```bash
sudo nano /etc/blackbox/site.env          # BLACKBOX_SMTP_HOST, _PORT, _USER, _PASSWORD, _FROM
sudo /opt/blackbox/src/docker/setup.sh
```

Check from a PC: `https://blackbox.example.com` opens the start page, "Try the demo" plays the recorded day,
"Create account" sends the confirmation mail.

A **mail service on this server** itself: `BLACKBOX_SMTP_HOST=host.docker.internal`, the name of the server inside the
containers. The mail service must accept connections from `172.30.77.0/24`, the network of the containers. When it
has no encryption, add `BLACKBOX_SMTP_SECURITY=none` (with its port, often 25); the website allows that only for
this server and private networks.

### Behind the server's own web server

When nginx (or Apache) already serves other sites on ports 80 and 443, it stays in front and keeps the certificate;
Caddy does not run (D72). The website then answers on one port of the server itself, `127.0.0.1:8770` here:

```bash
sudo /opt/blackbox/src/docker/setup.sh --domain blackbox.example.com --behind-proxy 8770
```

The choice is kept for later runs and updates; `--behind-proxy off` goes back to Caddy. Give nginx a `server` for the
domain (certificate with certbot as for the other sites), then `sudo nginx -t && sudo systemctl reload nginx`:

```nginx
server {
    listen 443 ssl;
    server_name blackbox.example.com;
    ssl_certificate     /etc/letsencrypt/live/blackbox.example.com/fullchain.pem;
    ssl_certificate_key /etc/letsencrypt/live/blackbox.example.com/privkey.pem;
    add_header Strict-Transport-Security "max-age=31536000" always;
    client_max_body_size 1m;

    location / {
        proxy_pass http://127.0.0.1:8770;
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto https;
    }
}

server {
    listen 80;
    server_name blackbox.example.com;
    location /.well-known/ { root /usr/share/nginx/html; }   # certbot renewals
    location / { return 301 https://$host$request_uri; }
}
```

`X-Forwarded-For` must be set as above: the website limits sign-in attempts per visitor's address, and it trusts
that header from nginx only, so one visitor cannot write someone else's address into it. Without it every visitor
has the address of nginx, and one person guessing passwords locks everyone out.

**Connecting keys** on the website is off until it is opened (see [server.md](server.md), section 10):

```bash
sudo nano /etc/blackbox/keys.env          # BLACKBOX_KEYS=sandbox  (or sandbox,live; empty = none)
sudo /opt/blackbox/src/docker/setup.sh
```

**The recorder of stage H2** (one key from a file, no website needed) starts once `FP_API_KEY` is set in
`/etc/blackbox/blackbox.env` and `setup.sh` runs again. Leave it empty when traders connect keys on the website.

## 4. Every day

All commands from `/opt/blackbox/src/docker`, as a member of the group `docker` (or with sudo). `docker/.env`,
written by `setup.sh`, tells `docker compose` which files and parts belong to this server:

```bash
cd /opt/blackbox/src/docker
docker compose ps                         # what runs
docker compose logs -f site supervisor    # follow the logs
docker compose restart site               # restart one part
```

`setup.sh` lets the group `docker` read the settings in `/etc/blackbox` (not the supervisor's private key), because
`docker compose` reads them itself. Members of that group already control the server through Docker; give it only to
the people who run it (D80).

Check that each worker is isolated (D81), after an install or an update. A probe starts in a worker's place and
reports what it reaches; the last line must be `isolation: ok`:

```bash
docker compose exec -T supervisor blackbox-keeper --check-isolation --worker-uid-base 300000 \
  --keys-dir /keys --private-key /run/secrets/supervisor.key --traders-dir /traders --inputs-dir /inputs
```

The check also needs the host's `fs.protected_hardlinks = 1` and `fs.protected_symlinks = 1`, the default of current
distributions (`sysctl fs.protected_hardlinks fs.protected_symlinks` on the host).

**Accounts** (D112). `users.sh` runs `blackbox users` in the website's container: the accounts and their state (key,
invited, asking for a place, blocked, asking for deletion), the feedback of the traders, invitations, a block, a
deletion. It never shows a key or a trader's trades:

```bash
/opt/blackbox/src/docker/users.sh list
/opt/blackbox/src/docker/users.sh feedback                         # the latest 20 messages; feedback 50 for more
/opt/blackbox/src/docker/users.sh invite-only on                   # only invited accounts connect a key; off; alone: the state
/opt/blackbox/src/docker/users.sh invite 7                         # keep a place for account 7 and tell it by mail
/opt/blackbox/src/docker/users.sh uninvite 7                       # withdraw it, as long as no key is connected
/opt/blackbox/src/docker/users.sh admit 2                          # invite the first two of the waiting list
/opt/blackbox/src/docker/users.sh block 7                          # no sign-in, key dropped, data stays; unblock 7
/opt/blackbox/src/docker/users.sh delete 7 trader@example.com      # the account, its key and its folders
```

**A beta by invitation** (D211). `invite-only on` lets only invited accounts connect a key; anybody else reads "The beta
is by invitation." and the key is not sent on. It is off by default, kept in the website's database, and works at once:
no restart and no root. Who is connected when it is turned on stays connected and counts as invited.

- An invitation belongs to the account. It stays when the trader disconnects or changes the key, and its place is kept until
  `uninvite` or `block`.
- `invite` needs no request from the trader. It refuses an unknown or blocked account, one that has not confirmed its
  address, and any account when every place is taken or promised. Repeated, it sends no second mail. When the mail could not
  be sent, the invitation stands, the command says so, and the same command sends the mail again.
- `uninvite` sends no mail and takes the account off the waiting list too; the trader may ask again.
- `list` ends with the places that are taken and promised, and whether the setting is on.

`delete` needs the account's own address, so a wrong number deletes nothing. The website only drops the key; the
trader's folders are erased by the supervisor's control socket, which only `docker compose exec` reaches. A trader
joins the waiting list when every place (`BLACKBOX_WORKERS_MAX` in `keys.env`, 20 by default) is taken, and an invited
trader keeps the place. With `BLACKBOX_OWNER_EMAIL` in `site.env` the operator is told by mail of each new account, each
trader joining the waiting list, each message sent as feedback and each request to delete an account (D113). The
privacy page promises that such a request is carried out within 7 days; the trader's mail follows from `delete`.
It promises too that the operator then deletes the mails with the trader's address and feedback from the mailbox: do it by
hand, right after `delete`.
The same address gets a mail when less than 10 GB are free on the disk of the recordings; below 5 GB new keys wait too
(D130, the limits are optional lines of `site.env`, see [server.md](server.md), section 10).

Do not edit `compose.yaml` or `Caddyfile` on the server: an update replaces them. Every choice they need is an
option of `setup.sh`.

The containers start again by themselves after a crash and after the server restarts. A wrong setting or a key the
firm refused stops a container on purpose (state `exited (0)`, the reason in its log): fix it, then run `setup.sh`.

## 5. Update

As a member of the group `docker`, without sudo:

```bash
/opt/blackbox/src/docker/update.sh v0.4.27      # a release tag, or a commit
```

It moves the code to that version (git runs as the owner of `/opt/blackbox/src`, also when the script is run with
sudo), builds the image and restarts the website and the recorder.

**Recording goes on through an update** (D82). The supervisor's container is not restarted: the new code is
installed as a release in the volume `releases` and named current; the supervisor moves to it in place, without
stopping a worker. Each trader's worker then moves to the new release when that trader has no open position, so no
trade is cut by the update; a worker whose trader keeps a position moves at the next midnight in New York at the
latest, and that trade is flagged. A worker that ends for any other reason starts again on the new release.

```bash
/opt/blackbox/src/docker/update.sh v0.4.27 --now   # an urgent fix: every worker moves at once, open trades flagged
cd /opt/blackbox/src/docker && docker compose exec -T supervisor blackbox-keeper ctl '{"op": "state"}'
```

The second line shows each worker's release and open positions. Only a change to the supervisor's own container
(its small image `keeper` or its settings in `compose.yaml`, changed rarely and said in the release notes) restarts
every worker: then `update.sh` waits, like the recorder, until no trader has an open position, unless `--force` or `--now`. The release before the
current one stays in the volume, for going back. Run it as the owner of that folder; after a `sudo git clone` it
is root's, so give it once to the person who updates: `sudo chown -R NAME /opt/blackbox/src`. When the recorder runs, it waits until no trade is open
(`--force` restarts anyway; that trade is then flagged). Going back is the same command with the earlier tag.

When a release needs setup that only root can do (a new folder or setting), `update.sh` moves the code, restarts
nothing and says so (exit 3). Then root runs `sudo /opt/blackbox/src/docker/setup.sh` once: it builds and restarts
too. `setup.sh` records the level of setup it did in `docker/.env`; each release's `setup.sh` names the level it needs.

**Earlier reports in the new look.** A day report keeps the look of the version that wrote it. To write a trader's
finished days again from the raw logs, run this after the update as a member of the group `docker`. Here for trader 1
(`docker/users.sh list` shows the numbers), whose user is 300000 + 1:

```bash
cd /opt/blackbox/src/docker && docker compose exec -T --user 300001:300001 supervisor sh -c 'umask 027; export FP_DATA_DIR=/traders/1 PYTHONPATH=/releases/$(cat /releases/current); for f in /traders/1/events_*.jsonl.gz; do nice python -m blackbox rebuild --file "$f"; done'
```

It runs as that trader's own user, writes only the reports and the tables of fills and trades, and leaves the raw logs,
the alerts and the day being recorded alone. It prints a summary of each day.

**From 0.4.26 (or any version from 0.4.2) to 0.4.27.** The usual update above, no `--force` needed: no new folder or
setting, and `setup.sh` is not needed. The supervisor's container is kept. The website restarts with the new pages (D208);
each worker moves to the new code once its trader has no open position, or at midnight in New York. The tables of fills and
trades and the alerts of a day do not change. Day reports written before keep their layout and their words; rebuild a day as
above to write its report again. A line `BLACKBOX_CHECK_LOG` in `keys.env` has no effect any more (D207) and can be deleted.
Going back to 0.4.26 needs no step on the server. Coming from a version before 0.4.26, read the next paragraphs too.

**From 0.4.25 (or any version from 0.4.2) to 0.4.26.** The usual update above, no `--force` needed: no new folder or
setting, and `setup.sh` is not needed. The supervisor's container is kept. The website restarts with the new pages (D203 to
D205); each worker moves to the new code once its trader has no open position, or at midnight in New York. The tables of
fills and trades and the alerts of a day do not change. Day reports written before keep their wording, "Stop within 1 min and
kept"; rebuild a day as above to write its report again. Going back to 0.4.25 needs no step on the server. Coming from a
version before 0.4.25, read the next paragraphs too.

**From 0.4.24 (or any version from 0.4.2) to 0.4.25.** The usual update above, no `--force` needed: no new folder or
setting, and `setup.sh` is not needed. The supervisor's container is kept. The website restarts with the new pages (D196 to
D201); each worker moves to the new code once its trader has no open position, or at midnight in New York. No number of a
day changes. Day reports written before have "Take this day to your AI" too, with nothing to write again. Going back to
0.4.24 needs no step on the server; that line is not on the reports there. Coming from a version before 0.4.24, read the
next paragraphs too.

**From 0.4.23 (or any version from 0.4.2) to 0.4.24.** The usual update above, no `--force` needed: no new folder or
setting, and `setup.sh` is not needed. The supervisor's container is kept. The website restarts with the new start page
(D192, D194); each worker moves to the new code once its trader has no open position, or at midnight in New York. It
reads its day again then: a stop order for an entry placed earlier that day, when no entry was allowed, can stand among
the alerts as a reminder (D191). It is no rule break, and no number of a day changes. Going back to 0.4.23 needs no step
on the server; entry stops are not named there. Coming from a version before 0.4.23, read the next paragraphs too.

**From 0.4.22 (or any version from 0.4.2) to 0.4.23.** The usual update above, no `--force` needed: no new folder or
setting, and `setup.sh` is not needed. The supervisor's container is kept. The website restarts and adds a table to its
database (D190); each worker moves to the new code once its trader has no open position, or at midnight in New York. No
number of a day changes. Whoever has rules or recorded days keeps the rules and the mode and is asked nothing; the first
question (D187) is for a trader without both. Day reports written before keep their look; write them again as above for the
sentence at the top (D183) and the dollars first (D185). Going back to 0.4.22 needs no step on the server: it leaves the new
table alone and reads the days and the rules written by 0.4.23. A trader who has not answered the first question then
records with no rule on and is not asked; the reminder about a waiting order (D186) is gone. Coming from a version before
0.4.22, read the next paragraphs too.

**From 0.4.21 (or any version from 0.4.2) to 0.4.22.** The usual update above, no `--force` needed: no new folder or
setting, and `setup.sh` is not needed. The supervisor's container is kept. The website restarts; each worker moves to the
new code once its trader has no open position, or at midnight in New York. It reads its day again then: the alerts of that
day say a long time in minutes from its start, and none is told twice (D182). No number changes. Going back to 0.4.21 needs
no step on the server. Coming from a version before 0.4.21, read the next paragraphs too.

**From 0.4.20 (or any version from 0.4.2) to 0.4.21.** The usual update above, no `--force` needed: no new folder or
setting, and `setup.sh` is not needed. The supervisor's container is kept. The website restarts; each worker moves to the
new code once its trader has no open position, or at midnight in New York. Whoever had the settings lock on is in the mode
Steady, whoever had it off in Flexible, and no rule or number changes (D179). A worker reads its day again when it moves, and
the number of rule breaks of that day can change: an entry on another account during a red pause is one (D178). "Entry after
you ended the day" is red for everybody (D168). A position is watched over
midnight when the new version recorded that midnight: the first one after the worker has moved. Going back to 0.4.20 needs
no step on the server: it reads the days, the plans and the rules written by 0.4.21, and Flexible is the settings lock turned
off. It counts the day in its own way again, and a position held over midnight leaves the session screen until its next fill.
Coming from a version before 0.4.20, read the next paragraphs too.

**From 0.4.19 (or any version from 0.4.2) to 0.4.20.** The usual update above, no `--force` needed: no new folder or
setting, and `setup.sh` is not needed. The supervisor's container is kept. The website restarts and adds a table to its
database; each worker moves to the new code once its trader has no open position. It reads its day again then, and the
number of rule breaks of that day can change: two different trades within 5 s are two, and "A good day" is none (D169).
"Entry after you ended the day" is on for everybody, amber where it was off or a quiet note (D161). A page without a chosen
theme is dark (D172). Day reports written before open dark too and keep their words; write them again as above. Going back
to 0.4.19 needs no step on the server: it leaves the new table alone, reads the days, the plans and the rules written by
0.4.20, and counts the day in its own way again. Coming from a version before 0.4.18, read the next paragraphs too.

**From 0.4.18 (or any version from 0.4.2) to 0.4.19.** The usual update above, no `--force` needed: no new folder or
setting, and `setup.sh` is not needed. The website restarts; each worker moves to the new code once its trader has no open
position, and sets the modes of its `inputs/<id>/` itself (D159). With Caddy from this install (`--domain`) its container is
replaced once: the website is away for a few seconds more. Nobody has to press Ctrl+F5 any more (D154). A session screen that
stayed open over the update works on; the trader's rule beside the time since the last loss (D160) is there after a reload. A
worker reads its day again when it moves: if a rule was made stricter that day, what came before it is no rule break any
more (D156), so the count of that day can go down. Day reports written before keep their chart and their words; write them
again as above. Going back to 0.4.18 needs no step on the server: it reads the days, the plans and the rules written by
0.4.19, and a rule made stricter on that day counts from its morning again. A session screen that is open then is reloaded
once, or it can miss a sound. Coming from a version before 0.4.17, read the next paragraphs too.

**From 0.4.17 (or any version from 0.4.2) to 0.4.18.** The usual update above, no `--force` needed: no new folder or
setting, and `setup.sh` is not needed. Only the pages changed. The website restarts; each worker moves to the new code once
its trader has no open position. A browser keeps the website's scripts of the version before for up to an hour. Until then the
session screen can say "An alert came without its sound" after a reload although no alert came: a click anywhere on the
page takes the notice away and turns the sound on. The stripes under the header of Settings may keep running. Both pass by
themselves within the hour. Going back to 0.4.17 needs no step on the server; for up to an hour parts of Settings can be
missing, until that page is reloaded with Ctrl+F5. Versions after 0.4.18 do not have this: their pages name the scripts of
their own version (D154). Coming from a version before 0.4.17, read the next paragraphs too.

**From 0.4.16 (or any version from 0.4.2) to 0.4.17.** The usual update above, no `--force` needed: no new folder or
setting, and `setup.sh` is not needed. The website restarts; each worker moves to the new code once its trader has no open
position. Until then the session screen shows several accounts as before. A session screen that stayed open over the update
has to be reloaded once: with two or more accounts it shows no result beside a copied trade until then. Day reports
written before keep their look; to have an earlier day with one report per account, write it again as above. Going back to
0.4.16 needs no step: it reads the days written by 0.4.17, and an open session screen is reloaded again. Coming from a
version before 0.4.15, read the next paragraphs too.

**From 0.4.15 (or any version from 0.4.2) to 0.4.16.** The usual update above, no `--force` needed: no new folder or
setting, and `setup.sh` is not needed. The website restarts; each worker moves to the new code once its trader has no open
position. From then on the blocks of the accounts can be pressed and the answers under "State" are kept with "No session
today"; within two minutes the most traded markets are at the top of the market list, after the trader's own. Going back to
0.4.15 needs no step: it reads the days, the plans and the market list written by 0.4.16. Coming from a version before
0.4.15, read the next paragraphs too.

**From 0.4.14 (or any version from 0.4.2) to 0.4.15.** The usual update above, no `--force` needed: no new folder or
setting, and `setup.sh` is not needed. The website restarts and adds a table to its database; each worker moves to the
new code once its trader has no open position. Until then it skips what a trader chooses in "Sounds": choose it again
after that. Coming from a version before 0.4.14, read the next paragraph too.

**Going back to a version before 0.4.15.** Such a version does not know the choices of the card "Sounds" (D134) and does
not start a recording while they are in a trader's rules file. Take them out first, as a member of the group `docker`,
once for each trader with a key. Here for trader 1 (`docker/users.sh list` shows the numbers), whose user is 300000 + 1:

```bash
cd /opt/blackbox/src/docker && docker compose exec -T --user 300001:300001 supervisor sed -i '/^\[sound\]/,/^\[/{/^\[sound\]/d;/^\[/!d}' /traders/1/alerts.toml
```

Then run `update.sh` with the earlier tag right away. The rules, the recorded days and the reports stay. An earlier
version does not read the lock's note of that day: on the day of going back a looser rule applies at once.

**From 0.4.13 (or any version from 0.4.2) to 0.4.14.** The usual update above, no `--force` needed: no new folder, and
`setup.sh` is not needed. The website restarts; each worker moves to the new code once its trader has no open position.
From then on the prices of its day go to `prices_<day>/` (D128); a day begun on the version before is read as one day.
Optional settings, all described in [server.md](server.md): `BLACKBOX_DISK_WARN_GB` and `BLACKBOX_DISK_STOP_GB` in
`site.env`. An earlier version, after going back, reads the trades and results of
the days recorded with 0.4.14 but not their prices: it counts MAE and MFE from the fills only and flags these trades
`no_ticks`. Nothing is lost: 0.4.14 reads the same days in full again. Coming from a version before 0.4.10, read the
paragraph on 0.4.10 too: it names an optional setting.

**From 0.4.12 (or any version from 0.4.2) to 0.4.13.** The usual update above, no `--force` needed: no new folder or
setting. The website restarts; each worker moves to the new code once its trader has no open position.

**From 0.4.9 (or any version from 0.4.2) to 0.4.10.** The usual update above, no `--force` needed: no new folder, and
`setup.sh` is not needed. To be told by mail of new accounts, the waiting list, feedback and deletion requests, add
`BLACKBOX_OWNER_EMAIL=you@example.com` to `/etc/blackbox/site.env` before the update (`sudo nano`); the website reads it
when the update restarts it. The website adds a table to its database at the first start; each worker moves to the new
code once its trader has no open position.

**From 0.4.8 (or 0.4.7, 0.4.6, 0.4.5, 0.4.4, 0.4.3, 0.4.2) to 0.4.9.** The usual update above, no `--force` needed: no
new folder or setting. The website restarts; each worker moves to the new code once its trader has no open position.

**From 0.4.7 (or 0.4.6, 0.4.5, 0.4.4, 0.4.3, 0.4.2) to 0.4.8.** The usual update above, no `--force` needed: no new
folder or setting. The website restarts; each worker moves to the new code once its trader has no open position.

**From 0.4.6 (or 0.4.5, 0.4.4, 0.4.3, 0.4.2) to 0.4.7.** The usual update above, no `--force` needed: no new folder
or setting. The website restarts; each worker moves to the new code once its trader has no open position.

**From 0.4.5 (or 0.4.4, 0.4.3, 0.4.2) to 0.4.6.** The usual update above, no `--force` needed: no new folder or
setting. The website restarts; each worker moves to the new code once its trader has no open position.

**From 0.4.4 (or 0.4.3, 0.4.2) to 0.4.5.** The usual update above, no `--force` needed: no new folder or setting.
The website restarts; each worker moves to the new code once its trader has no open position.

**From 0.4.3 (or 0.4.2) to 0.4.4.** The usual update above, no `--force` needed: no new folder or setting. The
website restarts; each worker moves to the new code once its trader has no open position.

**From 0.4.2 to 0.4.3.** The usual update above, no `--force` needed. The website restarts; each worker moves to
the new code once its trader has no open position. Then run the isolation check above.

**From 0.4.1 to 0.4.2.** The usual update above: only the website changes, no `--force` needed.

**From 0.4.0 to 0.4.1.** 0.4.1 gives the supervisor one more capability (D83), which replaces its container once;
the update script of 0.4.0 does not see that change. Update at a moment when no trader has an open position:

```bash
/opt/blackbox/src/docker/update.sh v0.4.1 --force
```

**From 0.3.2 to 0.4.0.** The update script of 0.3.2 does not know releases. Move the code by hand and run the new
script, at a moment when no trader has an open position: the supervisor's container is replaced once, so every
worker restarts this one time.

```bash
cd /opt/blackbox/src && git fetch --tags origin && git checkout --detach v0.4.0   # as the owner of the folder
/opt/blackbox/src/docker/update.sh v0.4.0 --force
```

**From 0.3.1 or earlier** the update script of that release needs root. The first update to a release with this
script is done by hand, then `update.sh` works as above:

```bash
cd /opt/blackbox/src && git fetch --tags origin && git checkout --detach v0.3.2   # as the owner of the folder
sudo /opt/blackbox/src/docker/setup.sh                                             # root, once
```

## 6. Files

| Path on the server | What |
|---|---|
| `/etc/blackbox/site.env` | the website's address and the mail service. Root writes, the group `docker` reads |
| `/etc/blackbox/keys.env` | `BLACKBOX_KEYS`: which keys traders may connect. Root writes, the group `docker` reads |
| `/etc/blackbox/blackbox.env` | the recorder's key and Telegram (optional). Root writes, the group `docker` reads |
| `/etc/blackbox/alerts.toml` | the recorder's rules |
| `/etc/blackbox/supervisor.key` | the supervisor's private key: opens every stored key. **Never in a backup** |
| `/etc/blackbox/supervisor.pub` | the public key the website seals keys with |
| `/var/lib/blackbox/` | recorded days, and `site/` with `app.db` (accounts) and `secret.key` |
| `/var/lib/blackbox-keys/` | traders' sealed keys. Not in backups |
| `/var/lib/blackbox/traders/<id>/` | each trader's recording, written by that trader's worker (D73) under the trader's own user, id 300000 + `<id>` (D81); the website only reads it |
| `/var/lib/blackbox/inputs/<id>/` | what each trader did on the website, waiting for the worker (D75); the website's user and the trader's group |
| `/opt/blackbox/src/docker/.env` | the domain, the port behind a web server, which compose files and parts run, the setup level. Written by `setup.sh` |

`setup.sh` never replaces an existing key pair. If `supervisor.key` is lost, delete `/var/lib/blackbox-keys/*.sealed`
and the pair, run `setup.sh`: every trader connects the key again. `app.db` and `secret.key` belong together: with
another `secret.key` the website does not start and says so.

Logs stay in Docker (`docker compose logs`), rotated by Docker's `local` driver; Caddy keeps no access log.

## 7. Trouble

| Sign | Cause | Fix |
|---|---|---|
| `setup.sh`: `Docker with the compose plugin is needed` | no Docker, or the old `docker-compose` only | Install Docker Engine with the compose plugin |
| `site` is `exited (0)`, log `Config error: ...` | a wrong value in `site.env` or `keys.env` | Fix it, run `setup.sh` |
| `supervisor` is `exited (0)`, log `Config error: ... private key` | `supervisor.key` missing or damaged | See section 6 |
| `recorder` is `exited (0)`, log `The firm refused the API key` | key revoked or expired | New read-only key in `blackbox.env`, run `setup.sh` |
| `setup.sh`: `Ports 80/443 are in use by another program` | another web server (nginx, Apache) already serves this host | Keep it in front: `--behind-proxy PORT` (section 3). The program holding the port is printed below the message |
| `setup.sh`: `Port N is in use by another program` | `--behind-proxy` with a port another program holds | Another port |
| `site` log: `SSL` or `STARTTLS extension not supported by server` when mail is sent | the mail service has no encryption | `BLACKBOX_SMTP_SECURITY=none` if it is on this server (section 3) |
| nginx: `502 Bad Gateway` | `site` not running, or another port in nginx than in `--behind-proxy` | `docker compose ps`; the same port in both |
| `docker compose`: `failed to load /etc/blackbox/site.env: permission denied` | settings from a release before 0.3.2, or the user is not in the group `docker` | `sudo setup.sh` once; `sudo usermod -aG docker NAME`, then log in again |
| `update.sh`: `this release needs setup that only root can do` | the release adds a folder or a setting | `sudo /opt/blackbox/src/docker/setup.sh` |
| `update.sh`: `this user cannot run Docker` | the user is not in the group `docker` | `sudo usermod -aG docker NAME`, then log in again; or run it with sudo |
| `update.sh`: `Your local changes ... would be overwritten` | `compose.yaml` or `Caddyfile` edited on the server | `cd /opt/blackbox/src && git checkout docker/`, then the options of `setup.sh` |
| Caddy log: `obtaining certificate` errors | DNS not pointing here yet, or port 80 closed | Fix DNS or the firewall; Caddy tries again |
| `Pool overlaps with other one on this address space` | the network `172.30.77.0/24` is taken on this server | Change the subnet and the three addresses in `docker/compose.yaml` (and `FORWARDED_ALLOW_IPS`) |
| Website: "The recording service does not answer" | `supervisor` stopped | `docker compose ps`, its log, `setup.sh` |
| `supervisor` log: `trader N: the firm refused the key; recording stopped` | the key was revoked or has expired | The trader disconnects it and connects a new one |
| Mail: "the disk is nearly full, no new keys" | less free space than `BLACKBOX_DISK_STOP_GB` (5 GB) on the disk of `/var/lib/blackbox` | `df -h /var/lib/blackbox`; make room, for example old images: `docker image prune`. New keys are taken again at once |
| Website: "This server takes no more keys for now" | `BLACKBOX_WORKERS_MAX` keys are stored (`keys.env`, see [server.md](server.md), section 10) | Raise it if the server has the memory, run `setup.sh` |

## 8. Remove

```bash
cd /opt/blackbox/src/docker
sudo docker compose --profile caddy --profile recorder down --volumes --rmi all
sudo rm -r /etc/blackbox /var/lib/blackbox-keys   # settings and traders' sealed keys
sudo rm -r /var/lib/blackbox                      # accounts and recorded days: copy them first if needed
sudo rm -r /opt/blackbox
```
