#!/usr/bin/env bash
# Update Trade Blackbox in Docker (D71, D80) to a release tag or a commit. Run it as a member of the group docker,
# without sudo:
#   /opt/blackbox/src/docker/update.sh v0.3.2
# git runs as the owner of the code folder, so nothing in it becomes root's. When the release needs setup that only
# root can do (a new folder or setting), it stops before restarting anything and says to run docker/setup.sh with
# sudo. When the recorder runs, it waits for no open trade: a restart during a trade flags that trade. --force
# restarts anyway. Going back is the same command with the earlier tag.
# Written for old servers: no `git -C`, no bash 4.4 features.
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
docker info >/dev/null 2>&1 || { echo "this user cannot run Docker: add it to the group docker, or use sudo" >&2; exit 1; }
[[ -e "$SRC/docker/.env" ]] || { echo "not set up yet: run sudo $SRC/docker/setup.sh --domain NAME first" >&2; exit 1; }
compose() { (cd "$SRC/docker" && docker compose "$@"); }  # files and profiles from docker/.env
OWNER="$(stat -c %U "$SRC")"
if [[ $EUID -ne 0 && "$OWNER" != "$(id -un)" ]]; then
    echo "the code folder belongs to $OWNER: run it as $OWNER, or once: sudo chown -R $(id -un) $SRC" >&2
    exit 1
fi
code_git() {  # the code folder's git, run as its owner
    if [[ $EUID -eq 0 && "$OWNER" != root ]]; then
        (cd "$SRC" && sudo -u "$OWNER" git "$@")
    else
        (cd "$SRC" && git "$@")
    fi
}
level() {  # the setup level a file names, 1 when it names none (releases before D80)
    local found
    found="$(sed -n "s/^$1=//p" "$2" 2>/dev/null | head -n 1 || true)"
    if [[ "$found" =~ ^[0-9]+$ ]]; then echo "$found"; else echo 1; fi
}

if [[ $FORCE -eq 0 ]] && [[ -n "$(compose ps --status running -q recorder 2>/dev/null)" ]]; then
    state="$(compose exec -T recorder blackbox status)"
    if ! grep -qx 'open trades: 0' <<<"$state"; then
        echo "$state"
        echo "a trade is open: update when it is closed, or add --force (that trade is then flagged)" >&2
        exit 1
    fi
fi

taken="$(getent passwd | awk -F: '$3 >= 300000 && $3 < 400000 && n < 3 { printf "%s ", $1; n++ }' || true)"
[[ -z "$taken" ]] || echo "!! the host has users with ids for workers (300000-399999): $taken" >&2

code_git fetch --quiet --tags origin
code_git -c advice.detachedHead=false checkout --quiet --detach "$REF"
echo "== code at $(code_git describe --tags --always)"

have="$(level BLACKBOX_SETUP_LEVEL "$SRC/docker/.env")"
need="$(level SETUP_LEVEL "$SRC/docker/setup.sh")"
if [[ "$need" -gt "$have" ]]; then
    echo "this release needs setup that only root can do (setup level $have -> $need). Nothing was restarted." >&2
    echo "Ask for: sudo $SRC/docker/setup.sh   (it builds and restarts too)" >&2
    exit 3
fi

echo "== image"
compose build --pull
echo "== start"
compose up -d --remove-orphans
compose ps
docker image prune -f >/dev/null
