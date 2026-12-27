from datetime import UTC, date, datetime

import pytest

from blackbox.days import in_words, trading_day, trading_day_start_ms


def ms(*args: int) -> int:
    return int(datetime(*args, tzinfo=UTC).timestamp() * 1000)


@pytest.mark.parametrize(
    ("utc_ms", "expected"),
    [
        # Summer (EDT, UTC-4): the day rolls at 04:00 UTC.
        (ms(2026, 7, 15, 3, 59, 59), date(2026, 7, 14)),
        (ms(2026, 7, 15, 4, 0, 0), date(2026, 7, 15)),
        # Winter (EST, UTC-5): the day rolls at 05:00 UTC.
        (ms(2026, 1, 15, 4, 59, 59), date(2026, 1, 14)),
        (ms(2026, 1, 15, 5, 0, 0), date(2026, 1, 15)),
    ],
)
def test_trading_day_rolls_at_new_york_midnight(utc_ms, expected):
    assert trading_day(utc_ms) == expected


@pytest.mark.parametrize(
    ("day", "expected_utc"),
    [
        # US daylight saving starts 2026-03-08 at 02:00 local: that midnight is still EST.
        (date(2026, 3, 8), ms(2026, 3, 8, 5, 0, 0)),
        (date(2026, 3, 9), ms(2026, 3, 9, 4, 0, 0)),
        # Daylight saving ends 2026-11-01 at 02:00 local: that midnight is still EDT.
        (date(2026, 11, 1), ms(2026, 11, 1, 4, 0, 0)),
        (date(2026, 11, 2), ms(2026, 11, 2, 5, 0, 0)),
    ],
)
def test_trading_day_start_across_dst(day, expected_utc):
    assert trading_day_start_ms(day) == expected_utc


def test_start_and_day_are_consistent():
    day = date(2026, 11, 24)
    start = trading_day_start_ms(day)
    assert trading_day(start) == day
    assert trading_day(start - 1) == date(2026, 11, 23)


def test_next_day_start_in_a_far_time_zone():
    from datetime import date, timedelta, timezone

    from blackbox.days import next_day_start_local

    plus5 = timezone(timedelta(hours=5))
    # December: New York is UTC-5, so its midnight is 10:00 at UTC+5
    assert next_day_start_local(date(2026, 12, 9), plus5) == "2026-12-10 10:00"
    # July: daylight saving, UTC-4 -> 09:00
    assert next_day_start_local(date(2026, 7, 9), plus5) == "2026-07-10 09:00"


@pytest.mark.parametrize(
    ("sec", "words"),
    [
        *((0, "0 s"), (59.4, "59 s"), (59.6, "1 min"), (60, "1 min"), (85, "1 min 25 s")),
        *((300, "5 min"), (370, "6 min 10 s"), (3600, "1 h 0 min"), (3930, "1 h 5 min")),
    ],
)
def test_a_length_of_time_in_words(sec, words):
    assert in_words(sec) == words
