"""The Docker install (D71): what can be checked without Docker.

Building and running it is the CI job `docker`."""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
DOCKER = ROOT / "docker"


def text(name: str) -> str:
    return (DOCKER / name).read_text(encoding="utf-8")


@pytest.mark.parametrize("name", ["setup.sh", "update.sh", "entrypoint.sh"])
def test_scripts_have_unix_line_ends_and_run_as_programs(name):
    raw = (DOCKER / name).read_bytes()
    assert b"\r\n" not in raw
    assert raw.startswith(b"#!/usr/bin/env bash\n") or raw.startswith(b"#!/bin/sh\n")
    if name.endswith(".sh") and name != "entrypoint.sh":
        assert b"\nset -euo pipefail\n" in raw
    if shutil.which("git"):
        mode = subprocess.run(
            ["git", "ls-files", "-s", str(DOCKER / name)], capture_output=True, text=True
        ).stdout.split()
        assert not mode or mode[0] == "100755"


def test_compose_holds_no_secret_and_publishes_only_caddy():
    for name in ("compose.yaml", "compose.proxy.yaml"):
        for secret in ("FP_API_KEY", "SMTP_PASSWORD", "TG_BOT_TOKEN", "fp_test_", "fp_live_"):
            assert secret not in text(name)
    compose = text("compose.yaml")
    assert compose.count("ports:") == 1  # Caddy's 80 and 443 only
    assert '"80:80"' in compose and '"443:443"' in compose
    # Caddy does not run behind the server's own web server
    assert "\n  caddy:\n    profiles: [caddy]\n" in compose


def test_behind_a_proxy_the_website_is_published_to_this_server_only():
    proxy = text("compose.proxy.yaml")
    assert proxy.count("ports:") == 1
    assert '- "127.0.0.1:${BLACKBOX_PROXY_PORT:?' in proxy
    # the host's web server comes from the host's address on the network of the containers
    gateway = re.search(r"subnet: (\d+\.\d+\.\d+)\.0/24", text("compose.yaml")).group(1) + ".1"
    assert f"FORWARDED_ALLOW_IPS: {gateway}\n" in proxy
    assert f'"host.docker.internal:{gateway}"' in text("compose.yaml")


def test_setup_keeps_the_mode_in_the_compose_dotenv():
    setup = text("setup.sh")
    assert "--behind-proxy) PROXY_PORT=" in setup
    assert "COMPOSE_FILE=compose.yaml:compose.proxy.yaml" in setup
    assert "COMPOSE_PROFILES=" in setup
    assert 'compose() { (cd "$SRC/docker" && docker compose "$@"); }' in setup
    assert 'compose() { (cd "$SRC/docker" && docker compose "$@"); }' in text("update.sh")


def test_the_supervisor_gets_the_private_key_and_the_website_does_not():
    compose = text("compose.yaml")
    site = compose.split("\n  site:\n")[1].split("\n  supervisor:\n")[0]
    supervisor = compose.split("\n  supervisor:\n")[1].split("\n  recorder:\n")[0]
    assert "supervisor.key" not in site and "secrets:" not in site
    assert "/etc/blackbox/supervisor.pub:/config/supervisor.pub:ro" in site
    assert "secrets:\n      - supervisor.key" in supervisor
    # root with a few capabilities, to start each worker under its trader's own user (D81)
    assert 'user: "0:10001"' in supervisor
    assert "cap_add: [SETUID, SETGID, CHOWN, FOWNER, FSETID, DAC_OVERRIDE, KILL]" in supervisor
    assert '--worker-uid-base, "300000"]' in supervisor
    assert "privileged" not in supervisor and "SYS_ADMIN" not in supervisor
    assert "--private-key, /run/secrets/supervisor.key" in supervisor
    assert "site.env" not in supervisor  # no mail password in the supervisor
    # the workers record each trader into its own folder (D73)
    assert "--traders-dir, /traders, --inputs-dir, /inputs," in supervisor
    assert "/var/lib/blackbox/traders:/traders" in supervisor
    assert "/var/lib/blackbox/inputs:/inputs" in supervisor
    assert "/var/lib/blackbox/traders" not in site.replace("/var/lib/blackbox:/data", "")


