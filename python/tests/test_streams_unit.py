import asyncio
import random

import pytest

from blackbox.account_stream import SINCE_MARGIN_MS, AccountStream, StreamState
from blackbox.market_stream import Market, parse_market, subscribe_messages
from blackbox.rawlog import RawLog
from blackbox.reconnect import NETWORK_CAP_S, Backoff
from blackbox.rest import RestReader


def test_backoff_grows_to_cap_with_jitter_and_resets():
    b = Backoff(rng=random.Random(1))
    delays = [b.next_delay() for _ in range(8)]
    for n, d in enumerate(delays):
        nominal = min(30.0, 2.0**n)
        assert nominal * 0.5 <= d <= nominal
    b.reset()
    assert 0.5 <= b.next_delay() <= 1.0


def test_resume_query_needs_stream_and_seq():
    assert StreamState().resume_query() is None
    assert StreamState(stream_id="s").resume_query() is None
    assert StreamState("s", 7).resume_query() == {"resume": "s", "last_seq": 7}
    since = {"since": 9000 - SINCE_MARGIN_MS}
    assert StreamState("s", 7, 9000).resume_query() == {"resume": "s", "last_seq": 7, **since}
    assert StreamState(heard=9000).since_query() == since and StreamState().since_query() == {}


def test_a_quiet_account_is_asked_for_from_its_last_heartbeat(tmp_path):
    """The firm replays about 100 s: the last event of a quiet account is older than that (D120)."""
    s = AccountStream("ws://x", "k", RawLog(tmp_path))
    s._handle({"type": "hello", "stream_id": "s", "server_time": 1})
    s._handle({"type": "fill", "seq": 3, "time": 1_000_000})
    s._handle({"type": "heartbeat", "time": 1_600_000})
    s._handle({"type": "order", "seq": 4, "time": 1_700_000, "replay": True})  # sent again: no news
    assert s.state.resume_query()["since"] == 1_600_000 - SINCE_MARGIN_MS
    assert s.state.last_seq == 4


def test_parse_market():
    assert parse_market("binance:BTCUSDT") == Market("binance", "BTCUSDT")
    for bad in ("BTCUSDT", "binance:", ":BTC", "a:b:c", "bin ance:BTC"):
        with pytest.raises(ValueError):
            parse_market(bad)


def test_subscribe_one_message_per_provider():
    msgs = subscribe_messages(
        [Market("binance", "BTCUSDT"), Market("binance", "ETHUSDT"), Market("bybit", "BTCUSDT")]
    )
    assert msgs == [
        {
            "op": "sub",
            "id": 1,
            "channel": "ticks",
            "payload": {"symbols": ["BTCUSDT", "ETHUSDT"], "providers": ["binance"]},
        },
        {
            "op": "sub",
            "id": 2,
            "channel": "ticks",
            "payload": {"symbols": ["BTCUSDT"], "providers": ["bybit"]},
        },
    ]


def test_rest_refuses_paths_outside_allowlist(tmp_path):
    async def main():
        rest = RestReader("http://127.0.0.1:9/v1", "k", RawLog(tmp_path))
        try:
            for path in (
                "/orders",
                "/orders/cancel-all",
                "/positions/close-all",
                "/accounts/x/cancel-all",
                "/accounts/x/close-all",
                "/accounts/../orders",
                "/accounts/x?y=1",
                "/accounts/",
                "/accounts/x/",
                "/accounts/..",
            ):
                with pytest.raises(ValueError):
                    await rest.get(path)
        finally:
            await rest.aclose()

    asyncio.run(main())
    assert list(tmp_path.iterdir()) == []


def test_backoff_cap_for_network_errors():
    b = Backoff(rng=random.Random(1))
    delays = [b.next_delay(NETWORK_CAP_S) for _ in range(10)]
    assert max(delays) <= NETWORK_CAP_S
    assert max(b.next_delay() for _ in range(5)) > NETWORK_CAP_S  # server-side refusals: up to 30 s


def test_account_stream_network_errors_use_the_short_cap(tmp_path):
    s = AccountStream("ws://x", "k", RawLog(tmp_path), backoff=Backoff(rng=random.Random(2)))
    for _ in range(8):
        action, delay = s._decide(None, None)
        assert action == "resume" and delay <= NETWORK_CAP_S
    action, delay = s._decide(4013, None)
    assert delay > NETWORK_CAP_S  # attempt 8: the full 30 s cap applies
