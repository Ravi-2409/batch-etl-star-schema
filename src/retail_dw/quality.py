"""Post-load data quality checks (the warehouse's unit tests).

Every file in ``sql/checks/`` is a query returning the rows that VIOLATE an invariant.
Zero rows = pass. This is the same contract dbt uses for its data tests.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

import duckdb

from retail_dw.config import SQL_DIR
from retail_dw.db import execute, scalar

log = logging.getLogger(__name__)


class DataQualityError(RuntimeError):
    """Raised when at least one post-load check fails."""


@dataclass(frozen=True)
class CheckResult:
    name: str
    violations: int

    @property
    def passed(self) -> bool:
        return self.violations == 0


def run_checks(con: duckdb.DuckDBPyConnection, run_id: int | None = None) -> list[CheckResult]:
    results: list[CheckResult] = []
    for path in sorted((SQL_DIR / "checks").glob("*.sql")):
        sql = path.read_text(encoding="utf-8").strip().rstrip(";")
        violations = int(scalar(con, f"SELECT count(*) FROM ({sql}) AS v"))
        results.append(CheckResult(path.stem, violations))
        if run_id is not None:
            execute(
                con,
                "INSERT INTO etl.dq_result VALUES ($run_id, $name, $violations, $passed)",
                {"run_id": run_id, "name": path.stem, "violations": violations,
                 "passed": violations == 0},
            )
        level = logging.INFO if violations == 0 else logging.ERROR
        log.log(level, "check %-28s %s", path.stem,
                "PASS" if violations == 0 else f"FAIL ({violations} rows)")
    return results


def assert_checks(results: list[CheckResult]) -> None:
    failed = [r for r in results if not r.passed]
    if failed:
        detail = ", ".join(f"{r.name}={r.violations}" for r in failed)
        raise DataQualityError(f"data quality checks failed: {detail}")
