"""Unit tests for the SCD2 logic in sql/dw/dim_customer_scd2.sql.

Each test hand-builds ``staging.stg_customers`` (the cleaned delta) and applies the SQL,
so the behaviour is tested in isolation from extraction and generation.
"""

from __future__ import annotations

from datetime import datetime

import duckdb

from retail_dw.db import run_sql_file
from retail_dw.load import scd2_action_counts

HIGH = datetime(9999, 12, 31)


def _stage(con: duckdb.DuckDBPyConnection, rows: list[dict]) -> None:
    con.execute("""
        CREATE OR REPLACE TABLE staging.stg_customers (
            customer_id VARCHAR, first_name VARCHAR, last_name VARCHAR, email VARCHAR,
            city VARCHAR, state VARCHAR, country VARCHAR, loyalty_tier VARCHAR,
            created_at TIMESTAMP, updated_at TIMESTAMP, _run_id BIGINT)
    """)
    for r in rows:
        base = {"first_name": "Ada", "last_name": "Lee", "email": "ada@example.com",
                "city": "Seattle", "state": "WA", "country": "US", "loyalty_tier": "BRONZE",
                "created_at": datetime(2026, 1, 1, 9), "_run_id": 1}
        base.update(r)
        con.execute(
            "INSERT INTO staging.stg_customers VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            [base["customer_id"], base["first_name"], base["last_name"], base["email"],
             base["city"], base["state"], base["country"], base["loyalty_tier"],
             base["created_at"], base["updated_at"], base["_run_id"]],
        )


def _apply(con: duckdb.DuckDBPyConnection, run_id: int = 1) -> dict[str, int]:
    run_sql_file(con, "dw/dim_customer_scd2.sql", {"run_id": run_id})
    return scd2_action_counts(con)


def _versions(con: duckdb.DuckDBPyConnection, customer_id: str) -> list[tuple]:
    return con.execute(
        "SELECT version, city, loyalty_tier, email, effective_from, effective_to, is_current "
        "FROM dw.dim_customer WHERE customer_id = ? ORDER BY version", [customer_id]
    ).fetchall()


def test_new_customer_gets_version_1(mem_con) -> None:
    _stage(mem_con, [{"customer_id": "C1", "updated_at": datetime(2026, 1, 1, 9)}])
    assert _apply(mem_con) == {"NEW": 1}
    rows = _versions(mem_con, "C1")
    assert rows == [(1, "Seattle", "BRONZE", "ada@example.com",
                     datetime(2026, 1, 1, 9), HIGH, True)]


def test_type2_change_expires_old_version_and_inserts_new(mem_con) -> None:
    _stage(mem_con, [{"customer_id": "C1", "updated_at": datetime(2026, 1, 1, 9)}])
    _apply(mem_con)
    moved_at = datetime(2026, 1, 3, 15)
    _stage(mem_con, [{"customer_id": "C1", "city": "Denver", "state": "CO",
                      "updated_at": moved_at}])
    assert _apply(mem_con, run_id=2) == {"CHANGED": 1}

    v1, v2 = _versions(mem_con, "C1")
    assert v1[1] == "Seattle" and v1[5] == moved_at and v1[6] is False
    assert v2[0] == 2 and v2[1] == "Denver" and v2[4] == moved_at and v2[5] == HIGH
    assert v2[6] is True
    # surrogate keys differ per version, natural key is shared
    sks = mem_con.execute(
        "SELECT count(DISTINCT customer_sk) FROM dw.dim_customer WHERE customer_id='C1'"
    ).fetchone()
    assert sks == (2,)


def test_type1_change_overwrites_all_versions_without_new_version(mem_con) -> None:
    _stage(mem_con, [{"customer_id": "C1", "updated_at": datetime(2026, 1, 1, 9)}])
    _apply(mem_con)
    _stage(mem_con, [{"customer_id": "C1", "loyalty_tier": "SILVER",
                      "updated_at": datetime(2026, 1, 2, 9)}])
    _apply(mem_con, 2)
    _stage(mem_con, [{"customer_id": "C1", "loyalty_tier": "SILVER",
                      "email": "ada.new@example.com", "updated_at": datetime(2026, 1, 4, 9)}])
    assert _apply(mem_con, 3) == {"UNCHANGED": 1}

    rows = _versions(mem_con, "C1")
    assert len(rows) == 2  # no third version for a Type 1 attribute
    assert {r[3] for r in rows} == {"ada.new@example.com"}  # history rewritten


def test_reapplying_same_input_is_a_noop(mem_con) -> None:
    _stage(mem_con, [{"customer_id": "C1", "updated_at": datetime(2026, 1, 1, 9)},
                     {"customer_id": "C2", "updated_at": datetime(2026, 1, 1, 10)}])
    _apply(mem_con)
    _stage(mem_con, [{"customer_id": "C1", "loyalty_tier": "GOLD",
                      "updated_at": datetime(2026, 1, 2, 9)}])
    _apply(mem_con, 2)
    before = mem_con.execute(
        "SELECT * EXCLUDE (_run_id) FROM dw.dim_customer ORDER BY customer_sk").fetchall()

    assert _apply(mem_con, 3) == {"UNCHANGED": 1}  # same staging rows again
    after = mem_con.execute(
        "SELECT * EXCLUDE (_run_id) FROM dw.dim_customer ORDER BY customer_sk").fetchall()
    assert before == after


def test_stale_change_is_ignored(mem_con) -> None:
    """An older version replayed after a newer one must not reopen history."""
    _stage(mem_con, [{"customer_id": "C1", "updated_at": datetime(2026, 1, 1, 9)}])
    _apply(mem_con)
    _stage(mem_con, [{"customer_id": "C1", "city": "Boston", "state": "MA",
                      "updated_at": datetime(2026, 1, 5, 9)}])
    _apply(mem_con, 2)
    _stage(mem_con, [{"customer_id": "C1", "city": "Austin", "state": "TX",
                      "updated_at": datetime(2026, 1, 3, 9)}])
    assert _apply(mem_con, 3) == {"STALE": 1}
    assert [r[1] for r in _versions(mem_con, "C1")] == ["Seattle", "Boston"]


def test_inferred_member_is_completed_in_place(mem_con) -> None:
    mem_con.execute("""
        CREATE OR REPLACE TABLE staging.stg_orders AS
        SELECT 'O1' AS order_id, 'C9' AS customer_id
    """)
    mem_con.execute("""
        CREATE OR REPLACE TABLE staging.stg_order_items AS
        SELECT 'O1' AS order_id, 1 AS line_number, NULL::VARCHAR AS product_id
    """)
    run_sql_file(mem_con, "dw/inferred_members.sql", {"run_id": 1})
    sk, inferred, eff_from = mem_con.execute(
        "SELECT customer_sk, is_inferred, effective_from FROM dw.dim_customer "
        "WHERE customer_id = 'C9'").fetchone()
    assert inferred is True and eff_from == datetime(1900, 1, 1)

    _stage(mem_con, [{"customer_id": "C9", "city": "Boston", "state": "MA",
                      "updated_at": datetime(2026, 1, 2, 4)}])
    assert _apply(mem_con, 2) == {"INFERRED": 1}
    rows = mem_con.execute(
        "SELECT customer_sk, is_inferred, city, effective_from, version "
        "FROM dw.dim_customer WHERE customer_id = 'C9'").fetchall()
    # same surrogate key (facts already point at it), now complete, still version 1
    assert rows == [(sk, False, "Boston", datetime(1900, 1, 1), 1)]
