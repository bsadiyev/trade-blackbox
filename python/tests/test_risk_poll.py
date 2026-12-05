"""Account risk snapshots (D25): when `GET /accounts/{id}` is read, and the limits around it.

Scheduling is checked on a fake clock by calling `next_read` and `_read` directly; one test runs the
real loop. Frames follow the shapes of the 2026-12-02 scenario fixture (nested `position`).
"""

from __future__ import annotations

import asyncio

import pytest

from blackbox.risk_poll import RiskPoller


class Clock:
    def __init__(self) -> None:
        self.t = 1000.0

    def __call__(self) -> float:
        return self.t


class StubRest:
    """Stands in for RestReader: records paths, answers with queued statuses (default 200)."""

    def __init__(self) -> None:
        self.paths: list[str] = []
        self.answers: list[tuple[int, float | None]] = []
        self.last_retry_after: float | None = None

    async def get(self, path, params=None, *, quiet=False):
        assert quiet is True
        self.paths.append(path)
        status, retry = self.answers.pop(0) if self.answers else (200, None)
        self.last_retry_after = retry
        return status, {}


def snapshot(acc, positions=()):
    return {"type": "snapshot", "seq": 1, "account_id": acc, "positions": list(positions)}


def snapshot_end():
    return {"type": "snapshot_end", "seq": 9, "time": 1, "accounts": 1}


def position(acc, event, pid="pos_1"):
    return {
        "type": "position",
        "event": event,
        "seq": 10,
        "time": 2,
        "account_id": acc,
        "position": {"id": pid, "size": 1.0},
    }


def make(**kw):
    clock = Clock()
    rest = StubRest()
    statuses: list[str] = []
    poller = RiskPoller(rest, clock=clock, status=statuses.append, **kw)
    return poller, rest, clock, statuses


def step(poller, clock) -> str | None:
    """Advance the clock to the next allowed read and do it. Returns the account read, or None."""
    acc, at = poller.next_read()
    if acc is None:
        return None
    clock.t = max(clock.t, at)
    asyncio.run(poller._read(acc))
    return acc


def test_one_read_per_account_after_snapshot_end_then_quiet_without_positions():
    poller, rest, clock, _ = make()
    for acc in ("acc_1", "acc_2"):
        poller.handle_frame(snapshot(acc))
    assert poller.next_read() == (None, None)  # nothing before snapshot_end
    poller.handle_frame(snapshot_end())
    assert step(poller, clock) is not None
    assert step(poller, clock) is not None
    assert sorted(rest.paths) == ["/accounts/acc_1", "/accounts/acc_2"]
    assert poller.next_read() == (None, None)


def test_position_event_reads_after_one_second_then_every_15_s_until_closed():
    poller, rest, clock, _ = make()
    poller.handle_frame(snapshot("acc_1"))
    poller.handle_frame(snapshot_end())
    step(poller, clock)
    t_open = clock.t + 30
    clock.t = t_open
    poller.handle_frame(position("acc_1", "opened"))
    assert poller.next_read() == ("acc_1", t_open + 1.0)
    step(poller, clock)
    times = [clock.t]
    for _ in range(3):
        step(poller, clock)
        times.append(clock.t)
    assert [round(b - a, 6) for a, b in zip(times, times[1:], strict=False)] == [15.0] * 3
    clock.t += 3
    poller.handle_frame(position("acc_1", "closed"))
    t_close = clock.t
    step(poller, clock)
    # 1 s after the close, but not sooner than 6 s after the previous read.
    assert clock.t == max(t_close + 1.0, times[-1] + 6.0)
    assert poller.next_read() == (None, None)
    assert len(rest.paths) == 1 + 1 + 3 + 1


def test_open_position_from_snapshot_is_polled():
    poller, rest, clock, _ = make()
    poller.handle_frame(snapshot("acc_1", positions=[{"id": "pos_9"}]))
    poller.handle_frame(snapshot_end())
    step(poller, clock)
    t0 = clock.t
    step(poller, clock)
    assert clock.t == t0 + 15.0
    poller.handle_frame(position("acc_1", "closed", pid="pos_9"))
    step(poller, clock)
    assert poller.next_read() == (None, None)


