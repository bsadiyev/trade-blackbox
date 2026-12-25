"""Telegram (stage 8, D42): configuration, the Bot API client, the outbox, who gets what, the
settings lock on the second recipient, and that the token never shows up anywhere."""

from __future__ import annotations

import asyncio
import json
import threading
from pathlib import Path

import httpx
import pytest
from fakes import FakeRest, FakeWs, earlier_trade, wait_for
from test_alerts import long_trade, loss
from test_live_alerts import Clock, arrived, file_alerts, make, run_live
from test_rebuild import T0
from test_record import handshake, idle, rest_ok, run_record, stop

from blackbox import __main__ as cli
from blackbox import telegram as tg
from blackbox.alerts import parse
from blackbox.alerts.engine import Alert
from blackbox.alerts.lock import apply_lock, describe_change, lock_for_day, settings_from_record
from blackbox.config import ConfigError, load_telegram_config, mask_token
from blackbox.rebuild import read_log
from blackbox.view import _Status

S = 1000
# Built at run time, so no token-shaped string sits in the repository (test_no_secrets).
TOKEN = "123456789:" + "T" * 35
CHAT, SECOND = "1001", "2002"


# --------------------------------------------------------------------------- configuration


def test_no_token_means_telegram_is_off():
    assert load_telegram_config({}) is None
    assert load_telegram_config({"TG_CHAT_ID": CHAT}) is None


def test_config_reads_token_and_chat_ids_and_masks_them():
    cfg = load_telegram_config(
        {"TG_BOT_TOKEN": TOKEN, "TG_CHAT_ID": CHAT, "TG_SECOND_CHAT_ID": "-" + SECOND}
    )
    assert (cfg.token, cfg.chat_id, cfg.second_chat_id) == (TOKEN, CHAT, "-" + SECOND)
    for text in (repr(cfg), str(cfg), f"{cfg}"):
        assert TOKEN not in text and "T" * 10 not in text
        assert CHAT not in text and SECOND not in text
        assert "123456789:***" in text
    assert mask_token(TOKEN) == "123456789:***"
    assert mask_token("garbage") == "***"


@pytest.mark.parametrize(
    "env",
    [
        {"TG_BOT_TOKEN": "123456789"},
        {"TG_BOT_TOKEN": "abc:" + "T" * 35},
        {"TG_BOT_TOKEN": TOKEN, "TG_CHAT_ID": "@me"},
        {"TG_BOT_TOKEN": TOKEN, "TG_SECOND_CHAT_ID": "12 34"},
    ],
)
def test_bad_values_are_refused_without_echoing_them(env):
    with pytest.raises(ConfigError) as err:
        load_telegram_config(env)
    for value in env.values():
        assert value not in str(err.value)


# --------------------------------------------------------------------------- Bot API client


class Api:
    """Fake Bot API behind httpx.MockTransport; `answers` are (status, body) in order."""

    def __init__(self, *answers):
        self.answers = list(answers)
        self.requests: list[httpx.Request] = []
        self.slept: list[float] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        status, body = self.answers.pop(0) if self.answers else (200, {"ok": True, "result": {}})
        if isinstance(body, Exception):
            raise body
        return httpx.Response(status, json=body)

    def bot(self) -> tg.Bot:
        return tg.Bot(TOKEN, transport=httpx.MockTransport(self), sleep=self.slept.append)

    def sent(self) -> list[tuple[str, str]]:
        out = []
        for r in self.requests:
            body = json.loads(r.content)
            out.append((body["chat_id"], body["text"]))
        return out


def test_send_posts_to_the_bot_api():
    api = Api()
    api.bot().send(CHAT, "hello")
    (req,) = api.requests
    assert req.method == "POST"
    assert str(req.url) == f"https://api.telegram.org/bot{TOKEN}/sendMessage"
    assert json.loads(req.content) == {
        "chat_id": CHAT,
        "text": "hello",
        "disable_web_page_preview": True,
    }


def test_long_text_is_cut_to_the_api_limit():
    api = Api()
    api.bot().send(CHAT, "x" * 5000)
    (_, text) = api.sent()[0]
    assert len(text) == tg.MAX_TEXT and text.endswith("…")


