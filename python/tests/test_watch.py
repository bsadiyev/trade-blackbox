"""The mails about an interrupted recording (D132): when they come, how many, and to whom."""

# ruff: noqa: F811 (the fixture `env` of test_site_keys, imported so that pytest finds it here)

from __future__ import annotations

import asyncio
from datetime import UTC, datetime

import pytest

pytest.importorskip("starlette")
pytest.importorskip("argon2")
pytest.importorskip("nacl")

from test_site_keys import GOOD, SITE, connect, env, post, trader, uid  # noqa: E402, F401
from test_workers import make, put, settle  # noqa: E402

from blackbox.site.supervisor import SupervisorDown  # noqa: E402
from blackbox.site.watch import RecordingWatch  # noqa: E402

MIN = 60
START = datetime(2026, 12, 14, 19, 5, tzinfo=UTC).timestamp()  # 14:05 in New York
STOPPED = "Trade Blackbox: recording stopped"
BACK = "Trade Blackbox: recording is back"
REFUSED = "Trade Blackbox: the firm refused your API key"


class Answers:
    """The supervisor: what it says of each trader; `down`: it does not answer."""

    def __init__(self, clock) -> None:
        self.clock = clock
        self.down = False
        self.of: dict[int, dict] = {}
        self.asked = 0

    def ask(self, request: dict) -> dict:
        assert request["op"] == "status"
        self.asked += 1
        if self.down:
            raise SupervisorDown
        return self.of[request["uid"]]

    def says(self, user_id: int, recording, state: str = "running", ago_s: float = 0) -> None:
        changed = int((self.clock.t - ago_s) * 1000)
        worker = {"state": state, "recording": recording, "changed_ms": changed}
        self.of[user_id] = {"ok": True, "key": True, "worker": worker}


class World:
    def __init__(self, e, *names: str) -> None:
        self.e = e
        self.clock = e["clock"]
        self.clock.t = START - 3600
        self.traders = {n: trader(e, f"{n}@example.com") for n in names}
        self.ids = {n: uid(e, f"{n}@example.com") for n in names}
        for c in self.traders.values():
            assert connect(c).status_code == 200
        self.clock.t = START
        self.answers = Answers(self.clock)
        for user_id in self.ids.values():
            self.answers.says(user_id, True)
        self.lines: list[str] = []
        self.again()
        self.look()
        self.seen = len(e["box"].sent)

    def again(self) -> None:
        """The website starts again: only `app.db` is left of what it knew."""
        self.watch = RecordingWatch(self.e["accounts"], self.answers, status=self.lines.append)

    def look(self, minutes: int = 0) -> None:
        """Now, or once a minute for so long."""
        for _ in range(minutes):
            self.clock.t += MIN
            self.watch.look()
        if not minutes:
            self.watch.look()

    def mails(self) -> list[tuple[str, str, str]]:
        """What was sent since the last call."""
        new = self.e["box"].sent[self.seen :]
        self.seen += len(new)
        return new


def test_told_after_five_minutes_and_when_it_is_back(env):
    w = World(env, "a", "b")
    a = w.ids["a"]
    w.answers.says(a, False)
    w.look(4)
    assert w.mails() == []
    w.look(20)
    ((to, subject, text),) = w.mails()  # once, and only to the trader it happened to
    assert (to, subject) == ("a@example.com", STOPPED)
    assert text == (
        "Recording stopped at 14:05 New York time. While this lasts, trades are not recorded and "
        "no alert can come. It keeps trying by itself."
    )
    w.clock.t += 2 * MIN
    w.answers.says(a, True)
    w.look(1)
    w.look(5)
    ((to, subject, text),) = w.mails()
    assert (to, subject) == ("a@example.com", BACK)
    assert text == (
        "Recording is back since 14:31 New York time, after 26 min. "
        "A trade that closed or changed in between is flagged."
    )
    assert not any("@" in line for line in w.lines)  # the log names the trader by number


