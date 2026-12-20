from __future__ import annotations

import csv
from pathlib import Path

from retail_dw.generator import GeneratorConfig, generate


def _read(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


def test_generator_is_deterministic(tmp_path: Path) -> None:
    a, b = tmp_path / "a", tmp_path / "b"
    generate(GeneratorConfig(out_dir=a, days=3, seed=11, orders_per_day=20))
    generate(GeneratorConfig(out_dir=b, days=3, seed=11, orders_per_day=20))
    for name in ("customers", "products", "stores", "orders", "order_items"):
        assert (a / f"{name}.csv").read_bytes() == (b / f"{name}.csv").read_bytes()


def test_generator_produces_the_scenarios_the_pipeline_must_handle(source_dir: Path) -> None:
    customers = _read(source_dir / "customers.csv")
    orders = _read(source_dir / "orders.csv")

    # changing customers: some customer_id has more than one version
    ids = [c["customer_id"] for c in customers]
    assert len(ids) > len(set(ids))

    # late-arriving customers: visible (updated_at) a day after creation
    late = [c for c in customers if c["updated_at"][:10] > c["created_at"][:10]
            and c["created_at"] >= "2026-01-01"]
    assert late

    # late-arriving facts: an order synced on a later day than it happened
    assert any(o["updated_at"][:10] > o["order_ts"][:10] and o["order_status"] == "COMPLETED"
               for o in orders)

    # dirty data exists for the staging layer to clean
    assert any(c["country"] not in ("US", "CA") for c in customers)
