"""Recorder against local fake servers: frame order, resume, close codes, REST, key safety.

Frames use the field names confirmed in sandbox on 2026-11-30 (docs/api-notes.md);
all values are synthetic.
"""

from __future__ import annotations

import asyncio
from http import HTTPStatus
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest
from fakes import FAKE_KEY, FakeRest, FakeWs, frame, metas, no_sleep, read_log, wait_for

from blackbox.account_stream import SINCE_MARGIN_MS, AccountStream
from blackbox.market_stream import Market
from blackbox.rawlog import RawLog
from blackbox.record import EXIT_KEY_REFUSED, Endpoints, record
from blackbox.rest import RestReader

T0 = 1796000000000


def hello(stream_id: str = "str_1", resumed: bool = False) -> str:
    return frame(
        {
            "type": "hello",
            "stream_id": stream_id,
            "environment": "sandbox",
            "resumed": resumed,
            "heartbeat_interval_ms": 15000,
            "server_time": T0,
        }
    )


def snapshot(seq: int, account_id: str) -> str:
    return frame(
        {
            "type": "snapshot",
            "seq": seq,
            "account_id": account_id,
            "account": {"id": account_id, "balance": 100000.0, "locked_out": False},
            "orders": [],
            "positions": [],
            "latest_fill": None,
        }
    )


def snapshot_end(seq: int, accounts: int, time_ms: int) -> str:
    return frame({"type": "snapshot_end", "seq": seq, "accounts": accounts, "time": time_ms})


def event(seq: int, time_ms: int) -> str:
    return frame({"type": "heartbeat_like_event", "seq": seq, "time": time_ms})


async def handshake(ws, accounts=("acc_1",), stream_id="str_1") -> int:
    """Send hello, snapshots, snapshot_end; return the last seq used."""
    await ws.send(hello(stream_id))
    seq = 0
    for acc in accounts:
        seq += 1
        await ws.send(snapshot(seq, acc))
    seq += 1
    await ws.send(snapshot_end(seq, len(accounts), T0 + seq))
    return seq


def rest_ok(accounts=("acc_1",)) -> dict[str, tuple[int, bytes]]:
    routes = {
        "/v1/accounts": (200, b'{"items": [], "balance": 1.10}'),
        "/v1/markets?venues=all": (200, b'{"data": []}'),
    }
    for acc in accounts:
        routes[f"/v1/fills?account_id={acc}&limit=100"] = (200, b'{"items":[],"has_more":false}')
        routes[f"/v1/accounts/{acc}"] = (200, b'{"id":"' + acc.encode() + b'","risk":{}}')
    return routes


async def idle(ws) -> None:
    await ws.wait_closed()


def run_record(tmp_path: Path, account_url: str, market_url: str, rest_url: str, **kw):
    statuses: list[str] = kw.pop("statuses", [])
    return record(
        env="sandbox",
        api_key=FAKE_KEY,
        data_dir=tmp_path,
        markets=kw.pop("markets", []),
        endpoints=Endpoints(account_stream=account_url, market_data=market_url, rest=rest_url),
        status=statuses.append,
        sleep=kw.pop("sleep", no_sleep),
        alerts=kw.pop("alerts", None),
        alerts_off=kw.pop("alerts_off", False),
        telegram_meta=kw.pop("telegram_meta", None),
    )


async def stop(task: asyncio.Task) -> None:
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task


