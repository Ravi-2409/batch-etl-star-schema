"""The source (OLTP) side: table contracts and the incremental extract query.

How the emulation works
-----------------------
The generator stores *every version* of each mutable row. To behave like a real OLTP
queried at time ``high`` we keep, per primary key, only the latest version with
``updated_at < high`` (that is "the table as it looked at ``high``"). Then we apply the
classic high-watermark predicate ``updated_at > low``. The result is exactly what
``SELECT * FROM t WHERE updated_at > :low`` would have returned if you had run it against
the live database at ``high`` -- including its weakness: intermediate versions that
happened between two extracts are collapsed into the latest one (CDC would keep them).

Two backends share the same SQL:
* ``csv``      -> DuckDB ``read_csv`` over files in ``data/source`` (default, no infra)
* ``postgres`` -> DuckDB's postgres extension over the docker-compose database
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import duckdb

from retail_dw.config import Settings


@dataclass(frozen=True)
class TableSpec:
    """A data contract for one source table: explicit names and types, no inference."""

    name: str
    keys: tuple[str, ...]
    columns: dict[str, str]
    versioned: bool = True  # False = append-only (rows never change after insert)


SOURCE_TABLES: dict[str, TableSpec] = {
    "customers": TableSpec(
        "customers",
        ("customer_id",),
        {
            "customer_id": "VARCHAR", "first_name": "VARCHAR", "last_name": "VARCHAR",
            "email": "VARCHAR", "city": "VARCHAR", "state": "VARCHAR",
            "country": "VARCHAR", "loyalty_tier": "VARCHAR",
            "created_at": "TIMESTAMP", "updated_at": "TIMESTAMP",
        },
    ),
    "products": TableSpec(
        "products",
        ("product_id",),
        {
            "product_id": "VARCHAR", "product_name": "VARCHAR", "category": "VARCHAR",
            "brand": "VARCHAR", "list_price": "DECIMAL(10,2)",
            "created_at": "TIMESTAMP", "updated_at": "TIMESTAMP",
        },
    ),
    "stores": TableSpec(
        "stores",
        ("store_id",),
        {
            "store_id": "VARCHAR", "store_name": "VARCHAR", "store_type": "VARCHAR",
            "city": "VARCHAR", "state": "VARCHAR", "region": "VARCHAR",
            "opened_date": "DATE", "created_at": "TIMESTAMP", "updated_at": "TIMESTAMP",
        },
    ),
    "orders": TableSpec(
        "orders",
        ("order_id",),
        {
            "order_id": "VARCHAR", "customer_id": "VARCHAR", "store_id": "VARCHAR",
            "order_ts": "TIMESTAMP", "order_status": "VARCHAR",
            "payment_method": "VARCHAR", "created_at": "TIMESTAMP",
            "updated_at": "TIMESTAMP",
        },
    ),
    "order_items": TableSpec(
        "order_items",
        ("order_id", "line_number"),
        {
            "order_id": "VARCHAR", "line_number": "INTEGER", "product_id": "VARCHAR",
            "quantity": "INTEGER", "unit_price": "DECIMAL(10,2)",
            "discount_amount": "DECIMAL(10,2)", "created_at": "TIMESTAMP",
            "updated_at": "TIMESTAMP",
        },
        versioned=False,
    ),
}


def _quote(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


class SourceSystem:
    """Resolves a source table name to a relation DuckDB can query."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def attach(self, con: duckdb.DuckDBPyConnection) -> None:
        if self.settings.source_type == "postgres":
            # Downloads the extension on first use; requires network access once.
            con.execute("INSTALL postgres")
            con.execute("LOAD postgres")
            attached = {r[0] for r in con.execute("SELECT database_name FROM duckdb_databases()")
                        .fetchall()}
            if "src" not in attached:
                con.execute(f"ATTACH {_quote(self.settings.postgres_dsn)} AS src "
                            "(TYPE postgres, READ_ONLY)")

    def relation(self, spec: TableSpec) -> str:
        if self.settings.source_type == "postgres":
            return f"src.public.{spec.name}"
        path = Path(self.settings.source_dir) / f"{spec.name}.csv"
        if not path.exists():
            raise FileNotFoundError(
                f"Source file {path} not found. Run `make data` (or `retail-dw generate`)."
            )
        cols = ", ".join(f"{_quote(c)}: {_quote(t)}" for c, t in spec.columns.items())
        return (
            f"read_csv({_quote(str(path))}, header = true, columns = {{{cols}}}, "
            "timestampformat = '%Y-%m-%d %H:%M:%S', dateformat = '%Y-%m-%d')"
        )


def extract_sql(spec: TableSpec, relation: str) -> str:
    """Build the incremental extract for one table into ``staging.raw_<table>``.

    Parameters bound at execution time: ``$low`` (exclusive), ``$high`` (exclusive upper
    bound = the moment we "query" the OLTP) and ``$run_id``.
    """
    cols = ", ".join(spec.columns)
    target = f"staging.raw_{spec.name}"
    if spec.versioned:
        keys = ", ".join(spec.keys)
        return f"""
CREATE OR REPLACE TABLE {target} AS
SELECT {cols}, $run_id::BIGINT AS _run_id
FROM (
    SELECT src.*,
           row_number() OVER (PARTITION BY {keys} ORDER BY updated_at DESC) AS _version_rank
    FROM {relation} AS src
    WHERE updated_at < $high            -- the table as it looked at $high
)
WHERE _version_rank = 1                 -- current version of each row at $high
  AND updated_at > $low                 -- high-watermark predicate
"""
    return f"""
CREATE OR REPLACE TABLE {target} AS
SELECT {cols}, $run_id::BIGINT AS _run_id
FROM {relation} AS src
WHERE updated_at > $low AND updated_at < $high
"""
