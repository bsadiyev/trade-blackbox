#!/usr/bin/env bash
# Set up or repair Trade Blackbox in Docker (D71), on a server with Docker Engine and the compose plugin.
# Run as root from the cloned repository:
#   sudo /opt/blackbox/src/docker/setup.sh --domain blackbox.example.com
# It writes the settings to /etc/blackbox, creates the supervisor's key pair, builds the image and starts the
# website, the supervisor and Caddy; the recorder of stage H2 too once FP_API_KEY is set in blackbox.env.
# Safe to run again: it keeps the settings, the key pair, the accounts, the sealed keys and the recorded days.
set -euo pipefail

SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
ETC=/etc/blackbox
DATA=/var/lib/blackbox
KEYS=/var/lib/blackbox-keys
DOTENV="$SRC/docker/.env"
DOMAIN=""

while [[ $# -gt 0 ]]; do
    case "$1" in
        --domain) DOMAIN="$2"; shift 2 ;;
        *) echo "unknown option: $1" >&2; exit 2 ;;
    esac
done

[[ $EUID -eq 0 ]] || { echo "run it with sudo" >&2; exit 1; }
docker compose version >/dev/null 2>&1 || { echo "Docker with the compose plugin is needed (docs/docker.md)" >&2; exit 1; }
if [[ -z "$DOMAIN" && -e "$DOTENV" ]]; then
    DOMAIN="$(sed -n 's/^BLACKBOX_DOMAIN=//p' "$DOTENV")"
fi
[[ -n "$DOMAIN" ]] || { echo "the first run needs --domain NAME" >&2; exit 2; }
if ! [[ "$DOMAIN" =~ ^[A-Za-z0-9]([A-Za-z0-9.-]*[A-Za-z0-9])?$ ]]; then
    echo "--domain: a host name such as blackbox.example.com, without https:// or a path" >&2; exit 2
fi
compose() { docker compose -f "$SRC/docker/compose.yaml" "$@"; }

echo "== folders and settings"
# 10001 = blackbox, 10002 = blackbox-keys inside the image (docker/Dockerfile). A login of the host with one of these
# numbers could read what they own here, the supervisor's private key included.
for id in 10001 10002; do
    if who=$(getent passwd "$id"); then
        echo "!! the host has a user with id $id (${who%%:*}): it could read the files of the containers" >&2
    fi
done
install -d -o root -g root -m 0700 "$ETC"
install -d -o 10001 -g 10001 -m 0750 "$DATA"
install -d -o 10002 -g 10001 -m 0700 "$KEYS"
new_secret_file() {  # name, example: created once from the example, root only
    if [[ ! -e "$ETC/$1" ]]; then
        sed "s/__DOMAIN__/$DOMAIN/" "$2" > "$ETC/$1"
        echo "   $ETC/$1 created"
    fi
    chown root:root "$ETC/$1"
    chmod 0600 "$ETC/$1"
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
printf 'BLACKBOX_DOMAIN=%s\n' "$DOMAIN" > "$DOTENV"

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
# Caddy needs ports 80 and 443 of the host. Say so plainly if another program holds them.
if [[ -z "$(compose ps -q caddy 2>/dev/null)" ]] && command -v ss >/dev/null; then
    busy=$(ss -Hltnp '( sport = :80 or sport = :443 )' || true)
    if [[ -n "$busy" ]]; then
        echo "Ports 80/443 are in use by another program; stop it or move it, then run setup.sh again:" >&2
        echo "$busy" >&2
        exit 1
    fi
fi
profiles=()
if grep -Eq '^FP_API_KEY=.+' "$ETC/blackbox.env"; then
    profiles=(--profile recorder)
fi
compose "${profiles[@]}" up -d --remove-orphans
compose "${profiles[@]}" ps
if ! grep -Eq '^BLACKBOX_SMTP_HOST=.+' "$ETC/site.env"; then
    echo "   no mail service yet: sudo nano $ETC/site.env, then run this script again"
fi
if [[ ${#profiles[@]} -eq 0 ]]; then
    echo "   recorder not started: FP_API_KEY is empty in $ETC/blackbox.env (not needed for the website)"
fi
echo "== done: https://$DOMAIN ; logs: docker compose -f $SRC/docker/compose.yaml logs -f"
