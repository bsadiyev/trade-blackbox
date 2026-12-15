#!/bin/sh
# The supervisor's container (D82). It runs the release named in /releases/current, which the service `release`
# installs at every `docker compose up`; this script itself changes rarely, because a change to it restarts every
# worker. Two uses:
#   blackbox-keeper [supervisor options]   the supervisor (the container's command)
#   blackbox-keeper ctl '<json>'           one request to the supervisor's control socket, from `docker compose exec`
#                                          (docker/update.sh); the answer is printed as one JSON line
# A wrong setting (exit 2) ends the container with 0, so `on-failure` does not start it again in a loop.
set -u
CONTROL=/run/blackbox-ctl/control.sock

if [ "${1:-}" = ctl ]; then
    exec python -c '
import json, socket, sys
s = socket.socket(socket.AF_UNIX)
s.settimeout(120)
s.connect(sys.argv[1])
s.sendall(sys.argv[2].encode() + b"\n")
print(s.makefile("rb").readline().decode().strip())
' "$CONTROL" "${2:-}"
fi

n=0
name="$(cat /releases/current 2>/dev/null || true)"
while { [ -z "$name" ] || [ ! -d "/releases/$name" ]; } && [ "$n" -lt 120 ]; do
    sleep 1  # the first `up`: the service release installs it alongside
    n=$((n + 1))
    name="$(cat /releases/current 2>/dev/null || true)"
done
if [ -z "$name" ] || [ ! -d "/releases/$name" ]; then
    echo "no release in /releases: the service release did not run (docker compose up -d)" >&2
    exit 1
fi
export PYTHONPATH="/releases/$name"
export BLACKBOX_RELEASES=/releases
python -m blackbox supervisor --control "$CONTROL" "$@" &
child=$!
trap 'kill -TERM "$child" 2>/dev/null' TERM INT
while :; do
    wait "$child"
    code=$?
    kill -0 "$child" 2>/dev/null || break  # still running: the wait was cut short by the signal
done
if [ "$code" = 2 ]; then
    echo "stopped (exit 2): fix the setting, then: docker compose up -d" >&2
    exit 0
fi
exit "$code"