def test_the_website_trusts_forwarded_addresses_from_caddy_only():
    compose = text("compose.yaml")
    caddy_ip = re.search(r"\n  caddy:\n.*?ipv4_address: ([\d.]+)", compose, re.S).group(1)
    assert f"FORWARDED_ALLOW_IPS: {caddy_ip}" in compose
    assert "reverse_proxy site:8770" in text("Caddyfile")
    caddy = compose.split("\n  caddy:\n")[1].split("\nsecrets:\n")[0]
    assert "cap_drop: [ALL]\n    cap_add: [NET_BIND_SERVICE]" in caddy
    assert "no-new-privileges:true" in caddy
    assert '--port, "8770"' in compose


def test_ids_of_the_image_match_the_setup():
    dockerfile, setup = text("Dockerfile"), text("setup.sh")
    assert "--uid 10001 --gid 10001" in dockerfile and "--uid 10002 --gid 10001" in dockerfile
    assert "USER 10001:10001" in dockerfile
    assert 'install -d -o 10002 -g 10001 -m 0700 "$KEYS"' in setup
    assert 'install -d -o 10002 -g 10001 -m 2751 "$DATA/traders"' in setup
    assert 'install -d -o 10001 -g 10001 -m 2771 "$DATA/inputs"' in setup
    assert 'chown 10002:root "$ETC/supervisor.key"' in setup
    assert 'chmod 0400 "$ETC/supervisor.key"' in setup
    assert 'if [[ ! -e "$ETC/supervisor.key" ]]; then' in setup  # never a new pair over an old one


def test_a_wrong_setting_or_refused_key_ends_the_container_without_a_restart_loop():
    from blackbox.record import EXIT_KEY_REFUSED

    entry = text("entrypoint.sh")
    assert f"    2 | {EXIT_KEY_REFUSED})" in entry and "exit 0" in entry
    assert "restart: on-failure" in text("compose.yaml")
    assert "kill -TERM" in entry  # docker stop reaches the program: the log is closed


def test_the_domain_file_stays_out_of_git():
    assert "docker/.env" in (ROOT / ".gitignore").read_text(encoding="utf-8")
    ignore = (ROOT / ".dockerignore").read_text(encoding="utf-8").splitlines()
    assert ignore[1] == "*"  # the image gets only what is listed after it
    assert "!docker/.env" not in ignore and "!.env" not in ignore


def test_every_file_the_images_copy_is_in_the_build_context():
    """A file left out by .dockerignore fails the build on the server, not in the tests."""
    allowed = [line[1:] for line in text_root(".dockerignore") if line.startswith("!")]
    for line in text("Dockerfile").splitlines():
        if not line.startswith("COPY "):
            continue
        source = [w for w in line.split()[1:] if not w.startswith("--")][0]
        assert any(
            source == a.rstrip("/") or source.startswith(a) or a.startswith(source + "/")
            for a in allowed
        ), source


def text_root(name: str) -> list[str]:
    return (ROOT / name).read_text(encoding="utf-8").splitlines()


