# 08 - Columnar Storage and Query Performance

> Goal: understand why analytical engines (DuckDB, Snowflake, BigQuery, Redshift,
> Parquet-based lakehouses) store data by column, how compression and pruning make
> scans fast, and how that should influence the way you model and load data.

## 1. Row storage vs column storage

Take five rows of `fact_sales` with columns `(order_id, date_key, store_sk, net)`.

```
 Row store (Postgres heap, MySQL InnoDB): rows stored together

 page 1: [O1,20260101,3,10.0][O2,20260101,5,99.0][O3,20260102,3,45.5] ...

 Column store (DuckDB, Parquet, Snowflake micro-partitions): columns stored together

 order_id : [O1, O2, O3, O4, O5]
 date_key : [20260101, 20260101, 20260102, 20260102, 20260102]
 store_sk : [3, 5, 3, 3, 1]
 net      : [10.0, 99.0, 45.5, 12.0, 7.5]
```

Query: `SELECT sum(net) FROM fact_sales WHERE date_key = 20260102`.

* The **row store** reads every page of the table (all columns) to get two of them.
* The **column store** reads only `date_key` and `net`. With 40 columns in a wide fact
  or OBT, that is a 20x reduction in I/O before any other trick.

Row stores win for OLTP: inserting or reading one whole row touches one place.
Column stores win for analytics: few columns, many rows.

## 2. Compression: why columns compress so well

A column holds values of one type and often similar values. Encodings exploit that:

* **Dictionary encoding** - store distinct values once, then small integer codes.
  `category` with 6 distinct values over 1 billion rows becomes a 6-entry dictionary
  plus 1 billion 3-bit codes.
* **Run-length encoding (RLE)** - `date_key` sorted by date: store
  `(20260101, 2), (20260102, 3)` instead of five values.
* **Bit-packing / frame-of-reference** - store integers as offsets from a base using
  only the bits needed (`store_sk` from 1 to 9 needs 4 bits, not 64).
* **Delta encoding** - store differences between consecutive values (timestamps,
  sequences).
* General-purpose codecs (ZSTD, Snappy, LZ4) on top.

Typical analytical data compresses 5-10x or more. Compression is not just about storage
cost: **less data read = faster queries**, and many engines operate directly on
compressed or dictionary-encoded data.

Modeling implication: denormalized dimension attributes (the string "Footwear" on every
row of an OBT) are cheap in a column store. This is a big reason OBTs and wide
dimensions became practical.

## 3. Pruning: not reading data at all

Column stores split tables into chunks (DuckDB **row groups** of ~122k rows, Parquet
row groups, Snowflake **micro-partitions** of 50-500 MB uncompressed, BigQuery blocks)
and keep **min/max statistics (zone maps)** per column per chunk.

```
 row group | date_key min | date_key max
 1         | 20260101     | 20260104
 2         | 20260105     | 20260109
 3         | 20260110     | 20260114

 WHERE date_key = 20260106  ->  only row group 2 is read
```

Pruning only works if data is **clustered** on the filter column: if every row group
contains every date, min/max is useless. Ways to get clustering:

* **Load order** - inserting in date order naturally clusters by date. `fact_sales.sql`
  inserts `ORDER BY date_key, order_id, line_number` for exactly this reason.
* **Partitioning** - physically separate files/directories per value
  (`date=2026-01-06/`), as in Hive-style Parquet, BigQuery partitioned tables, Delta
  and Iceberg partitions. Query filters on the partition column skip whole partitions.
* **Clustering keys / sort keys** - Snowflake clustering keys, Redshift sort keys,
  BigQuery clustering, Delta Z-ORDER / liquid clustering.

Choosing a partition key: a column almost every query filters on (usually a date), with
moderate cardinality. Too fine (per hour for small data) creates the **small files
problem**: thousands of tiny files whose metadata and open costs dominate. Aim for
files of roughly 100 MB to 1 GB in lakehouses.

## 4. Vectorized execution

Column engines process data in **vectors/batches** (DuckDB: 2048 values) rather than
one row at a time. A tight loop over an array of integers uses CPU caches and SIMD
instructions efficiently, and per-row interpretation overhead disappears. That is why a
single DuckDB process can run simple aggregations over 100M+ rows per second on a
laptop.

## 5. MPP and separation of storage and compute

Cloud warehouses add **massively parallel processing**: data is spread over nodes, each
scans its share, partial results are combined. Joins require either co-located data
(distribution keys in Redshift) or **shuffling**/broadcasting rows across nodes, which
is the most expensive operation in distributed SQL. Small dimensions are broadcast to
every node; large-large joins shuffle.

Modern warehouses (Snowflake, BigQuery, Databricks) **separate storage (object store)
from compute (elastic clusters)**: you pay for storage continuously and for compute only
while queries run, and several compute clusters can read the same data.

## 6. Why updates are expensive in column stores

