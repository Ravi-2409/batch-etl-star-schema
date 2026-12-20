# Interview Preparation: Batch ETL and Dimensional Modeling

> How to present this project, defend its design, and answer the questions data
> engineering interviewers ask about warehousing, incremental loads, SCDs, idempotency
> and backfills. Read the docs first; this file assumes you know the material.

## 1. The 2-minute walkthrough (say it aloud)

> "This project is a batch ETL pipeline for a fictional retail chain with seven stores
> and a web shop. The operational system is an OLTP database with customers, products,
> stores, orders and order lines. Analysts needed questions like 'revenue by loyalty
> tier at the time of purchase' answered, which the OLTP can't do because it only keeps
> current state.
>
> I built a Python and SQL pipeline that loads a Kimball star schema in DuckDB. Each
> night it extracts only what changed using a high watermark on `updated_at`, with a
> fixed upper bound and a one-hour lookback. Data lands in a staging layer where it's
> cleaned, deduplicated and validated; bad rows are quarantined with the rule that
> rejected them, and a circuit breaker fails the run if too many rows are bad.
>
> The model has a sales fact at order-line grain, a customer dimension that's SCD
> Type 2 for address and loyalty tier and Type 1 for name and email, Type 1 product and
> store dimensions and a generated date dimension. Facts look up the customer version
> valid at the order timestamp. Late-arriving customers become inferred members that
> get completed in place, and late-arriving orders land on their event date.
>
> The thing I'm proudest of is reliability: every load step is idempotent, the whole
> run including the watermark update is one transaction, and re-runs reuse the logged
> extract window. I have tests that re-run days and compare the entire warehouse, and a
> test that proves daily incremental runs produce exactly the same warehouse as a full
> rebuild. On top there's an incremental aggregate mart and a One Big Table for BI."

## 2. The 10-minute deep dive

Use this structure. Bracketed cues tell you when to draw.

**Minute 0-1: context and goal.**
"Retailer, OLTP source, nightly batch, analysts need history-aware reporting. Success
criteria: correct numbers including history, re-runnable without fear, cheap to run."

**Minute 1-3: architecture.** [DRAW: source boxes on the left -> staging -> dw star ->
marts on the right; an `etl` state box underneath connected to every step.]
"Five source tables. Extract writes `staging.raw_*`; staging SQL cleans into `stg_*`;
validation quarantines into `etl.rejected_rows`; then dimensions, inferred members, the
fact, marts and data quality checks. State tables - run log, extract log, watermarks -
live in the warehouse so they commit with the data."

**Minute 3-5: the model.** [DRAW: the star - fact in the middle, four dimensions.]
"Grain is one row per order line because it's atomic. Measures are additive: quantity,
gross, discount, net; unit price is kept but is non-additive. `order_id` and
`line_number` are degenerate dimensions. Customer is SCD2 with half-open validity
intervals and a row hash for change detection. Surrogate keys are deterministic:
max plus row_number ordered by natural key, which matters for reproducible rebuilds.
Unknown member -1 instead of NULL foreign keys."

**Minute 5-7: incremental loading and idempotency.** [DRAW: a timeline with the
watermark, the lookback overlap, and the fixed upper bound at end of day.]
"Window is watermark minus lookback to end of run date, both exclusive. The lookback
means rows are re-read, so every write must be idempotent: facts are delete-insert by
business key, the aggregate is partition delete-insert on affected dates, SCD1
dimensions use MERGE with change detection, and SCD2 classifies each incoming row as
NEW, CHANGED, UNCHANGED, INFERRED or STALE first, then applies four statements. Re-runs
of a date reuse its logged window, so input is identical."

**Minute 7-8: failures handled.**
"Failure mid-run: one transaction, rollback, run marked FAILED, watermark unchanged.
Bad data: quarantine plus circuit breaker. Late facts: event-time date key and
point-in-time dimension lookup, affected days re-aggregated. Late dimensions: inferred
members. Out-of-order reprocessing: refused unless forced, guarded by source
timestamps, and the safe path is a full ordered rebuild. Post-load invariants - grain,
FKs, SCD2 tiling, mart reconciliation - roll the run back if violated."

