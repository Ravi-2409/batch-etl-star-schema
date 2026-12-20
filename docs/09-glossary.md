# 09 - Glossary

Terms used in this repo and in data warehousing interviews, alphabetically. Where a
term is implemented here, the file is named.

**Accumulating snapshot fact** - One row per process instance (an order), updated as
milestones happen (paid, shipped, delivered). Has several date keys.

**Additive measure** - Can be summed across every dimension (quantity, net_amount).

**ASOF join** - Join each row to the latest matching row at or before its timestamp.
Alternative to the range join used in `sql/dw/fact_sales.sql`.

**Atomic grain** - The lowest level of detail available from the source; the preferred
grain for fact tables.

**Audit columns** - Columns describing how a row got there (`_run_id`,
`source_updated_at`, `created_at`, `updated_at`).

**Backfill** - Processing historical periods, e.g. `retail-dw backfill --start ...
--end ...`.

**BCNF** - Boyce-Codd normal form, a stricter 3NF where every determinant is a
candidate key.

**Bridge table** - Resolves many-to-many relationships between a fact and a dimension
(accounts with several owners), optionally with weighting factors.

**Bronze / silver / gold** - Medallion layers: raw, cleaned/conformed, business-ready.

**Bus matrix** - Grid of business processes (facts) vs conformed dimensions; Kimball's
planning tool.

**CDC (change data capture)** - Capturing every insert/update/delete from a source,
ideally from its transaction log (Debezium, DMS, Fivetran).

**Circuit breaker** - A rule that fails a run when an error rate passes a threshold
(`max_reject_ratio` in `src/retail_dw/validation.py`).

**Clustering** - Physically co-locating rows with similar values (by sort order,
clustering keys) so min/max pruning works.

**Columnar storage** - Storing each column contiguously; enables compression, pruning
and vectorized execution (doc 08).

**Conformed dimension** - A dimension shared, with identical meaning and keys, by
several fact tables.

**Copy-on-write / merge-on-read** - Two strategies for updating immutable columnar
files: rewrite files vs. write delete/delta files merged at read time.

**Data contract** - Agreed schema, semantics and SLAs between a data producer and
consumers (`SOURCE_TABLES` in `src/retail_dw/source.py` is a minimal one).

**Data mart** - Subject-specific, consumer-facing subset of the warehouse (`mart`
schema).

**Data quality check** - A test on loaded data that must hold (`sql/checks/*.sql`).

**Data Vault** - Modeling method with hubs, links and satellites; insert-only and
audit-friendly.

**Degenerate dimension** - A dimension key on the fact with no dimension table
(`order_id`, `line_number`).

**Delete-insert** - Idempotent write: delete the target rows for the batch keys or
partition, then insert the recomputed rows.

**Denormalization** - Deliberately storing redundant data to simplify and speed up
reads.

**Dictionary encoding** - Storing distinct values once and replacing them with small
integer codes.

**Dimension** - Descriptive context of a business event (who, what, where, when).

**Durable key** - A key that identifies an entity across all its SCD2 versions (the
natural key `customer_id` here).

**Effective dates** - `effective_from` / `effective_to` bounding the validity of an SCD2
version; half-open `[from, to)` in this repo.

**ELT / ETL** - Load then transform inside the warehouse, vs transform before loading.

**Event time / processing time** - When something happened vs when the system received
it (`order_ts` vs `updated_at`).

**Exactly-once (effective)** - At-least-once delivery combined with idempotent writes,
producing results as if each record were processed once.

**Fact table** - Table of measurements of a business process at a declared grain.

**Factless fact table** - Records events or coverage with no numeric measure.

**Fan-out** - Row multiplication caused by joining at a finer grain, leading to double
counting.

**Full refresh** - Rebuild a table entirely from its inputs (`mart.obt_sales`,
`retail-dw rebuild`).

**Grain** - The exact meaning of one row of a fact table.

**Hash diff / row hash** - Hash of the tracked attributes used to detect changes with
one comparison (`row_hash` in `dim_customer`).

**High watermark** - The highest change marker (timestamp/id) already loaded;
`etl.watermark`.

