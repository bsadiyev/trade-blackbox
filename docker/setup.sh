#!/usr/bin/env bash
# Set up or repair Trade Blackbox in Docker (D71), on a server with Docker Engine and the compose plugin.
# Run as root from the cloned repository:
#   sudo /opt/blackbox/src/docker/setup.sh --domain blackbox.example.com
#   sudo /opt/blackbox/src/docker/setup.sh --domain blackbox.example.com --behind-proxy 8770
# It writes the settings to /etc/blackbox, creates the supervisor's key pair, builds the image and starts the
# website, the supervisor and Caddy; the recorder of stage H2 too once FP_API_KEY is set in blackbox.env.
# --behind-proxy PORT: the server's own web server (nginx) keeps ports 80 and 443 and passes the website on to
# 127.0.0.1:PORT; Caddy does not run (D72). --behind-proxy off goes back to Caddy. Both are kept for later runs.
# Safe to run again: it keeps the settings, the key pair, the accounts, the sealed keys and the recorded days.
# The settings are readable by the group docker, whose members already control the server through Docker: they run
# docker compose and docker/update.sh without root (D80). Only this script needs root.
set -euo pipefail

# What this script sets up, as a number: docker/update.sh stops and asks for this script when a release raises it.
SETUP_LEVEL=2

SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
ETC=/etc/blackbox
DATA=/var/lib/blackbox
KEYS=/var/lib/blackbox-keys
DOTENV="$SRC/docker/.env"
DOMAIN=""
PROXY_PORT=""

while [[ $# -gt 0 ]]; do
    case "$1" in
        --domain) DOMAIN="$2"; shift 2 ;;
        --behind-proxy) PROXY_PORT="$2"; shift 2 ;;
        *) echo "unknown option: $1" >&2; exit 2 ;;
    esac
done

[[ $EUID -eq 0 ]] || { echo "run it with sudo" >&2; exit 1; }
docker compose version >/dev/null 2>&1 || { echo "Docker with the compose plugin is needed (docs/docker.md)" >&2; exit 1; }
if [[ -z "$DOMAIN" && -e "$DOTENV" ]]; then
    DOMAIN="$(sed -n 's/^BLACKBOX_DOMAIN=//p' "$DOTENV")"
fi
if [[ -z "$PROXY_PORT" && -e "$DOTENV" ]]; then
    PROXY_PORT="$(sed -n 's/^BLACKBOX_PROXY_PORT=//p' "$DOTENV")"
fi
[[ "$PROXY_PORT" == off ]] && PROXY_PORT=""
if [[ -n "$PROXY_PORT" ]] && ! [[ "$PROXY_PORT" =~ ^[0-9]+$ && "$PROXY_PORT" -ge 1024 && "$PROXY_PORT" -le 65535 ]]; then
    echo "--behind-proxy: a port number from 1024 to 65535, or off" >&2; exit 2
fi
[[ -n "$DOMAIN" ]] || { echo "the first run needs --domain NAME" >&2; exit 2; }
if ! [[ "$DOMAIN" =~ ^[A-Za-z0-9]([A-Za-z0-9.-]*[A-Za-z0-9])?$ ]]; then
    echo "--domain: a host name such as blackbox.example.com, without https:// or a path" >&2; exit 2
fi
# docker/.env, written below, says which files and profiles: plain `docker compose` in docker/ then does the same.
compose() { (cd "$SRC/docker" && docker compose "$@"); }

echo "== folders and settings"
# 10001 = blackbox, 10002 = blackbox-keys inside the image (docker/Dockerfile). A login of the host with one of these
# numbers could read what they own here, the supervisor's private key included.
for id in 10001 10002; do
    if who=$(getent passwd "$id"); then
        echo "!! the host has a user with id $id (${who%%:*}): it could read the files of the containers" >&2
    fi
done
# 300000-399999: each trader's worker runs under one of these numbers (D81); a login among them could read a trader
taken="$(getent passwd | awk -F: '$3 >= 300000 && $3 < 400000 && n < 3 { printf "%s ", $1; n++ }' || true)"
[[ -z "$taken" ]] || echo "!! the host has users with ids for workers (300000-399999): $taken" >&2
# the group that may run Docker reads the settings, so `docker compose` works without root (D80)
OPS=root
if getent group docker >/dev/null; then OPS=docker; fi
install -d -o root -g "$OPS" -m 0750 "$ETC"
install -d -o 10001 -g 10001 -m 0750 "$DATA"
install -d -o 10002 -g 10001 -m 0700 "$KEYS"
# one folder per trader, written by its worker (D73) under the trader's own user (D81): others pass, never list
install -d -o 10002 -g 10001 -m 2751 "$DATA/traders"
install -d -o 10001 -g 10001 -m 2771 "$DATA/inputs"  # what traders do on the website, for their workers (D75)
new_secret_file() {  # name, example: created once from the example; root writes, the group docker reads
    if [[ ! -e "$ETC/$1" ]]; then
        sed "s/__DOMAIN__/$DOMAIN/" "$2" > "$ETC/$1"
        echo "   $ETC/$1 created"
    fi
    chown root:"$OPS" "$ETC/$1"
    chmod 0640 "$ETC/$1"
}
new_secret_file site.env "$SRC/server/site.env.example"
new_secret_file keys.env "$SRC/server/keys.env.example"
new_secret_file blackbox.env "$SRC/server/blackbox.env.example"
if [[ ! -e "$ETC/alerts.toml" ]]; then
    install -m 0640 "$SRC/alerts.example.toml" "$ETC/alerts.toml"
    echo "   $ETC/alerts.toml created from alerts.example.toml"