@pytest.mark.parametrize(
    "answer, words",
    [
        ((0, httpx.ConnectError(f"cannot reach https://api.telegram.org/bot{TOKEN}/x")), "network"),
        ((401, {"ok": False, "error_code": 401, "description": "Unauthorized"}), "token"),
        ((400, {"ok": False, "description": "Bad Request: chat not found"}), "chat not found"),
        ((502, "not json"), "HTTP 502"),
    ],
)
def test_errors_never_carry_the_token(answer, words):
    with pytest.raises(tg.TelegramError) as err:
        Api(answer, answer, answer).bot().send(CHAT, "x")  # network errors and 5xx are retried
    text = str(err.value)
    assert words in text
    assert TOKEN not in text and "T" * 10 not in text and "api.telegram.org" not in text
    assert err.value.__cause__ is None
    assert err.value.__context__ is None or err.value.__suppress_context__


def test_network_errors_and_5xx_are_tried_again():
    fail = (0, httpx.ConnectError("x"))
    api = Api(fail, (502, {"ok": False}), (200, {"ok": True}))
    api.bot().send(CHAT, "x")
    assert len(api.requests) == 3 and api.slept == list(tg.NETWORK_WAITS_SEC)

    api = Api(fail, fail, fail, (200, {"ok": True}))
    with pytest.raises(tg.Transient):
        api.bot().send(CHAT, "x")
    assert len(api.requests) == 3


def test_refusals_are_not_tried_again():
    api = Api((400, {"ok": False, "description": "Bad Request: chat not found"}))
    with pytest.raises(tg.TelegramError):
        api.bot().send(CHAT, "x")
    assert len(api.requests) == 1 and api.slept == []


def test_day_summary_reports_each_recipient():
    fail = (0, httpx.ConnectError("x"))
    statuses: list[str] = []
    box, _ = outbox(Api(fail, fail, fail, (200, {"ok": True})), statuses)
    t = tg.Telegram(box, CHAT, SECOND, True, True)
    assert t.day_summary(["line"], []) == [
        ("you", "sendMessage: network error (ConnectError)"),
        ("the second recipient", None),
    ]


def test_429_carries_retry_after():
    body = {"ok": False, "error_code": 429, "parameters": {"retry_after": 7}}
    with pytest.raises(tg.RateLimited) as err:
        Api((429, body)).bot().send(CHAT, "x")
    assert err.value.retry_after == 7


def test_chats_lists_who_wrote_to_the_bot():
    updates = [
        {"update_id": 1, "message": {"chat": {"id": 1001, "type": "private", "first_name": "A"}}},
        {"update_id": 2, "message": {"chat": {"id": 1001, "type": "private", "first_name": "A"}}},
        {"update_id": 3, "message": {"chat": {"id": -5, "type": "group", "title": "G"}}},
        {"update_id": 4, "callback_query": {}},
    ]
    chats = Api((200, {"ok": True, "result": updates})).bot().chats()
    assert [(c["id"], c["type"], c["name"]) for c in chats] == [
        ("1001", "private", "A"),
        ("-5", "group", "G"),
    ]


# --------------------------------------------------------------------------- outbox


class FakeTime:
    def __init__(self):
        self.t = 100.0
        self.slept: list[float] = []

    def clock(self) -> float:
        return self.t

    def sleep(self, sec: float) -> None:
        self.slept.append(round(sec, 3))
        self.t += sec


def outbox(api: Api, statuses: list[str] | None = None, **kw) -> tuple[tg.Outbox, FakeTime]:
    t = FakeTime()
    box = tg.Outbox(
        api.bot(),
        status=(statuses if statuses is not None else []).append,
        sleep=t.sleep,
        clock=t.clock,
        **kw,
    )
    return box, t


def test_one_message_per_second_per_chat():
    api = Api()
    box, t = outbox(api)
    assert box.deliver(CHAT, "1") and box.deliver(SECOND, "2") and box.deliver(CHAT, "3")
    assert t.slept == [1.0]  # only the second message to the same chat waits
    assert box.sent == 3