**Minute 8-10: at scale.** [DRAW: CDC -> Kafka/object storage bronze -> Spark/dbt ->
Iceberg/Snowflake gold.]
"At 100x I'd move extraction to log-based CDC for customers and orders so I keep every
version and deletes; land bronze in object storage partitioned by ingestion date; run
transforms in Snowflake or Spark with the fact partitioned and clustered by date;
restrict MERGEs to affected partitions; model returns as separate transactions so facts
stay append-only; run dimensions in parallel and facts per partition; and wire it into
Airflow or Dagster with SLAs, freshness and volume anomaly alerts."

## 3. Design decisions and trade-offs

### 3.1 Grain: order line
* **Choice**: one row per order line.
* **Alternatives**: order grain; daily aggregate grain.
* **Why**: atomic, answers product questions, aggregates up to anything.
* **When the alternative wins**: order grain as an *additional* fact for order-level
  measures (shipping fee, payment) that do not allocate cleanly to lines; aggregate
  grain only as a derived mart for performance.

### 3.2 High watermark instead of CDC
* **Choice**: query-based watermark on `updated_at` with lookback and fixed upper bound.
* **Alternatives**: full refresh; log-based CDC (Debezium); snapshot diff.
* **Why**: works with any SQL source, no infra, reliable `updated_at` in this source,
  no hard deletes.
* **When the alternative wins**: CDC for large/high-churn tables, hard deletes, or when
  every intermediate version matters; full refresh for small tables.

### 3.3 SCD2 for customer location and tier, Type 1 for name/email
* **Choice**: per-attribute SCD types.
* **Alternatives**: everything Type 2; everything Type 1; snapshots.
* **Why**: history only where the business asks "as of then"; avoids version explosion
  from corrections.
* **When the alternative wins**: regulated audit needs (full Type 2 or insert-only
  history of every attribute).

### 3.4 Deterministic surrogate keys (max + row_number)
* **Choice**: computed in SQL, single writer.
* **Alternatives**: sequences/IDENTITY; hash keys.
* **Why**: reproducible keys, so rebuild equals incremental (tested).
* **When the alternative wins**: hash keys for parallel/multi-writer pipelines and Data
  Vault; IDENTITY when reproducibility across rebuilds is not required.

### 3.5 Delete-insert for facts
* **Choice**: delete by `(order_id, line_number)`, insert batch.
* **Alternatives**: MERGE; append-only with deduplicating views.
* **Why**: simple, idempotent, easy to reason about.
* **When the alternative wins**: MERGE where the engine optimises it and you need
  update counts; append-only + dedup view in lakehouses with heavy write volume.

### 3.6 Returns as status updates
* **Choice**: update `order_status` on existing fact rows.
* **Alternatives**: negative transaction rows; a separate `fact_returns`.
* **Why**: simplest for "is this line returned?" questions; one row per line.
* **When the alternative wins**: append-only storage, "as reported" stability, return
  reasons and dates as their own analysis, very large facts.

### 3.7 Inferred members for late customers
* **Choice**: placeholder row with real SK, completed in place.
* **Alternatives**: Unknown member; park facts until the dimension arrives.
* **Why**: revenue is counted immediately and gets correct attributes automatically.
* **When the alternative wins**: parking when a fact without its dimension is
  meaningless or must not be reported (e.g. compliance), Unknown member when the
  dimension will never arrive.

### 3.8 One transaction per run
* **Choice**: everything including watermark in one DuckDB transaction.
* **Alternatives**: per-step commits with checkpoints; write-audit-publish.
* **Why**: all-or-nothing; no partial states; trivial recovery.
* **When the alternative wins**: very long jobs or engines without multi-statement
  transactions: per-partition commits or WAP with atomic swaps.

