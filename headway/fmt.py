"""Small formatting helpers the templates use as filters.

Nothing here uses strftime codes like %-d or %-I, which Windows doesn't have.
"""
from __future__ import annotations

import datetime as dt
import re

from .clock import PACIFIC

DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


def clock_time(seconds) -> str:
    """27600 -> '7:40 AM'. Stop times run past 86400 after midnight, so they wrap."""
    if seconds is None:
        return ""
    seconds = int(seconds)
    hour, minute = (seconds // 3600) % 24, (seconds % 3600) // 60
    return f"{hour % 12 or 12}:{minute:02d} {'AM' if hour < 12 else 'PM'}"


def hhmm_seconds(text) -> int | None:
    """'16:30' -> 59400. The queries return times as HH24:MI text, and the hour can pass 24."""
    try:
        hours, minutes = str(text).split(":")[:2]
        return int(hours) * 3600 + int(minutes) * 60
    except (ValueError, AttributeError):
        return None


def hhmm(text) -> str:
    """'16:30' -> '4:30 PM'."""
    seconds = hhmm_seconds(text)
    return clock_time(seconds) if seconds is not None else ""


def hour_label(hour) -> str:
    """5 -> '5a', 12 -> '12p', 24 -> '12a'."""
    hour = int(hour) % 24
    return f"{hour % 12 or 12}{'a' if hour < 12 else 'p'}"


def hour_long(hour) -> str:
    """7 -> '7 AM', 13 -> '1 PM', 24 -> '12 AM'."""
    hour = int(hour) % 24
    return f"{hour % 12 or 12} {'AM' if hour < 12 else 'PM'}"


def wait(seconds) -> str:
    """How long until a departure: 'now', '6 min', '1 hr 5 min'."""
    seconds = int(seconds)
    if seconds < 60:
        return "now"
    minutes = seconds // 60
    if minutes < 60:
        return f"{minutes} min"
    hours, rest = divmod(minutes, 60)
    return f"{hours} hr {rest} min" if rest else f"{hours} hr"


def _moment(value) -> dt.datetime | None:
    if not value:
        return None
    if isinstance(value, dt.datetime):
        return value
    if isinstance(value, dt.date):
        return dt.datetime(value.year, value.month, value.day)
    try:
        parsed = dt.datetime.fromisoformat(str(value))
    except ValueError:
        return None
    return parsed.astimezone(PACIFIC) if parsed.tzinfo else parsed


def day(value) -> str:
    """'2026-12-09' -> 'Wed, Dec 9'."""
    m = _moment(value)
    return f"{DAYS[m.weekday()]}, {MONTHS[m.month - 1]} {m.day}" if m else ""


def day_year(value) -> str:
    """'2026-12-09' -> 'Dec 9, 2026'."""
    m = _moment(value)
    return f"{MONTHS[m.month - 1]} {m.day}, {m.year}" if m else ""


def month_label(value) -> str:
    """'2026-12' -> 'Dec 2026'."""
    try:
        year, month = str(value).split("-")[:2]
        return f"{MONTHS[int(month) - 1]} {int(year)}"
    except (ValueError, IndexError):
        return str(value or "")


def moment(value) -> str:
    """'2026-12-09T07:40:00-08:00' -> 'Wed, Dec 9 at 7:40 AM'."""
    m = _moment(value)
    if not m:
        return ""
    return f"{day(m)} at {clock_time(m.hour * 3600 + m.minute * 60)}"


def time_of_day(value) -> str:
    """A TIME column, '07:00:00' -> '7:00 AM'."""
    if not value:
        return ""
    parts = str(value).split(":")
    return clock_time(int(parts[0]) * 3600 + int(parts[1]) * 60)


def number(value) -> str:
    """1003328 -> '1,003,328'. Keeps one decimal when there is one."""
    if value is None:
        return ""
    if isinstance(value, float) and not value.is_integer():
        return f"{value:,.1f}"
    return f"{int(value):,}"


def compact(value) -> str:
    """Stat-tile figures: 1,284 / 12.9K / 1.0M."""
    if value is None:
        return ""
    value = float(value)
    if abs(value) < 10000:
        return f"{int(value):,}"
    if abs(value) < 1_000_000:
        return f"{value / 1000:.1f}K"
    return f"{value / 1_000_000:.1f}M"


def plural(count, singular: str, plural_form: str | None = None) -> str:
    """plural(1, 'stop') -> '1 stop'; plural(3, 'stop') -> '3 stops'."""
    count = count or 0
    word = singular if count == 1 else (plural_form or singular + "s")
    return f"{number(count)} {word}"


def names(text) -> list[str]:
    """Split the comma list a STRING_AGG returns."""
    return [part.strip() for part in str(text or "").split(",") if part.strip()]


def natural_key(text: str):
    """Sort key that puts route 101 before 1012 and 'Swift Blue' after the numbers."""
    return [(0, int(p), "") if p.isdigit() else (1, 0, p.lower()) for p in re.split(r"(\d+)", str(text)) if p]


def mode(route_type) -> str:
    """GTFS route_type -> the icon to draw."""
    try:
        route_type = int(route_type)
    except (TypeError, ValueError):
        return "bus"
    if route_type in (0, 1, 2, 5, 7, 12):
        return "train"
    if route_type == 4:
        return "ferry"
    return "bus"


def mode_word(route_type) -> str:
    words = {0: "Light rail", 1: "Subway", 2: "Commuter rail", 3: "Bus", 4: "Ferry"}
    try:
        return words.get(int(route_type), "Bus")
    except (TypeError, ValueError):
        return "Bus"


FILTERS = {
    "clock": clock_time,
    "hhmm": hhmm,
    "month_label": month_label,
    "hour_label": hour_label,
    "hour_long": hour_long,
    "wait": wait,
    "day": day,
    "day_year": day_year,
    "moment": moment,
    "time_of_day": time_of_day,
    "num": number,
    "compact": compact,
    "names": names,
    "mode": mode,
    "mode_word": mode_word,
}