def test_a_message_beside_the_thread_waits_for_its_turn():
    """A notice of the recorder goes out while an alert is on its way (`unattended.Notices`)."""
    sent: list[tuple[str, float]] = []
    t = FakeTime()

    class Bot:
        def send(self, chat_id, text):
            sent.append((text, t.t))
            if text == "1":
                assert box.deliver(CHAT, "2")  # nothing is locked while a message is on its way
                assert box.deliver(SECOND, "other chat")

    box = tg.Outbox(Bot(), status=print, sleep=t.sleep, clock=t.clock)
    assert box.deliver(CHAT, "1") and box.deliver(CHAT, "3")
    assert sent == [("1", 100.0), ("2", 101.0), ("other chat", 101.0), ("3", 102.0)]


def test_the_connection_stays_open_while_a_message_is_on_its_way():
    gate, closed = threading.Event(), []

    class SlowBot:
        def send(self, chat_id, text):
            gate.wait(5)

        def close(self):
            closed.append(True)

    box = tg.Outbox(SlowBot(), status=print, sleep=lambda s: None)
    box.close_bot()  # nothing was ever sent
    assert closed == [True]
    box.put(CHAT, "1")
    box.close(timeout=0.05)
    box.close_bot()
    assert closed == [True] and box.sent == 0
    gate.set()
    box._thread.join(5)
    box.close_bot()
    assert closed == [True, True] and box.sent == 1


def test_429_waits_and_retries_once():
    limited = (429, {"ok": False, "error_code": 429, "parameters": {"retry_after": 3}})
    api = Api(limited, (200, {"ok": True}))
    box, t = outbox(api)
    assert box.deliver(CHAT, "x")
    assert 3 in t.slept and box.sent == 1 and box.errors == 0

    statuses: list[str] = []
    box, _ = outbox(Api(limited, limited), statuses)
    assert not box.deliver(CHAT, "x")
    assert box.errors == 1 and "too many requests" in statuses[0]


def test_retry_after_is_capped():
    limited = (429, {"ok": False, "error_code": 429, "parameters": {"retry_after": 3600}})
    box, t = outbox(Api(limited, (200, {"ok": True})))
    box.deliver(CHAT, "x")
    assert max(t.slept) == tg.MAX_RETRY_AFTER_SEC


def test_failures_are_reported_without_the_token_and_not_every_time():
    fail = (0, httpx.ConnectError(f"https://api.telegram.org/bot{TOKEN}/sendMessage"))
    statuses: list[str] = []
    box, _ = outbox(Api(*[fail] * 36), statuses)  # 3 tries per message
    for _ in range(12):
        assert not box.deliver(CHAT, "x")
    assert box.errors == 12
    assert len(statuses) == 2  # the 1st and the 10th
    assert all(TOKEN not in s and "api.telegram.org" not in s for s in statuses)


def test_outbox_thread_sends_in_order_and_drops_overflow():
    gate = threading.Event()
    sent: list[str] = []

    class SlowBot:
        def send(self, chat_id, text):
            gate.wait(2)
            sent.append(text)

    statuses: list[str] = []
    box = tg.Outbox(SlowBot(), status=statuses.append, sleep=lambda s: None, queue_size=3)
    results = [box.put(CHAT, str(i)) for i in range(6)]
    assert results.count(False) >= 2  # never blocks: overflow is dropped
    gate.set()
    box.close(timeout=2)
    assert sent == [str(i) for i, ok in enumerate(results) if ok]
    assert box.dropped == results.count(False)
    assert "dropped" in statuses[-1] and "alerts_<day>.jsonl" in statuses[-1]


def test_unexpected_error_does_not_end_the_thread():
    calls = []

    class BrokenBot:
        def send(self, chat_id, text):
            calls.append(text)
            if text == "1":
                raise RuntimeError(f"boom {TOKEN}")

    statuses: list[str] = []
    box = tg.Outbox(BrokenBot(), status=statuses.append, sleep=lambda s: None)
    box.put(CHAT, "1")
    box.put(CHAT, "2")
    box.close(timeout=2)
    assert calls == ["1", "2"] and box.sent == 1
    assert all(TOKEN not in s for s in statuses)


# --------------------------------------------------------------------------- who gets what


def alert(severity="pause", account=1, code="fast_reentry") -> Alert:
    return Alert(
        time=T0,
        account=account,
        rule=code,
        template=code,
        code=code,
        severity=severity,
        message="Entry 20 s after a loss",
        params_id="x",
        trade_no=2,
        symbol="BTCUSDT",
    )


