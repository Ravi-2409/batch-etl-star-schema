# 05 - ETL vs ELT and Incremental Loading Strategies

> Goal: explain how data gets from the source into the warehouse, choose between full
> refresh, high watermark and CDC, and understand exactly how this repo's extractor
> works (`src/retail_dw/source.py`, `state.py`, `extract.py`).

## 1. ETL vs ELT

**ETL - Extract, Transform, Load.** Data is transformed *before* it reaches the target,
in a separate engine (an ETL server, Informatica, SSIS, a Python/Spark job). The
warehouse receives finished, modeled data.

**ELT - Extract, Load, Transform.** Raw data is loaded into the warehouse first and
transformed *inside* it with SQL (dbt is the archetypal tool). Became dominant with
elastic cloud warehouses (Snowflake, BigQuery, Databricks) where compute is cheap and
scalable.

```
 ETL:  source --extract--> [transform engine] --load--> warehouse (modeled)

 ELT:  source --extract--> warehouse raw --transform (SQL in-warehouse)--> modeled
```

| Aspect | ETL | ELT |
|---|---|---|
| Transform engine | External (Spark, Python) | The warehouse itself |
| Raw data kept | Often not | Yes, replayable |
| Skills | Code-heavy | SQL-heavy |
| Good when | Heavy non-SQL logic, PII must not land | Cloud DWH, fast iteration |

**Where does this repo sit?** It is ELT-shaped: raw extracts land in `staging.raw_*`
inside the warehouse and all transforms are SQL files executed by DuckDB. Python only
orchestrates. Because DuckDB is in-process, the distinction is mostly architectural,
which is a nice interview point: *ETL vs ELT is about where transformation logic runs
and whether raw data lands first, not about the tool's name.*

Reasons you might still transform before loading: PII that must be masked before it
lands, very large semi-structured data cheaper to process in Spark, or legacy
warehouses with little spare compute.

## 2. The extraction problem

Each night the pipeline must answer: **which rows changed since last time?** Options:

### 2.1 Full refresh (full load)

Re-read the whole source table and replace the target (`CREATE OR REPLACE` / truncate +
insert).

* Pros: trivially correct, catches deletes, no state, naturally idempotent.
* Cons: cost grows with table size, not with change volume; heavy load on the source;
  cannot build SCD2 history from it alone (you only ever see the latest snapshot -
  though comparing consecutive snapshots is a valid way to *derive* changes).
* Use for: small tables (stores, products here would qualify), reference data, or as a
  periodic reconciliation for incremental tables.

In this repo `mart.obt_sales` is maintained with a full refresh (from the warehouse, not
the source).

### 2.2 Query-based incremental: high watermark

Remember the highest change timestamp (or monotonically increasing id) already loaded;
next time read only newer rows:

```sql
SELECT * FROM orders WHERE updated_at > :watermark AND updated_at < :run_upper_bound
```

* Pros: simple, cheap, works with any SQL source, no special permissions.
* Cons:
  * needs a **reliable `updated_at`** maintained on every change (application code or
    trigger); a bulk update that forgets to bump it is invisible;
  * **misses hard deletes**;
  * **misses intermediate versions** between two extracts (only the latest state is
    visible);
  * **late-committing transactions** can be missed: a transaction that set
    `updated_at = 10:00:00` but committed at 10:00:05, after an extract at 10:00:02 that
    already moved the watermark past 10:00:00;
  * clock skew between application servers.

### 2.3 Change Data Capture (CDC)

Capture every insert, update and delete as an event.

* **Log-based CDC**: read the database's transaction log (Postgres WAL via logical
  replication, MySQL binlog, SQL Server CDC, Oracle redo) - tools: Debezium, Fivetran,
  AWS DMS, Airbyte. Captures every version and deletes, in commit order, with minimal
  source load. Requires log access/configuration and operating a streaming component
  (often Kafka).
* **Trigger-based CDC**: database triggers write every change to an audit table. Works
  anywhere but adds write overhead to every transaction.
* **Snapshot diff**: compare today's full snapshot with yesterday's to derive changes.
  Expensive but needs nothing from the source.

