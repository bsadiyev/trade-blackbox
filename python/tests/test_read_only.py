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


def test_market_stream_never_receives_the_key():
    text = (SRC / "market_stream.py").read_text(encoding="utf-8")
    assert "api_key" not in text
    assert "Authorization" not in text
    assert "additional_headers" not in text
