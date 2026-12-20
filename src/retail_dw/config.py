"""Pipeline settings: YAML file + environment variable overrides.

Precedence (highest first): environment variables -> YAML file -> dataclass defaults.
Keeping config outside the code is what lets the same pipeline run locally, in CI and in a
container without edits.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

import yaml

# Repo root (holds sql/ and config/). Override with RETAIL_DW_HOME when the package is
# installed somewhere else than a source checkout (e.g. a non-editable pip install).
PROJECT_ROOT = Path(os.environ.get("RETAIL_DW_HOME", Path(__file__).resolve().parents[2]))
SQL_DIR = PROJECT_ROOT / "sql"
DEFAULT_CONFIG = PROJECT_ROOT / "config" / "pipeline.yaml"


@dataclass
class Settings:
    warehouse_path: Path = PROJECT_ROOT / "data" / "warehouse.duckdb"
    source_type: str = "csv"  # "csv" (default, no infra) or "postgres" (docker-compose)
    source_dir: Path = PROJECT_ROOT / "data" / "source"
    postgres_dsn: str = "host=localhost port=5432 dbname=retail user=retail password=changeme"
    start_date: date = date(2026, 1, 1)
    lookback_minutes: int = 60
    max_reject_ratio: float = 0.05
    dim_date_start: date = date(2025, 1, 1)
    dim_date_end: date = date(2027, 12, 31)
    generator: dict[str, Any] = field(default_factory=dict)

    @property
    def sql_dir(self) -> Path:
        return SQL_DIR


def _resolve(path: str | Path) -> Path:
    p = Path(path)
    return p if p.is_absolute() else PROJECT_ROOT / p


def _as_date(value: Any) -> date:
    return value if isinstance(value, date) else date.fromisoformat(str(value))


def load_settings(config_path: str | Path | None = None) -> Settings:
    """Load settings from YAML (if present) and apply ``RETAIL_DW_*`` env overrides."""
    path = Path(config_path) if config_path else DEFAULT_CONFIG
    raw: dict[str, Any] = {}
    if path.exists():
        raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}

    source = raw.get("source", {}) or {}
    dim_date = raw.get("dim_date", {}) or {}
    s = Settings()
    if "warehouse_path" in raw:
        s.warehouse_path = _resolve(raw["warehouse_path"])
    s.source_type = source.get("type", s.source_type)
    if "csv_dir" in source:
        s.source_dir = _resolve(source["csv_dir"])
    s.postgres_dsn = source.get("postgres_dsn", s.postgres_dsn)
    if "start_date" in raw:
        s.start_date = _as_date(raw["start_date"])
    s.lookback_minutes = int(raw.get("lookback_minutes", s.lookback_minutes))
    s.max_reject_ratio = float(raw.get("max_reject_ratio", s.max_reject_ratio))
    if "start" in dim_date:
        s.dim_date_start = _as_date(dim_date["start"])
    if "end" in dim_date:
        s.dim_date_end = _as_date(dim_date["end"])
    s.generator = raw.get("generator", {}) or {}

    env = os.environ
    if env.get("RETAIL_DW_WAREHOUSE"):
        s.warehouse_path = _resolve(env["RETAIL_DW_WAREHOUSE"])
    if env.get("RETAIL_DW_SOURCE_TYPE"):
        s.source_type = env["RETAIL_DW_SOURCE_TYPE"]
    if env.get("RETAIL_DW_SOURCE_DIR"):
        s.source_dir = _resolve(env["RETAIL_DW_SOURCE_DIR"])
    if env.get("RETAIL_DW_PG_DSN"):
        s.postgres_dsn = env["RETAIL_DW_PG_DSN"]
    if s.source_type not in {"csv", "postgres"}:
        raise ValueError(f"Unknown source type: {s.source_type!r}")
    return s
