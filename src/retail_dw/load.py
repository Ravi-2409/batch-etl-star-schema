"""Load: dimensions -> inferred members -> fact -> marts, each step one SQL file.

Order matters:
1. Dimensions first, so facts can look up surrogate keys.
2. Inferred members AFTER the dimension load (a customer arriving in this same batch must
   not become a placeholder) and BEFORE the fact load (so every fact finds a key).
3. Marts last, from the finished fact table.
"""

from __future__ import annotations

import duckdb

from retail_dw.db import run_sql_file, scalar


def load_dimensions(con: duckdb.DuckDBPyConnection, run_id: int) -> None:
    params = {"run_id": run_id}
    run_sql_file(con, "dw/dim_store.sql", params)
    run_sql_file(con, "dw/dim_product.sql", params)
    run_sql_file(con, "dw/dim_customer_scd2.sql", params)


def load_inferred_members(con: duckdb.DuckDBPyConnection, run_id: int) -> None:
    run_sql_file(con, "dw/inferred_members.sql", {"run_id": run_id})


def load_facts(con: duckdb.DuckDBPyConnection, run_id: int) -> int:
    run_sql_file(con, "dw/fact_sales.sql", {"run_id": run_id})
    return int(scalar(con, "SELECT count(*) FROM staging.wrk_fact_sales"))


def refresh_marts(con: duckdb.DuckDBPyConnection, run_id: int) -> None:
    run_sql_file(con, "mart/agg_daily_sales.sql", {"run_id": run_id})
    run_sql_file(con, "mart/obt_sales.sql", {"run_id": run_id})


def scd2_action_counts(con: duckdb.DuckDBPyConnection) -> dict[str, int]:
    """How the last dim_customer load classified its input (for logging/tests)."""
    rows = con.execute(
        "SELECT action, count(*) FROM staging.wrk_customer_in GROUP BY action"
    ).fetchall()
    return {str(a): int(n) for a, n in rows}
