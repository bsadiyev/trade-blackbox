#!/bin/sh
# Runs one program of Trade Blackbox in its container (D71).
# - `recorder` runs `blackbox record --unattended` with the markets of BLACKBOX_RECORD_ARGS.
# - `release` copies this image's code into /releases and makes it current (D82).
# - A wrong setting (exit 2) or a key the firm refused (exit 3) ends the container with 0, so the restart policy
#   `on-failure` does not start it again in a loop, as RestartPreventExitStatus does in the systemd units.
# - SIGTERM from `docker stop` goes on to the program, which closes its log as on Ctrl+C.
set -u

case "${1:-}" in
    recorder)
        # word splitting on purpose: "--market a --market b"
        # shellcheck disable=SC2086
        set -- blackbox record --unattended --config /config/alerts.toml ${BLACKBOX_RECORD_ARGS:-}
        ;;
    release)
        # this image's code into the volume of releases, as the current one (D82)
        set -- python /opt/release-tools/release.py install /opt/release /releases
        ;;
esac

"$@" &
child=$!
trap 'kill -TERM "$child" 2>/dev/null' TERM INT
while :; do
    wait "$child"
    code=$?
    kill -0 "$child" 2>/dev/null || break  # still running: the wait was cut short by the signal
done

case "$code" in
    2 | 3)
        echo "stopped (exit $code): fix the setting or the key, then: docker compose -f docker/compose.yaml up -d" >&2
        exit 0
        ;;
esac
exit "$code"