**HTAP** - Hybrid transactional/analytical processing in one database.

**Idempotency** - Running an operation once or many times yields the same state.

**Incremental load** - Loading only what changed since the previous run.

**Inferred member** - Placeholder dimension row created when a fact arrives before its
dimension member; completed in place later (`sql/dw/inferred_members.sql`).

**Inmon** - Top-down approach: normalized enterprise warehouse first, marts derived.

**Junk dimension** - Dimension combining miscellaneous low-cardinality flags.

**Kimball** - Bottom-up dimensional modeling with stars and conformed dimensions.

**Late-arriving dimension** - A dimension member that reaches the warehouse after facts
referencing it.

**Late-arriving fact** - A fact that arrives after its event period was processed.

**Lookback window** - Overlap re-read before the watermark to catch late commits
(`lookback_minutes`).

**MERGE** - SQL upsert statement: update matched rows, insert unmatched ones.

**Micro-partition** - Snowflake's immutable storage unit with per-column metadata.

**Mini-dimension** - Small dimension holding fast-changing attribute bands (SCD
Type 4).

**Natural key** - Identifier from the source system (`customer_id`).

**Non-additive measure** - Cannot be summed meaningfully (unit price, ratios, distinct
counts).

**Normalization** - Organizing data to remove redundancy (1NF, 2NF, 3NF ...).

**OBT (One Big Table)** - A single wide denormalized table at fact grain
(`mart.obt_sales`).

**OLAP / OLTP** - Analytical vs transactional processing.

**Outrigger** - A dimension referenced from another dimension.

**Parquet** - Open columnar file format with row groups and column statistics.

**Partition** - Physical division of a table by a column value (usually date) enabling
pruning and partition-level overwrites.

**Periodic snapshot fact** - State of entities at regular intervals (daily inventory).

**Point-in-time lookup** - Resolving the dimension version valid at the event time.

**Pruning** - Skipping partitions/row groups that cannot match a filter, using metadata.

**QUALIFY** - Clause that filters on window function results.

**Quarantine** - Storing rejected rows with the reason instead of dropping them
(`etl.rejected_rows`).

**Reconciliation** - Comparing totals across layers/systems to prove consistency
(`sql/checks/mart_reconciles_to_fact.sql`).

**Role-playing dimension** - One dimension used in several roles (order date, ship date).

**Row group** - Horizontal chunk of a columnar file/table with its own column stats.

**Run log** - Table recording every pipeline run (`etl.etl_run`).

**SCD (slowly changing dimension)** - Strategy for dimension attribute changes: Types
0-7 (doc 04).

**Semi-additive measure** - Additive across some dimensions but not time (balances,
inventory).

**Snowflake schema** - Star schema with normalized dimensions.

**Staging layer** - Transient tables where extracted data is cleaned and validated
(`staging` schema).

**Star schema** - Fact table surrounded by denormalized dimensions, one join each.

**Surrogate key** - Meaningless warehouse-generated key (`customer_sk`).

**Transaction fact** - One row per business event (`fact_sales`).

**Unknown member** - Special dimension row (SK -1) used instead of NULL foreign keys.

**Vectorized execution** - Processing batches of column values per operator call for
CPU efficiency.

**Watermark lag** - Now minus the current watermark; a freshness metric to alert on.

**Window function** - Function computed over a set of related rows without collapsing
them (doc 07).

**Write-audit-publish** - Write to a hidden location, run checks, then atomically
publish.

**Zone map** - Min/max metadata per chunk used for pruning.

## Check yourself

1. Define grain, and name the grain of `fact_sales`.
2. What is the difference between a natural key and a durable key?
3. Which term describes re-reading a little before the watermark?
4. What is a degenerate dimension in this repo?

### Answers

1. The exact meaning of one fact row; one row per order line.
2. Often the same column. The natural key comes from the source; a durable key is
   whatever stays constant across all SCD2 versions of the entity (it may be a
   warehouse-assigned key if the natural key can change).
3. Lookback window (overlap).
4. `order_id` and `line_number` on `fact_sales`.