### 3.9 Pipeline state in the warehouse
* **Choice**: `etl.*` tables next to the data.
* **Alternatives**: orchestrator metadata (Airflow variables/XCom), a separate state DB.
* **Why**: atomic with the data, queryable for audits.
* **When the alternative wins**: multi-warehouse platforms with a central metadata
  service.

### 3.10 SQL files + thin Python
* **Choice**: transforms in versioned SQL, Python orchestrates.
* **Alternatives**: dbt; pandas/Spark DataFrame code.
* **Why**: portable to any warehouse, reviewable, close to what dbt would generate.
* **When the alternative wins**: dbt for lineage, docs and tests at team scale; Spark
  for non-SQL logic and very large data.

### 3.11 Star plus OBT
* **Choice**: governed star as core; OBT derived by full refresh.
* **Alternatives**: OBT only; star only.
* **Why**: one place for logic, simple consumption for BI.
* **When the alternative wins**: OBT-only for a single-consumer prototype; star-only when
  storage/compute for the OBT is not justified.

## 4. Tough questions with model answers

### A. Fundamentals

**Q1. What is the difference between OLTP and OLAP, and why not report from the
OLTP?**
OLTP handles many small concurrent reads/writes of whole rows with normalized schemas
and current state only; OLAP scans many rows of few columns, needs history and
integrates many sources. Reporting on the OLTP competes with production traffic, uses a
row layout that is inefficient for scans, and cannot answer historical questions
because values are overwritten.

**Q2. Kimball vs Inmon vs Data Vault - which would you choose for this project?**
Kimball: one main source, BI consumers, small team, fast delivery. Data Vault pays off
with many sources, frequent source changes and audit requirements, but needs automation
and still requires marts on top. Inmon fits enterprises mandating one integrated 3NF
core. In larger companies I'd expect Data Vault or a normalized silver layer plus
Kimball marts.
*Follow-up: "Isn't a star just denormalized tables?"* No: it requires a declared grain,
conformed dimensions, correct additivity and surrogate-keyed history. A random wide
table has none of these guarantees.

**Q3. What is grain and why declare it first?**
The meaning of one fact row. Everything else (which dimensions and measures are valid)
follows from it; mixing grains causes double counting. I write it in the DDL and test
it with a uniqueness check.

**Q4. Explain additive, semi-additive and non-additive measures with examples.**
Additive: sales amount, sums everywhere. Semi-additive: inventory or balance, sums
across stores but not across days - use period-end or average over time.
Non-additive: unit price, ratios, distinct counts - store numerators and denominators,
divide at query time.

**Q5. Walk me through SCD types 1, 2 and 3. When would you use Type 6?**
Type 1 overwrites (no history), Type 2 adds a versioned row with effective dates and a
new surrogate key, Type 3 adds a previous-value column. Type 6 combines them: Type 2
rows plus current-value columns overwritten on all versions, so one join gives both
historical and current views. I used the Type 7 variant instead: join through the
durable key to a current view, which avoids rewriting history rows.

**Q6. Why surrogate keys?**
Type 2 history (natural key is no longer unique), insulation from source key changes
and collisions across systems, special members like -1 and inferred rows, and compact
integer joins.

**Q7. ETL vs ELT?**
Where transformation runs and whether raw data lands first. ELT loads raw into the
warehouse and transforms with SQL - replayable and fast to iterate. ETL transforms
before loading - useful for masking PII before it lands or for heavy non-SQL logic.
This project is ELT-shaped.

**Q8. Full refresh vs incremental vs CDC?**
Full refresh: simplest, catches deletes, cost proportional to table size. Watermark:
cheap, needs reliable `updated_at`, misses deletes and intermediate versions. Log-based
CDC: every change including deletes, in commit order, minimal source load, but needs
log access and streaming infrastructure.

### B. This project's design

**Q9. How does your incremental extraction work exactly?**
Per table: `watermark - lookback < updated_at < end of run date`. The upper bound is
fixed so re-runs are reproducible; the lookback catches late commits. The watermark is
the max `updated_at` actually loaded and advances inside the run's transaction. Re-runs
reuse the window logged in `etl.extract_log`.
*Follow-up: "Why not just use `now()` as the upper bound?"* Then a re-run or backfill
reads a different slice depending on when it executes, breaking reproducibility and
idempotency.

