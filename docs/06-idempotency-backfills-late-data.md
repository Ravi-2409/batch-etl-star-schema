# 06 - Idempotency, Backfills, Late Data and Data Quality

> Goal: build pipelines you can re-run without fear. This doc explains the reliability
> design of `src/retail_dw/pipeline.py` and the SQL in `sql/dw/` and `sql/mart/`, and
> the tests that prove it (`tests/test_idempotency.py`, `tests/test_incremental.py`).

## 1. Idempotency

An operation is **idempotent** if running it once or many times with the same input
leaves the system in the same state. For pipelines: *re-running a day must not create
duplicates, double-count revenue, or create extra SCD2 versions.*

Why it matters more than almost anything else:

* Jobs fail halfway and are retried automatically by orchestrators.
* Engineers re-run days after fixing bugs.
* Overlapping windows (the lookback in doc 05) re-read the same rows on purpose.
* At-least-once delivery is the norm in distributed systems; idempotent writes turn it
  into exactly-once *results*.

### Non-idempotent patterns to avoid

```sql
-- appends again on every run -> duplicates
INSERT INTO fact_sales SELECT * FROM staging.lines;

-- adds deltas to a running total -> double counting on re-run
UPDATE agg SET revenue = revenue + :todays_revenue WHERE date_key = :d;

-- surrogate keys from a sequence on re-run -> new keys for the same rows
INSERT INTO dim SELECT nextval('seq'), * FROM stg;
```

### Idempotent patterns used in this repo

| Pattern | Where | How |
|---|---|---|
| Overwrite (full refresh) | `mart.obt_sales`, staging | `CREATE OR REPLACE TABLE` |
| Delete-insert by key | `fact_sales` | delete batch keys, insert batch |
| Delete-insert by partition | `agg_daily_sales` | delete affected days, recompute |
| MERGE / upsert | `dim_product`, `dim_store` | update if changed, else insert |
| Compare-before-write | `dim_customer` | hash compare, no-op if equal |

**Delete-insert by business key** (`sql/dw/fact_sales.sql`, step 3):

```sql
DELETE FROM dw.fact_sales AS f
USING staging.wrk_fact_sales AS w
WHERE f.order_id = w.order_id AND f.line_number = w.line_number;

INSERT INTO dw.fact_sales SELECT ... FROM staging.wrk_fact_sales;
```

Run it twice: the second delete removes exactly the rows the first insert created, and
the insert puts them back identically.

**Partition delete-insert** (`sql/mart/agg_daily_sales.sql`): recompute every affected
day *from the fact table*:

```sql
DELETE FROM mart.agg_daily_sales
WHERE date_key IN (SELECT date_key FROM staging.wrk_affected_dates);
INSERT INTO mart.agg_daily_sales SELECT ... FROM dw.fact_sales
WHERE date_key IN (SELECT date_key FROM staging.wrk_affected_dates) GROUP BY ...;
```

In Spark/Hive/BigQuery the same idea is "insert overwrite partition"; in dbt it is the
`insert_overwrite` or `delete+insert` incremental strategy.

**MERGE** is the declarative upsert; it is idempotent as long as the source has at most
one row per key (we dedupe in staging) and the update is a pure function of the source
row (set values, never increment).

### Deterministic surrogate keys

Idempotency also covers *keys*. Our SKs are `max(sk) + row_number() OVER (ORDER BY
natural_key)`, and rows are only inserted when they do not exist yet, so a re-run
inserts nothing and consumes no keys; a rebuild assigns the same keys in the same order.
`tests/test_idempotency.py::test_daily_runs_equal_a_full_rebuild` compares an
incrementally built warehouse with a rebuilt one, key for key.

### Atomicity: the other half of idempotency

A run that dies after loading dimensions but before the fact leaves a warehouse that
matches no input. `Pipeline.run_day()` therefore wraps everything in one transaction:

```
 INSERT etl_run (RUNNING)              <- committed first, so failures are visible
 BEGIN
   extract, staging, validate, dims, inferred, fact, marts, DQ checks
   advance watermarks; mark run SUCCESS
 COMMIT        on error: ROLLBACK; mark run FAILED (with the error message)
```

`tests/test_incremental.py::test_failed_run_rolls_back_data_and_watermark` forces a
failure (circuit breaker) and asserts no row from the failed run survives and the
watermark did not move. In warehouses without multi-statement transactions (or for very
long jobs), the equivalent is **write-audit-publish**: build into a staging/shadow
table, run checks, then atomically swap or `INSERT OVERWRITE` into the published table.

### Proving it

```bash
retail-dw rerun-check --date 2026-01-14
# re-ran 2026-01-14 as run 15 (rerun); warehouse unchanged: True
```

`cli.snapshot()` reads every warehouse table (minus the `_run_id` audit column) before
and after the re-run and compares them. The same comparison runs in CI.

