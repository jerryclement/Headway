#!/usr/bin/env python3
"""Pull every screen's results from the database once and lock them in a file.

    python tools/snapshot.py                         # POSTGRES_URL, as of HEADWAY_NOW or right now
    python tools/snapshot.py --at 2026-12-15T07:10   # read schedules as of a fixed time

The tool signs in as each account listed on the sign-in page, opens every
page those accounts can reach, and saves the rows each statement returned to
data/snapshot/recording.json. Commit that file, set HEADWAY_DATA=snapshot,
and the app replays those rows with its clock fixed at the snapshot time. It
never touches the database again until you switch back.

Nothing is written to the database. The delay report form is skipped, and
password hashes are left out of the file.
"""
from __future__ import annotations

import argparse
import html
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

try:
    from dotenv import load_dotenv
    for _name in (".env.local", ".env"):
        load_dotenv(ROOT / _name)
except ImportError:
    pass

LINK = re.compile(r'href="(/[^"#]*)')
MAX_PAGES = 800


def main() -> int:
    from headway import config

    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--dsn", default=config.database_url(),
                    help="connection string (default: POSTGRES_URL from .env.local, or DATABASE_URL)")
    ap.add_argument("--at", default=os.environ.get("HEADWAY_NOW"),
                    help="read schedules as of this Pacific time, like 2026-12-15T07:10 (default: HEADWAY_NOW, or now)")
    ap.add_argument("--out", default="snapshot", choices=["snapshot", "sample"],
                    help="write data/snapshot/ (default) or replace the copy that ships in data/sample/")
    args = ap.parse_args()
    if not args.dsn:
        ap.error("give --dsn or set POSTGRES_URL")

    os.environ["HEADWAY_DATA"] = "db"
    import app as web
    from headway import sqlfile
    from headway.clock import Clock, parse_local
    from headway.sources import Database, QueryError, Recorder

    at = parse_local(args.at) if args.at else Clock().now()
    if at is None:
        ap.error("--at should look like 2026-12-15T07:10")

    database = Database(args.dsn)
    database.STATEMENT_TIMEOUT_MS = 120_000  # a one-time pull can wait longer than a page should
    recorder = Recorder(database)
    failures: dict[str, str] = {}
    run = recorder.run

    def watched(name, params):
        try:
            return run(name, params)
        except QueryError as exc:
            failures[name] = exc.message
            raise

    recorder.run = watched
    web.app.config.update(TESTING=True, HEADWAY_CSRF=False, HEADWAY_CLOCK=at,
                          HEADWAY_SOURCE_FACTORY=lambda: recorder)
    client = web.app.test_client()
    pages: set[tuple[str, str]] = set()

    def crawl(who: str, start: list[str]) -> None:
        queue, seen = list(start), set()
        while queue and len(pages) < MAX_PAGES:
            path = queue.pop(0)
            if path in seen:
                continue
            seen.add(path)
            response = client.get(path)
            if response.status_code != 200:
                continue
            pages.add((who, path))
            for href in LINK.findall(response.get_data(as_text=True)):
                href = html.unescape(href)
                if not href.startswith(("/static/", "/sign-out", "/test-db")):
                    queue.append(href)

    crawl("", ["/", "/data", "/sign-in"])
    try:
        accounts, _ = recorder.run("demo_accounts", {"per_role": config.DEMO_ACCOUNTS_PER_ROLE})
    except QueryError as exc:
        print(f"Couldn't list accounts: {exc.message}")
        return 1
    for account in accounts:
        client.post("/sign-in", data={"email": account["email"]})
        crawl(account["email"], ["/", "/rider", "/planner", "/data"])
        client.post("/sign-out")

    # A short hash of each statement that was run, so the app can tell later
    # whether queries.sql has been edited since these results were saved.
    ran = sorted({key.split(" ", 1)[0] for key in recorder.calls if not key.startswith("count:")})
    path = config.recording_path(args.out)
    recorder.save(path, dict(
        kind=args.out,
        as_of=at.isoformat(timespec="minutes"),
        recorded_at=Clock().now().isoformat(timespec="minutes"),
        pages=len(pages),
        calls=len(recorder.calls),
        accounts=[a["display_name"] or a["email"] for a in accounts],
        statements={name: sqlfile.load(name).mark for name in ran},
    ))
    size = path.stat().st_size / 1024
    print(f"Saved {len(recorder.calls)} results from {len(pages)} pages to {path.relative_to(ROOT)} ({size:,.0f} KB).")
    print(f"Clock in the snapshot: {at:%Y-%m-%d %H:%M} Pacific. Accounts: {len(accounts)}.")
    if failures:
        print("\nThese statements failed, so their screens will show the error in the snapshot too:")
        for name, message in sorted(failures.items()):
            print(f"  {name}: {message}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
