"""Run log, extract windows and high watermarks (the pipeline's memory).

All state is stored in the warehouse itself (schema ``etl``). Because the watermark is
advanced inside the same transaction as the data load, a crash can never leave the
watermark ahead of the data (which would silently skip rows) or behind it (harmless here
because every load step is idempotent).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta

import duckdb

from retail_dw.db import execute, scalar

EPOCH = datetime(1900, 1, 1)


@dataclass(frozen=True)
class Window:
    """Half-open extract window: ``low < updated_at < high``."""

    low: datetime
    high: datetime


def day_bounds(run_date: date) -> tuple[datetime, datetime]:
    start = datetime.combine(run_date, datetime.min.time())
    return start, start + timedelta(days=1)


def next_run_id(con: duckdb.DuckDBPyConnection) -> int:
    return int(scalar(con, "SELECT coalesce(max(run_id), 0) + 1 FROM etl.etl_run"))


def start_run(con: duckdb.DuckDBPyConnection, run_date: date, mode: str) -> int:
    run_id = next_run_id(con)
    execute(
        con,
        "INSERT INTO etl.etl_run (run_id, run_date, mode, status, started_at) "
        "VALUES ($run_id, $run_date, $mode, 'RUNNING', now()::TIMESTAMP)",
        {"run_id": run_id, "run_date": run_date, "mode": mode},
    )
    return run_id


def finish_run(
    con: duckdb.DuckDBPyConnection,
    run_id: int,
    status: str,
    *,
    rows_extracted: int | None = None,
    rows_rejected: int | None = None,
    fact_rows: int | None = None,
    message: str | None = None,
) -> None:
    execute(
        con,
        "UPDATE etl.etl_run SET status = $status, finished_at = now()::TIMESTAMP, "
        "rows_extracted = $rows_extracted, rows_rejected = $rows_rejected, "
        "fact_rows_written = $fact_rows, message = $message WHERE run_id = $run_id",
        {
            "run_id": run_id, "status": status, "rows_extracted": rows_extracted,
            "rows_rejected": rows_rejected, "fact_rows": fact_rows,
            "message": (message or "")[:1000] or None,
        },
    )


def latest_successful_date(con: duckdb.DuckDBPyConnection) -> date | None:
    return scalar(con, "SELECT max(run_date) FROM etl.etl_run WHERE status = 'SUCCESS'")


def previous_success_run(con: duckdb.DuckDBPyConnection, run_date: date) -> int | None:
    return scalar(
        con,
        "SELECT max(run_id) FROM etl.etl_run WHERE status = 'SUCCESS' AND run_date = $d",
        {"d": run_date},
    )


def get_watermark(con: duckdb.DuckDBPyConnection, table: str) -> datetime | None:
    return scalar(
        con, "SELECT high_watermark FROM etl.watermark WHERE table_name = $t", {"t": table}
    )


def logged_window(con: duckdb.DuckDBPyConnection, run_id: int, table: str) -> Window | None:
    row = execute(
        con,
        "SELECT window_low, window_high FROM etl.extract_log "
        "WHERE run_id = $run_id AND table_name = $t",
        {"run_id": run_id, "t": table},
    ).fetchone()
    return Window(row[0], row[1]) if row else None


def compute_window(
    con: duckdb.DuckDBPyConnection,
    table: str,
    run_date: date,
    lookback_minutes: int,
    reuse_run_id: int | None = None,
    forced: bool = False,
) -> Window:
    """Decide which slice of the source this run reads.

    * re-run of an already successful date -> reuse that run's logged window (exact replay)
    * forced run of an older date           -> that calendar day only
    * normal run                            -> (watermark - lookback, end of run_date)
    """
    if reuse_run_id is not None:
        logged = logged_window(con, reuse_run_id, table)
        if logged is not None:
            return logged
    day_start, day_end = day_bounds(run_date)
    if forced:
        return Window(day_start - timedelta(minutes=lookback_minutes), day_end)
    wm = get_watermark(con, table)
    low = EPOCH if wm is None else wm - timedelta(minutes=lookback_minutes)
    return Window(low, day_end)


def log_extract(
    con: duckdb.DuckDBPyConnection, run_id: int, table: str, window: Window
) -> tuple[int, datetime | None]:
    rows, max_ts = execute(con, f"SELECT count(*), max(updated_at) FROM staging.raw_{table}") \
        .fetchone()
    execute(
        con,
        "INSERT INTO etl.extract_log VALUES ($run_id, $t, $low, $high, $rows, $max_ts)",
        {"run_id": run_id, "t": table, "low": window.low, "high": window.high,
         "rows": rows, "max_ts": max_ts},
    )
    return int(rows), max_ts


def advance_watermark(
    con: duckdb.DuckDBPyConnection, run_id: int, table: str, max_seen: datetime | None
) -> None:
    """Move the watermark forward to max(updated_at) seen. It never moves backwards."""
    if max_seen is None:
        return
    current = get_watermark(con, table)
    if current is None:
        execute(
            con,
            "INSERT INTO etl.watermark VALUES ($t, $wm, $run_id, now()::TIMESTAMP)",
            {"t": table, "wm": max_seen, "run_id": run_id},
        )
    elif max_seen > current:
        execute(
            con,
            "UPDATE etl.watermark SET high_watermark = $wm, last_run_id = $run_id, "
            "updated_at = now()::TIMESTAMP WHERE table_name = $t",
            {"t": table, "wm": max_seen, "run_id": run_id},
        )