| Strategy | Deletes | Every version | Source load |
|---|---|---|---|
| Full refresh | Yes | No | High |
| High watermark | No | No | Low |
| Log-based CDC | Yes | Yes | Very low |
| Trigger CDC | Yes | Yes | Medium (writes) |
| Snapshot diff | Yes | No | High |

**Rule of thumb**: small tables -> full refresh; medium tables with a trustworthy
`updated_at` and no hard deletes -> watermark; large, high-churn, or delete-heavy tables
or when full history matters -> log-based CDC.

## 3. How this repo implements the high watermark

### 3.1 State

`sql/ddl/002_etl_tables.sql` creates:

* `etl.watermark(table_name, high_watermark, last_run_id, updated_at)` - per table, the
  maximum `updated_at` successfully loaded.
* `etl.extract_log(run_id, table_name, window_low, window_high, rows_extracted,
  max_updated_at)` - the exact window each run read.
* `etl.etl_run` - one row per run with status, counts and timings.

### 3.2 The window

`state.compute_window()` builds a **half-open window** `(low, high)`:

```
 low  = watermark - lookback        (exclusive; EPOCH 1900-01-01 on the first run)
 high = run_date + 1 day, 00:00     (exclusive; a FIXED upper bound, not now())

   ... ----|=========================================|---->  updated_at
         low                                        high
           (watermark - 60 min lookback)            (end of the business day)
```

Two important choices:

1. **A fixed upper bound** instead of "everything up to now". If you extract with no
   upper bound, the result depends on when the job ran; re-running it later would read
   more rows. With `high = end of run_date` a run for 2026-01-03 always reads the same
   slice. That is a prerequisite for reproducible backfills.
2. **A lookback (overlap)** of `lookback_minutes` (config, default 60). Each run re-reads
   the last hour before the watermark to catch late-committing transactions and clock
   skew. Re-reading rows is only safe because **every load step is idempotent**
   (doc 06). Overlap + idempotency is the standard recipe for at-least-once extraction
   with exactly-once results.

### 3.3 The extract query

`source.extract_sql()` generates, for versioned tables:

```sql
CREATE OR REPLACE TABLE staging.raw_customers AS
SELECT <explicit column list>, $run_id::BIGINT AS _run_id
FROM (
    SELECT src.*,
           row_number() OVER (PARTITION BY customer_id ORDER BY updated_at DESC)
               AS _version_rank
    FROM <source relation> AS src
    WHERE updated_at < $high              -- the table as it looked at $high
)
WHERE _version_rank = 1                   -- current version of each row at $high
  AND updated_at > $low                   -- high-watermark predicate
```

Why the inner `row_number()`? Our generator stores *every version* of each row so we
can replay history. Keeping the latest version before `$high` reproduces "the source
table as it looked at the end of that day", and then the watermark predicate applies.
The net effect is exactly what `SELECT * FROM customers WHERE updated_at > :low` would
return against the live OLTP at that moment - including its known weakness of
collapsing intermediate versions. For the append-only `order_items` table the query is a
plain range filter, so duplicates in the source reach staging and are removed there.

Values are passed as bound parameters (`$low`, `$high`), never formatted into SQL
strings (`src/retail_dw/db.py`).

### 3.4 Advancing the watermark

After *all* steps succeed, `state.advance_watermark()` sets the watermark to the
`max(updated_at)` actually extracted (never moving backwards), in the **same
transaction** as the data load. If the run fails, the transaction rolls back and the
watermark stays where it was, so the next attempt re-reads the same slice.

Why `max(updated_at)` and not `high`? Both are defensible. `max(updated_at)` is the
classic choice and is robust if rows can appear with timestamps just below `high`
after the run (late commits): the next window starts from what was actually seen (minus
lookback). Using `high` would skip such rows unless the lookback covers them.

A quiet table (e.g. `stores`, which changes once in two weeks) keeps an old watermark,
so each run re-reads its lookback slice. Harmless here; at scale, monitor watermark lag
per table to spot sources that stopped sending data.

### 3.5 Re-runs reuse their window

If 2026-01-14 already succeeded and you run it again, `pipeline.run_day()` finds the
previous successful run and `compute_window()` reuses the windows logged in
`etl.extract_log` for that run. The re-run therefore reads exactly the same input and
produces exactly the same output (`retail-dw rerun-check` proves it).

