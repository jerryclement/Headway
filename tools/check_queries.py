#!/usr/bin/env python3
"""Run every statement the app uses once and report which ones the database accepts.

    python tools/check_queries.py
    python tools/check_queries.py --install-functions

Use it after pointing POSTGRES_URL at a database, or after editing queries.sql.
Each read statement in queries.sql runs with real values picked from the
database, inside a transaction that is rolled back. The one write the app
uses, create_delay_report, runs the same way, so nothing is left behind. The
other write statements are listed and not run.

Several scenario queries call services_on() or current_feeds(), the two
functions at the top of queries.sql. --install-functions creates them, using
the text in queries.sql as written.
"""
from __future__ import annotations

import argparse
import datetime as dt
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

try:
    from dotenv import load_dotenv
    for _name in (".env.local", ".env"):
        load_dotenv(ROOT / _name)
except ImportError:
    pass


def main() -> int:
    from headway import config, sqlfile
    from headway.clock import Clock, parse_local

    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--dsn", default=config.database_url(),
                    help="connection string (default: POSTGRES_URL from .env.local, or DATABASE_URL)")
    ap.add_argument("--at", default=os.environ.get("HEADWAY_NOW"),
                    help="read schedules as of this Pacific time, like 2026-12-15T07:10 (default: HEADWAY_NOW, or now)")
    ap.add_argument("--install-functions", action="store_true",
                    help="create services_on() and current_feeds() from queries.sql, then check")
    args = ap.parse_args()
    if not args.dsn:
        ap.error("give --dsn or set POSTGRES_URL")
    if args.at and parse_local(args.at) is None:
        ap.error("--at should look like 2026-12-15T07:10")

    import psycopg
    from psycopg.rows import dict_row

    clock = Clock(parse_local(args.at)) if args.at else Clock()
    try:
        conn = psycopg.connect(args.dsn, autocommit=True, row_factory=dict_row, connect_timeout=15,
                               prepare_threshold=None)
    except psycopg.Error as exc:
        print(f"Couldn't connect: {str(exc).strip().splitlines()[0]}")
        return 1

    def attempt(statement: str, values: dict):
        started = time.perf_counter()
        with conn.transaction(force_rollback=True):
            cur = conn.execute(statement, values)
            rows = cur.fetchall() if cur.description else []
        return rows, (time.perf_counter() - started) * 1000

    def lookup(statement: str, values: dict | None = None) -> dict | None:
        try:
            rows, _ = attempt(statement, values or {})
            return rows[0] if rows else None
        except psycopg.Error:
            return None

    team, support = sqlfile.team(), sqlfile.support()
    failed = 0

    # ---- the two helper functions ------------------------------------------------
    setup = [q for q in team if q.kind == "setup"]
    if args.install_functions:
        for query in setup:
            try:
                conn.execute(query.runnable, {})
                print(f"  made  {query.name}")
            except psycopg.Error as exc:
                failed += 1
                print(f"  FAIL  {query.name:32} {str(exc).strip().splitlines()[0]}")
    have = lookup(sqlfile.load("helper_functions").runnable) or {}
    for function in ("services_on", "current_feeds"):
        if have.get(function):
            print(f"  ok    function {function}(date)")
        else:
            failed += 1
            print(f"  FAIL  function {function}(date) is not in this database")
            print("        create it with: python tools/check_queries.py --install-functions")

    # ---- real values to run the statements with ----------------------------------
    today = clock.today
    values = dict(travel_date=today, after_time=clock.time_text, per_role=config.DEMO_ACCOUNTS_PER_ROLE,
                  min_routes=config.P1_MIN_ROUTES, max_rows=5, peak_start=config.P5_WINDOWS[0][1],
                  peak_end=config.P5_WINDOWS[0][2], min_reports=config.P5_MIN_REPORTS, search_text="st",
                  delay_minutes=5, crowding_level=3, comment="check_queries.py test row, rolled back",
                  old_date=today, new_date=today + dt.timedelta(days=7),
                  user_id=None, email=None, commute_id=None, feed_id=None, stop_id=None, trip_id=None,
                  route_id=None, old_feed_id=None, new_feed_id=None)
    rider = lookup("SELECT u.user_id, u.email FROM app_user u "
                   "WHERE EXISTS (SELECT 1 FROM saved_stop s WHERE s.user_id = u.user_id) "
                   "ORDER BY EXISTS (SELECT 1 FROM commute c WHERE c.user_id = u.user_id) DESC, u.user_id LIMIT 1")
    rider = rider or lookup("SELECT user_id, email FROM app_user ORDER BY user_id LIMIT 1")
    if rider:
        values.update(user_id=rider["user_id"], email=rider["email"])
        stop = lookup("SELECT feed_id, stop_id FROM saved_stop WHERE user_id = %(u)s ORDER BY stop_id LIMIT 1",
                      {"u": rider["user_id"]})
        commute = lookup("SELECT commute_id FROM commute WHERE user_id = %(u)s ORDER BY commute_id LIMIT 1",
                         {"u": rider["user_id"]})
        if stop:
            values.update(feed_id=stop["feed_id"], stop_id=stop["stop_id"])
        if commute:
            values.update(commute_id=commute["commute_id"])
    feeds = []
    try:
        feeds, _ = attempt("SELECT feed_id, valid_start_date, valid_end_date FROM feed ORDER BY feed_id", {})
    except psycopg.Error:
        pass
    current = next((f for f in feeds if (not f["valid_start_date"] or f["valid_start_date"] <= today)
                    and (not f["valid_end_date"] or f["valid_end_date"] >= today)), feeds[0] if feeds else None)
    if current:
        if values["feed_id"] is None:
            values.update(feed_id=current["feed_id"])
        values.update(old_feed_id=current["feed_id"], new_feed_id=feeds[-1]["feed_id"])
    trip = lookup("SELECT trip_id, route_id FROM trip WHERE feed_id = %(f)s ORDER BY trip_id LIMIT 1",
                  {"f": values["feed_id"]})
    if trip:
        values.update(trip_id=trip["trip_id"], route_id=trip["route_id"])

    print(f"\nClock: {clock.now():%Y-%m-%d %H:%M} Pacific. Rider: {values['email'] or 'none found'}. "
          f"Feed: {values['feed_id']}.\n")

    # ---- every statement ---------------------------------------------------------
    used_writes = {"create_delay_report"}
    for label, queries in (("queries.sql", team), ("headway/support.sql", support)):
        print(f"{label}")
        for query in queries:
            if query.kind == "setup":
                continue
            if query.kind == "write" and query.name not in used_writes:
                print(f"  skip  {query.name:32} a write the app doesn't run")
                continue
            try:
                rows, ms = attempt(query.runnable, {name: values.get(name) for name in query.params})
                note = "" if rows or query.kind == "write" else "   (no rows with these values)"
                print(f"  ok    {query.name:32} {len(rows):>6} rows {ms:>8.0f} ms{note}")
            except psycopg.Error as exc:
                failed += 1
                print(f"  FAIL  {query.name:32} {str(exc).strip().splitlines()[0]}")
        print()

    print("tables")
    for table in config.TABLES:
        try:
            rows, _ = attempt(f"SELECT COUNT(*) AS n FROM {table}", {})
            print(f"  ok    {table:32} {rows[0]['n']:>6,} rows")
        except psycopg.Error as exc:
            failed += 1
            print(f"  FAIL  {table:32} {str(exc).strip().splitlines()[0]}")
    conn.close()

    print()
    if failed:
        print(f"{failed} failed.")
        return 1
    print("Everything the app runs works on this database.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
