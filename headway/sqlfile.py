"""Named SQL statements, read from .sql files.

The team's queries.sql keeps every statement under a comment line:

    -- name: r1_next_departures
    -- Purpose (R1): Next three departures at each saved stop ...
    WITH days (service_date, shift) AS (
        ...
    ORDER BY stop_label, n;

Values the user supplies are written :name. The app runs these statements as
they are written. This module finds one by name and turns each :name into the
%(name)s form psycopg expects. It changes nothing else, so the SQL a screen
shows is the SQL in the file.

headway/support.sql uses the same layout for the few lookups the screens need
that queries.sql doesn't have, such as the account list on the sign-in page.
"""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from pathlib import Path

from . import config

TEAM_FILE = config.ROOT / "queries.sql"
SUPPORT_FILE = Path(__file__).with_name("support.sql")

NAME_LINE = re.compile(r"^--\s*name:\s*([A-Za-z_]\w*)(.*)$")
PURPOSE_LABEL = re.compile(r"^Purpose(?:\s*\([^)]*\))?:\s*")
WRITE_WORDS = re.compile(r"\b(INSERT|UPDATE|DELETE|TRUNCATE|DROP|ALTER|GRANT)\b", re.I)

# The parts of a statement that must be left alone, and the two that matter:
# a :: cast, which is not a parameter, and :name, which is.
TOKEN = re.compile(r"""
    (?P<comment> --[^\n]* | /\*.*?\*/ )
  | (?P<string>  '(?:[^']|'')*' )
  | (?P<dollar>  \$(?P<tag>[A-Za-z_]*)\$.*?\$(?P=tag)\$ )
  | (?P<quoted>  "(?:[^"]|"")*" )
  | (?P<cast>    :: )
  | (?P<param>   :(?P<pname>[A-Za-z_]\w*) )
""", re.S | re.X)


@dataclass(frozen=True)
class Query:
    name: str
    file: str                # path from the repo root, such as "queries.sql"
    purpose: str             # the comment under the name line
    tags: tuple[str, ...]    # such as ("COMPLEX",)
    text: str                # the statement exactly as written, without its closing semicolon
    runnable: str            # the same statement with :name written as %(name)s
    params: tuple[str, ...]  # parameter names, in order of first use
    kind: str                # "read", "write" (INSERT, UPDATE, DELETE) or "setup" (CREATE)
    mark: str = ""           # a short hash of the text, to tell whether it changed since results were saved

    @property
    def scenario(self) -> bool:
        return "COMPLEX" in self.tags


def _statement_end(text: str) -> int:
    """Where the first statement ends: a semicolon outside strings and comments, or -1."""
    position = 0
    for token in TOKEN.finditer(text):
        semicolon = text.find(";", position, token.start())
        if semicolon != -1:
            return semicolon
        position = token.end()
    return text.find(";", position)


def _prepare(statement: str) -> tuple[str, tuple[str, ...], str]:
    """Return the statement for psycopg, its parameter names, and the code with strings and comments removed."""
    out, code, params, position = [], [], [], 0

    def escaped(piece: str) -> str:
        return piece.replace("%", "%%")  # psycopg reads a bare % as the start of a parameter

    for token in TOKEN.finditer(statement):
        between = statement[position:token.start()]
        out.append(escaped(between))
        code.append(between)
        if token.lastgroup == "param":
            name = token.group("pname")
            out.append(f"%({name})s")
            if name not in params:
                params.append(name)
        else:
            out.append(escaped(token.group(0)))
        position = token.end()
    out.append(escaped(statement[position:]))
    code.append(statement[position:])
    return "".join(out), tuple(params), " ".join(code)


def _parse(path: Path) -> dict[str, Query]:
    try:
        shown = path.relative_to(config.ROOT).as_posix()
    except ValueError:
        shown = path.name
    lines = path.read_text(encoding="utf-8").splitlines()
    found: dict[str, Query] = {}
    index = 0
    while index < len(lines):
        named = NAME_LINE.match(lines[index])
        if not named:
            index += 1
            continue
        name, rest = named.group(1), named.group(2)
        index += 1
        purpose = []
        while index < len(lines) and lines[index].startswith("--") and not NAME_LINE.match(lines[index]):
            purpose.append(lines[index][2:].strip())
            index += 1
        body = []
        while index < len(lines) and not NAME_LINE.match(lines[index]):
            body.append(lines[index])
            index += 1
        text = "\n".join(body)
        end = _statement_end(text)
        statement = (text if end == -1 else text[:end]).strip()
        if not statement or name in found:
            continue
        runnable, params, code = _prepare(statement)
        first_word = code.split(None, 1)[0].upper() if code.split() else ""
        kind = "setup" if first_word == "CREATE" else "write" if WRITE_WORDS.search(code) else "read"
        # Spacing and line endings don't count as a change, so a Windows checkout marks the same.
        mark = hashlib.sha256(" ".join(statement.split()).encode("utf-8")).hexdigest()[:12]
        found[name] = Query(name=name, file=shown, purpose=PURPOSE_LABEL.sub("", " ".join(purpose)).strip(),
                            tags=tuple(re.findall(r"\[(\w+)\]", rest)), text=statement, runnable=runnable,
                            params=params, kind=kind, mark=mark)
    return found


_cache: dict[Path, tuple[float, dict[str, Query]]] = {}


def _file(path: Path) -> dict[str, Query]:
    """The statements in one file, read again whenever the file changes."""
    try:
        mtime = path.stat().st_mtime
    except OSError:
        raise LookupError(f"{path.name} is missing from the repo.") from None
    hit = _cache.get(path)
    if not hit or hit[0] != mtime:
        hit = (mtime, _parse(path))
        _cache[path] = hit
    return hit[1]


def load(name: str) -> Query:
    """Find a statement by name. The team's file is searched first."""
    for path in (TEAM_FILE, SUPPORT_FILE):
        query = _file(path).get(name)
        if query:
            return query
    raise LookupError(f"No statement named {name} in queries.sql.")


def team() -> list[Query]:
    """Every statement in queries.sql, in file order."""
    return list(_file(TEAM_FILE).values())


def support() -> list[Query]:
    """The app's own lookups, in file order."""
    return list(_file(SUPPORT_FILE).values())
