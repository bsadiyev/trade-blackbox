#!/usr/bin/env bash
# Install or repair Trade Blackbox on an Ubuntu server (stage H2, D64; the website: stage H3 part D, D69;
# the supervisor of API keys: stage H4 part A, D70).
# Run as root from the cloned repository:
#   sudo /opt/blackbox/src/server/install.sh [--owner LOGIN] [--domain NAME]
# --domain installs the website too: the service blackbox-site and Caddy for HTTPS on that name.
# Safe to run again: it keeps the settings, the key, the accounts and the recorded days. Once the website is
# installed, running it again without --domain keeps it.
set -euo pipefail

SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
APP=/opt/blackbox
ETC=/etc/blackbox
DATA=/var/lib/blackbox
OWNER=""
DOMAIN=""

while [[ $# -gt 0 ]]; do
    case "$1" in
        --owner) OWNER="$2"; shift 2 ;;
        --domain) DOMAIN="$2"; shift 2 ;;
        *) echo "unknown option: $1" >&2; exit 2 ;;
    esac
done

[[ $EUID -eq 0 ]] || { echo "run it with sudo" >&2; exit 1; }
[[ "$SRC" == "$APP/src" ]] || { echo "clone the repository to $APP/src first (docs/server.md)" >&2; exit 1; }
if [[ -n "$DOMAIN" ]] && ! [[ "$DOMAIN" =~ ^[A-Za-z0-9]([A-Za-z0-9.-]*[A-Za-z0-9])?$ ]]; then
    echo "--domain: a host name such as blackbox.example.com, without https:// or a path" >&2; exit 2
fi
# Caddy needs ports 80 and 443. Say so before anything is installed if another program holds them: Caddy would
# refuse the new settings, and systemd would wait for its answer without end.
if [[ -n "$DOMAIN" ]] && command -v ss >/dev/null; then
    busy="$(ss -Hltnp '( sport = :80 or sport = :443 )' | grep -vF '"caddy"' || true)"
    if [[ -n "$busy" ]]; then
        echo "Ports 80/443 are in use by another program; stop it or move it, then run install.sh again:" >&2
        echo "$busy" >&2
        exit 1
    fi
fi
SITE=0
[[ -n "$DOMAIN" || -e "$ETC/site.env" ]] && SITE=1

python3 -c 'import sys; sys.exit(sys.version_info < (3, 12))' \
    || { echo "Python 3.12 or newer is needed (Ubuntu 24.04 has it)" >&2; exit 1; }
if ! python3 -c 'import venv, ensurepip' 2>/dev/null; then
    apt-get update -qq && apt-get install -y python3-venv
fi

echo "== user and folders"
id blackbox >/dev/null 2>&1 \
    || useradd --system --home-dir "$DATA" --no-create-home --shell /usr/sbin/nologin blackbox
install -d -o blackbox -g blackbox -m 0751 "$DATA"  # workers pass to their folders (D81)
install -d -o root -g blackbox -m 0750 "$ETC"
if [[ ! -e "$ETC/blackbox.env" ]]; then
    install -o root -g root -m 0600 "$SRC/server/blackbox.env.example" "$ETC/blackbox.env"
    echo "   $ETC/blackbox.env created: put the API key in it"
fi
chmod 0600 "$ETC/blackbox.env"
chown root:root "$ETC/blackbox.env"
if [[ ! -e "$ETC/alerts.toml" ]]; then
    install -o root -g blackbox -m 0640 "$SRC/alerts.example.toml" "$ETC/alerts.toml"
    echo "   $ETC/alerts.toml created from alerts.example.toml"
fi
if [[ -n "$OWNER" ]]; then
    usermod -aG blackbox "$OWNER"  # reads the recorded days and the settings, never the key
    echo "   $OWNER can read $DATA (from the next login)"
fi

echo "== program"
[[ -x "$APP/venv/bin/python" ]] || python3 -m venv "$APP/venv"
# the locked versions, each file checked against its hash (D106); the website's packages too
"$APP/venv/bin/pip" install --quiet --require-hashes -r "$SRC/python/requirements/setup.txt" \
    -r "$SRC/python/requirements/server.txt"
"$APP/venv/bin/pip" install --quiet --no-deps --no-build-isolation "$SRC/python"
"$APP/venv/bin/pip" check
"$APP/venv/bin/blackbox" self-test

echo "== service"
install -o root -g root -m 0644 "$SRC/server/blackbox.service" /etc/systemd/system/blackbox.service
systemctl daemon-reload
systemctl enable blackbox.service >/dev/null

if [[ "$(timedatectl show -p NTPSynchronized --value 2>/dev/null || true)" != "yes" ]]; then
    echo "!! the clock is not synchronized: days are closed at midnight by this clock (timedatectl)"
