"""Data validation: quarantine bad rows, keep warned rows, trip the circuit breaker."""

from __future__ import annotations

import json

import pytest

from retail_dw.validation import ValidationError, validate_staging


def _stage_orders_and_items(con) -> None:
    con.execute("""
        CREATE OR REPLACE TABLE staging.stg_customers AS
        SELECT * FROM (VALUES
            ('C1', 'a@example.com', 'US', 'GOLD'),
            ('C2', 'not-an-email',  'US', 'GOLD')
        ) t(customer_id, email, country, loyalty_tier)
    """)
    con.execute("CREATE OR REPLACE TABLE staging.stg_products AS "
                "SELECT 'P1' AS product_id, 10.0 AS list_price")
    con.execute("CREATE OR REPLACE TABLE staging.stg_stores AS SELECT 'S1' AS store_id")
    con.execute("""
        CREATE OR REPLACE TABLE staging.stg_orders AS
        SELECT * FROM (VALUES
            ('O1', TIMESTAMP '2026-01-01 10:00', 'COMPLETED', TIMESTAMP '2026-01-01 10:05'),
            ('O2', TIMESTAMP '2026-01-01 11:00', 'LOST',      TIMESTAMP '2026-01-01 11:05')
        ) t(order_id, order_ts, order_status, updated_at)
    """)
    con.execute("""
        CREATE OR REPLACE TABLE staging.stg_order_items AS
        SELECT * FROM (VALUES
            ('O1', 1, 'P1', 2,  10.0, 0.0),
            ('O1', 2, NULL, 1,  10.0, 0.0),   -- missing product
            ('O1', 3, 'P1', -1, 10.0, 0.0),   -- negative quantity
            ('O1', 4, 'P1', 1,  10.0, 50.0),  -- discount > gross
            ('O2', 1, 'P1', 1,  10.0, 0.0)    -- parent order rejected -> orphan
        ) t(order_id, line_number, product_id, quantity, unit_price, discount_amount)
    """)


def test_bad_rows_are_quarantined_and_removed(mem_con) -> None:
    _stage_orders_and_items(mem_con)
    rejected = validate_staging(mem_con, run_id=1, max_reject_ratio=1.0)

    assert rejected == 5  # 1 order + 4 lines
    remaining = mem_con.execute(
        "SELECT order_id, line_number FROM staging.stg_order_items").fetchall()
    assert remaining == [("O1", 1)]

    reasons = dict(mem_con.execute(
        "SELECT record_key, rule_name FROM etl.rejected_rows WHERE action = 'REJECTED' "
        "AND table_name = 'stg_order_items'").fetchall())
    assert reasons == {
        "O1#2": "product_id_not_null",
        "O1#3": "quantity_positive",
        "O1#4": "discount_within_gross",
        "O2#1": "order_exists",
    }
    # the full offending record is kept as JSON for debugging / replay
    payload = mem_con.execute(
        "SELECT record FROM etl.rejected_rows WHERE record_key = 'O1#3'").fetchone()[0]
    assert json.loads(payload)["quantity"] == -1


def test_warn_rules_keep_the_row(mem_con) -> None:
    _stage_orders_and_items(mem_con)
    validate_staging(mem_con, run_id=1, max_reject_ratio=1.0)
    assert mem_con.execute("SELECT count(*) FROM staging.stg_customers").fetchone() == (2,)
    assert mem_con.execute(
        "SELECT record_key FROM etl.rejected_rows WHERE action = 'WARNED'").fetchall() \
        == [("C2",)]


def test_circuit_breaker_fails_when_too_many_rows_are_bad(mem_con) -> None:
    _stage_orders_and_items(mem_con)
    with pytest.raises(ValidationError, match="stg_order_items"):
        validate_staging(mem_con, run_id=1, max_reject_ratio=0.5)