class Box:
    def __init__(self):
        self.put_calls: list[tuple[str, str]] = []
        self.delivered: list[tuple[str, str]] = []
        self.sent = 0

    def put(self, chat_id, text):
        self.put_calls.append((chat_id, text))
        return True

    def deliver(self, chat_id, text):
        self.delivered.append((chat_id, text))
        self.sent += 1
        return True


def telegram(chat=CHAT, second=SECOND, summary=True, second_on=True) -> tg.Telegram:
    return tg.Telegram(Box(), chat, second, summary, second_on)


def test_trader_gets_alerts_of_telegram_rules_second_gets_limits_only():
    t = telegram()
    t.alert(alert("pause"), to_trader=True)
    t.alert(alert("violation"), to_trader=False)
    t.alert(alert("limit", code="daily_limit"), to_trader=False)
    t.alert(alert("limit", code="daily_limit"), to_trader=True)
    chats = [c for c, _ in t.outbox.put_calls]
    assert chats == [CHAT, SECOND, CHAT, SECOND]
    assert t.outbox.put_calls[1][1].startswith("Trade Blackbox, as second recipient:")


@pytest.mark.parametrize("second, on", [("", True), (SECOND, False)])
def test_second_recipient_needs_the_setting_and_a_chat_id(second, on):
    t = telegram(second=second, second_on=on)
    assert not t.second_reachable
    t.alert(alert("limit"), to_trader=True)
    t.day_summary(["day 2026-12-09 (New York): no trades"], [])
    assert {c for c, _ in t.outbox.put_calls + t.outbox.delivered} == {CHAT}


def test_summary_setting_is_the_traders_own():
    t = telegram(summary=False)
    t.day_summary(["line"], ["note"])
    assert [c for c, _ in t.outbox.delivered] == [SECOND]
    text = t.outbox.delivered[0][1]
    assert text.splitlines() == [
        "Trade Blackbox, day summary (as second recipient)",
        "line",
        "",
        "note",
    ]


def test_alert_text_has_no_ids():
    text = tg.alert_text(alert("pause"))
    assert text.splitlines() == [
        "⚠️ Rule break · fast re-entry after a loss",
        "Entry 20 s after a loss",
        "BTCUSDT, trade 2",
    ]
    assert "account 2" in tg.alert_text(alert(account=2))  # numbered, never an account id


# --------------------------------------------------------------------------- live alerts


def test_live_alerts_go_to_telegram_after_catch_up_only(tmp_path):
    t = telegram(second_on=False)
    clock = Clock(T0)
    rules = {"fast_reentry": {"channels": ["telegram"]}, "loss_streak": {"channels": ["console"]}}
    live, _ = make(tmp_path, rules, clock)
    live.telegram = t
    early = [arrived(r) for r in [*loss(0, "a"), *loss(10 * S, "b")]]
    run_live(live, clock, early)  # catching up: notify_from is None
    assert t.outbox.put_calls == []
    live.notify_from = 0
    run_live(live, clock, [arrived(r) for r in long_trade(45 * S, "c", S)])
    live.close()
    codes = [r["code"] for r in file_alerts(tmp_path)]
    assert "loss_streak" in codes and "fast_reentry" in codes
    texts = [text for _, text in t.outbox.put_calls]
    assert len(texts) == 1 and "fast re-entry" in texts[0]


# --------------------------------------------------------------------------- settings and lock


def test_telegram_section_defaults_and_errors():
    s = parse({})
    assert s.telegram == {"summary": True, "second_recipient": False}
    assert parse({"telegram": {"second_recipient": True}}).telegram["second_recipient"] is True
    with pytest.raises(Exception) as err:
        parse({"telegram": {"second_recipient": "yes", "chat_id": 1}})
    assert "telegram.second_recipient" in str(err.value) and "telegram.chat_id" in str(err.value)


def _settings(second: bool, summary: bool = True):
    return parse({"telegram": {"second_recipient": second, "summary": summary}})


def test_second_recipient_off_waits_for_the_next_trading_day():
    effective, changes = apply_lock(_settings(True), _settings(False))
    assert effective.telegram["second_recipient"] is True
    (c,) = changes
    assert (c["section"], c["param"], c["direction"], c["applied"]) == (
        "telegram",
        "second_recipient",
        "looser",
        False,
    )
    assert c["rule"] is None
    text = describe_change(c)
    assert text == "telegram.second_recipient true -> false (looser): from the next trading day"


