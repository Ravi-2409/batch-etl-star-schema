"""Idempotency: the same input must always produce the same warehouse."""

from __future__ import annotations

from dataclasses import replace
from datetime import date, timedelta

from retail_dw.cli import snapshot
from retail_dw.config import Settings
from retail_dw.pipeline import Pipeline, rebuild

from .conftest import START


def test_running_the_same_day_twice_changes_nothing(pipeline: Pipeline) -> None:
    pipeline.backfill(START, START + timedelta(days=2))
    before = snapshot(pipeline.con)

    again = pipeline.run_day(START + timedelta(days=2))

    assert again.mode == "rerun"
    assert snapshot(pipeline.con) == before


def test_forced_rerun_of_an_old_day_changes_nothing(pipeline: Pipeline) -> None:
    pipeline.backfill(START, START + timedelta(days=4))
    before = snapshot(pipeline.con)
    pipeline.run_day(START + timedelta(days=1), force=True)
    assert snapshot(pipeline.con) == before


def test_daily_runs_equal_a_full_rebuild(settings: Settings, tmp_path) -> None:
    end = START + timedelta(days=4)
    pipe = Pipeline(settings)
    for i in range(5):
        pipe.run_day(START + timedelta(days=i))
    incremental = snapshot(pipe.con)
    pipe.close()

    rebuilt_settings = replace(settings, warehouse_path=tmp_path / "rebuilt.duckdb")
    rebuild(rebuilt_settings, through=end)
    fresh = Pipeline(rebuilt_settings)
    try:
        assert snapshot(fresh.con) == incremental
    finally:
        fresh.close()


def test_backfill_produces_one_successful_run_per_day(pipeline: Pipeline) -> None:
    results = pipeline.backfill(date(2026, 1, 1), date(2026, 1, 3))
    assert [r.run_date for r in results] == [date(2026, 1, d) for d in (1, 2, 3)]
    assert all(r.status == "SUCCESS" for r in results)
    statuses = pipeline.con.execute(
        "SELECT status, count(*) FROM etl.etl_run GROUP BY status").fetchall()
    assert statuses == [("SUCCESS", 3)]
