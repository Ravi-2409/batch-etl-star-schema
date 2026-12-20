"""Orchestration of one daily run, a backfill range and a full rebuild.

A daily run is ONE database transaction:

    start run (committed, so failures are visible)
    BEGIN
      extract -> staging -> validate -> dims -> inferred -> fact -> marts -> DQ checks
      advance watermarks, mark run SUCCESS
    COMMIT            (or ROLLBACK + mark run FAILED)

Either everything for the day is visible, or nothing is: no half-loaded fact table and
no watermark that ran ahead of the data.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path

import duckdb

from retail_dw import db, state
from retail_dw.config import Settings
from retail_dw.extract import extract_all
from retail_dw.load import (
    load_dimensions,
    load_facts,
    load_inferred_members,
    refresh_marts,
    scd2_action_counts,
)
from retail_dw.logging_setup import timed_step
from retail_dw.quality import assert_checks, run_checks
from retail_dw.source import SOURCE_TABLES, SourceSystem
from retail_dw.transform import build_staging
from retail_dw.validation import validate_staging

log = logging.getLogger(__name__)


class PipelineError(RuntimeError):
    """Raised for invalid run requests (e.g. out-of-order dates without --force)."""


@dataclass
class RunResult:
    run_id: int
    run_date: date
    mode: str
    status: str
    rows_extracted: dict[str, int] = field(default_factory=dict)
    rows_rejected: int = 0
    fact_rows_written: int = 0
    scd2_actions: dict[str, int] = field(default_factory=dict)
    seconds: float = 0.0


def init_warehouse(con: duckdb.DuckDBPyConnection, settings: Settings) -> None:
    """Create schemas and tables (idempotent: safe to run any number of times)."""
    db.run_sql_file(con, "ddl/001_schemas.sql")
    db.run_sql_file(con, "ddl/002_etl_tables.sql")
    db.run_sql_file(con, "ddl/003_dw_tables.sql")
    db.run_sql_file(con, "ddl/004_dim_date.sql",
                    {"start": settings.dim_date_start, "end": settings.dim_date_end})
    db.run_sql_file(con, "ddl/005_mart_tables.sql")


class Pipeline:
    def __init__(self, settings: Settings, con: duckdb.DuckDBPyConnection | None = None):
        self.settings = settings
        self.con = con if con is not None else db.connect(settings.warehouse_path)
        self.source = SourceSystem(settings)
        init_warehouse(self.con, settings)
        self.source.attach(self.con)

    def close(self) -> None:
        self.con.close()

    # ------------------------------------------------------------------ one day
    def run_day(self, run_date: date, force: bool = False) -> RunResult:
        con = self.con
        latest = state.latest_successful_date(con)
        if latest is not None and run_date < latest and not force:
            raise PipelineError(
                f"{run_date} is older than the latest successful run ({latest}). "
                "Re-processing an old day after newer days can corrupt SCD2 history. "
                "Use `rebuild` (safe full replay) or pass --force if you know why."
            )
        prev_run = state.previous_success_run(con, run_date)
        mode = "rerun" if prev_run else ("forced" if force and latest and run_date < latest
                                         else "daily")
        run_id = state.start_run(con, run_date, mode)
        log.info("run %d for %s (mode=%s)", run_id, run_date, mode)
        started = time.perf_counter()
        result = RunResult(run_id, run_date, mode, "RUNNING")

        con.execute("BEGIN TRANSACTION")
        try:
            windows = {
                t: state.compute_window(con, t, run_date, self.settings.lookback_minutes,
                                        reuse_run_id=prev_run, forced=(mode == "forced"))
                for t in SOURCE_TABLES
            }
            with timed_step(log, "extract"):
                extracted = extract_all(con, self.source, run_id, windows)
            with timed_step(log, "staging"):
                build_staging(con)
            with timed_step(log, "validate"):
                result.rows_rejected = validate_staging(
                    con, run_id, self.settings.max_reject_ratio)
            with timed_step(log, "dimensions"):
                load_dimensions(con, run_id)
                result.scd2_actions = scd2_action_counts(con)
                log.info("dim_customer actions: %s", result.scd2_actions)
            with timed_step(log, "inferred_members"):
                load_inferred_members(con, run_id)
            with timed_step(log, "fact_sales"):
                result.fact_rows_written = load_facts(con, run_id)
            with timed_step(log, "marts"):
                refresh_marts(con, run_id)
            with timed_step(log, "dq_checks"):
                assert_checks(run_checks(con, run_id))
            for table, ex in extracted.items():
                state.advance_watermark(con, run_id, table, ex.max_updated_at)
            result.rows_extracted = {t: e.rows for t, e in extracted.items()}
            state.finish_run(
                con, run_id, "SUCCESS",
                rows_extracted=sum(result.rows_extracted.values()),
                rows_rejected=result.rows_rejected, fact_rows=result.fact_rows_written,
            )
            con.execute("COMMIT")
            result.status = "SUCCESS"
        except Exception as exc:
            con.execute("ROLLBACK")
            state.finish_run(con, run_id, "FAILED", message=f"{type(exc).__name__}: {exc}")
            log.error("run %d FAILED: %s", run_id, exc)
            raise
        finally:
            result.seconds = time.perf_counter() - started
        log.info("run %d SUCCESS in %.2fs: extracted=%s rejected=%d fact_rows=%d", run_id,
                 result.seconds, result.rows_extracted, result.rows_rejected,
                 result.fact_rows_written)
        return result

    # ---------------------------------------------------------------- many days
    def backfill(self, start: date, end: date, force: bool = False) -> list[RunResult]:
        """Run each day in order. Sequential on purpose: SCD2 history depends on order."""
        if end < start:
            raise PipelineError("backfill end date is before start date")
        results = []
        day = start
        while day <= end:
            results.append(self.run_day(day, force=force))
            day += timedelta(days=1)
        return results


def rebuild(settings: Settings, through: date | None = None) -> list[RunResult]:
    """Full refresh: delete the warehouse file and replay every day from start_date.

    This is the safe way to backfill after a logic change to an SCD2 dimension: history
    is rebuilt in order instead of being patched.
    """
    path = Path(settings.warehouse_path)
    if through is None and path.exists():
        con = db.connect(path)
        try:
            init_warehouse(con, settings)
            through = state.latest_successful_date(con)
        finally:
            con.close()
    if through is None:
        raise PipelineError("Nothing to rebuild: pass --through YYYY-MM-DD")
    for p in (path, path.with_suffix(path.suffix + ".wal")):
        if p.exists():
            p.unlink()
    pipe = Pipeline(settings)
    try:
        return pipe.backfill(settings.start_date, through)
    finally:
        pipe.close()
