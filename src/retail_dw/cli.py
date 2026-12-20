"""Command line interface (argparse, no extra dependencies).

Examples::

    python -m retail_dw generate --days 14
    python -m retail_dw run --date 2026-01-01
    python -m retail_dw backfill --start 2026-01-01 --end 2026-01-14
    python -m retail_dw rerun-check --date 2026-01-14   # proves idempotency
    python -m retail_dw rebuild
    python -m retail_dw status
    python -m retail_dw analyze top_products_per_category
"""

from __future__ import annotations

import argparse
import logging
import sys
from datetime import date
from pathlib import Path

from retail_dw import db
from retail_dw.config import SQL_DIR, load_settings
from retail_dw.generator import GeneratorConfig, generate
from retail_dw.logging_setup import setup_logging
from retail_dw.pipeline import Pipeline, PipelineError, init_warehouse, rebuild
from retail_dw.quality import run_checks

log = logging.getLogger("retail_dw.cli")

# Tables compared by `rerun-check` (audit columns excluded).
COMPARED_TABLES = {
    "dw.dim_customer": "customer_sk",
    "dw.dim_product": "product_sk",
    "dw.dim_store": "store_sk",
    "dw.fact_sales": "order_id, line_number",
    "mart.agg_daily_sales": "date_key, store_sk, category",
}


def _date(value: str) -> date:
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"expected YYYY-MM-DD, got {value!r}") from exc


def _print_rows(headers: list[str], rows: list[tuple]) -> None:
    widths = [max(len(str(h)), *(len(str(r[i])) for r in rows)) if rows else len(str(h))
              for i, h in enumerate(headers)]
    print("  ".join(str(h).ljust(w) for h, w in zip(headers, widths, strict=True)))
    print("  ".join("-" * w for w in widths))
    for r in rows:
        print("  ".join(str(v).ljust(w) for v, w in zip(r, widths, strict=True)))


