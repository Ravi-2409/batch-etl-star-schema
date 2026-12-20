"""DuckDB connection helpers and a tiny SQL-file runner.

Transform logic lives in ``sql/**.sql`` (reviewable, testable, portable); Python only
orchestrates. The runner splits a file into statements and binds named parameters
(``$run_id``) so values are never string-formatted into SQL.
"""

from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Any

import duckdb

from retail_dw.config import SQL_DIR

log = logging.getLogger(__name__)
_PARAM_RE = re.compile(r"\$([A-Za-z_][A-Za-z0-9_]*)")


def connect(path: str | Path) -> duckdb.DuckDBPyConnection:
    """Open (or create) the warehouse file. DuckDB allows one writer process at a time."""
    p = Path(path)
    if str(p) != ":memory:":
        p.parent.mkdir(parents=True, exist_ok=True)
    return duckdb.connect(str(p))


def split_statements(sql: str) -> list[str]:
    """Split SQL text on semicolons, ignoring those inside quotes and ``--`` comments."""
    statements: list[str] = []
    buf: list[str] = []
    in_single = in_double = in_comment = False
    i = 0
    while i < len(sql):
        ch = sql[i]
        nxt = sql[i + 1] if i + 1 < len(sql) else ""
        if in_comment:
            if ch == "\n":
                in_comment = False
                buf.append(ch)
            i += 1
            continue
        if not in_single and not in_double and ch == "-" and nxt == "-":
            in_comment = True
            i += 2
            continue
        if ch == "'" and not in_double:
            in_single = not in_single
        elif ch == '"' and not in_single:
            in_double = not in_double
        if ch == ";" and not in_single and not in_double:
            stmt = "".join(buf).strip()
            if stmt:
                statements.append(stmt)
            buf = []
        else:
            buf.append(ch)
        i += 1
    tail = "".join(buf).strip()
    if tail:
        statements.append(tail)
    return statements


def execute(
    con: duckdb.DuckDBPyConnection, sql: str, params: dict[str, Any] | None = None
) -> duckdb.DuckDBPyConnection:
    """Execute one statement, binding only the ``$params`` it actually references."""
    used = set(_PARAM_RE.findall(sql))
    bound = {k: v for k, v in (params or {}).items() if k in used}
    missing = used - bound.keys()
    if missing:
        raise KeyError(f"SQL references unbound parameters: {sorted(missing)}")
    return con.execute(sql, bound) if bound else con.execute(sql)


def run_sql_file(
    con: duckdb.DuckDBPyConnection, relative_path: str, params: dict[str, Any] | None = None
) -> None:
    """Run every statement of ``sql/<relative_path>`` in order."""
    path = SQL_DIR / relative_path
    for stmt in split_statements(path.read_text(encoding="utf-8")):
        execute(con, stmt, params)
    log.debug("ran %s", relative_path)


def scalar(con: duckdb.DuckDBPyConnection, sql: str, params: dict[str, Any] | None = None) -> Any:
    row = execute(con, sql, params).fetchone()
    return row[0] if row else None


def table_count(con: duckdb.DuckDBPyConnection, table: str) -> int:
    return int(scalar(con, f"SELECT count(*) FROM {table}"))