fi
chown root:10001 "$ETC/alerts.toml"
chmod 0640 "$ETC/alerts.toml"
profiles=()
if [[ -z "$PROXY_PORT" ]]; then profiles+=(caddy); fi
if grep -Eq '^FP_API_KEY=.+' "$ETC/blackbox.env"; then profiles+=(recorder); fi
{
    printf '# written by docker/setup.sh; change it by running setup.sh again\n'
    printf 'BLACKBOX_SETUP_LEVEL=%s\n' "$SETUP_LEVEL"
    printf 'BLACKBOX_DOMAIN=%s\n' "$DOMAIN"
    if [[ -n "$PROXY_PORT" ]]; then
        printf 'BLACKBOX_PROXY_PORT=%s\n' "$PROXY_PORT"
        printf 'COMPOSE_FILE=compose.yaml:compose.proxy.yaml\n'
    else
        printf 'COMPOSE_FILE=compose.yaml\n'
    fi
    printf 'COMPOSE_PROFILES=%s\n' "$(IFS=,; echo "${profiles[*]:-}")"
} > "$DOTENV"

echo "== image"
compose build --pull

echo "== supervisor key pair"
if [[ ! -e "$ETC/supervisor.key" ]]; then
    docker run --rm --network none --user 0:0 -v "$ETC:/out" trade-blackbox:local \
        blackbox supervisor --keygen /out
    echo "   new key pair in $ETC. Losing supervisor.key means every trader pastes the key again;"
    echo "   it is never in the backups, by design"
fi
chown 10002:root "$ETC/supervisor.key"  # read by the supervisor's container only
chmod 0400 "$ETC/supervisor.key"
chown root:root "$ETC/supervisor.pub"
chmod 0644 "$ETC/supervisor.pub"

echo "== start"
# Caddy needs ports 80 and 443 of the host, the website behind a proxy its own port. Say so plainly if another
# program holds them, before Docker fails with a bare "address already in use".
if [[ -n "$PROXY_PORT" ]]; then
    ours=$(compose ps -q site 2>/dev/null || true); filter="( sport = :$PROXY_PORT )"
    want="Port $PROXY_PORT is in use by another program; choose another --behind-proxy port"
else
    ours=$(compose ps -q caddy 2>/dev/null || true); filter="( sport = :80 or sport = :443 )"
    want="Ports 80/443 are in use by another program; stop it or move it, or use --behind-proxy PORT"
fi
if [[ -z "$ours" ]] && command -v ss >/dev/null; then
    busy=$(ss -Hltnp "$filter" || true)
    if [[ -n "$busy" ]]; then
        echo "$want, then run setup.sh again:" >&2
        echo "$busy" >&2
        exit 1
    fi
fi
if [[ -n "$PROXY_PORT" ]]; then
    compose --profile caddy rm -sf caddy >/dev/null 2>&1 || true  # from an earlier run without --behind-proxy
fi
compose up -d --remove-orphans
# the new code as the current release; a supervisor that stayed up moves to it, its workers when flat (D82)
compose run --rm --no-deps release
compose exec -T supervisor blackbox-keeper ctl '{"op": "upgrade"}' 2>/dev/null || true
compose ps
if ! grep -Eq '^BLACKBOX_SMTP_HOST=.+' "$ETC/site.env"; then
    echo "   no mail service yet: sudo nano $ETC/site.env, then run this script again"
fi
if [[ " ${profiles[*]:-} " != *" recorder "* ]]; then
    echo "   recorder not started: FP_API_KEY is empty in $ETC/blackbox.env (not needed for the website)"
fi
if [[ -n "$PROXY_PORT" ]]; then
    echo "   the website answers on 127.0.0.1:$PROXY_PORT: pass https://$DOMAIN on to it (docs/docker.md, section 3)"
fi
if [[ "$OPS" == root ]]; then
    echo "   no group docker on this server: docker/update.sh and docker compose need sudo"
fi
echo "== done: https://$DOMAIN ; logs: cd $SRC/docker && docker compose logs -f"
