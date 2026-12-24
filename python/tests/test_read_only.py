"""Guard: the package source never contains write calls or order endpoints (read-only tool)."""

import re
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src" / "blackbox"

FORBIDDEN = [
    re.compile(r"(?<!_queue)\.(post|put|patch|delete)\("),  # `_queue.put` is a thread's queue
    re.compile(r"cancel-all|close-all"),
    re.compile(r"[\"']/orders"),
    re.compile(r"method\s*=\s*[\"'](POST|PUT|PATCH|DELETE)", re.I),
]


# Telegram (stage 8, D42) sends messages with POST to the Bot API, never to the firm: checked on its
# own in `test_telegram_posts_only_to_the_bot_api`.
TELEGRAM = "telegram.py"


def test_no_write_calls_in_source():
    offenders = []
    for path in sorted(SRC.rglob("*.py")):  # with the alerts and the website
        if path.name == TELEGRAM:
            continue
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


def test_market_volumes_use_the_key_only_in_the_auth_header():
    text = (SRC / "market_volume.py").read_text(encoding="utf-8")
    uses = [ln.strip() for ln in text.splitlines() if "api_key" in ln]
    assert uses == [
        "url: str, api_key: str, markets: list[Market], log: RawLog, *, wait_s: float = WAIT_S",
        'headers = {"Authorization": f"Bearer {api_key}"}',
    ]


def test_telegram_posts_only_to_the_bot_api():
    from blackbox import telegram

    text = (SRC / TELEGRAM).read_text(encoding="utf-8")
    assert telegram.API_URL == "https://api.telegram.org"
    assert "myfundedperp" not in text.lower()
    posts = re.findall(r"\.post\(", text)
    assert posts == [".post("]  # the one call in Bot._call
    assert "httpx.Client(base_url=API_URL" in text
    called = set(re.findall(r'_call\(\s*"(\w+)"', text))
    assert called == {"sendMessage", "getMe", "getUpdates"}
    for pattern in FORBIDDEN[1:]:
        assert not pattern.search(text)


def test_app_calls_the_firm_only_with_get_accounts_and_markets():
    # The app page (stage 9, D43, D44) makes two read-only calls: GET /accounts (key check) and
    # GET /markets (market picker), both through `_firm_get`, which refuses any other path.
    from blackbox import app

    text = (SRC / "app.py").read_text(encoding="utf-8")
    calls = re.findall(r"client\.(\w+)\((.*)\)$", text, re.M)
    assert calls == [
        ("get", "base + path, params=params"),
        ("get", 'base[: -len("/v1")] + path, params=params'),
    ]
    assert app.FIRM_PATHS == ("/accounts", "/markets")
    used = set(re.findall(r'_firm_get\(environ, "([^"]+)"', text))
    assert used == {"/accounts", "/markets"}
    for pattern in FORBIDDEN:
        assert not pattern.search(text)
