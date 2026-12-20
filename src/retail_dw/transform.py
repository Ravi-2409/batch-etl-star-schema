"""Transform: build the cleaned staging layer (``staging.stg_*``) from the raw extract."""

from __future__ import annotations

import duckdb

from retail_dw.db import run_sql_file

STAGING_MODELS = ("stg_customers", "stg_products", "stg_stores", "stg_orders",
                  "stg_order_items")


def build_staging(con: duckdb.DuckDBPyConnection) -> None:
    for model in STAGING_MODELS:
        run_sql_file(con, f"staging/{model}.sql")
