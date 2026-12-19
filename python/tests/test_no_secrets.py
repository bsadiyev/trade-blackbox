"""Guard: no API-key-shaped string may be tracked by git.

Runs on tracked files only (`git ls-files`), so a local, ignored `.env` does not trip it.
"""

import re
import shutil
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
KEY_PATTERN = re.compile(r"fp_(?:live|test)_[A-Za-z0-9]{16,}")
# Telegram bot token (stage 8): the bot number, a colon, 35 characters.
BOT_TOKEN_PATTERN = re.compile(r"\b\d{6,12}:[A-Za-z0-9_-]{35}\b")


def _tracked_files() -> list[Path]:
    if shutil.which("git") is None or not (REPO_ROOT / ".git").exists():
        pytest.skip("not a git checkout")
    out = subprocess.run(
        ["git", "ls-files", "-z"], cwd=REPO_ROOT, capture_output=True, check=True
    ).stdout
    return [REPO_ROOT / name for name in out.decode("utf-8").split("\0") if name]


def test_raw_logs_only_as_fixtures_and_samples():
    """Raw logs and CSV output stay out of the repository: only anonymized fixtures, the demo's
    copy of one and the synthetic sample."""
    allowed = ("python/tests/fixtures/", "python/src/blackbox/demo/", "examples/sample/")
    names = [p.relative_to(REPO_ROOT).as_posix() for p in _tracked_files()]
    logs = [n for n in names if n.endswith((".jsonl", ".jsonl.gz", ".csv"))]
    assert logs and [n for n in logs if not n.startswith(allowed)] == []


def test_no_api_keys_in_tracked_files():
    offenders = []
    for path in _tracked_files():
        if not path.is_file():
            continue
        text = path.read_bytes().decode("utf-8", errors="ignore")
        if KEY_PATTERN.search(text):
            offenders.append(str(path.relative_to(REPO_ROOT)))
    assert offenders == [], f"API-key-shaped strings found in: {offenders}"


def test_no_telegram_tokens_in_tracked_files():
    offenders = []
    for path in _tracked_files():
        if not path.is_file():
            continue
        text = path.read_bytes().decode("utf-8", errors="ignore")
        if BOT_TOKEN_PATTERN.search(text):
            offenders.append(str(path.relative_to(REPO_ROOT)))
    assert offenders == [], f"Telegram-token-shaped strings found in: {offenders}"