def test_end_to_end_frames_order_and_key_never_leaks(tmp_path):
    async def account_script(ws, n):
        await handshake(ws, accounts=("acc_1", "acc_2"))
        await ws.send(event(4, T0 + 4))
        await idle(ws)

    async def market_script(ws, n):
        await market.recv(ws)
        await ws.send('{"channel":"ticks","data":{"price":"95000.10"}}')
        await idle(ws)

    market = None

    async def main():
        nonlocal market
        statuses: list[str] = []
        with FakeRest(rest_ok(("acc_1", "acc_2"))) as rest:
            async with FakeWs(account_script) as account, FakeWs(market_script) as market_:
                market = market_
                task = asyncio.create_task(
                    run_record(
                        tmp_path,
                        account.url,
                        market.url,
                        rest.url,
                        markets=[Market("binance", "BTCUSDT")],
                        statuses=statuses,
                    )
                )
                await wait_for(
                    lambda: (
                        len(rest.requests) == 6
                        and any(ln["src"] == "market" for ln in read_log(tmp_path))
                        and any(
                            ln["src"] == "account" and ln["frame"].get("seq") == 4
                            for ln in read_log(tmp_path)
                        )
                    )
                )
                await wait_for(
                    lambda: len([ln for ln in read_log(tmp_path) if ln["src"] == "rest"]) == 6
                )
                await stop(task)
        return account, market, rest, statuses

    account, market, rest, statuses = asyncio.run(main())
    lines = read_log(tmp_path)

    # Account frames in the order received, untouched.
    acc_types = [ln["frame"]["type"] for ln in lines if ln["src"] == "account"]
    assert acc_types == ["hello", "snapshot", "snapshot", "snapshot_end", "heartbeat_like_event"]
    assert metas(lines)[0]["type"] == "start"
    assert metas(lines)[-1] == {"type": "stop", "reason": "interrupted"}

    # REST: GET only, accounts first; per snapshot account the first fills page and one risk read.
    assert [r["method"] for r in rest.requests] == ["GET"] * 6
    paths = [r["path"] for r in rest.requests]
    assert paths.index("/v1/accounts") < min(i for i, p in enumerate(paths) if "fills" in p)
    assert sorted(paths) == [
        "/v1/accounts",
        "/v1/accounts/acc_1",
        "/v1/accounts/acc_2",
        "/v1/fills?account_id=acc_1&limit=100",
        "/v1/fills?account_id=acc_2&limit=100",
        "/v1/markets?venues=all",  # the market list (D54), after the accounts read
    ]
    assert paths.index("/v1/accounts") < paths.index("/v1/markets?venues=all")
    # The console never shows account ids.
    assert not any("acc_1" in s or "acc_2" in s for s in statuses)
    assert all(r["headers"]["authorization"] == f"Bearer {FAKE_KEY}" for r in rest.requests)
    rest_frames = [ln["frame"] for ln in lines if ln["src"] == "rest"]
    assert all(f["status"] == 200 for f in rest_frames)

    # Both sockets carry the key in the Authorization header only (market data: since 2026-12-01).
    assert account.requests[0]["headers"]["authorization"] == f"Bearer {FAKE_KEY}"
    market_req = market.requests[0]
    assert market_req["headers"]["authorization"] == f"Bearer {FAKE_KEY}"
    assert FAKE_KEY not in market_req["path"]
    assert all(FAKE_KEY not in msg for msg in market.received)
    assert FAKE_KEY[len("fp_test_") :] not in market_req["path"] + "".join(market.received)

    # The key never reaches the log or the console.
    for path in tmp_path.glob("events_*.jsonl"):
        assert FAKE_KEY.encode() not in path.read_bytes()
        assert FAKE_KEY[len("fp_test_") :].encode() not in path.read_bytes()
    assert all(FAKE_KEY not in s for s in statuses)


def test_rest_body_keeps_original_number_text(tmp_path):
    async def account_script(ws, n):
        await handshake(ws)
        await idle(ws)

    async def main():
        with FakeRest(rest_ok()) as rest:
            async with FakeWs(account_script) as account:
                task = asyncio.create_task(
                    run_record(tmp_path, account.url, "ws://unused", rest.url)
                )
                await wait_for(
                    lambda: any(
                        ln["src"] == "rest" and ln["frame"]["path"] == "/v1/accounts"
                        for ln in read_log(tmp_path)
                    )
                )
                await stop(task)

    asyncio.run(main())
    raw = next(tmp_path.glob("events_*.jsonl")).read_text(encoding="utf-8")
    assert '"body":{"items": [], "balance": 1.10}' in raw


def test_resume_after_restart_close_code(tmp_path):
    async def account_script(ws, n):
        if n == 0:
            seq = await handshake(ws)
            await ws.send(event(seq + 1, T0 + 500))
            await ws.close(1012, "restart")
        else:
            await ws.send(hello("str_1", resumed=True))
            await idle(ws)

    delays: list[float] = []

    async def rec_sleep(d: float) -> None:
        delays.append(d)

    async def main():
        with FakeRest(rest_ok()) as rest:
            async with FakeWs(account_script) as account:
                task = asyncio.create_task(
                    run_record(tmp_path, account.url, "ws://unused", rest.url, sleep=rec_sleep)
                )
                await wait_for(
                    lambda: (
                        len(account.requests) == 2
                        and len(metas(read_log(tmp_path), "connect")) == 2
                    )
                )
                await stop(task)
                return account

    account = asyncio.run(main())
    query = parse_qs(urlsplit(account.requests[1]["path"]).query)
    since = T0 + 500 - SINCE_MARGIN_MS
    assert query == {"resume": ["str_1"], "last_seq": ["3"], "since": [str(since)]}
    lines = read_log(tmp_path)
    disc = metas(lines, "disconnect")[0]
    assert disc["code"] == 1012 and disc["next"] == "resume" and disc["delay_s"] == 0
    assert metas(lines, "resume")[0] == {
        "type": "resume",
        "stream": "account",
        "resume": "str_1",
        "last_seq": 3,
        "since": since,
    }
    assert [m["resume"] for m in metas(lines, "connect")] == [False, True]
    assert delays == []  # 1012 after hello: reconnect at once


