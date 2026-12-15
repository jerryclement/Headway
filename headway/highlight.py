"""A very small SQL highlighter for the "SQL behind this screen" panel.

It only wraps keywords, function calls, comments, strings and :name
parameters in spans. Every character of the source is escaped first, so the
output is safe to mark as HTML.
"""
from __future__ import annotations

import re

from markupsafe import Markup, escape

KEYWORDS = {
    "SELECT", "FROM", "WHERE", "JOIN", "LEFT", "RIGHT", "FULL", "OUTER", "INNER", "CROSS", "LATERAL",
    "ON", "AND", "OR", "NOT", "EXISTS", "IN", "AS", "WITH", "UNION", "EXCEPT", "ALL", "DISTINCT", "GROUP",
    "BY", "ORDER", "HAVING", "LIMIT", "CASE", "WHEN", "THEN", "ELSE", "END", "INSERT", "INTO", "VALUES",
    "UPDATE", "SET", "DELETE", "RETURNING", "BETWEEN", "IS", "NULL", "NULLS", "FIRST", "LAST", "OVER",
    "PARTITION", "DESC", "ASC", "FILTER", "TRUE", "FALSE", "USING", "DO", "CONFLICT", "NOTHING", "EPOCH",
    "ISODOW", "ARRAY",
}

TOKEN = re.compile(
    r"(?P<comment>--[^\n]*)"
    r"|(?P<string>'(?:[^']|'')*')"
    r"|(?P<cast>::)"
    r"|(?P<param>:[A-Za-z_]\w*)"
    r"|(?P<call>[A-Za-z_][A-Za-z_0-9]*(?=\())"
    r"|(?P<word>[A-Za-z_][A-Za-z_0-9]*)"
    r"|(?P<other>.)",
    re.S,
)


def sql(text: str) -> Markup:
    out = []
    for match in TOKEN.finditer(text):
        kind, value = match.lastgroup, match.group()
        safe = escape(value)
        keyword = value.isupper() and value in KEYWORDS
        if kind == "comment":
            out.append(f'<span class="c">{safe}</span>')
        elif kind == "string":
            out.append(f'<span class="s">{safe}</span>')
        elif kind == "param":
            out.append(f'<span class="p">{safe}</span>')
        elif kind in ("word", "call") and keyword:
            out.append(f'<span class="k">{safe}</span>')
        elif kind == "call":
            out.append(f'<span class="f">{safe}</span>')
        else:
            out.append(str(safe))
    return Markup("".join(out))
