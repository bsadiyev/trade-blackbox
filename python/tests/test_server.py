"""The server files of stage H2 (D64): the key kept out, no restart in a loop.
Installing them for real runs in CI (`server` job) on Ubuntu with systemd."""

from __future__ import annotations

import configparser
import shutil
import subprocess
from pathlib import Path

import pytest

from blackbox.market_stream import parse_market
from blackbox.record import EXIT_KEY_REFUSED

SERVER = Path(__file__).resolve().parents[2] / "server"


def unit() -> configparser.ConfigParser:
    parser = configparser.ConfigParser(interpolation=None, strict=False)
    parser.optionxform = str
    parser.read(SERVER / "blackbox.service", encoding="utf-8")
    return parser


def test_unit_does_not_restart_a_refused_key_or_a_wrong_setting():
    service = unit()["Service"]
    assert service["Restart"] == "always"
    assert set(service["RestartPreventExitStatus"].split()) == {"2", str(EXIT_KEY_REFUSED)}
    assert service["KillMode"] == "mixed"  # SIGTERM to the recorder: the log is closed as on Ctrl+C


def test_unit_runs_unattended_with_the_key_from_a_file_only():
    service = unit()["Service"]
    assert "record --unattended" in service["ExecStart"]
    assert service["EnvironmentFile"] == "/etc/blackbox/blackbox.env"
    assert service["User"] == "blackbox" and service["NoNewPrivileges"] == "yes"
    text = (SERVER / "blackbox.service").read_text(encoding="utf-8")
    assert "FP_API_KEY" not in text and "TG_BOT_TOKEN" not in text
    assert "--dashboard" not in text  # nothing listens on the server


def test_env_example_has_no_values_for_secrets():
    values = {}
    for line in (SERVER / "blackbox.env.example").read_text(encoding="utf-8").splitlines():
        if line and not line.startswith("#"):
            name, _, value = line.partition("=")
            values[name] = value
    for secret in ("FP_API_KEY", "TG_BOT_TOKEN", "TG_CHAT_ID", "TG_SECOND_CHAT_ID", "TG_YOUR_NAME"):
        assert values[secret] == ""
    assert values["FP_ENV"] == "sandbox"
    args = values["BLACKBOX_RECORD_ARGS"].split()
    assert args[0] == "--market" and parse_market(args[1])


@pytest.mark.parametrize("name", ["install.sh", "update.sh"])
def test_scripts_stop_on_the_first_error_and_have_unix_line_ends(name):
    raw = (SERVER / name).read_bytes()
    assert b"\r\n" not in raw
    assert raw.startswith(b"#!/usr/bin/env bash\n") and b"\nset -euo pipefail\n" in raw
    if shutil.which("git"):
        mode = subprocess.run(
            ["git", "ls-files", "-s", str(SERVER / name)], capture_output=True, text=True
        ).stdout.split()
        assert not mode or mode[0] == "100755"


def test_install_checks_the_ports_first_and_never_waits_for_caddy_without_end():
    """A busy port 443 made the reload of Caddy wait without end; CI runs the real install."""
    text = (SERVER / "install.sh").read_text(encoding="utf-8")
    assert text.index("Ports 80/443 are in use") < text.index("apt-get")
    for line in text.splitlines():
        if "caddy.service" in line and ("restart" in line or "reload" in line):
            assert "timeout -k 5 60 systemctl" in line


def test_update_waits_for_no_open_trade():
    text = (SERVER / "update.sh").read_text(encoding="utf-8")
    assert "grep -qx 'open trades: 0'" in text and "--force" in text


# ---- the website (stage H3 part D, D69)


def site_unit() -> configparser.ConfigParser:
    parser = configparser.ConfigParser(interpolation=None, strict=False)
    parser.optionxform = str
    parser.read(SERVER / "blackbox-site.service", encoding="utf-8")
    return parser


def test_the_site_listens_on_this_computer_only_behind_caddy():
    from blackbox.site.config import DEFAULT_PORT

    service = site_unit()["Service"]
    assert service["ExecStart"].endswith(f"blackbox site --host 127.0.0.1 --port {DEFAULT_PORT}")
    caddy = (SERVER / "Caddyfile.template").read_text(encoding="utf-8")
    assert f"reverse_proxy 127.0.0.1:{DEFAULT_PORT}" in caddy
    assert "Strict-Transport-Security" in caddy and "\t\t-Server\n" in caddy and "defer" in caddy
    in_docker = (SERVER.parent / "docker" / "Caddyfile").read_text(encoding="utf-8")
    assert "max_size 1MB" in caddy and "max_size 1MB" in in_docker  # larger bodies end at Caddy
    rules = [line.strip() for line in caddy.splitlines() if not line.lstrip().startswith("#")]
    assert not any(line.startswith("log") for line in rules)  # no access log of addresses
    assert caddy.startswith("# Trade Blackbox: written by")  # install.sh rewrites only its own file