def test_key_revoked_close_stops_without_retry(tmp_path):
    async def account_script(ws, n):
        await ws.send(hello())
        await ws.close(4001, "key revoked")

    async def main():
        with FakeRest(rest_ok()) as rest:
            async with FakeWs(account_script) as account:
                code = await asyncio.wait_for(
                    run_record(tmp_path, account.url, "ws://unused", rest.url), 5
                )
                return code, account

    code, account = asyncio.run(main())
    assert code == EXIT_KEY_REFUSED
    assert len(account.requests) == 1
    lines = read_log(tmp_path)
    assert metas(lines, "disconnect")[0]["next"] == "stop"
    assert metas(lines)[-1]["type"] == "stop"
    assert "key refused" in metas(lines)[-1]["reason"]


def test_http_401_on_upgrade_stops(tmp_path):
    def refuse(connection, request):
        return connection.respond(HTTPStatus.UNAUTHORIZED, "unauthorized\n")

    async def account_script(ws, n):
        await idle(ws)

    async def main():
        with FakeRest(rest_ok()) as rest:
            async with FakeWs(account_script, process_request=refuse) as account:
                return await asyncio.wait_for(
                    run_record(tmp_path, account.url, "ws://unused", rest.url), 5
                )

    assert asyncio.run(main()) == EXIT_KEY_REFUSED
    disc = metas(read_log(tmp_path), "disconnect")[0]
    assert disc["http_status"] == 401 and disc["next"] == "stop"


def test_too_slow_close_starts_new_stream(tmp_path):
    async def account_script(ws, n):
        if n == 0:
            await handshake(ws)
            await ws.close(4008, "too slow")
        else:
            await handshake(ws, stream_id="str_2")
            await idle(ws)

    async def main():
        with FakeRest(rest_ok()) as rest:
            async with FakeWs(account_script) as account:
                task = asyncio.create_task(
                    run_record(tmp_path, account.url, "ws://unused", rest.url)
                )
                await wait_for(lambda: len(account.requests) == 2)
                await stop(task)
                return account

    account = asyncio.run(main())
    # no `resume`, but what was missed since the last frame is asked for (D120)
    since = T0 + 2 - SINCE_MARGIN_MS
    assert urlsplit(account.requests[1]["path"]).query == f"since={since}"
    disc = metas(read_log(tmp_path), "disconnect")[0]
    assert disc["code"] == 4008 and disc["next"] == "new"


@pytest.mark.parametrize("code", [1011, 4013])
def test_backoff_then_resume(tmp_path, code):
    async def account_script(ws, n):
        if n == 0:
            await handshake(ws)
            await ws.close(code, "later")
        else:
            await ws.send(hello("str_1", resumed=True))
            await idle(ws)

    delays: list[float] = []

    async def rec_sleep(d: float) -> None:
        delays.append(d)

    async def main():
        with FakeRest(rest_ok()) as rest:
            async with FakeWs(account_script) as account:
                task = asyncio.create_task(
                    run_record(tmp_path, account.url, "ws://unused", rest.url, sleep=rec_sleep)
                )
                await wait_for(lambda: len(account.requests) == 2)
                await stop(task)
                return account

    account = asyncio.run(main())
    assert len(delays) >= 1 and 0.5 <= delays[0] <= 1.0
    assert "resume=str_1" in account.requests[1]["path"]


