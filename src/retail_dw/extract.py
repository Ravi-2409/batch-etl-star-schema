"""Extract: copy the incremental slice of every source table into ``staging.raw_*``."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime

import duckdb

from retail_dw.db import execute
from retail_dw.source import SOURCE_TABLES, SourceSystem, extract_sql
from retail_dw.state import Window, log_extract

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class ExtractResult:
    table: str
    window: Window
    rows: int
    max_updated_at: datetime | None


def extract_all(
    con: duckdb.DuckDBPyConnection,
    source: SourceSystem,
    run_id: int,
    windows: dict[str, Window],
) -> dict[str, ExtractResult]:
    """Extract each table with its own window and record it in ``etl.extract_log``."""
    results: dict[str, ExtractResult] = {}
    for name, spec in SOURCE_TABLES.items():
        window = windows[name]
        sql = extract_sql(spec, source.relation(spec))
        execute(con, sql, {"low": window.low, "high": window.high, "run_id": run_id})
        rows, max_ts = log_extract(con, run_id, name, window)
        results[name] = ExtractResult(name, window, rows, max_ts)
        log.info("extract %-12s window=(%s, %s) rows=%d", name, window.low, window.high, rows)
    return results
