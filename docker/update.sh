#!/usr/bin/env bash
# Update Trade Blackbox in Docker (D71) to a release tag or a commit:
#   sudo /opt/blackbox/src/docker/update.sh v0.2.7
# When the recorder runs, it waits for no open trade: a restart during a trade flags that trade. --force restarts
# anyway. Going back is the same command with the earlier tag.
set -euo pipefail

SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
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
compose() { (cd "$SRC/docker" && docker compose "$@"); }  # files and profiles from docker/.env

if [[ $FORCE -eq 0 ]] && [[ -n "$(compose ps --status running -q recorder 2>/dev/null)" ]]; then
    state="$(compose exec -T recorder blackbox status)"
    if ! grep -qx 'open trades: 0' <<<"$state"; then
        echo "$state"
        echo "a trade is open: update when it is closed, or add --force (that trade is then flagged)" >&2
        exit 1
    fi
fi

(cd "$SRC" && git fetch --quiet --tags origin)
(cd "$SRC" && git -c advice.detachedHead=false checkout --quiet --detach "$REF")
echo "== code at $(cd "$SRC" && git describe --tags --always)"
"$SRC/docker/setup.sh"  # builds the image again and restarts what changed
docker image prune -f >/dev/null