def test_market_resubscribes_after_reconnect(tmp_path):
    async def account_script(ws, n):
        await handshake(ws)
        await idle(ws)

    async def market_script(ws, n):
        await market.recv(ws)
        await market.recv(ws)
        if n == 0:
            await ws.close(1012, "restart")
        else:
            await idle(ws)

    market = None

    async def main():
        nonlocal market
        with FakeRest(rest_ok()) as rest:
            async with FakeWs(account_script) as account, FakeWs(market_script) as market_:
                market = market_
                task = asyncio.create_task(
                    run_record(
                        tmp_path,
                        account.url,
                        market.url,
                        rest.url,
                        markets=[Market("binance", "BTCUSDT"), Market("bybit", "ETHUSDT")],
                    )
                )
                await wait_for(lambda: len(market.received) == 4)
                await stop(task)

    asyncio.run(main())
    assert market.received[0] == (
        '{"op":"sub","id":1,"channel":"ticks",'
        '"payload":{"symbols":["BTCUSDT"],"providers":["binance"]}}'
    )
    assert market.received[2:] == market.received[:2]
    assert all(r["headers"]["authorization"] == f"Bearer {FAKE_KEY}" for r in market.requests)
    assert len(metas(read_log(tmp_path), "subscribe")) == 4


MARKET_401_BODY = (
    b'{"error":{"code":"api_key_required","message":"Send an API key as a Bearer token."}}'
)


@pytest.mark.parametrize("refusal", ["http_401", "close_4002"])
def test_market_key_refusal_stops_market_only(tmp_path, refusal):
    def refuse(connection, request):
        return connection.respond(HTTPStatus.UNAUTHORIZED, MARKET_401_BODY.decode())

    async def account_script(ws, n):
        seq = await handshake(ws)
        await asyncio.sleep(0.3)
        await ws.send(event(seq + 1, T0 + 9))
        await idle(ws)

    async def market_script(ws, n):
        await ws.close(4002, "api_key_required")

    market = None

    async def main():
        nonlocal market
        statuses: list[str] = []
        process = refuse if refusal == "http_401" else None
        with FakeRest(rest_ok()) as rest:
            async with (
                FakeWs(account_script) as account,
                FakeWs(market_script, process_request=process) as market_,
            ):
                market = market_
                task = asyncio.create_task(
                    run_record(
                        tmp_path,
                        account.url,
                        market.url,
                        rest.url,
                        markets=[Market("binance", "BTCUSDT")],
                        statuses=statuses,
                    )
                )
                await wait_for(
                    lambda: any(
                        ln["src"] == "account" and ln["frame"].get("seq") == 3
                        for ln in read_log(tmp_path)
                    )
                )
                await asyncio.sleep(0.1)
                assert not task.done()  # account recording goes on
                await stop(task)
        return statuses

    statuses = asyncio.run(main())
    assert len(market.requests) == 1  # no retry
    disc = [m for m in metas(read_log(tmp_path), "disconnect") if m["stream"] == "market"]
    assert len(disc) == 1 and disc[0]["next"] == "stop"
    if refusal == "http_401":
        assert disc[0]["http_status"] == 401
        assert disc[0]["reason"] == "HTTP 401 api_key_required"
    else:
        assert disc[0]["code"] == 4002
    assert any("market data: refused" in s for s in statuses)


def test_rest_404_fallback_and_errors_do_not_stop_recording(tmp_path):
    routes = {
        "/accounts": (200, b'{"items":[]}'),
        "/fills?account_id=acc_1&limit=100": (500, b"oops"),
    }

    async def account_script(ws, n):
        seq = await handshake(ws)
        await asyncio.sleep(0.3)
        await ws.send(event(seq + 1, T0 + 9))
        await idle(ws)

    async def main():
        with FakeRest(routes) as rest:
            async with FakeWs(account_script) as account:
                task = asyncio.create_task(
                    run_record(tmp_path, account.url, "ws://unused", rest.url)
                )
                await wait_for(
                    lambda: (
                        any(
                            ln["frame"].get("seq") == 3
                            for ln in read_log(tmp_path)
                            if ln["src"] == "account"
                        )
                        and len(rest.requests) == 5
                    )
                )
                await wait_for(
                    lambda: len([ln for ln in read_log(tmp_path) if ln["src"] == "rest"]) == 5
                )
                await stop(task)
                return rest

    rest = asyncio.run(main())
    # The risk snapshot read runs alongside; its 404 (no route) must not stop anything either.
    risk = [r for r in rest.requests if r["path"].endswith("/accounts/acc_1")]
    assert len(risk) == 1
    # The market list is read after the fallback, on the base URL that answered; its 404 waits.
    markets = [r for r in rest.requests if "markets" in r["path"]]
    assert [r["path"] for r in markets] == ["/markets?venues=all"]
    risk += markets
    assert [r["path"] for r in rest.requests if r not in risk] == [
        "/v1/accounts",
        "/accounts",
        "/fills?account_id=acc_1&limit=100",
    ]
    assert {r["method"] for r in rest.requests} == {"GET"}
    frames = [
        ln["frame"]
        for ln in read_log(tmp_path)
        if ln["src"] == "rest"
        and not ln["frame"]["path"].endswith("/accounts/acc_1")
        and "markets" not in ln["frame"]["path"]
    ]
    assert [f["status"] for f in frames] == [404, 200, 500]
    assert frames[2]["body"] == "oops"


