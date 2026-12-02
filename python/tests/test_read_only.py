"""Guard: the package source never contains write calls or order endpoints (read-only tool)."""

import re
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src" / "blackbox"

FORBIDDEN = [
    re.compile(r"\.(post|put|patch|delete)\("),
    re.compile(r"cancel-all|close-all"),
    re.compile(r"[\"']/orders"),
    re.compile(r"method\s*=\s*[\"'](POST|PUT|PATCH|DELETE)", re.I),
]


def test_no_write_calls_in_source():
    offenders = []
    for path in sorted(SRC.glob("*.py")):
        text = path.read_text(encoding="utf-8")
        for pattern in FORBIDDEN:
            for match in pattern.finditer(text):
                offenders.append(f"{path.name}: {match.group(0)}")
    assert offenders == []


def test_market_stream_uses_the_key_only_in_the_auth_header():
    # Since 2026-12-01 the market data socket needs the key (D22). It may appear only as the
    # constructor parameter and in the Authorization header, never in a URL, message or log call.
    text = (SRC / "market_stream.py").read_text(encoding="utf-8")
    uses = [
        ln.strip() for ln in text.splitlines() if "api_key" in ln and not ln.strip().startswith("#")
    ]
    assert uses == [
        "api_key: str,",
        'self._headers = {"Authorization": f"Bearer {api_key}"}',
    ]