**Q10. How do you know your pipeline is idempotent?**
By construction (overwrite, delete-insert, MERGE with change detection, compare before
write, deterministic keys, one transaction) and by test: `rerun-check` snapshots all
warehouse tables, re-runs a date and compares; CI runs it. Another test builds the
warehouse day by day and via full rebuild and asserts they are identical.

**Q11. Walk me through your SCD2 implementation.**
Classify each staged customer against its current row into NEW, INFERRED, STALE,
CHANGED, UNCHANGED, frozen in a work table. Then: complete inferred rows in place;
overwrite Type 1 columns on all versions; expire current rows of CHANGED customers by
setting `effective_to = updated_at`; insert new versions with new SKs and
`version + 1`. Change detection is an md5 over the Type 2 columns with delimiters and
coalesce.
*Follow-up: "Why not one MERGE?"* Possible with the union trick, but the explicit steps
are clearer with inferred members, the stale guard and mixed Type 1 columns, and they
run in one transaction so atomicity is the same.

**Q12. How do facts get the right customer version?**
Range join `order_ts >= effective_from AND order_ts < effective_to` on the natural key,
with a fallback to version 1 for clock-skew cases, then coalesce to -1. Half-open
intervals guarantee exactly one match.

**Q13. What happens when an order arrives before its customer?**
The inferred member step inserts a placeholder with a real SK, `is_inferred = TRUE`,
validity 1900 to 9999. The fact points at it. When the customer arrives, the SCD2
routine sees the placeholder and updates that row in place - same SK - so old facts
show real attributes with no fact rewrite.

**Q14. Why did you put the watermark in the same transaction as the data?**
If the watermark advanced and the load then failed, the next run would skip those rows
forever. If the data committed but the watermark did not, the next run would re-read
rows - harmless only because loads are idempotent. One transaction removes both cases.

**Q15. How is the aggregate mart kept correct when late data arrives?**
The fact load records affected `date_key`s, including dates of orders whose status
changed. The mart deletes and recomputes those days from the fact table - never adding
deltas - and a reconciliation check compares mart and fact totals per day.

**Q16. Why do you refuse out-of-order runs?**
SCD2 history must be built in time order. Re-processing an old day after newer ones
cannot insert a change into the middle of history. Forced runs are guarded (stale
changes ignored, older fact versions skipped), but the correct fix is a full ordered
rebuild.

**Q17. What did you validate, and what happens to bad rows?**
Nulls in keys, non-positive quantities, negative prices, discounts above gross, unknown
statuses, orphan lines; warnings for malformed emails. Rejected rows go to
`etl.rejected_rows` as JSON with rule and key; the rest loads. If a table's reject
ratio exceeds 5%, the run fails.

### C. Debugging and failure scenarios

**Q18. The job is 3x slower today. What do you do?**
First localise: per-step durations in the logs and `etl.etl_run`. Then compare inputs:
`etl.extract_log.rows_extracted` vs normal - a backfill-sized window (watermark stuck
or reset), a source bulk update touching every `updated_at`, or a quiet table's growing
lookback. Then the engine: `EXPLAIN ANALYZE` the slow step for spills, fan-out joins or
lost pruning (e.g. data no longer clustered by date). Also check environment: resource
contention, warehouse size, concurrent jobs. Fix the cause, not just the symptom, and
add an alert on the metric that would have caught it.
*Follow-up: "Extract rows are 50x normal."* Probably a mass update in the source (data
migration) or a watermark reset. Confirm with the source team; if legitimate, the
idempotent loads absorb it, maybe run it as a separate backfill off-hours.

**Q19. Revenue for last Tuesday changed between two reports. Is that a bug?**
Not necessarily: late-arriving orders and returns legitimately restate past days
(event-time modeling). I'd check `fact_sales.source_updated_at` and `_run_id` for that
date to see which runs changed it. If the business needs stable "as reported" numbers,
add snapshot tables or model returns as separate transactions.