fi

if [[ $SITE -eq 1 ]]; then
    echo "== website"
    if [[ ! -e "$ETC/site.env" ]]; then
        sed "s/__DOMAIN__/$DOMAIN/" "$SRC/server/site.env.example" > "$ETC/site.env"
        echo "   $ETC/site.env created: put the mail service in it"
    fi
    chmod 0600 "$ETC/site.env"
    chown root:root "$ETC/site.env"
    install -d -o blackbox -g blackbox -m 0750 "$DATA/site"
    install -o root -g root -m 0644 "$SRC/server/blackbox-site.service" /etc/systemd/system/blackbox-site.service
    systemctl daemon-reload
    systemctl enable blackbox-site.service >/dev/null
    if [[ -n "$DOMAIN" ]]; then
        command -v caddy >/dev/null || { apt-get update -qq && apt-get install -y caddy; }
        marker="# Trade Blackbox: written by"
        if [[ ! -s /etc/caddy/Caddyfile ]] || head -n1 /etc/caddy/Caddyfile | grep -qF "$marker" \
            || grep -q '^:80 {' /etc/caddy/Caddyfile; then  # Ubuntu's own placeholder may be replaced
            sed "s/__DOMAIN__/$DOMAIN/" "$SRC/server/Caddyfile.template" > /etc/caddy/Caddyfile
            systemctl enable caddy.service >/dev/null
            # a reload that Caddy refuses may never end: wait a minute, then one restart, which fails plainly
            if ! timeout -k 5 60 systemctl reload-or-restart caddy.service \
                && ! timeout -k 5 60 systemctl restart caddy.service; then
                echo "!! Caddy did not start with /etc/caddy/Caddyfile. Its last messages:" >&2
                journalctl -u caddy --no-pager -n 20 >&2 || true
                exit 1
            fi
            echo "   Caddy serves https://$DOMAIN"
        else
            echo "!! /etc/caddy/Caddyfile was not written by this script: left as it is (see docs/server.md)"
        fi
    fi
    echo "== supervisor of API keys (D70)"
    id blackbox-keys >/dev/null 2>&1 || useradd --system --gid blackbox --home-dir /var/lib/blackbox-keys \
        --no-create-home --shell /usr/sbin/nologin blackbox-keys
    # one folder per trader, written by that trader's worker (D73) under the trader's own user (D81);
    # the website's group may read, other users pass but never list
    install -d -o blackbox-keys -g blackbox -m 2751 "$DATA/traders"
    # what traders do on the website, for their workers (D75): the website writes, the workers apply
    install -d -o blackbox -g blackbox -m 2771 "$DATA/inputs"
    taken="$(getent passwd | awk -F: '$3 >= 300000 && $3 < 400000 && n < 3 { printf "%s ", $1; n++ }' || true)"
    [[ -z "$taken" ]] || echo "!! the host has users with ids for workers (300000-399999): $taken" >&2
    if [[ ! -e "$ETC/keys.env" ]]; then
        install -o root -g root -m 0600 "$SRC/server/keys.env.example" "$ETC/keys.env"
        echo "   $ETC/keys.env created: connecting keys is off until BLACKBOX_KEYS is set in it"
    fi
    chmod 0600 "$ETC/keys.env"
    chown root:root "$ETC/keys.env"
    if [[ ! -e "$ETC/supervisor.key" ]]; then
        "$APP/venv/bin/blackbox" supervisor --keygen "$ETC"
        echo "   new key pair in $ETC. Losing supervisor.key means every trader pastes the key again;"
        echo "   it is never in the backups, by design"
    fi
    chown root:root "$ETC/supervisor.key" "$ETC/supervisor.pub"
    chmod 0600 "$ETC/supervisor.key"
    chmod 0644 "$ETC/supervisor.pub"
    install -o root -g root -m 0644 "$SRC/server/blackbox-supervisor.service" \
        /etc/systemd/system/blackbox-supervisor.service
    systemctl daemon-reload
    systemctl enable blackbox-supervisor.service >/dev/null
    systemctl restart blackbox-supervisor.service
    systemctl restart blackbox-site.service
    if grep -Eq '^BLACKBOX_SMTP_HOST=.+' "$ETC/site.env"; then
        echo "   website started"
    else
        echo "   website started without mail: sudo nano $ETC/site.env, then sudo systemctl restart blackbox-site"
    fi
fi

if grep -Eq '^FP_API_KEY=.+' "$ETC/blackbox.env"; then
    systemctl restart blackbox.service
    echo "== started; follow it with: journalctl -u blackbox -f"
else
    echo "== installed. Next: sudo nano $ETC/blackbox.env, then sudo systemctl start blackbox"
fi
