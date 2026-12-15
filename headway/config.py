"""Settings read from the environment.

The app has one switch that matters, HEADWAY_DATA, which says where the
screens get their rows:

    db        run the statements in queries.sql against the database
    snapshot  replay results saved from the database by tools/snapshot.py
    sample    replay the saved copy of the seed data that ships in data/sample/

Left unset, it is "db" when a database address is set (POSTGRES_URL, the name
Vercel's Neon integration uses, or DATABASE_URL), then "snapshot" if one has
been saved, then "sample".
"""
from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
TIMEZONE = "America/Los_Angeles"

MODES = ("db", "snapshot", "sample")

# Accounts of each role listed on the sign-in page, and saved by a snapshot.
DEMO_ACCOUNTS_PER_ROLE = 3

# Starting values for the forms on the planner screens.
P1_MIN_ROUTES = 2
P1_MAX_ROWS = 15
P5_MIN_REPORTS = 10
P5_WINDOWS = [("Morning peak", "06:00", "09:00"), ("Evening peak", "16:00", "19:00")]

# The 16 tables, in the order the data page lists them.
SCHEDULE_TABLES = [
    ("feed", "One published version of a schedule and its valid dates"),
    ("agency", "A transit operator listed in a feed"),
    ("route", "A named line run by one agency"),
    ("service", "Days of the week a trip runs, with start and end dates"),
    ("service_exception", "One date added to or removed from a service"),
    ("trip", "One run of a route in one direction"),
    ("stop_time", "A trip's arrival and departure at one stop"),
    ("stop", "A boarding location with latitude and longitude"),
    ("transfer", "Two stops within a short walk of each other"),
]
RIDER_TABLES = [
    ("app_user", "An account with a role: user (a rider), planner or admin"),
    ("saved_stop", "A stop a user bookmarked, with a nickname"),
    ("commute", "A user's usual origin, destination and time window"),
    ("delay_report", "One rider's report of delay and crowding on a trip"),
    ("service_alert", "A notice for a date range"),
    ("alert_stop", "A stop an alert affects"),
    ("alert_route", "A route an alert affects"),
]
TABLES = [name for name, _ in SCHEDULE_TABLES + RIDER_TABLES]


def database_url() -> str | None:
    return os.environ.get("POSTGRES_URL") or os.environ.get("DATABASE_URL") or None


def recording_path(kind: str) -> Path:
    return DATA_DIR / kind / "recording.json"


def data_mode() -> str:
    asked = (os.environ.get("HEADWAY_DATA") or "").strip().lower()
    if asked in MODES:
        return asked
    if database_url():
        return "db"
    if recording_path("snapshot").exists():
        return "snapshot"
    return "sample"


def flag(name: str, default: bool = False) -> bool:
    value = os.environ.get(name)
    if value is None or value.strip() == "":
        return default
    return value.strip().lower() in ("1", "true", "yes", "on")


def require_password() -> bool:
    """Sign-in checks app_user.password_hash only when this is on."""
    return flag("HEADWAY_REQUIRE_PASSWORD", False)


def on_vercel() -> bool:
    return bool(os.environ.get("VERCEL"))