def test_second_recipient_on_applies_at_once():
    effective, changes = apply_lock(_settings(False), _settings(True))
    assert effective.telegram["second_recipient"] is True
    assert [(c["direction"], c["applied"]) for c in changes] == [("tighter", True)]


def test_summary_is_not_locked():
    effective, changes = apply_lock(_settings(True, summary=True), _settings(True, summary=False))
    assert effective.telegram["summary"] is False and changes == []


def test_lock_record_round_trip_and_records_before_stage_8(tmp_path):
    _, record = lock_for_day(_settings(True), tmp_path / "none.jsonl")
    back = settings_from_record(record["effective"])
    assert back.telegram == {"summary": True, "second_recipient": True}
    old = dict(record["effective"])
    del old["telegram"]
    assert settings_from_record(old).telegram["second_recipient"] is False


def test_restart_with_the_second_recipient_removed_keeps_it(tmp_path):
    log = tmp_path / "events_2026-12-09.jsonl"
    earlier_trade(tmp_path)
    _, first = lock_for_day(_settings(True), log)
    log.write_text(
        json.dumps({"recv_ms": T0, "src": "meta", "frame": {"type": "alert_settings", **first}})
        + "\n",
        encoding="utf-8",
    )
    effective, second = lock_for_day(_settings(False), log)
    assert effective.telegram["second_recipient"] is True
    assert [c["applied"] for c in second["changes"]] == [False]


# --------------------------------------------------------------------------- day notes, report


def meta(kind, **fields):
    return {"recv_ms": T0, "src": "meta", "frame": {"type": kind, **fields}}


def test_session_notes():
    change = {"rule": "x", "param": "max", "applied": False}
    records = [
        meta("alert_settings", changes=[change, {**change, "applied": True}]),
        meta("alert_settings", carried=True, changes=[change]),  # repeated at a new day: skip
        meta("alerts_off"),
        meta("telegram", second_recipient=True, second_reachable=False),
        meta("telegram", second_recipient=False, second_reachable=False),
    ]
    assert tg.session_notes(records) == [
        "settings: 2 changes during the day, 1 looser (from tomorrow)",
        "started without alerts: 1 time",
        "second recipient on, but not reachable at a start (no chat id or token)",
    ]
    assert tg.session_notes([meta("telegram", second_recipient=True, second_reachable=True)]) == []


def test_view_shows_an_unreachable_second_recipient():
    status = _Status()
    status.feed(meta("telegram", trader=True, second_recipient=True, second_reachable=False))
    status.feed(meta("telegram", trader=True, second_recipient=True, second_reachable=True))
    assert status.second_unreachable == [T0]


def test_record_logs_who_gets_messages_without_ids(tmp_path):
    async def account_script(ws, n):
        await handshake(ws)
        await idle(ws)

    meta_fields = {
        "trader": True,
        "summary": True,
        "second_recipient": True,
        "second_reachable": False,
    }
    statuses: list[str] = []

    async def main():
        with FakeRest(rest_ok()) as rest:
            async with FakeWs(account_script) as account:
                task = asyncio.create_task(
                    run_record(
                        tmp_path,
                        account.url,
                        "ws://unused",
                        rest.url,
                        statuses=statuses,
                        telegram_meta=meta_fields,
                    )
                )
                await wait_for(lambda: any(s.startswith("recording") for s in statuses))
                await stop(task)

    asyncio.run(main())
    (log,) = tmp_path.glob("events_*.jsonl")
    frames = [r["frame"] for r in read_log(log) if r["src"] == "meta"]
    (rec,) = [f for f in frames if f["type"] == "telegram"]
    assert rec == {
        "type": "telegram",
        "trader": True,
        "summary": True,
        "second_recipient": True,
        "second_reachable": False,
    }


# --------------------------------------------------------------------------- command line


@pytest.fixture
def no_env(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)  # no .env here
    for name in ("TG_BOT_TOKEN", "TG_CHAT_ID", "TG_SECOND_CHAT_ID"):
        monkeypatch.delenv(name, raising=False)
    return monkeypatch


