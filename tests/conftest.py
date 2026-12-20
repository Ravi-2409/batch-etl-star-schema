"""Shared fixtures: a small deterministic dataset and an isolated warehouse per test."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import duckdb
import pytest

from retail_dw.config import Settings
from retail_dw.generator import GeneratorConfig, generate
from retail_dw.pipeline import Pipeline, init_warehouse

START = date(2026, 1, 1)


@pytest.fixture(scope="session")
def source_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Generate a small dataset once per test session (5 days, ~40 orders/day)."""
    out = tmp_path_factory.mktemp("source")
    generate(GeneratorConfig(out_dir=out, start_date=START, days=5, seed=7,
                             initial_customers=60, new_customers_per_day=6,
                             orders_per_day=40, customer_change_per_day=5))
    return out


@pytest.fixture
def settings(tmp_path: Path, source_dir: Path) -> Settings:
    return Settings(warehouse_path=tmp_path / "wh.duckdb", source_dir=source_dir,
                    start_date=START, lookback_minutes=60, max_reject_ratio=0.2)


@pytest.fixture
def pipeline(settings: Settings):
    pipe = Pipeline(settings)
    yield pipe
    pipe.close()


@pytest.fixture
def mem_con(settings: Settings):
    """An empty in-memory warehouse with all tables created (for SQL unit tests)."""
    con = duckdb.connect(":memory:")
    init_warehouse(con, settings)
    yield con
    con.close()