def test_update_runs_without_root_and_stops_when_root_setup_is_needed():
    """D80: a member of the group docker updates; git runs as the code's owner; the root setup only
    when a release needs it."""
    update, setup = text("update.sh"), text("setup.sh")
    assert "run it with sudo" not in update and "EUID -eq 0 ]] ||" not in update
    code = lambda t: "\n".join(x for x in t.splitlines() if not x.lstrip().startswith("#"))  # noqa: E731
    assert "git -C" not in code(update) and "git -C" not in code(setup)  # old git on servers
    # every git command goes through code_git (its two lines): the code folder stays its owner's
    assert code(update).count(" git ") == 2
    assert '(cd "$SRC" && sudo -u "$OWNER" git "$@")' in update
    # the setup level: written by setup.sh, compared before anything is built or restarted
    level = re.search(r"^SETUP_LEVEL=(\d+)$", setup, re.M)
    assert level and int(level.group(1)) >= 2
    assert "printf 'BLACKBOX_SETUP_LEVEL=%s\\n' \"$SETUP_LEVEL\"" in setup
    stop = update.index('if [[ "$need" -gt "$have" ]]; then')
    build, up = update.index("compose build --pull"), update.index("compose up -d --remove-orphans")
    assert stop < build < up
    assert "exit 3" in update[stop : update.index("compose build --pull")]
    # never runs the root setup itself (it only reads its level)
    assert re.search(r'^\s*(sudo )?"\$SRC/docker/setup.sh"', update, re.M) is None


def test_setup_lets_the_group_docker_read_the_settings_but_not_the_private_key():
    setup = text("setup.sh")
    assert "if getent group docker >/dev/null; then OPS=docker; fi" in setup
    assert 'install -d -o root -g "$OPS" -m 0750 "$ETC"' in setup
    assert 'chown root:"$OPS" "$ETC/$1"' in setup and 'chmod 0640 "$ETC/$1"' in setup
    assert 'chown 10002:root "$ETC/supervisor.key"' in setup  # the private key: the supervisor only


# ---- updates that do not stop recording (D82)


def test_the_supervisor_runs_a_release_from_a_container_an_update_keeps():
    compose, dockerfile = text("compose.yaml"), text("Dockerfile")
    supervisor = compose.split("\n  supervisor:\n")[1].split("\n  recorder:\n")[0]
    assert "image: trade-blackbox-keeper:local" in supervisor and "target: keeper" in supervisor
    assert "depends_on:" not in supervisor  # a new release never recreates it
    assert "- releases:/releases" in supervisor
    assert '"/run/blackbox-ctl:mode=0700"' in supervisor  # the control socket: root only
    site = compose.split("\n  site:\n")[1].split("\n  release:\n")[0]
    assert "releases" not in site and "blackbox-ctl" not in site
    # the keeper's base is pinned, so `build --pull` leaves it as it is
    keeper = dockerfile.split(" AS keeper")[0].rsplit("FROM ", 1)[1]
    assert re.fullmatch(r"python:3\.12-slim-bookworm@sha256:[0-9a-f]{64}", keeper)
    assert "COPY python" not in dockerfile.split(" AS program")[0]  # no code in the keeper


def test_the_release_service_installs_the_images_code():
    compose = text("compose.yaml")
    release = compose.split("\n  release:\n")[1].split("\n  supervisor:\n")[0]
    assert "command: [release]" in release and "- releases:/releases" in release
    assert 'restart: "no"' in release and "network_mode: none" in release
    assert "release.py install /opt/release /releases" in text("entrypoint.sh")


def test_update_moves_to_the_release_and_is_read_whole_before_it_runs():
    update = text("update.sh")
    assert update.rstrip().endswith('main "$@"')  # a checkout cannot change the running script
    assert "compose run --rm --no-deps release" in update
    assert '"op": "upgrade", "now": true' in update and '"op": "upgrade"}' in update
    assert "--now" in update and "git -C" not in update.replace("no `git -C`", "")
    assert "blackbox-keeper ctl" in update


def test_update_sees_a_change_to_the_supervisors_settings():
    """D83: a change to the supervisor's service in compose.yaml replaces its container like a new
    image, so the update waits for no open position there too."""
    update = text("update.sh")
    assert "compose config --hash supervisor" in update
    assert update.index('conf_old="$(compose config --hash') < update.index("checkout --quiet")
    assert '[[ "$keeper_old" == "$keeper_new" ]] || replaced=1' in update
    assert "if [[ $replaced -eq 1 ]]; then" in update
