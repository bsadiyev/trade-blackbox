#!/usr/bin/env bash
# Install or repair Trade Blackbox on an Ubuntu server (stage H2, D64). Run as root from the cloned repository:
#   sudo /opt/blackbox/src/server/install.sh [--owner LOGIN]
# Safe to run again: it keeps the settings, the key and the recorded days.
set -euo pipefail

SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
APP=/opt/blackbox
ETC=/etc/blackbox
DATA=/var/lib/blackbox
OWNER=""

while [[ $# -gt 0 ]]; do
    case "$1" in
        --owner) OWNER="$2"; shift 2 ;;
        *) echo "unknown option: $1" >&2; exit 2 ;;
    esac
done

[[ $EUID -eq 0 ]] || { echo "run it with sudo" >&2; exit 1; }
[[ "$SRC" == "$APP/src" ]] || { echo "clone the repository to $APP/src first (docs/server.md)" >&2; exit 1; }

python3 -c 'import sys; sys.exit(sys.version_info < (3, 12))' \
    || { echo "Python 3.12 or newer is needed (Ubuntu 24.04 has it)" >&2; exit 1; }
if ! python3 -c 'import venv, ensurepip' 2>/dev/null; then
    apt-get update -qq && apt-get install -y python3-venv
fi

echo "== user and folders"
id blackbox >/dev/null 2>&1 \
    || useradd --system --home-dir "$DATA" --no-create-home --shell /usr/sbin/nologin blackbox
install -d -o blackbox -g blackbox -m 0750 "$DATA"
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
"$APP/venv/bin/pip" install --quiet --upgrade pip
"$APP/venv/bin/pip" install --quiet "$SRC/python"
"$APP/venv/bin/blackbox" self-test

echo "== service"
install -o root -g root -m 0644 "$SRC/server/blackbox.service" /etc/systemd/system/blackbox.service
systemctl daemon-reload
systemctl enable blackbox.service >/dev/null

if [[ "$(timedatectl show -p NTPSynchronized --value 2>/dev/null || true)" != "yes" ]]; then
    echo "!! the clock is not synchronized: days are closed at midnight by this clock (timedatectl)"
fi

if grep -Eq '^FP_API_KEY=.+' "$ETC/blackbox.env"; then
    systemctl restart blackbox.service
    echo "== started; follow it with: journalctl -u blackbox -f"
else
    echo "== installed. Next: sudo nano $ETC/blackbox.env, then sudo systemctl start blackbox"
fi
