"""Declarative data validation on the staging layer.

Each rule is a SQL predicate that is TRUE for a *bad* row. ``reject`` rules move the row
to ``etl.rejected_rows`` (quarantine) and delete it from staging; ``warn`` rules record it
but keep it. A circuit breaker fails the whole run when a table's reject ratio exceeds
``max_reject_ratio``: a sudden flood of bad rows usually means an upstream bug, and
loading 40% of a day silently is worse than loading nothing and alerting.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Literal

import duckdb

from retail_dw.db import execute, scalar

log = logging.getLogger(__name__)


class ValidationError(RuntimeError):
    """Raised when the reject ratio of a table breaches the configured threshold."""


@dataclass(frozen=True)
class Rule:
    table: str  # staging table name without schema, e.g. "stg_orders"
    name: str
    bad_when: str  # SQL predicate, TRUE for a violating row
    action: Literal["reject", "warn"]
    key_expr: str  # how to identify the row in the quarantine table


_EMAIL_RE = r"'^[^@\s]+@[^@\s]+\.[^@\s]+$'"

# Order matters: header rules run before line rules so rejected orders cascade to
# their lines through the "order_exists" rule.
RULES: tuple[Rule, ...] = (
    Rule("stg_customers", "customer_id_not_null", "customer_id IS NULL", "reject",
         "customer_id"),
    Rule("stg_customers", "email_format",
         f"email IS NOT NULL AND NOT regexp_matches(email, {_EMAIL_RE})", "warn",
         "customer_id"),
    Rule("stg_customers", "country_in_scope", "country NOT IN ('US', 'CA')", "warn",
         "customer_id"),
    Rule("stg_customers", "loyalty_tier_valid",
         "loyalty_tier NOT IN ('BRONZE', 'SILVER', 'GOLD')", "warn", "customer_id"),
    Rule("stg_products", "product_id_not_null", "product_id IS NULL", "reject", "product_id"),
    Rule("stg_products", "list_price_non_negative",
         "list_price IS NULL OR list_price < 0", "reject", "product_id"),
    Rule("stg_stores", "store_id_not_null", "store_id IS NULL", "reject", "store_id"),
    Rule("stg_orders", "order_id_not_null", "order_id IS NULL", "reject", "order_id"),
    Rule("stg_orders", "order_ts_not_null", "order_ts IS NULL", "reject", "order_id"),
    Rule("stg_orders", "order_status_valid",
         "order_status IS NULL OR order_status NOT IN ('COMPLETED', 'RETURNED')",
         "reject", "order_id"),
    Rule("stg_orders", "order_ts_not_in_future", "order_ts > updated_at", "warn",
         "order_id"),
    Rule("stg_order_items", "product_id_not_null", "product_id IS NULL", "reject",
         "order_id || '#' || line_number"),
    Rule("stg_order_items", "quantity_positive", "quantity IS NULL OR quantity <= 0",
         "reject", "order_id || '#' || line_number"),
    Rule("stg_order_items", "unit_price_non_negative",
         "unit_price IS NULL OR unit_price < 0", "reject", "order_id || '#' || line_number"),
    Rule("stg_order_items", "discount_within_gross",
         "discount_amount < 0 OR discount_amount > quantity * unit_price", "reject",
         "order_id || '#' || line_number"),
    Rule("stg_order_items", "order_exists",
         "order_id NOT IN (SELECT order_id FROM staging.stg_orders WHERE order_id IS NOT NULL)",
         "reject", "order_id || '#' || line_number"),
)


def validate_staging(
    con: duckdb.DuckDBPyConnection,
    run_id: int,
    max_reject_ratio: float,
    rules: tuple[Rule, ...] = RULES,
) -> int:
    """Apply all rules; return the number of rejected rows. Raises ValidationError."""
    rows_before: dict[str, int] = {}
    rejected: dict[str, int] = {}
    for rule in rules:
        table = f"staging.{rule.table}"
        if rule.table not in rows_before:
            rows_before[rule.table] = int(scalar(con, f"SELECT count(*) FROM {table}"))
        predicate = f"coalesce(({rule.bad_when}), FALSE)"
        n_bad = int(scalar(con, f"SELECT count(*) FROM {table} AS t WHERE {predicate}"))
        if n_bad == 0:
            continue
        action = "REJECTED" if rule.action == "reject" else "WARNED"
        execute(
            con,
            f"INSERT INTO etl.rejected_rows "
            f"SELECT $run_id, $table_name, $rule_name, $action, "
            f"CAST({rule.key_expr} AS VARCHAR), to_json(t) "
            f"FROM {table} AS t WHERE {predicate}",
            {"run_id": run_id, "table_name": rule.table, "rule_name": rule.name,
             "action": action},
        )
        if rule.action == "reject":
            execute(con, f"DELETE FROM {table} WHERE {predicate}")
            rejected[rule.table] = rejected.get(rule.table, 0) + n_bad
            log.warning("rule %s.%s rejected %d row(s)", rule.table, rule.name, n_bad)
        else:
            log.info("rule %s.%s warned on %d row(s)", rule.table, rule.name, n_bad)

    for table, n in rejected.items():
        total = rows_before.get(table, 0)
        ratio = n / total if total else 0.0
        if ratio > max_reject_ratio:
            raise ValidationError(
                f"{table}: {n}/{total} rows rejected ({ratio:.1%}) > "
                f"max_reject_ratio {max_reject_ratio:.1%}; failing the run"
            )
    return sum(rejected.values())