**Q20. A run failed halfway through. What state is the warehouse in?**
Exactly the state before the run: everything is in one transaction which was rolled
back; the run row says FAILED with the error; watermarks did not move. Fix the cause and
re-run the same date.

**Q21. The DQ check `scd2_one_current_row` fails. How could that happen and what do you
do?**
Possible causes: duplicate customer ids in staging (dedupe broken), concurrent
pipeline runs (two writers), a manual update, or a code change in the SCD2 steps. The
run already rolled back, so the published data is safe. Query the violating customer's
versions, check staging for duplicates and `etl.etl_run` for overlapping runs, add a
regression test, then re-run.

**Q22. Analysts say some sales show customer "Unknown". Why?**
Either guest checkouts (by design, SK -1), or inferred members whose real record never
arrived (check `is_inferred` rows and their age), or a key mismatch (trailing spaces,
case) between orders and customers that staging should normalise. Alert on inferred
members older than N days.

**Q23. The source team says they hard-delete cancelled orders. Impact?**
A watermark extract never sees deletes, so cancelled orders stay in the fact. Options:
ask for soft deletes, switch to log-based CDC, or run a periodic key reconciliation
(compare source and fact keys for recent days) and mark missing ones as deleted.

**Q24. A bulk script in the source updated rows without touching `updated_at`. How
would you notice and recover?**
Notice through reconciliation: periodic counts and sums per day between source and
warehouse diverge. Recover by forcing a re-extract of the affected range (full refresh
of the affected partitions or a rebuild), and fix the root cause (trigger-maintained
`updated_at` or CDC).

### D. Scale scenarios

**Q25. Data grows 10x. What changes?**
Probably nothing structural: DuckDB handles tens of GB on one machine. I'd write facts
ordered by date (already done) or export to date-partitioned Parquet, check that steps
scale linearly, and parallelise independent dimension loads.

**Q26. Data grows 100x - 50 million order lines a day. What changes?**
Move to a cloud warehouse or lakehouse; log-based CDC into object storage; facts
partitioned by date and clustered by store/product; MERGE restricted to affected
partitions; returns as separate rows to keep facts append-only; SCD2 via dbt snapshots
or MERGE with hash keys so dimensions can load in parallel; the OBT incremental or a
view; orchestration with retries, SLAs and data quality gates.
*Follow-up: "Your SCD2 uses max(sk)+row_number - does that still work?"* Only with a
single writer per dimension. At scale I'd use hash-based keys of natural key plus
effective_from, or a warehouse IDENTITY column, accepting non-reproducible numbering.

**Q27. The customer dimension has 200 million rows and 5% change daily. Concerns?**
Change detection should only scan changed keys (CDC gives them), the dimension should be
clustered by natural key for the MERGE, and fast-changing attributes should move to a
mini-dimension to avoid version explosion. Type 1 overwrites across all versions become
expensive - consider Type 7 (current view) instead of rewriting history.

**Q28. A backfill of two years must run while daily loads continue. How?**
Separate target (shadow tables) built by the same code with logical dates, run in
date order for SCD2, in parallel per partition for facts that do not depend on order;
validate with reconciliation against production for overlapping periods; then swap
atomically and replay the days that ran meanwhile. Throttle source reads (replica,
off-peak).

**Q29. Analysts run heavy queries on the OBT and costs explode. What do you do?**
Look at query patterns: add pre-aggregated marts for the top queries, partition and
cluster the OBT by date, require date filters, consider materialised views, and set
workload isolation (separate warehouse/cluster, quotas). Also check whether a
star-schema query with small dimensions is cheaper than scanning a wide OBT.

### E. Follow-up probes

**Q30. How would you port this to dbt?**
Staging models as views or tables, `dim_customer` as a dbt snapshot (timestamp
strategy on `updated_at`) feeding a dimension model, `fact_sales` as an incremental
model with `delete+insert` on the business key, the mart as an incremental model with
`insert_overwrite` by date, and `sql/checks` as dbt tests (unique, relationships,
custom). The watermark becomes `is_incremental()` with `max(updated_at)` from `{{ this
}}`.

