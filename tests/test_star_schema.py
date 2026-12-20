"""End-to-end properties of the star schema after a multi-day run."""

from __future__ import annotations

from datetime import timedelta

from retail_dw.pipeline import Pipeline
from retail_dw.quality import run_checks

from .conftest import START


def test_all_data_quality_checks_pass(pipeline: Pipeline) -> None:
    pipeline.backfill(START, START + timedelta(days=4))
    results = run_checks(pipeline.con)
    assert results and all(r.passed for r in results), results


def test_facts_point_at_the_customer_version_valid_at_order_time(pipeline: Pipeline) -> None:
    pipeline.backfill(START, START + timedelta(days=4))
    wrong = pipeline.con.execute("""
        SELECT count(*)
        FROM dw.fact_sales f
        JOIN dw.dim_customer c ON c.customer_sk = f.customer_sk
        WHERE f.customer_sk <> -1
          AND c.version > 1
          AND NOT (f.order_ts >= c.effective_from AND f.order_ts < c.effective_to)
    """).fetchone()[0]
    assert wrong == 0
    # and SCD2 history exists in the fixture, so the test is meaningful
    assert pipeline.con.execute(
        "SELECT count(*) FROM dw.dim_customer WHERE version > 1").fetchone()[0] > 0


def test_late_customers_became_inferred_members_then_were_completed(
    pipeline: Pipeline,
) -> None:
    pipeline.backfill(START, START + timedelta(days=4))
    completed = pipeline.con.execute("""
        SELECT count(*) FROM dw.dim_customer
        WHERE effective_from = TIMESTAMP '1900-01-01' AND customer_sk > 0 AND NOT is_inferred
    """).fetchone()[0]
    assert completed > 0
    # facts that arrived before their customer point at that customer's (now completed)
    # placeholder row with a real surrogate key, not at the Unknown member (-1)
    assert pipeline.con.execute("""
        SELECT count(*) FROM dw.fact_sales f
        JOIN dw.dim_customer c ON c.customer_sk = f.customer_sk
        WHERE c.effective_from = TIMESTAMP '1900-01-01' AND c.customer_sk > 0
    """).fetchone()[0] > 0


def test_returns_update_existing_fact_rows(pipeline: Pipeline) -> None:
    pipeline.backfill(START, START + timedelta(days=4))
    returned = pipeline.con.execute(
        "SELECT count(*) FROM dw.fact_sales WHERE order_status = 'RETURNED'").fetchone()[0]
    assert returned > 0
    # a return never creates new fact rows: grain stays one row per order line
    dupes = pipeline.con.execute("""
        SELECT count(*) FROM (SELECT order_id, line_number FROM dw.fact_sales
                              GROUP BY ALL HAVING count(*) > 1)
    """).fetchone()[0]
    assert dupes == 0


def test_obt_matches_fact_row_count(pipeline: Pipeline) -> None:
    pipeline.backfill(START, START + timedelta(days=2))
    fact = pipeline.con.execute("SELECT count(*) FROM dw.fact_sales").fetchone()
    obt = pipeline.con.execute("SELECT count(*) FROM mart.obt_sales").fetchone()
    assert fact == obt
