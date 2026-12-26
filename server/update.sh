#!/usr/bin/env bash
# Update Trade Blackbox on the server to a release tag or a commit (stage H2, D64; the website: D69):
#   sudo /opt/blackbox/src/server/update.sh v0.2.7
# It waits for no open trade: a restart during a trade flags that trade. --force restarts anyway.
# Going back is the same command with the earlier tag.
set -euo pipefail

APP=/opt/blackbox
REF=""
FORCE=0
for arg in "$@"; do
    case "$arg" in
        --force) FORCE=1 ;;
        -*) echo "unknown option: $arg" >&2; exit 2 ;;
        *) REF="$arg" ;;
    esac
done
[[ -n "$REF" ]] || { echo "usage: update.sh <tag or commit> [--force]" >&2; exit 2; }
[[ $EUID -eq 0 ]] || { echo "run it with sudo" >&2; exit 1; }

state() { FP_DATA_DIR=/var/lib/blackbox "$APP/venv/bin/blackbox" status; }

if [[ $FORCE -eq 0 ]] && systemctl is-active --quiet blackbox.service; then
    if ! state | grep -qx 'open trades: 0'; then
        state
        echo "a trade is open: update when it is closed, or add --force (that trade is then flagged)" >&2
        exit 1
    fi
fi

# the traders of the website: install.sh restarts the supervisor, and with it their recording
if [[ $FORCE -eq 0 ]] && systemctl is-active --quiet blackbox-supervisor.service; then
    for folder in /var/lib/blackbox/traders/*/; do
        [[ -d "$folder" ]] || continue
        if ! FP_DATA_DIR="$folder" "$APP/venv/bin/blackbox" status | grep -qx 'open trades: 0'; then
            echo "trader $(basename "$folder") has an open trade: update when it is closed, or add --force" >&2
            echo "(that trade is then flagged)" >&2
            exit 1
        fi
    done
fi

(cd "$APP/src" && git fetch --quiet origin)
(cd "$APP/src" && git fetch --quiet --tags origin)  # twice: before git 1.9, --tags alone fetches only the tags
(cd "$APP/src" && git -c advice.detachedHead=false checkout --quiet --detach "$REF")
echo "== code at $(cd "$APP/src" && git describe --tags --always)"
"$APP/src/server/install.sh"  # restarts the website too, when it is installed
systemctl --no-pager --lines=15 status blackbox.service || true
if [[ -e /etc/systemd/system/blackbox-site.service ]]; then
    systemctl --no-pager --lines=5 status blackbox-site.service blackbox-supervisor.service || true
fi
