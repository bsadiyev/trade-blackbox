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


def test_update_waits_for_no_open_trade():
    text = (SERVER / "update.sh").read_text(encoding="utf-8")
    assert "grep -qx 'open trades: 0'" in text and "--force" in text