**Q31. How would you schedule it in Airflow?**
One DAG with `run --date {{ ds }}`, `catchup=True` for backfills,
`max_active_runs=1` because SCD2 needs order, retries with backoff (safe because
idempotent), an SLA, and sensors or data-aware scheduling on the source extract.

**Q32. What would you test if you had more time?**
Property-based tests for SCD2 (random change sequences always produce tiled
intervals), contract tests for source schemas, performance tests on a 100x dataset,
and source-to-warehouse reconciliation tests.

**Q33. What is the weakest part of your design?**
Watermark extraction: it loses intermediate versions and hard deletes, and depends on
the source maintaining `updated_at`. In production I'd use CDC for customers and orders.
Second, returns as updates make past days restate; for finance I'd model them as
transactions.

## 5. Mini system design

**Prompt**: "Design the sales analytics platform for a retailer with 2,000 stores and an
online shop. Store managers need yesterday's sales by 7 AM; finance needs monthly
numbers that don't change after close; marketing needs customer history."

**Requirements**
* Functional: daily sales by store/product/customer segment; customer history (SCD2);
  returns; monthly finance close with frozen numbers.
* Non-functional: freshness by 07:00 local; correctness and re-runnability;
  auditability; cost-aware; PII protected.

**Estimates**
* ~50M order lines/day; ~150 bytes/row raw -> ~7.5 GB/day raw, ~1-1.5 GB/day as
  compressed Parquet; ~18B rows/year, a few hundred GB/year compressed.
* Customers: ~50M rows, ~1-2% changing daily.
* Nightly batch window: ~4-5 hours after the last store closes (time zones).

**Architecture**

```
 POS + web OLTP --CDC (Debezium)--> Kafka --> object storage (bronze, by ingest date)
 CRM, product master --batch extract--------^
                                             |
                               Spark / dbt on Snowflake or Databricks
                                             |
     silver: cleaned, deduped, conformed (customer, product, store), quarantine
                                             |
     gold:  fact_sales (partition date, cluster store), fact_returns,
            dim_customer SCD2, dim_product, dim_store, dim_date,
            agg_daily_store_sales, finance_monthly_snapshot (frozen)
                                             |
                    BI (dashboards), finance, marketing, ML features

 Orchestrator (Airflow/Dagster): per-date runs, retries, SLAs, DQ gates
```

**Data model**
* `fact_sales` at line grain (append-only); `fact_returns` at return-line grain with
  return reason and date; both conformed to the same dimensions.
* `dim_customer` SCD2 (segment, address, tier) with mini-dimension for fast-changing
  bands; `dim_product` SCD1 + Type 2 on category if merchandising needs history.
* `finance_monthly_snapshot`: periodic snapshot written at close and never updated.

**Failure handling**
* Idempotent partition overwrites keyed by logical date; retries are safe.
* Write-audit-publish: build gold partitions in staging, run DQ (volume vs trailing
  average, reconciliation with POS totals, uniqueness, FK), then publish atomically.
* Late data: lookback of 3 days for store syncs; affected partitions recomputed;
  finance snapshot untouched after close, with adjustments booked in the next period.
* Late dimensions: inferred members; alert if older than 2 days.
* Monitoring: freshness, row counts, reject ratios, cost per run.

**Trade-offs to discuss**
* CDC vs watermark (cost and complexity vs completeness).
* Returns as separate facts (stable history) vs status updates (simplicity).
* Snowflake/BigQuery (managed, SQL) vs Databricks/Iceberg (open formats, ML).
* Freshness vs cost: hourly micro-batches for managers vs one nightly run.

## 6. Tie it to your experience (STAR prompts)

Fill these with your real experience; do not invent facts.