def snapshot(con, exclude=("_run_id",)) -> dict[str, list[tuple]]:
    """Content of the warehouse tables minus audit columns (used to prove idempotency)."""
    out = {}
    for table, order_by in COMPARED_TABLES.items():
        cols = [r[0] for r in con.execute(f"DESCRIBE {table}").fetchall()
                if r[0] not in exclude]
        out[table] = con.execute(
            f"SELECT {', '.join(cols)} FROM {table} ORDER BY {order_by}").fetchall()
    return out


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="retail-dw", description=__doc__.split("\n")[0])
    p.add_argument("--config", help="path to pipeline.yaml (default: config/pipeline.yaml)")
    p.add_argument("--log-level", default="INFO")
    sub = p.add_subparsers(dest="command", required=True)

    g = sub.add_parser("generate", help="generate deterministic synthetic source data")
    g.add_argument("--days", type=int)
    g.add_argument("--seed", type=int)
    g.add_argument("--start-date", type=_date)
    g.add_argument("--out", type=Path, help="output dir (default: source.csv_dir)")

    sub.add_parser("init", help="create warehouse schemas/tables (idempotent)")

    r = sub.add_parser("run", help="process one business date")
    r.add_argument("--date", type=_date, required=True)
    r.add_argument("--force", action="store_true",
                   help="allow a date older than the latest successful run")

    b = sub.add_parser("backfill", help="process an inclusive date range, day by day")
    b.add_argument("--start", type=_date, required=True)
    b.add_argument("--end", type=_date, required=True)
    b.add_argument("--force", action="store_true")

    rb = sub.add_parser("rebuild", help="drop the warehouse and replay from start_date")
    rb.add_argument("--through", type=_date)

    rc = sub.add_parser("rerun-check", help="re-run a date and prove nothing changed")
    rc.add_argument("--date", type=_date, required=True)

    sub.add_parser("status", help="show recent runs and watermarks")
    sub.add_parser("check", help="run the data quality checks")

    a = sub.add_parser("analyze", help="run a teaching query from sql/analysis/")
    a.add_argument("name", nargs="?", help="query name (omit to list)")
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    setup_logging(args.log_level)
    settings = load_settings(args.config)

    try:
        if args.command == "generate":
            gen = dict(settings.generator)
            cfg = GeneratorConfig(
                out_dir=args.out or settings.source_dir,
                start_date=args.start_date or settings.start_date,
                days=args.days or int(gen.get("days", 14)),
                seed=args.seed if args.seed is not None else int(gen.get("seed", 42)),
                orders_per_day=int(gen.get("orders_per_day", 100)),
            )
            counts = generate(cfg)
            for table, n in counts.items():
                print(f"{table:<12} {n:>7,} rows -> {Path(cfg.out_dir) / (table + '.csv')}")
            return 0

        if args.command == "init":
            con = db.connect(settings.warehouse_path)
            init_warehouse(con, settings)
            con.close()
            print(f"warehouse ready at {settings.warehouse_path}")
            return 0

        if args.command == "rebuild":
            results = rebuild(settings, args.through)
            print(f"rebuilt {len(results)} day(s) through {results[-1].run_date}")
            return 0

        pipe = Pipeline(settings)
        try:
            con = pipe.con
            if args.command == "run":
                res = pipe.run_day(args.date, force=args.force)
                print(f"run {res.run_id} {res.run_date} {res.status} ({res.mode}) "
                      f"fact_rows={res.fact_rows_written} rejected={res.rows_rejected}")
            elif args.command == "backfill":
                for res in pipe.backfill(args.start, args.end, force=args.force):
                    print(f"run {res.run_id} {res.run_date} {res.status} ({res.mode}) "
                          f"fact_rows={res.fact_rows_written} rejected={res.rows_rejected}")
            elif args.command == "rerun-check":
                before = snapshot(con)
                res = pipe.run_day(args.date, force=True)
                after = snapshot(con)
                same = before == after
                print(f"re-ran {args.date} as run {res.run_id} ({res.mode}); "
                      f"warehouse unchanged: {same}")
                return 0 if same else 1
            elif args.command == "status":
                print("Recent runs:")
                _print_rows(
                    ["run_id", "run_date", "mode", "status", "extracted", "rejected",
                     "fact_rows"],
                    con.execute(
                        "SELECT run_id, run_date, mode, status, rows_extracted, rows_rejected,"
                        " fact_rows_written FROM etl.etl_run ORDER BY run_id DESC LIMIT 15"
                    ).fetchall(),
                )
                print("\nWatermarks:")
                _print_rows(["table", "high_watermark", "last_run_id"], con.execute(
                    "SELECT table_name, high_watermark, last_run_id FROM etl.watermark "
                    "ORDER BY table_name").fetchall())
                print("\nRow counts:")
                tables = ["dw.dim_customer", "dw.dim_product", "dw.dim_store", "dw.dim_date",
                          "dw.fact_sales", "mart.agg_daily_sales", "mart.obt_sales",
                          "etl.rejected_rows"]
                _print_rows(["table", "rows"],
                            [(t, db.table_count(con, t)) for t in tables
                             if t != "mart.obt_sales" or _exists(con, "mart", "obt_sales")])
            elif args.command == "check":
                results = run_checks(con)
                _print_rows(["check", "violations", "result"],
                            [(r.name, r.violations, "PASS" if r.passed else "FAIL")
                             for r in results])
                return 0 if all(r.passed for r in results) else 1
            elif args.command == "analyze":
                names = sorted(p.stem for p in (SQL_DIR / "analysis").glob("*.sql"))
                if not args.name:
                    print("Available queries:\n  " + "\n  ".join(names))
                    return 0
                if args.name not in names:
                    print(f"unknown query {args.name!r}; choose from: {', '.join(names)}")
                    return 2
                sql = (SQL_DIR / "analysis" / f"{args.name}.sql").read_text()
                cur = con.execute(sql)
                _print_rows([d[0] for d in cur.description], cur.fetchall())
        finally:
            pipe.close()
    except (PipelineError, FileNotFoundError) as exc:
        log.error("%s", exc)
        return 2
    return 0


def _exists(con, schema: str, table: str) -> bool:
    return bool(con.execute(
        "SELECT count(*) FROM information_schema.tables "
        "WHERE table_schema = ? AND table_name = ?", [schema, table]).fetchone()[0])


if __name__ == "__main__":
    sys.exit(main())