def test_the_site_unit_keeps_the_settings_out_and_stops_on_a_wrong_one():
    service = site_unit()["Service"]
    assert service["User"] == "blackbox" and service["NoNewPrivileges"] == "yes"
    assert service["Restart"] == "always" and service["RestartPreventExitStatus"] == "2"
    text = (SERVER / "blackbox-site.service").read_text(encoding="utf-8")
    assert "\nEnvironmentFile=/etc/blackbox/site.env\n" in text
    assert "\nEnvironmentFile=-/etc/blackbox/keys.env\n" in text  # stage H4: which keys
    assert text.count("BLACKBOX_SITE_HOME") == 1
    assert "SMTP" not in text and "FP_API_KEY" not in text
    assert "supervisor.key" not in text  # the website never gets the private key


# ---- the supervisor of API keys (stage H4 part A, D70)


def test_the_supervisor_starts_workers_as_their_traders_and_has_the_private_key():
    parser = configparser.ConfigParser(interpolation=None, strict=False)
    parser.optionxform = str
    parser.read(SERVER / "blackbox-supervisor.service", encoding="utf-8")
    service = parser["Service"]
    # root with a few capabilities, only to start each worker under its trader's own user (D81)
    assert "User" not in service and service["Group"] == "blackbox"
    caps = set(service["CapabilityBoundingSet"].split())
    assert caps == {
        "CAP_SETUID",
        "CAP_SETGID",
        "CAP_CHOWN",
        "CAP_FOWNER",
        "CAP_FSETID",
        "CAP_DAC_OVERRIDE",
        "CAP_KILL",
    }
    assert service["NoNewPrivileges"] == "yes"
    assert "--worker-uid-base 300000" in service["ExecStart"]
    assert service["LoadCredential"] == "supervisor.key:/etc/blackbox/supervisor.key"
    # the keys folder stays 0700; a trader's files may be read by the website's group (D73)
    assert service["StateDirectoryMode"] == "0700" and service["UMask"] == "0027"
    assert service["ReadWritePaths"] == "/var/lib/blackbox/traders /var/lib/blackbox/inputs"
    assert "--traders-dir /var/lib/blackbox/traders" in service["ExecStart"]
    assert "--inputs-dir /var/lib/blackbox/inputs" in service["ExecStart"]
    assert service["RuntimeDirectoryMode"] == "0750"  # the website's group reaches the socket only
    assert "--keys-dir /var/lib/blackbox-keys" in service["ExecStart"]
    assert service["EnvironmentFile"] == "/etc/blackbox/keys.env"
    text = (SERVER / "blackbox-supervisor.service").read_text(encoding="utf-8")
    assert "site.env" not in text  # no mail password in the supervisor


def test_install_makes_the_traders_folder_for_the_workers():
    install = (SERVER / "install.sh").read_text(encoding="utf-8")
    assert 'install -d -o blackbox-keys -g blackbox -m 2751 "$DATA/traders"' in install
    assert 'install -d -o blackbox -g blackbox -m 2771 "$DATA/inputs"' in install


def test_keys_are_off_in_the_example_and_install_never_replaces_the_key_pair():
    lines = (SERVER / "keys.env.example").read_text(encoding="utf-8").splitlines()
    assert [line for line in lines if line and not line.startswith("#")] == ["BLACKBOX_KEYS="]
    text = (SERVER / "install.sh").read_text(encoding="utf-8")
    assert 'if [[ ! -e "$ETC/supervisor.key" ]]; then' in text
    assert 'chmod 0600 "$ETC/supervisor.key"' in text
    assert 'if [[ ! -e "$ETC/keys.env" ]]; then' in text


def test_the_site_env_example_has_no_values_for_secrets():
    values = {}
    for line in (SERVER / "site.env.example").read_text(encoding="utf-8").splitlines():
        if line and not line.startswith("#"):
            name, _, value = line.partition("=")
            values[name] = value
    assert values["BLACKBOX_SITE_URL"] == "https://__DOMAIN__"  # install.sh --domain fills it in
    for secret in ("BLACKBOX_SMTP_USER", "BLACKBOX_SMTP_PASSWORD", "BLACKBOX_SMTP_HOST"):
        assert values[secret] == ""
    pytest.importorskip("starlette")
    from blackbox.site.config import load_site_config

    filled = {k: v.replace("__DOMAIN__", "blackbox.example.com") for k, v in values.items()}
    cfg = load_site_config(filled)
    assert cfg.url == "https://blackbox.example.com" and cfg.smtp_port == 587


def test_install_keeps_the_site_and_never_overwrites_a_foreign_caddyfile():
    text = (SERVER / "install.sh").read_text(encoding="utf-8")
    assert '-e "$ETC/site.env" ]] && SITE=1' in text  # installed once: kept on every run
    assert 'head -n1 /etc/caddy/Caddyfile | grep -qF "$marker"' in text
    assert '-r "$SRC/python/requirements/server.txt"' in text