1. **Situation**: "At [company/team], [your pipeline] loaded [data domain] into
   [warehouse] and re-runs used to [create duplicates / need manual cleanup]."
   **Task**: "I had to make it safe to re-run." **Action**: "I changed [append] to
   [delete-insert / MERGE] keyed on [business key], moved the watermark update into
   [the same transaction / a final step], and added [a test]." **Result**: "[on-call
   pages / manual fixes] dropped from [X] to [Y]."
2. "In [project], analysts needed [metric] as of [time]. I designed [SCD type] for
   [attributes] because [reason], which enabled [report] and [outcome]."
3. "When [source system] started delivering [late / duplicated / malformed] data, I
   added [validation / quarantine / circuit breaker] so that [impact avoided]."
4. "A backfill of [period] was needed after [bug]. I ran it by [approach], validated with
   [reconciliation], and [result]."
5. "[Job] became [N]x slower. I found [root cause] using [logs/metrics/query plan] and
   fixed it by [change], reducing runtime from [A] to [B]."
6. "To connect to this project: in my day job I [did X]; in this project I implemented
   the same idea from scratch in [file], which helped me understand [concept] more
   deeply."

## 7. Red flags and seniority signals

**Red flags to avoid**
* "We just truncate and reload everything" (with no reason why that is fine at this
  size).
* "The watermark is updated first, then we load."
* Not knowing the grain of your own fact table.
* Summing unit prices, distinct counts or balances across time.
* NULL foreign keys in facts; joining on natural keys in a Type 2 model.
* "Idempotent" without being able to describe how a second run behaves.
* Using `now()` inside transformation logic.
* "Data quality" meaning only `NOT NULL` checks.

**Phrases that signal seniority**
* "Let me first state the grain."
* "Overlap plus idempotent writes gives us exactly-once results with at-least-once
  extraction."
* "The watermark advances atomically with the data."
* "We resolve the dimension as of event time, not load time."
* "That number restating is expected under event-time modeling; if finance needs
  stability we snapshot at close."
* "I'd rather fail the run loudly than publish 60% of a day."
* "Which consumers need history for this attribute? That decides the SCD type."
* "What is the blast radius if this step runs twice?"

## 8. One-page cheat sheet

**Definitions**
* Grain: meaning of one fact row. Here: one order line.
* SCD1 overwrite; SCD2 new row + `[effective_from, effective_to)` + `is_current`;
  SCD3 previous-value column; SCD6 = 1+2+3; SCD7 = SK + durable key to current view.
* Additive / semi-additive (not over time) / non-additive (ratios, distinct counts).
* Inferred member: placeholder dimension row for an early fact, completed in place.
* Idempotent: same input, run N times, same state.

**Key numbers in this repo**
* 14 simulated days, ~100 orders/day, ~2,600 fact rows, 8 DQ checks, 27 tests.
* Lookback 60 minutes; circuit breaker 5% rejects per table.
* Unknown member SK -1; current `effective_to` 9999-12-31; inferred `effective_from`
  1900-01-01.

**Commands**

```
retail-dw generate --days 14 --seed 42
retail-dw backfill --start 2026-01-01 --end 2026-01-14
retail-dw run --date 2026-01-14          # same date again = rerun
retail-dw rerun-check --date 2026-01-14  # proves idempotency
retail-dw rebuild                        # ordered full replay
retail-dw status | check | analyze <name>
make test | make lint | make demo
```

**Core SQL patterns**

```
-- dedupe latest per key
QUALIFY row_number() OVER (PARTITION BY k ORDER BY updated_at DESC) = 1
-- point-in-time SCD2 lookup
ON d.nk = f.nk AND f.ts >= d.effective_from AND f.ts < d.effective_to
-- idempotent fact write
DELETE FROM fact USING batch WHERE fact.key = batch.key; INSERT INTO fact SELECT ...
-- incremental extract
WHERE updated_at > :watermark - :lookback AND updated_at < :run_end
```

**Run lifecycle**

```
start run (committed) -> BEGIN -> extract -> stage -> validate -> dims -> inferred
-> fact -> marts -> DQ checks -> advance watermark -> SUCCESS -> COMMIT
(error -> ROLLBACK -> FAILED)
```