def test_a_short_interruption_is_not_told(env):
    w = World(env, "a")
    for _ in range(5):
        w.answers.says(w.ids["a"], False)
        w.look(4)
        w.answers.says(w.ids["a"], True)
        w.look(1)
    assert w.mails() == []


def test_a_silence_the_worker_reports_late_is_told_from_its_beginning(env):
    w = World(env, "a")
    w.clock.t += 5 * MIN
    w.answers.says(w.ids["a"], False, ago_s=5 * MIN)
    w.look()
    ((_, _, text),) = w.mails()
    assert "stopped at 14:05 New York time." in text


def test_two_interruptions_a_day_are_told_and_no_more(env):
    w = World(env, "a")
    a = w.ids["a"]
    told = []
    for _ in range(4):
        w.answers.says(a, False)
        w.look(10)
        w.answers.says(a, True)
        w.look(10)
        told += w.mails()
    assert [subject for _, subject, _ in told] == [STOPPED, BACK, STOPPED, BACK]
    assert "third" not in told[0][2] and "No mail comes about a third" in told[2][2]
    # one that lasts is told once a day has passed since the first, with its date
    w.answers.says(a, False)
    w.look(24 * 60)
    ((_, subject, text),) = w.mails()
    assert subject == STOPPED and "at 15:25 New York time on 14 December." in text


def test_a_refused_key_is_told_at_once_and_once(env):
    w = World(env, "a")
    a = w.ids["a"]
    w.answers.says(a, False, "refused")
    w.look(1)
    ((to, subject, text),) = w.mails()
    assert (to, subject) == ("a@example.com", REFUSED)
    assert f"{SITE}/app#connection" in text and "Read Only" in text
    w.look(30)
    # the supervisor starts again and tries the key once more
    w.answers.says(a, False, "running")
    w.look(1)
    w.answers.says(a, False, "refused")
    w.again()
    w.look(30)
    assert w.mails() == []


def test_a_key_refused_after_a_silence_is_told_too(env):
    w = World(env, "a")
    w.answers.says(w.ids["a"], False)
    w.look(6)
    w.answers.says(w.ids["a"], False, "refused")
    w.look(3)
    assert [m[1] for m in w.mails()] == [STOPPED, REFUSED]


def test_another_key_ends_the_interruption_without_a_mail(env):
    w = World(env, "a")
    a, c = w.ids["a"], w.traders["a"]
    w.answers.says(a, False, "refused")
    w.look(3)
    assert len(w.mails()) == 1
    assert post(c, "key/disconnect").status_code == 200
    assert connect(c).status_code == 200  # within the same minute
    w.mails()  # the mails about the key itself
    w.answers.says(a, True)
    w.look(3)
    assert w.mails() == []
    # a new key that does not record is told like any other, once
    assert post(c, "key/disconnect").status_code == 200
    assert connect(c).status_code == 200
    w.mails()
    w.answers.says(a, False, ago_s=1)  # its worker started a moment before the site noted the key
    w.look(30)
    assert [m[1] for m in w.mails()] == [STOPPED]


def test_a_trader_who_disconnected_hears_nothing(env):
    w = World(env, "a")
    w.answers.says(w.ids["a"], False)
    w.look(6)
    assert len(w.mails()) == 1
    assert post(w.traders["a"], "key/disconnect").status_code == 200
    w.mails()
    w.look(10)
    assert w.mails() == []


def test_a_recording_that_does_not_come_back_by_itself_says_what_to_do(env):
    w = World(env, "a", "b")
    w.answers.says(w.ids["a"], False, "failed")
    w.answers.of[w.ids["b"]] = {"ok": True, "key": False, "worker": None}
    w.look(6)
    mails = w.mails()
    assert [m[0] for m in mails] == ["a@example.com", "b@example.com"]
    for _, subject, text in mails:
        assert subject == STOPPED and "does not start again by itself" in text
        assert "keeps trying" not in text and f"{SITE}/app#connection" in text