## 4. Event time vs processing time

* **Event time**: when the business event happened (`order_ts`).
* **Processing (ingestion) time**: when the row reached the system (`updated_at`, our
  proxy for "synced into the OLTP").

Extraction uses processing time (what is new for me?). Modeling uses event time (which
day did this sale belong to?). In `sql/dw/fact_sales.sql`, `date_key` is derived from
`order_ts`, so an order placed on 2026-01-03 at 21:00 in a store whose till synced at
06:00 the next day is extracted by the 2026-01-04 run but counted on 2026-01-03. The
aggregate mart recomputes both affected days. `sql/analysis/late_arriving_facts.sql`
measures how late facts arrive - the input for choosing a lookback or a reprocessing
window.

## 5. Staging layer and cleaning

Landing raw data before transforming it gives you:

* a **replayable** copy of exactly what was read (debugging "why is this number wrong");
* a place to apply **typing, trimming, standardisation** (`sql/staging/*.sql`):
  normalise `'USA'`, `'United States'`, `'us '` to `'US'`, lower-case emails,
  default missing categories to `'Uncategorized'`;
* **deduplication** with `QUALIFY row_number() OVER (PARTITION BY key ORDER BY
  updated_at DESC) = 1`;
* **validation** before anything touches the model (doc 06).

Here staging tables are recreated every run (they hold the current batch only). Many
teams additionally keep a persistent, append-only raw history (bronze), partitioned by
load date, for full replays.

## 6. Data contracts

`source.SOURCE_TABLES` declares, per table, the business key, every column and its
type, and whether rows can change. Reading CSV with explicit types (no inference) means
a malformed value fails loudly at extract time instead of silently becoming a string
column. In larger organisations this is formalised as a **data contract** between the
producing team and the data platform: schema, semantics, freshness SLA, and how changes
are announced.

## 7. Pitfalls

* Watermark advanced before the load commits -> data loss on failure.
* No upper bound -> non-reproducible runs and backfills.
* No lookback -> silently missed late-committing rows.
* Trusting `updated_at` that is not updated by every code path (bulk scripts, admin
  tools).
* Using `>=` without idempotent loads -> duplicates of the boundary rows.
* Timezone mismatch between watermark and source timestamps.
* Ignoring deletes when the source hard-deletes.

## 8. Best practices

* Keep per-table state (watermark, window, row counts) in a table, committed atomically
  with the data.
* Make the window explicit and logged; make re-runs reuse it.
* Prefer CDC for large or delete-heavy tables; reconcile watermark tables periodically
  with counts or full key comparisons.
* Alert on zero-row extracts for tables that should always change, and on watermark lag.

## Check yourself

1. Is this repo ETL or ELT? Justify.
2. Give three weaknesses of high-watermark extraction.
3. Why does the extract window have a fixed upper bound?
4. What is the lookback for, and what makes it safe?
5. Why must the watermark advance in the same transaction as the data?
6. An order happened on Jan 3 but arrived on Jan 4. Which run extracts it, and which
   `date_key` does it get?
7. When would you choose log-based CDC over a watermark?

### Answers

1. ELT-shaped: raw extracts land in the warehouse (`staging.raw_*`) and all transforms
   are SQL executed inside DuckDB; Python only orchestrates.
2. Misses hard deletes, misses intermediate versions between runs, depends on a
   reliably maintained `updated_at`, can miss late-committing transactions, sensitive to
   clock skew.
3. So a run for a given date always reads the same slice regardless of when it executes;
   needed for reproducible re-runs and backfills.
4. To re-read a short overlap before the watermark and catch rows committed late with
   older timestamps; safe because all load steps are idempotent, so re-reading a row
   produces no duplicates or changes.
5. Otherwise a crash between "watermark advanced" and "data committed" makes the next
   run skip rows that were never loaded (silent data loss).
6. The Jan 4 run (its `updated_at` falls in Jan 4's window); `date_key = 20260103` from
   `order_ts`.
7. Large or high-churn tables, tables with hard deletes, when every intermediate version
   matters (full SCD2 history, audit), or when source query load must be minimal.