def test_snapshot_position_without_id_is_cleared_by_a_close():
    poller, _, clock, _ = make()
    poller.handle_frame(snapshot("acc_1", positions=[{"size": 1}]))
    assert poller.summary() == {"acc_1": (1, False)}
    poller.handle_frame(position("acc_1", "closed", pid="pos_x"))
    assert poller.summary()["acc_1"][0] == 0


def test_burst_of_position_events_gives_one_read_and_respects_min_gap():
    poller, rest, clock, _ = make()
    poller.handle_frame(position("acc_1", "opened"))
    poller.handle_frame(position("acc_1", "changed"))
    poller.handle_frame(position("acc_1", "changed"))
    step(poller, clock)
    first = clock.t
    assert len(rest.paths) == 1
    clock.t += 0.5
    poller.handle_frame(position("acc_1", "changed"))
    step(poller, clock)
    assert clock.t == first + 6.0
    assert len(rest.paths) == 2


def test_global_cap_per_rolling_window():
    poller, rest, clock, _ = make(max_per_window=3, window=60.0)
    for i in range(5):
        poller.handle_frame(snapshot(f"acc_{i}"))
    poller.handle_frame(snapshot_end())
    start = clock.t
    for _ in range(5):
        step(poller, clock)
    assert len(rest.paths) == 5
    # Three at once, the fourth and fifth only when the first read leaves the window.
    assert clock.t == start + 60.0


def test_429_pauses_all_reads_for_retry_after():
    poller, rest, clock, statuses = make()
    poller.handle_frame(snapshot("acc_1"))
    poller.handle_frame(snapshot("acc_2"))
    poller.handle_frame(snapshot_end())
    rest.answers = [(429, 42.0)]
    t0 = clock.t
    step(poller, clock)
    assert any("rate limited, pause 42 s" in s for s in statuses)
    acc, at = poller.next_read()
    assert at == t0 + 42.0
    step(poller, clock)
    step(poller, clock)
    assert len(rest.paths) == 3  # the refused account is read again after the pause
    assert poller.next_read() == (None, None)


def test_429_without_retry_after_waits_the_default():
    poller, rest, clock, _ = make()
    poller.handle_frame(snapshot("acc_1"))
    poller.handle_frame(snapshot_end())
    rest.answers = [(429, None)]
    t0 = clock.t
    step(poller, clock)
    assert poller.next_read() == ("acc_1", t0 + 60.0)


def test_removed_account_is_dropped_and_odd_frames_are_ignored():
    poller, rest, clock, _ = make()
    poller.handle_frame(position("acc_1", "opened"))
    poller.handle_frame({"type": "account", "event": "removed", "account_id": "acc_1"})
    for odd in ({}, {"type": "position"}, {"type": "position", "account_id": 5}, {"type": None}):
        poller.handle_frame(odd)
    poller.handle_frame({"type": "position", "account_id": "acc_2", "position": "not a dict"})
    assert set(poller.accounts) == {"acc_2"}


def test_unsafe_account_id_is_skipped_not_requested():
    poller, rest, clock, statuses = make()
    poller.handle_frame(position("../orders", "opened"))
    step(poller, clock)
    assert rest.paths == []
    assert any("skipped" in s for s in statuses)
    assert all("../orders" not in s for s in statuses)


def test_run_loop_reads_after_snapshot_end_and_after_an_event():
    async def main():
        rest = StubRest()
        poller = RiskPoller(rest, after_event=0.05, min_gap=0.05, open_interval=10.0)
        task = asyncio.create_task(poller.run())
        poller.handle_frame(snapshot("acc_1"))
        poller.handle_frame(snapshot_end())
        async with asyncio.timeout(5):
            while len(rest.paths) < 1:
                await asyncio.sleep(0.01)
        poller.handle_frame(position("acc_1", "opened"))
        async with asyncio.timeout(5):
            while len(rest.paths) < 2:
                await asyncio.sleep(0.01)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        return rest.paths

    assert asyncio.run(main()) == ["/accounts/acc_1", "/accounts/acc_1"]
