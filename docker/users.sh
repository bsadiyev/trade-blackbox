#!/usr/bin/env bash
# The accounts of the website in Docker (D112): `blackbox users` in the site's container. Run it as a member of the
# group docker, without sudo:
#   /opt/blackbox/src/docker/users.sh list
#   /opt/blackbox/src/docker/users.sh feedback         (the latest messages of the traders)
#   /opt/blackbox/src/docker/users.sh invite-only on   (off; alone: the state)
#   /opt/blackbox/src/docker/users.sh invite 7         (uninvite 7)
#   /opt/blackbox/src/docker/users.sh admit 2          (the first two of the waiting list)
#   /opt/blackbox/src/docker/users.sh block 7          (unblock 7)
#   /opt/blackbox/src/docker/users.sh delete 7 trader@example.com
# delete removes the account and its key, then asks the supervisor's control socket to erase the trader's folders:
# only that socket erases, the website cannot. Written for old servers: no bash 4.4 features.
set -euo pipefail

SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
[[ $# -ge 1 ]] || { echo "usage: users.sh list | feedback [N] | invite-only [on|off] | invite ID | uninvite ID | admit [N] | block ID | unblock ID | delete ID EMAIL" >&2; exit 2; }
docker info >/dev/null 2>&1 || { echo "this user cannot run Docker: add it to the group docker, or use sudo" >&2; exit 1; }
compose() { (cd "$SRC/docker" && docker compose "$@"); }

if [[ "$1" != delete ]]; then
    compose exec -T site blackbox users "$@"
    exit $?
fi
[[ $# -eq 3 && "$2" =~ ^[0-9]+$ ]] || { echo "usage: users.sh delete ID EMAIL" >&2; exit 2; }
compose exec -T site blackbox users delete "$2" "$3" | grep -v '^Now erase its folders' || exit 1
answer="$(compose exec -T supervisor blackbox-keeper ctl "{\"op\": \"erase\", \"uid\": $2}" || true)"
if grep -q '"ok": true' <<<"$answer"; then
    echo "folders of trader $2 erased: $answer"
else
    echo "the account is deleted, but its folders are not erased yet: $answer" >&2
    echo "run again: cd $SRC/docker && docker compose exec -T supervisor blackbox-keeper ctl '{\"op\": \"erase\", \"uid\": $2}'" >&2
    exit 1
fi