def test_fills_page_is_read_again_after_every_new_stream(tmp_path):
    # Stage 3: fills missed during an outage reach the log through REST after the new stream.
    async def account_script(ws, n):
        await handshake(ws, stream_id=f"str_{n + 1}")
        if n == 0:
            await ws.close(4008, "too slow")  # the server starts a new stream
        else:
            await idle(ws)

    async def main():
        with FakeRest(rest_ok()) as rest:
            async with FakeWs(account_script) as account:
                task = asyncio.create_task(
                    run_record(tmp_path, account.url, "ws://unused", rest.url)
                )
                await wait_for(lambda: sum("/fills" in r["path"] for r in rest.requests) == 2)
                await stop(task)
                return rest

    rest = asyncio.run(main())
    fills = [r["path"] for r in rest.requests if "/fills" in r["path"]]
    assert fills == ["/v1/fills?account_id=acc_1&limit=100"] * 2


def test_fills_page_refused_with_429_is_read_again_after_the_pause(tmp_path, monkeypatch):
    # D60: the page holds the exits missed during an outage, so a refusal must not lose it.
    monkeypatch.setattr("blackbox.rest.MIN_RETRY_AFTER_S", 0.05)
    path = "/v1/fills?account_id=acc_1&limit=100"
    limits = {"Retry-After": "0", "X-RateLimit-Scope": "api_key", "X-RateLimit-Limit": "60"}
    statuses: list[str] = []

    async def account_script(ws, n):
        await handshake(ws)
        await idle(ws)

    def fills():
        return [
            ln["frame"]
            for ln in read_log(tmp_path)
            if ln["src"] == "rest" and ln["frame"]["path"] == path
        ]

    async def main():
        with FakeRest(rest_ok()) as rest:
            rest.once[path] = [(429, b'{"error":"rate_limited"}', limits)] * 2
            async with FakeWs(account_script) as account:
                task = asyncio.create_task(
                    run_record(tmp_path, account.url, "ws://unused", rest.url, statuses=statuses)
                )
                await wait_for(lambda: len(fills()) == 3)
                await stop(task)

    asyncio.run(main())
    frames = fills()
    assert [f["status"] for f in frames] == [429, 429, 200]
    assert frames[0]["limits"] == limits
    assert "limits" not in frames[2]
    assert any("request limit is reached" in s for s in statuses)


def test_rate_limit_warning_is_logged_and_shown_once(tmp_path):
    warning = {"X-RateLimit-Warning": "hourly limit"}
    statuses: list[str] = []

    async def main():
        with FakeRest({"/v1/accounts": (200, b"{}")}) as rest:
            rest.once["/v1/accounts"] = [(200, b"{}", warning)] * 2
            log = RawLog(tmp_path)
            reader = RestReader(rest.url, FAKE_KEY, log, status=statuses.append)
            for _ in range(3):
                await reader.get("/accounts", quiet=True)
            await reader.aclose()
            log.close()

    asyncio.run(main())
    frames = [ln["frame"] for ln in read_log(tmp_path) if ln["src"] == "rest"]
    assert [f.get("limits") for f in frames] == [warning, warning, None]
    assert [s for s in statuses if "warns" in s] == [
        "REST: the firm warns that GET requests are above its limit"
    ]


def test_watchdog_resumes_a_silent_stream(tmp_path):
    async def account_script(ws, n):
        if n == 0:
            await handshake(ws)
            await asyncio.sleep(5)  # silent: no heartbeat
        else:
            await ws.send(hello("str_1", resumed=True))
            await idle(ws)

    async def main():
        async with FakeWs(account_script) as account:
            log = RawLog(tmp_path)
            stream = AccountStream(account.url, FAKE_KEY, log, sleep=no_sleep, watchdog_s=0.3)
            task = asyncio.create_task(stream.run())
            await wait_for(lambda: len(account.requests) == 2)
            await stop(task)
            log.close()
            return account

    account = asyncio.run(main())
    disc = metas(read_log(tmp_path), "disconnect")[0]
    assert disc["reason"] == "watchdog: no frames for 0.3 s" and disc["next"] == "resume"
    assert disc["delay_s"] <= 5.0
    assert "resume=str_1" in account.requests[1]["path"]
