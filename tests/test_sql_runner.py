from __future__ import annotations

import duckdb
import pytest

from retail_dw.db import execute, split_statements


def test_split_ignores_semicolons_in_strings_and_comments() -> None:
    sql = """
    -- a comment; with a semicolon
    SELECT 'a;b' AS x;
    SELECT "weird;col" FROM t; -- trailing; comment
    SELECT 3
    """
    stmts = split_statements(sql)
    assert len(stmts) == 3
    assert stmts[0] == "SELECT 'a;b' AS x"
    assert stmts[2] == "SELECT 3"


def test_execute_binds_only_referenced_params() -> None:
    con = duckdb.connect()
    assert execute(con, "SELECT $a + 1", {"a": 1, "unused": 5}).fetchone() == (2,)
    with pytest.raises(KeyError):
        execute(con, "SELECT $missing", {})
