"""Where the screens get their rows.

Three sources share one small interface, run(name, params):

    Database  runs a named statement from queries.sql against PostgreSQL
    Recorded  replays results saved earlier (the shipped copy, or a snapshot)
    Recorder  wraps a Database and keeps a copy of everything it returns

Rows come back as plain dictionaries holding only strings, numbers, booleans
and None. Dates and times are ISO strings in Pacific time. That keeps a row
from the database and a row from a saved file identical, so the pages never
need to know which source they are on.
"""
from __future__ import annotations

import datetime as dt
import decimal
import json
import time
from pathlib import Path

from . import config, sqlfile
from .clock import PACIFIC


class QueryError(Exception):
    """A query gave no rows: PostgreSQL rejected it, or there was no database to ask."""

    def __init__(self, name: str, message: str, detail: str | None = None, headline: str | None = None):
        super().__init__(message)
        self.name = name
        self.message = message           # shown on the page
        self.detail = detail or message  # written to the server log
        self.headline = headline         # set when the SQL never ran, such as UNREACHABLE below


UNREACHABLE = "The database couldn't be reached."
PRIVATE_COLUMNS = {"password_hash"}


class NotRecorded(Exception):
    """A saved file has no result for this query with these parameters."""

    def __init__(self, name: str):
        super().__init__(name)
        self.name = name


def plain(value):
    """Reduce a database value to something JSON can hold."""
    if isinstance(value, decimal.Decimal):
        return int(value) if value == value.to_integral_value() else float(value)
    if isinstance(value, dt.datetime):
        if value.tzinfo is not None:
            value = value.astimezone(PACIFIC)
        return value.isoformat(timespec="seconds")
    if isinstance(value, dt.date):
        return value.isoformat()
    if isinstance(value, dt.time):
        return value.strftime("%H:%M:%S")
    return value


def _first_line(exc: Exception) -> str:
    message = str(exc).strip() or type(exc).__name__
    return message.splitlines()[0]


def call_key(name: str, params: dict) -> str:
    """One string per (query, parameters) pair, used to file and find results."""
    return name + " " + json.dumps({k: plain(v) for k, v in params.items()}, sort_keys=True)


class Database:
    """Runs named statements against PostgreSQL. One connection per request."""

    kind = "db"
    STATEMENT_TIMEOUT_MS = 20000

    def __init__(self, dsn: str):
        self.dsn = dsn
        self._conn = None
        self._down: QueryError | None = None

    def _connection(self):
        if self._conn is None or self._conn.closed:
            import psycopg
            from psycopg.rows import dict_row
            # prepare_threshold=None: Neon's pooled endpoint is PgBouncer in
            # transaction mode, which can't keep server-side prepared statements.
            self._conn = psycopg.connect(self.dsn, autocommit=True, row_factory=dict_row,
                                         connect_timeout=15, prepare_threshold=None)
        return self._conn

    def run(self, name: str, params: dict) -> tuple[list[dict], float]:
        if name.startswith("count:"):
            table = name.split(":", 1)[1]
            if table not in config.TABLES:
                raise QueryError(name, f"{table} is not a Headway table")
            statement = f"SELECT COUNT(*) AS n FROM {table}"
        else:
            try:
                query = sqlfile.load(name)
            except LookupError as exc:
                raise QueryError(name, str(exc), headline="The statement wasn't found.") from exc
            missing = [p for p in query.params if p not in params]
            if missing:
                raise QueryError(name, "No value was given for " + ", ".join(":" + p for p in missing) + ".",
                                 headline="The statement wasn't run.")
            statement = query.runnable
        try:
            import psycopg
        except ImportError as exc:
            raise QueryError(name, "The psycopg package is missing. Run: pip install -r requirements.txt") from exc
        if self._down:  # the connection already failed on this page: don't wait out the timeout again
            raise QueryError(name, self._down.message, self._down.detail, self._down.headline)
        started = time.perf_counter()
        try:
            conn = self._connection()
        except psycopg.Error as exc:
            # A connection error names the host, the database and the user, so a
            # deployed site keeps it in the server log and off the page.
            detail = _first_line(exc)
            shown = "The reason is in the server log." if config.on_vercel() else detail
            self._down = QueryError(name, shown, detail, UNREACHABLE)
            raise self._down from exc
        try:
            with conn.transaction():
                conn.execute(f"SET LOCAL statement_timeout = {self.STATEMENT_TIMEOUT_MS}")
                cur = conn.execute(statement, params)
                rows = cur.fetchall() if cur.description else []
        except psycopg.Error as exc:
            self.close()
            raise QueryError(name, _first_line(exc)) from exc
        ms = (time.perf_counter() - started) * 1000
        return [{k: plain(v) for k, v in row.items()} for row in rows], ms

    def close(self):
        if self._conn is not None and not self._conn.closed:
            try:
                self._conn.close()
            except Exception:
                pass
        self._conn = None


class Recorded:
    """Replays saved results. Read-only: nothing here reaches a database."""

    def __init__(self, path: Path, kind: str):
        self.kind = kind                      # "sample" or "snapshot"
        self.path = path
        saved = json.loads(path.read_text(encoding="utf-8"))
        self.meta = saved.get("meta", {})
        self._calls = saved.get("calls", {})

    def run(self, name: str, params: dict) -> tuple[list[dict], float]:
        entry = self._calls.get(call_key(name, params))
        if entry is None:
            raise NotRecorded(name)
        columns = entry["columns"]
        return [dict(zip(columns, row)) for row in entry["rows"]], entry.get("ms", 0.0)

    def close(self):
        pass


class Recorder:
    """A Database that also remembers what it returned, for tools/snapshot.py."""

    kind = "db"

    def __init__(self, database: Database):
        self.database = database
        self.calls: dict[str, dict] = {}

    def run(self, name: str, params: dict) -> tuple[list[dict], float]:
        rows, ms = self.database.run(name, params)
        # Writes are never saved: a recording only ever replays reads. Password
        # hashes are left out too, since the file is committed to the repo.
        if name.startswith("count:") or sqlfile.load(name).kind == "read":
            columns = [c for c in rows[0].keys() if c not in PRIVATE_COLUMNS] if rows else []
            self.calls[call_key(name, params)] = {
                "columns": columns,
                "rows": [[row[c] for c in columns] for row in rows],
                "ms": round(ms, 1),
            }
        return rows, ms

    def save(self, path: Path, meta: dict) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        body = {"meta": meta, "calls": dict(sorted(self.calls.items()))}
        path.write_text(json.dumps(body, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8")

    def close(self):
        pass


_recorded: dict[tuple[str, float], Recorded] = {}


def open_recorded(kind: str) -> Recorded:
    """Load data/<kind>/recording.json once and reuse it until the file changes."""
    path = config.recording_path(kind)
    key = (str(path), path.stat().st_mtime)
    if key not in _recorded:
        _recorded.clear()
        _recorded[key] = Recorded(path, kind)
    return _recorded[key]