def fake_bot(monkeypatch, api: Api):
    real = tg.Bot
    monkeypatch.setattr(
        tg,
        "Bot",
        lambda token: real(token, transport=httpx.MockTransport(api), sleep=api.slept.append),
    )


def test_check_shows_the_masked_token_only(no_env, tmp_path, capsys):
    no_env.setenv("FP_ENV", "sandbox")
    no_env.setenv("FP_API_KEY", "fp_test_" + "a" * 24)
    no_env.setenv("FP_DATA_DIR", str(tmp_path))
    assert cli.main(["check"]) == 0
    assert "telegram     : off (TG_BOT_TOKEN not set)" in capsys.readouterr().out
    no_env.setenv("TG_BOT_TOKEN", TOKEN)
    no_env.setenv("TG_CHAT_ID", CHAT)
    assert cli.main(["check"]) == 0
    out = capsys.readouterr().out
    assert "bot 123456789:***, chat id set, no second chat id" in out
    assert TOKEN not in out and CHAT not in out


def test_chat_id_command_lists_chats(no_env, capsys):
    no_env.setenv("TG_BOT_TOKEN", TOKEN)
    updates = [{"message": {"chat": {"id": 1001, "type": "private", "first_name": "A"}}}]
    api = Api(
        (200, {"ok": True, "result": {"username": "my_bot"}}),
        (200, {"ok": True, "result": updates}),
    )
    fake_bot(no_env, api)
    assert cli.main(["telegram", "chat-id"]) == 0
    out = capsys.readouterr().out
    assert "bot @my_bot (123456789:***)" in out and "1001  private  A" in out
    assert TOKEN not in out


def test_chat_id_command_without_messages(no_env, capsys):
    no_env.setenv("TG_BOT_TOKEN", TOKEN)
    fake_bot(no_env, Api((200, {"ok": True, "result": {"username": "b"}}), (200, {"ok": True})))
    assert cli.main(["telegram", "chat-id"]) == 1
    assert "send /start" in capsys.readouterr().out


def test_test_command_sends_to_each_configured_chat(no_env, capsys):
    no_env.setenv("TG_BOT_TOKEN", TOKEN)
    no_env.setenv("TG_CHAT_ID", CHAT)
    no_env.setenv("TG_SECOND_CHAT_ID", SECOND)
    api = Api((200, {"ok": True, "result": {"username": "b"}}))
    fake_bot(no_env, api)
    assert cli.main(["telegram", "test"]) == 0
    posted = [json.loads(r.content).get("chat_id") for r in api.requests[1:]]
    assert posted == [CHAT, SECOND]
    out = capsys.readouterr().out
    assert "TG_CHAT_ID: test message sent" in out and "TG_SECOND_CHAT_ID: test message sent" in out


def test_refused_token_is_reported_without_it(no_env, capsys):
    no_env.setenv("TG_BOT_TOKEN", TOKEN)
    fake_bot(no_env, Api((401, {"ok": False, "description": "Unauthorized"})))
    assert cli.main(["telegram", "test"]) == 1
    err = capsys.readouterr().err
    assert "check TG_BOT_TOKEN" in err and TOKEN not in err


def test_telegram_command_without_a_token(no_env, capsys):
    assert cli.main(["telegram", "test"]) == 2
    assert "TG_BOT_TOKEN is not set" in capsys.readouterr().err


def test_day_summaries_after_record(tmp_path, capsys):
    day = "2026-11-16"
    sample = Path(__file__).resolve().parents[2] / "examples" / "sample"
    (tmp_path / f"events_{day}.jsonl").write_bytes((sample / f"events_{day}.jsonl").read_bytes())
    t = telegram()
    start = next(iter(read_log(tmp_path / f"events_{day}.jsonl")))["recv_ms"]
    cli._telegram_summaries(tmp_path, start, start, t)
    assert [c for c, _ in t.outbox.delivered] == [CHAT, SECOND]
    mine = t.outbox.delivered[0][1].splitlines()
    assert mine[0] == "Trade Blackbox, day summary" and mine[1].startswith(f"day {day} (New York)")
    out = capsys.readouterr().out
    assert "telegram: day summary 2026-11-16 sent to you" in out
    assert "telegram: day summary 2026-11-16 sent to the second recipient" in out
