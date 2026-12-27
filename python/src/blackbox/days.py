"""Trading day boundary: midnight America/New_York, the firm's daily loss reset.

New York midnight is 04:00 UTC during daylight saving time and 05:00 UTC otherwise;
`zoneinfo` follows the switch automatically. On Windows this needs the `tzdata` package.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

NEW_YORK = ZoneInfo("America/New_York")


def trading_day(utc_ms: int) -> date:
    """Trading day of an epoch-millisecond timestamp."""
    return datetime.fromtimestamp(utc_ms / 1000, tz=UTC).astimezone(NEW_YORK).date()


def trading_day_start_ms(day: date) -> int:
    """Epoch milliseconds of the New York midnight that opens ``day``."""
    start = datetime.combine(day, time(0, 0), tzinfo=NEW_YORK)
    return int(start.timestamp() * 1000)


def new_york_clock(utc_ms: float) -> str:
    """ "HH:MM" in New York, for a message."""
    return datetime.fromtimestamp(utc_ms / 1000, tz=UTC).astimezone(NEW_YORK).strftime("%H:%M")


def lasted(ms: float) -> str:
    """How long something took, for a message: "26 min", "1 h 5 min"; at least a minute."""
    minutes = max(1, round(ms / 60_000))
    return f"{minutes // 60} h {minutes % 60} min" if minutes >= 60 else f"{minutes} min"


def in_words(sec: float) -> str:
    """A length of time as the alerts and the day report say it: "45 s", "1 min 25 s", "5 min",
    "1 h 5 min"."""
    sec = max(0, round(sec))
    if sec < 60:
        return f"{sec} s"
    minutes, s = divmod(sec, 60)
    if minutes < 60:
        return f"{minutes} min {s} s" if s else f"{minutes} min"
    return f"{minutes // 60} h {minutes % 60} min"


def next_day_start_local(day: date, tz=None) -> str:
    """When the trading day after ``day`` opens, in this PC's time zone (or ``tz``), as
    "YYYY-MM-DD HH:MM". A trader far from New York sees the reset in their own clock."""
    start_ms = trading_day_start_ms(day + timedelta(days=1))
    local = datetime.fromtimestamp(start_ms / 1000, tz=UTC).astimezone(tz)
    return local.strftime("%Y-%m-%d %H:%M")