def test_a_restart_of_the_website_neither_repeats_nor_forgets(env):
    w = World(env, "a")
    w.answers.says(w.ids["a"], False)
    w.look(6)
    assert [m[1] for m in w.mails()] == [STOPPED]
    w.again()
    w.look(10)
    assert w.mails() == []
    w.again()
    w.answers.says(w.ids["a"], True)
    w.look(1)
    assert [m[1] for m in w.mails()] == [BACK]


def test_a_supervisor_that_does_not_answer_records_nobody(env):
    w = World(env, "a", "b")
    w.answers.down = True
    asked = w.answers.asked
    w.look(3)
    assert w.answers.asked == asked + 3  # one question a minute, not one for each trader
    w.answers.down = False  # up again; its workers have not connected yet, one has not started
    w.answers.says(w.ids["a"], False)
    w.answers.of[w.ids["b"]] = {"ok": True, "key": True, "worker": None}
    w.look(4)
    mails = w.mails()
    assert [m[:2] for m in mails] == [("a@example.com", STOPPED), ("b@example.com", STOPPED)]
    assert all("stopped at 14:06" in text for _, _, text in mails)  # when it went, not came


def test_a_short_restart_of_the_supervisor_is_not_told(env):
    w = World(env, "a")
    w.answers.down = True
    w.look(3)
    w.answers.down = False
    w.answers.says(w.ids["a"], True)
    w.look(10)
    w.answers.down = True
    w.look(4)
    assert w.mails() == []


@pytest.mark.parametrize(
    "answer",
    [
        {"ok": True, "key": True, "worker": {"state": "running", "since_ms": 1}},  # before 0.4.15
        {"ok": True, "key": True, "worker": {"state": "running", "recording": None}},
        {"ok": False, "reason": "bad"},
    ],
)
def test_a_release_that_does_not_say_is_no_interruption(env, answer):
    w = World(env, "a")
    w.answers.of[w.ids["a"]] = answer
    w.look(30)
    assert w.mails() == []


def test_a_mail_that_fails_does_not_stop_the_look(env):
    w = World(env, "a", "b")
    real = env["box"].send

    def send(to, subject, body):
        if to == "a@example.com":
            raise OSError("no network")
        real(to, subject, body)

    env["box"].send = send
    for user_id in w.ids.values():
        w.answers.says(user_id, False)
    w.look(6)
    assert [m[0] for m in w.mails()] == ["b@example.com"]


def test_what_was_told_is_forgotten_a_day_after_it_is_over(env):
    w = World(env, "a")
    w.answers.says(w.ids["a"], False)
    w.look(6)
    w.answers.says(w.ids["a"], True)
    w.look(1)
    count = "SELECT COUNT(*) FROM interruptions"
    assert env["accounts"].store.one(count)[0] == 1
    w.clock.t += 24 * 3600
    w.look()
    assert env["accounts"].store.one(count)[0] == 0


def test_the_supervisor_and_the_website_speak_of_the_same(env, tmp_path):
    """The real supervisor and its workers, asked by the watch."""
    w = World(env, "a")
    a = w.ids["a"]

    async def go():
        sup, workers, launcher, _, _ = make(tmp_path / "sup", clock=w.clock)
        await sup.handle(put(sup, a, GOOD))
        await settle()

        class Direct:
            def ask(self, request):
                return waiting(sup.handle(request))

        w.answers = Direct()
        w.again()
        launcher.outputs[0]("12:00:00 account stream: up")
        w.look(6)
        assert w.mails() == []
        now = int(w.clock.t * 1000)
        launcher.outputs[0](f"12:00:00 account stream: down since {now - 5 * 60_000}")
        w.look(1)
        assert [m[1] for m in w.mails()] == [STOPPED]
        launcher.outputs[0]("12:00:00 account stream: up")
        w.look(1)
        assert [m[1] for m in w.mails()] == [BACK]
        launcher.handles[0].end(3)
        await settle()
        w.look(1)
        assert [m[1] for m in w.mails()] == [REFUSED]
        await workers.stop_all()

    def waiting(coro):
        try:
            coro.send(None)  # `status` waits for nothing
        except StopIteration as done:
            return done.value
        raise AssertionError("the answer needed the loop")

    asyncio.run(go())