## 2. Backfills

A **backfill** processes historical dates: first load of a new pipeline, after a logic
fix, or after an outage.

```bash
retail-dw backfill --start 2026-01-01 --end 2026-01-14   # day by day, in order
retail-dw rebuild                                         # drop + replay from start
```

Design rules:

1. **Parameterise by logical date**, not by "now". Every run has `run_date`; windows
   and partitions derive from it.
2. **Same code path** for daily runs and backfills. `backfill()` just calls
   `run_day()` in a loop. A separate "backfill script" drifts and breaks.
3. **Order matters for history.** SCD2 history must be built in time order. Backfills
   here run sequentially; fact-only, partitioned loads could run in parallel.
4. **Out-of-order runs are refused**: running 2026-01-03 after 2026-01-14 raises
   `PipelineError` unless `--force`. Reprocessing an old day after newer ones cannot
   correctly reinsert history in the middle; the safe path is `rebuild`.
5. **Guards for forced replays**: the fact load skips rows whose stored
   `source_updated_at` is newer than the incoming one, the SCD1 `MERGE`s require
   `s.updated_at >= t.source_updated_at`, and the SCD2 routine classifies older changes
   as `STALE`. A forced re-run of an old day is therefore a no-op instead of a
   regression (`test_forced_rerun_of_an_old_day_changes_nothing`).
6. **Full rebuild as the escape hatch.** Because the source is replayable and every step
   deterministic, rebuilding from scratch yields the same warehouse. In production this
   requires retaining raw history (bronze layer) long enough.

### Backfill strategies compared

| Strategy | Use when | Risk |
|---|---|---|
| Re-run affected days | Fact-only bug, partitioned | Must cover late data |
| Rebuild from raw | SCD logic changed | Needs raw history, time |
| Targeted UPDATE | One column wrong | Bypasses pipeline logic |
| Shadow rebuild + swap | Big model change | 2x storage briefly |

## 3. Late-arriving data

### 3.1 Late-arriving facts

An event arrives after the period it belongs to has been processed. Here: store tills
that sync orders the next morning (`late_order_rate` in the generator).

Handling in this repo:

* Extraction uses processing time, so the late order is picked up by the next run.
* `date_key` comes from `order_ts` (event time), so it lands on the correct day.
* The customer SK is resolved **as of `order_ts`** (range join on effective dates), so
  even if the customer changed tier in between, the sale is attributed to the tier
  valid when it happened.
* `staging.wrk_affected_dates` includes the event date, so the aggregate for the old
  day is recomputed.

Tested by `test_late_arriving_order_lands_on_its_order_date`.

### 3.2 Late-arriving dimensions (early-arriving facts)

A fact references a dimension member the warehouse has not seen yet. Here: new
customers created in the CRM reach the OLTP extract a day after their first order
(`late_customer_rate`). Options:

1. **Drop or park the fact** until the dimension arrives. Revenue is missing from
   reports in the meantime, and parked rows need their own reprocessing loop.
2. **Point to the Unknown member (-1)**. Revenue is counted, but the fact stays
   attached to "Unknown" forever unless you re-key it later.
3. **Inferred member** (used here). Insert a placeholder dimension row with a real new
   SK and `is_inferred = TRUE` (`sql/dw/inferred_members.sql`). The fact points to it
   immediately. When the real customer arrives, the SCD2 routine detects
   `action = 'INFERRED'` and **updates that same row in place**, so all earlier facts
   now carry the real attributes - no fact rewrite needed.

```
 Day 1: order O1 for C00512 arrives, C00512 unknown
        dim_customer: sk=377 C00512 Unknown ... is_inferred=TRUE  [1900-01-01, 9999-12-31)
        fact_sales  : O1 -> customer_sk=377

 Day 2: C00512 arrives (Boston, BRONZE)
        dim_customer: sk=377 C00512 Boston BRONZE is_inferred=FALSE (same row, same sk)
        fact_sales  : O1 -> 377 (unchanged, now shows Boston)
```

The placeholder's validity starts at 1900-01-01 so the early fact finds a version in the
point-in-time lookup even though the customer's real `created_at` is not known yet. Trade-off: the first
version's `effective_from` is artificial; analysts filtering "customers created in
January" must use the source `created_at`, not `effective_from`.

### 3.3 Late-arriving changes (returns)

An order is RETURNED days later. The returned order's header arrives without its lines.
`fact_sales.sql` step 4 updates `order_status` on the existing fact rows (only if the
incoming change is newer), and the affected day is re-aggregated, so
`returned_amount` and `net_sales_after_returns` restate that day.

The alternative Kimball would often recommend: keep the sales fact strictly
insert-only and model returns as their own transactions (negative quantities in
`fact_sales` with a `transaction_type`, or a separate `fact_returns`). That preserves
"what we knew when" (sales reported on Jan 3 never change) and is friendlier for
append-only lakehouse storage. Updating status is simpler for consumers who want "is
this line returned?". Know both and say which reporting requirement drives the choice.

