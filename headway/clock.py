"""The app's clock.

Every screen asks this module what time it is instead of the operating
system, for two reasons. Schedules are in Pacific time wherever the server
runs, and a demo sometimes needs a fixed time: a date inside a loaded feed,
or the moment a snapshot was saved.
"""
from __future__ import annotations

import datetime as dt
from zoneinfo import ZoneInfo

from . import config

PACIFIC = ZoneInfo(config.TIMEZONE)


def parse_local(text: str | None) -> dt.datetime | None:
    """Read '2026-12-09T07:40' (or with seconds or an offset) as Pacific time."""
    if not text:
        return None
    try:
        value = dt.datetime.fromisoformat(text.strip())
    except ValueError:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=PACIFIC)
    return value.astimezone(PACIFIC).replace(second=0, microsecond=0)


class Clock:
    """A moment in Pacific time, either the real one or a fixed one."""

    def __init__(self, fixed: dt.datetime | None = None, fixed_by: str | None = None):
        self.fixed = fixed.astimezone(PACIFIC) if fixed else None
        # "recording", "session" or "environment" when fixed, else None
        self.fixed_by = fixed_by if fixed else None
        self._now = self.fixed or dt.datetime.now(PACIFIC).replace(second=0, microsecond=0)

    def now(self) -> dt.datetime:
        return self._now

    @property
    def today(self) -> dt.date:
        return self._now.date()

    @property
    def now_s(self) -> int:
        """Seconds since midnight, the unit stop times are stored in."""
        return self._now.hour * 3600 + self._now.minute * 60

    @property
    def time_text(self) -> str:
        """The time of day as 'HH:MM', the form the queries cast to a time."""
        return f"{self._now.hour:02d}:{self._now.minute:02d}"
