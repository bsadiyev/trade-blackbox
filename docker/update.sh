#!/usr/bin/env bash
# Update Trade Blackbox in Docker (D71, D80) to a release tag or a commit. Run it as a member of the group docker,
# without sudo:
#   /opt/blackbox/src/docker/update.sh v0.3.2
# git runs as the owner of the code folder, so nothing in it becomes root's. When the release needs setup that only
# root can do (a new folder or setting), it stops before restarting anything and says to run docker/setup.sh with
# sudo. When the recorder runs, it waits for no open trade: a restart during a trade flags that trade. --force
# restarts anyway. Going back is the same command with the earlier tag.
# The supervisor's container stays up (D82): the new code becomes the current release, the supervisor moves to it in
# place, and each trader's worker moves when that trader has no open position, all of them by midnight in New York.
# --now moves every worker at once (an urgent fix: a trade open over the move is flagged). Only a change to the
# supervisor's own container restarts all workers; then it waits, like the recorder, unless --force or --now.
# Written for old servers: no `git -C`, no bash 4.4 features. The whole script is read before it runs, so the
# checkout below cannot change it under the running shell.
set -euo pipefail
main() {

SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
REF=""
FORCE=0
NOW=0
for arg in "$@"; do
    case "$arg" in
        --force) FORCE=1 ;;
        --now) NOW=1 ;;
        -*) echo "unknown option: $arg" >&2; exit 2 ;;
        *) REF="$arg" ;;
    esac
done
[[ -n "$REF" ]] || { echo "usage: update.sh <tag or commit> [--now] [--force]" >&2; exit 2; }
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

# the supervisor's settings before the code moves, to see whether the new ones replace its container (D83)
conf_old="$(compose config --hash supervisor 2>/dev/null | awk '{ print $2 }' || true)"
# twice: before version 1.9, --tags alone fetches nothing but the tags
code_git fetch --quiet origin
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
# the supervisor's container is replaced when its image or its settings in compose.yaml change (D83)
running="$(compose ps -q supervisor 2>/dev/null || true)"
replaced=0
if [[ -n "$running" ]]; then
    keeper_old="$(docker inspect -f '{{.Image}}' "$running" 2>/dev/null || true)"
    keeper_new="$(docker image inspect -f '{{.Id}}' trade-blackbox-keeper:local 2>/dev/null || true)"
    conf_new="$(compose config --hash supervisor 2>/dev/null | awk '{ print $2 }' || true)"
    [[ "$keeper_old" == "$keeper_new" ]] || replaced=1
    [[ -z "$conf_old" || -z "$conf_new" || "$conf_old" == "$conf_new" ]] || replaced=1
fi
if [[ $replaced -eq 1 ]]; then
    # the supervisor's own container changes: every worker restarts once
    state="$(ctl '{"op": "state"}' || true)"
    if [[ $FORCE -eq 0 && $NOW -eq 0 ]] && ! grep -q '"open": 0, "unknown": 0' <<<"$state"; then
        [[ -n "$state" ]] || state="(the running supervisor cannot be asked: a version before 0.4.0)"
        echo "$state"
        echo "this release restarts the supervisor's container, and with it every worker; a trader has an open" >&2
        echo "position (or one not known yet). Update when none has, or add --force (open trades are flagged)" >&2
        exit 1
    fi
    echo "   the supervisor's container is replaced: every worker restarts"
fi
echo "== start"
compose up -d --remove-orphans
compose run --rm --no-deps release  # the new code is the current release, whatever `up` did with it
if [[ -n "$running" ]]; then
    echo "== move to the new release"
    # a container just replaced may have started with the release before: it is told too, once it answers
    request='{"op": "upgrade"}'
    if [[ $NOW -eq 1 ]]; then request='{"op": "upgrade", "now": true}'; fi
    tries=1
    if [[ $replaced -eq 1 ]]; then tries=30; fi
    answer=""
    while [[ $tries -gt 0 ]]; do
        answer="$(ctl "$request" 2>/dev/null || true)"
        if grep -q '"ok": true' <<<"$answer"; then break; fi
        tries=$((tries - 1))
        if [[ $tries -gt 0 ]]; then sleep 2; fi
    done
    echo "   $answer"
    grep -q '"ok": true' <<<"$answer" || { echo "the supervisor did not take the release" >&2; exit 1; }
fi
compose ps
docker image prune -f >/dev/null
}

ctl() {  # one request to the supervisor's control socket (D82)
    (cd "$SRC/docker" && docker compose exec -T supervisor blackbox-keeper ctl "$1")
}

main "$@"
