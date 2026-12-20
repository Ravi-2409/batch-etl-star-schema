"""High-watermark incremental loading, state handling and failure atomicity."""

from __future__ import annotations

import csv
from datetime import datetime, timedelta

import pytest

from retail_dw.config import Settings
from retail_dw.pipeline import Pipeline, PipelineError
from retail_dw.validation import ValidationError

from .conftest import START


def _max_updated(path, before: datetime) -> datetime:
    with path.open(encoding="utf-8") as fh:
        values = [datetime.fromisoformat(r["updated_at"]) for r in csv.DictReader(fh)]
    return max(v for v in values if v < before)


def test_watermark_is_max_updated_at_loaded(pipeline: Pipeline, settings: Settings) -> None:
    pipeline.run_day(START)
    end_of_day = datetime.combine(START + timedelta(days=1), datetime.min.time())
    wm = pipeline.con.execute(
        "SELECT high_watermark FROM etl.watermark WHERE table_name = 'orders'").fetchone()[0]
    assert wm == _max_updated(settings.source_dir / "orders.csv", end_of_day)


def test_second_run_extracts_only_rows_after_watermark_minus_lookback(
    pipeline: Pipeline, settings: Settings
) -> None:
    pipeline.run_day(START)
    wm = pipeline.con.execute(
        "SELECT high_watermark FROM etl.watermark WHERE table_name = 'orders'").fetchone()[0]
    pipeline.run_day(START + timedelta(days=1))

    low, high = pipeline.con.execute(
        "SELECT window_low, window_high FROM etl.extract_log "
        "WHERE run_id = 2 AND table_name = 'orders'").fetchone()
    assert low == wm - timedelta(minutes=settings.lookback_minutes)
    assert high == datetime.combine(START + timedelta(days=2), datetime.min.time())
    # the raw extract of run 2 respects the window
    bad = pipeline.con.execute(
        "SELECT count(*) FROM staging.raw_orders WHERE updated_at <= ? OR updated_at >= ?",
        [low, high]).fetchone()[0]
    assert bad == 0


def test_late_arriving_order_lands_on_its_order_date(pipeline: Pipeline) -> None:
    """An order placed on day 1 but synced on day 2 must get day 1's date_key."""
    pipeline.backfill(START, START + timedelta(days=2))
    late = pipeline.con.execute("""
        SELECT date_key, CAST(strftime(order_ts, '%Y%m%d') AS INTEGER) AS order_day,
               CAST(strftime(source_updated_at, '%Y%m%d') AS INTEGER) AS arrival_day
        FROM dw.fact_sales
        WHERE source_updated_at::DATE > order_ts::DATE AND order_status = 'COMPLETED'
    """).fetchall()
    assert late, "fixture data should contain late-arriving orders"
    assert all(date_key == order_day < arrival for date_key, order_day, arrival in late)


def test_out_of_order_run_is_refused(pipeline: Pipeline) -> None:
    pipeline.backfill(START, START + timedelta(days=2))
    with pytest.raises(PipelineError):
        pipeline.run_day(START)


def test_failed_run_rolls_back_data_and_watermark(settings: Settings) -> None:
    pipe = Pipeline(settings)
    try:
        pipe.run_day(START)
        facts_before = pipe.con.execute("SELECT count(*) FROM dw.fact_sales").fetchone()
        wm_before = pipe.con.execute("SELECT * FROM etl.watermark ORDER BY 1").fetchall()

        pipe.settings.max_reject_ratio = -1.0  # any rejected row now trips the breaker
        with pytest.raises(ValidationError):
            for i in range(1, 5):  # at least one of these days has a rejected row
                pipe.run_day(START + timedelta(days=i))

        assert pipe.con.execute("SELECT count(*) FROM dw.fact_sales").fetchone() \
            >= facts_before
        failed = pipe.con.execute(
            "SELECT run_id, run_date FROM etl.etl_run WHERE status = 'FAILED'").fetchall()
        assert len(failed) == 1
        failed_run_id = failed[0][0]
        # nothing written by the failed run survived the rollback
        for table in ("dw.fact_sales", "dw.dim_customer", "etl.extract_log"):
            col = "_run_id" if table.startswith("dw.") else "run_id"
            n = pipe.con.execute(f"SELECT count(*) FROM {table} WHERE {col} = ?",
                                 [failed_run_id]).fetchone()[0]
            assert n == 0, table
        # watermarks only reflect successful runs
        wm_after = pipe.con.execute(
            "SELECT max(last_run_id) FROM etl.watermark").fetchone()[0]
        assert wm_after < failed_run_id
        assert wm_before  # day 1 had set them
    finally:
        pipe.close()