## 4. Data validation and data quality

Two layers, two purposes.

### 4.1 Validation (before load) - `src/retail_dw/validation.py`

Rules are data, not code paths:

```python
Rule("stg_order_items", "quantity_positive",
     "quantity IS NULL OR quantity <= 0", "reject", "order_id || '#' || line_number")
```

* `reject`: copy the row as JSON to `etl.rejected_rows` with run id, table, rule and key;
  delete it from staging. The rest of the batch loads.
* `warn`: record but keep (e.g. malformed email - not a reason to lose a customer).
* **Cascade**: header rules run first; the `order_exists` rule then rejects lines whose
  order was rejected, so no orphan facts are created.
* **Circuit breaker**: if more than `max_reject_ratio` (5%) of a table is rejected, the
  run fails. A spike in bad rows usually means an upstream bug; loading 60% of a day
  silently is worse than failing loudly.

Quarantined rows are not lost: once the upstream issue is fixed, they can be corrected
and replayed. Alerting on the reject trend catches slow degradation.

### 4.2 Data quality checks (after load) - `sql/checks/`

Invariant queries that must return zero rows; any violation rolls back the run:

| Check | Invariant |
|---|---|
| `fact_grain_unique` | One row per order line |
| `fact_foreign_keys` | Every SK exists in its dimension |
| `scd2_one_current_row` | Exactly one current version per customer |
| `scd2_no_gaps_or_overlaps` | Versions tile the timeline |
| `mart_reconciles_to_fact` | Mart totals equal fact totals per day |
| `fact_amounts_consistent` | net = gross - discount, qty > 0 |

The dimensions of data quality you should be able to name: **completeness** (no
missing rows/values), **uniqueness**, **validity** (formats, ranges, enums),
**consistency** (reconciliation across tables/systems), **accuracy** (matches reality,
often checked against the source with counts and sums), **timeliness/freshness**.
Production stacks implement these with dbt tests, Great Expectations, Soda or
warehouse-native constraints, plus anomaly detection on volumes and distributions.

## 5. Observability of a run

Every run leaves an audit trail you can query:

```sql
SELECT run_id, run_date, mode, status, rows_extracted, rows_rejected, message
FROM etl.etl_run ORDER BY run_id DESC;

SELECT table_name, window_low, window_high, rows_extracted
FROM etl.extract_log WHERE run_id = 14;

SELECT rule_name, action, count(*) FROM etl.rejected_rows GROUP BY ALL;
```

Logs include per-step durations (`logging_setup.timed_step`), which is the first thing
to look at when "the job is 3x slower today".

## 6. Pitfalls

* Incrementing aggregates instead of recomputing affected partitions.
* Retrying a non-transactional job that partially succeeded.
* Using `now()` anywhere in transform logic (non-deterministic re-runs).
* Backfilling SCD2 dimensions in parallel or out of order.
* Assigning late facts to the load date instead of the event date.
* Letting bad rows silently disappear (no quarantine, no metric).

## Check yourself

1. Why is `UPDATE agg SET revenue = revenue + :delta` not idempotent? What replaces it?
2. What two properties together make a re-run safe here?
3. Why are out-of-order runs refused, and what is the safe alternative?
4. Explain the inferred member lifecycle with SKs.
5. Why does the inferred placeholder start at 1900-01-01?
6. What is the difference between validation and data quality checks in this repo?
7. Returns: update status or insert negative rows? Give one argument for each.

### Answers

1. Each run adds the delta again, so re-running double counts. Recompute the affected
   partition from the detailed facts and overwrite it (partition delete-insert).
2. Every step is idempotent (overwrite/delete-insert/merge/compare-before-write with
   deterministic keys) and the whole run is atomic (one transaction, watermark included),
   with re-runs reusing the same logged input window.
3. SCD2 history must be built in time order; an old day processed after newer ones
   cannot insert changes into the middle of history. Use `rebuild` (full ordered replay).
4. Fact arrives for unknown customer -> placeholder row with a new real SK and
   `is_inferred = TRUE`; fact uses that SK. When the customer arrives, the same row is
   updated in place (same SK, `is_inferred = FALSE`), so earlier facts show real data.
5. The real creation time is unknown when the placeholder is created; an open-ended
   interval guarantees every early fact falls inside it during point-in-time lookups,
   and it stays valid after the row is completed in place.
6. Validation runs on staging before loading and quarantines/warns per row; DQ checks
   run after loading on the whole model and fail (roll back) the run if an invariant
   breaks.
7. Update status: simplest for "is this line returned?" and keeps one row per line.
   Negative rows: facts stay immutable, past reports never change, and it fits
   append-only storage and auditing.