Column files (Parquet) are **immutable**. Updating one row means rewriting the chunk (or
file) containing it, or writing a **delete vector** plus a new row and merging later.
Table formats handle this with:

* **Copy-on-write** - rewrite affected files on update (fast reads, slow writes).
* **Merge-on-read** - write small delta/delete files, merge at read time, compact later
  (fast writes, slower reads until compaction).

Modeling implications for this repo's patterns at scale:

* `DELETE` + `INSERT` of a day's partition is cheap (drop/rewrite one partition).
* Row-level `UPDATE`s scattered across history (returns updating old fact rows, Type 1
  overwrites on all versions of a dimension) touch many files - acceptable for small
  dimensions, costly for huge facts. That is one more argument for modeling returns as
  new transaction rows in large systems.
* `MERGE` on a huge fact should be restricted to the affected partitions
  (`ON t.date_key IN (...) AND t.key = s.key`) so the engine can prune.

## 7. File formats you should know

| Format | Layout | Typical use |
|---|---|---|
| CSV / JSON | Row, text | Interchange, raw landing |
| Avro | Row, binary + schema | Kafka, CDC events |
| Parquet | Columnar | Lakehouse tables, analytics |
| ORC | Columnar | Hive ecosystem |

Table formats **Delta Lake, Apache Iceberg, Apache Hudi** add a transaction log on top
of Parquet: ACID commits, schema evolution, time travel, `MERGE`, partition evolution.
They turn a data lake into a warehouse-like "lakehouse".

DuckDB reads and writes Parquet natively; exporting this warehouse is one statement:

```sql
COPY (SELECT * FROM dw.fact_sales)
TO 'data/export/fact_sales' (FORMAT parquet, PARTITION_BY (date_key));
```

## 8. Performance checklist for warehouse queries and models

1. **Select only needed columns** (no `SELECT *` on wide tables).
2. **Filter on partition/cluster columns** with sargable predicates: `date_key BETWEEN
   ...` rather than `strftime(order_ts, ...) = ...` on every row.
3. **Aggregate before joining** large tables; join facts to small dimensions.
4. **Pre-aggregate** hot queries (`mart.agg_daily_sales`) - a few hundred rows instead of
   millions.
5. **Avoid exploding joins** (fan-out) and accidental cross joins.
6. **Use integer surrogate keys** for joins.
7. **Watch the query profile**: bytes scanned, partitions pruned, spill to disk, skew
   (one task processing most rows).
8. **Keep statistics fresh** where the engine needs them (`ANALYZE`).

In DuckDB, prefix a query with `EXPLAIN ANALYZE` to see operators, row counts and
timings:

```sql
EXPLAIN ANALYZE
SELECT d.year_month, sum(f.net_amount)
FROM dw.fact_sales f JOIN dw.dim_date d ON d.date_key = f.date_key
GROUP BY d.year_month;
```

## 9. Rough numbers worth remembering

| Thing | Order of magnitude |
|---|---|
| DuckDB simple aggregate | 100M+ rows/s on a laptop |
| Columnar compression | 5-10x typical |
| Lakehouse target file size | 100 MB - 1 GB |
| Snowflake micro-partition | 50-500 MB uncompressed |
| DuckDB row group | ~122,880 rows |
| DuckDB vector | 2,048 values |

Treat these as orders of magnitude to reason with, not guarantees; they vary with
hardware, data types and versions.

## 10. Pitfalls

* Partitioning by a high-cardinality column (customer_id) -> millions of tiny files.
* Functions on filter columns that defeat pruning.
* Frequent small inserts into columnar tables (micro-batches every second) without
  compaction.
* Assuming an index will help: most column stores have no secondary B-tree indexes;
  they rely on pruning, sorting and brute-force vectorized scans.

## Check yourself

1. Why does a column store read less data for `SELECT sum(net) ... WHERE date_key = x`?
2. Name three column encodings and what data each suits.
3. What are zone maps and what makes them effective?
4. Why does `fact_sales.sql` insert rows ordered by `date_key`?
5. Why are scattered row updates expensive in Parquet-based tables?
6. What is the small files problem?

### Answers

1. It reads only the referenced columns (and can skip chunks via min/max), instead of
   every column of every row.
2. Dictionary (low-cardinality strings), run-length (sorted or repetitive values),
   bit-packing/frame-of-reference (small integer ranges), delta (timestamps, sequences).
3. Per-chunk min/max statistics per column that let the engine skip chunks that cannot
   match a filter; effective when data is clustered/sorted on the filtered column.
4. To cluster data by date so min/max pruning works for date-filtered queries.
5. Files are immutable; an update rewrites whole files (copy-on-write) or adds delete
   files merged at read time (merge-on-read), so touching rows across many files is
   costly.
6. Too many small files (from over-partitioning or frequent tiny writes) make metadata
   handling and file-open overhead dominate query time; fix with compaction and coarser
   partitions.
