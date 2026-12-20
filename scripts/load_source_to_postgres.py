#!/usr/bin/env python3
"""Optional: copy the generated source CSVs into the docker-compose Postgres database.

This turns Postgres into the "OLTP" the pipeline extracts from (source.type = postgres).
It uses DuckDB's postgres extension, so no extra Python driver is needed. The extension
is downloaded by DuckDB on first use (needs network access once).

Usage:
    docker compose up -d postgres
    python scripts/load_source_to_postgres.py
    RETAIL_DW_SOURCE_TYPE=postgres python -m retail_dw backfill --start 2026-01-01 \
        --end 2026-01-14
"""

from __future__ import annotations

import sys
from dataclasses import replace
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import duckdb

from retail_dw.config import load_settings
from retail_dw.source import SOURCE_TABLES, SourceSystem


def main() -> int:
    settings = load_settings()
    csv_source = SourceSystem(replace(settings, source_type="csv"))
    con = duckdb.connect()
    con.execute("INSTALL postgres")
    con.execute("LOAD postgres")
    dsn = settings.postgres_dsn.replace("'", "''")
    con.execute(f"ATTACH '{dsn}' AS pg (TYPE postgres)")
    for name, spec in SOURCE_TABLES.items():
        con.execute(f"DROP TABLE IF EXISTS pg.public.{name}")
        con.execute(f"CREATE TABLE pg.public.{name} AS SELECT * FROM {csv_source.relation(spec)}")
        n = con.execute(f"SELECT count(*) FROM pg.public.{name}").fetchone()[0]
        print(f"loaded {name:<12} {n:>7,} rows into postgres")
    con.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
