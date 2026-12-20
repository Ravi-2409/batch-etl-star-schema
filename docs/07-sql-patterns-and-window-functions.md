# 07 - SQL Patterns and Window Functions for Warehouses

> Goal: master the SQL that warehouse pipelines and analysts actually use. Every
> pattern here appears in this repo; run the examples with
> `retail-dw analyze <name>` (files in `sql/analysis/`).

## 1. Window functions: the mental model

A window function computes a value **for each row** from a set of related rows (its
"window") **without collapsing rows** the way `GROUP BY` does.

```
 function(args) OVER (
     PARTITION BY ...     -- split rows into independent groups
     ORDER BY ...         -- order rows inside each group
     ROWS|RANGE BETWEEN ... AND ...   -- which rows around the current one (frame)
 )
```

```
 GROUP BY customer          ->  one row per customer
 sum() OVER (PARTITION BY customer)  ->  every row kept, each sees its customer's total

 order_id customer amount | sum() OVER (PARTITION BY customer)
 O1       C1       10     | 35
 O2       C1       25     | 35
 O3       C2       7      | 7
```

**Logical evaluation order** (why you cannot filter on a window in `WHERE`):

```
 FROM/JOIN -> WHERE -> GROUP BY -> HAVING -> WINDOW functions -> QUALIFY
           -> SELECT (aliases) -> DISTINCT -> ORDER BY -> LIMIT
```

Windows are computed after `WHERE` and `GROUP BY`, so to filter on them use a subquery
/CTE or `QUALIFY` (DuckDB, Snowflake, BigQuery, Databricks support it).

## 2. Ranking: ROW_NUMBER, RANK, DENSE_RANK, NTILE

| Values | row_number | rank | dense_rank |
|---|---|---|---|
| 100 | 1 | 1 | 1 |
| 100 | 2 | 1 | 1 |
| 90 | 3 | 3 | 2 |

* `row_number()` - unique sequence; ties broken arbitrarily unless you add a tiebreaker
  column to `ORDER BY` (always do, for determinism).
* `rank()` - ties share a rank, gaps after ties.
* `dense_rank()` - ties share a rank, no gaps.
* `ntile(4)` - quartiles.

### Pattern: deduplication (keep latest per key)

Used in every staging model (`sql/staging/*.sql`):

```sql
SELECT *
FROM staging.raw_customers
QUALIFY row_number() OVER (PARTITION BY customer_id ORDER BY updated_at DESC) = 1;
```

Without `QUALIFY`:

```sql
SELECT * FROM (
  SELECT *, row_number() OVER (PARTITION BY customer_id ORDER BY updated_at DESC) AS rn
  FROM staging.raw_customers
) WHERE rn = 1;
```

### Pattern: top-N per group

`sql/analysis/top_products_per_category.sql`:

```sql
SELECT p.category, p.product_name, sum(f.net_amount) AS net_sales,
       rank() OVER (PARTITION BY p.category ORDER BY sum(f.net_amount) DESC) AS rnk
FROM dw.fact_sales f JOIN dw.dim_product p ON p.product_sk = f.product_sk
GROUP BY p.category, p.product_name
QUALIFY rnk <= 3;
```

Note the window over an aggregate: `GROUP BY` runs first, then the window ranks the
groups.

## 3. LAG and LEAD: comparing with neighbours

* `lag(x, n, default)` - value from n rows before in the window order.
* `lead(x, n, default)` - value from n rows after.

**Day-over-day change** (`sql/analysis/day_over_day_by_region.sql`):

```sql
SELECT region, date_key, revenue,
       lag(revenue) OVER (PARTITION BY region ORDER BY date_key) AS prev_revenue
FROM daily;
```

**Time between events** (`sql/analysis/repeat_purchase_gaps.sql`):

```sql
date_diff('day', lag(order_ts) OVER (PARTITION BY customer_id ORDER BY order_ts),
          order_ts) AS days_since_prev
```

**SCD2 validity from a change log**: given versions with only a start time, derive the
end with `lead`:

```sql
SELECT customer_id, city, updated_at AS effective_from,
       coalesce(lead(updated_at) OVER (PARTITION BY customer_id ORDER BY updated_at),
                TIMESTAMP '9999-12-31') AS effective_to
FROM customer_changes;
```

**Validating SCD2** (`sql/checks/scd2_no_gaps_or_overlaps.sql`): `lead(effective_from)`
must equal the current row's `effective_to`.

## 4. Running totals, moving averages and frames

`sql/analysis/running_and_moving_totals.sql`:

```sql
sum(revenue) OVER (ORDER BY full_date
                   ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW) AS running_total,
avg(revenue) OVER (ORDER BY full_date
                   ROWS BETWEEN 6 PRECEDING AND CURRENT ROW)       AS moving_avg_7d
```

### Frames: ROWS vs RANGE (a classic interview trap)

* `ROWS` counts physical rows.
* `RANGE` groups rows with equal `ORDER BY` values (peers) and, with an interval,
  uses value distance (`RANGE BETWEEN INTERVAL 6 DAYS PRECEDING AND CURRENT ROW`).
* **Default frame** when `ORDER BY` is present:
  `RANGE BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW`. With duplicate order values, a
  "running total" jumps by all peers at once. Specify `ROWS` explicitly.
* `ROWS BETWEEN 6 PRECEDING` means "7 rows", which equals "7 days" only if every day
  has exactly one row. That is why the query first joins to `dim_date` to build a dense
  calendar - days with no sales would otherwise make the window span more than 7 days.

### FIRST_VALUE / LAST_VALUE trap

`last_value(x) OVER (PARTITION BY k ORDER BY t)` returns the *current* row's value with
the default frame (the frame ends at the current row). Use
`ROWS BETWEEN UNBOUNDED PRECEDING AND UNBOUNDED FOLLOWING`, or `first_value` with
`ORDER BY t DESC`.

## 5. Percent of total and window over aggregates

`sql/analysis/category_share_of_revenue.sql`:

```sql
SELECT category, sum(net_sales_after_returns) AS revenue,
       100.0 * sum(net_sales_after_returns)
             / sum(sum(net_sales_after_returns)) OVER () AS pct_of_total
FROM mart.agg_daily_sales GROUP BY category;
```

`OVER ()` is a window over the whole result; `sum(sum(x))` is "the window sum of the
group sums".

## 6. Conditional aggregation and pivots

```sql
-- FILTER (ANSI; DuckDB, Postgres) or CASE (portable)
sum(net_amount) FILTER (WHERE order_status = 'RETURNED')           AS returned_amount,
sum(CASE WHEN order_status <> 'RETURNED' THEN net_amount ELSE 0 END) AS kept_amount
```

Used in `sql/mart/agg_daily_sales.sql`. A manual pivot is just conditional
aggregation per pivot value. `GROUPING SETS`, `ROLLUP` and `CUBE` produce subtotals in
one pass:

```sql
SELECT store_region, category, sum(net_amount)
FROM mart.obt_sales
GROUP BY ROLLUP (store_region, category);   -- detail + per region + grand total
```

## 7. Point-in-time (as-of) joins

The core SCD2 join (`sql/dw/fact_sales.sql`): find the dimension version valid when the
event happened.

```sql
LEFT JOIN dw.dim_customer c
       ON c.customer_id = l.customer_id
      AND l.order_ts >= c.effective_from
      AND l.order_ts <  c.effective_to
```

Engines with `ASOF JOIN` (DuckDB, Snowflake `MATCH_CONDITION`, kdb, pandas
`merge_asof`) express "latest row at or before t" directly:

```sql
SELECT ... FROM orders o
ASOF LEFT JOIN dim_customer c
  ON o.customer_id = c.customer_id AND o.order_ts >= c.effective_from;
```

The range join is portable; ASOF can be faster and does not need `effective_to`.
`sql/analysis/customers_by_tier_as_of.sql` uses the same predicate to count customers
per tier at any moment in time.

## 8. Anti-joins and the NOT IN NULL trap

"Rows in A with no match in B":

```sql
-- safe
SELECT * FROM stg_orders o
WHERE NOT EXISTS (SELECT 1 FROM dim_customer d WHERE d.customer_id = o.customer_id);

-- dangerous: if the subquery returns any NULL, NOT IN returns no rows at all
SELECT * FROM stg_orders WHERE customer_id NOT IN (SELECT customer_id FROM x);
```

`x NOT IN (1, NULL)` is `x <> 1 AND x <> NULL` -> `... AND NULL` -> never TRUE. The
inferred member SQL uses `NOT EXISTS`; the validation rule `order_exists` uses `NOT IN`
but explicitly filters `WHERE order_id IS NOT NULL` in the subquery.

## 9. MERGE (upsert)

`sql/dw/dim_product.sql`:

```sql
MERGE INTO dw.dim_product AS t
USING staging.wrk_product_in AS s
ON t.product_id = s.product_id
WHEN MATCHED AND (t.product_name IS DISTINCT FROM s.product_name OR ...)
     THEN UPDATE SET ...
WHEN NOT MATCHED THEN INSERT (...) VALUES (...);
```

Rules: the source must have at most one row per key (otherwise most engines raise
"multiple source rows matched"), guard updates with change detection to avoid useless
writes, and use `IS DISTINCT FROM` for NULL-safe comparison.

## 10. Gaps and islands

Find consecutive runs (e.g. consecutive days a customer purchased):

```sql
WITH d AS (
  SELECT DISTINCT customer_id, order_ts::DATE AS day FROM mart.obt_sales
), g AS (
  SELECT customer_id, day,
         day - CAST(row_number() OVER (PARTITION BY customer_id ORDER BY day)
                    AS INTEGER) AS grp       -- constant within a streak
  FROM d
)
SELECT customer_id, min(day) AS streak_start, max(day) AS streak_end, count(*) AS days
FROM g GROUP BY customer_id, grp
HAVING count(*) >= 3;
```

Subtracting a row number from a date makes consecutive dates share the same value.

## 11. Sessionization

Group events into sessions separated by inactivity gaps (clickstreams):

```sql
WITH flagged AS (
  SELECT *, CASE WHEN ts - lag(ts) OVER (PARTITION BY user_id ORDER BY ts)
                      > INTERVAL 30 MINUTE THEN 1 ELSE 0 END AS new_session
  FROM events
)
SELECT *, sum(new_session) OVER (PARTITION BY user_id ORDER BY ts
                                 ROWS UNBOUNDED PRECEDING) AS session_no
FROM flagged;
```

A running sum of "new session" flags numbers the sessions.

## 12. Cohorts

```sql
WITH firsts AS (
  SELECT customer_id, min(order_date) OVER (PARTITION BY customer_id) AS first_day,
         order_date
  FROM mart.obt_sales WHERE customer_id <> '-1'
)
SELECT first_day AS cohort, date_diff('day', first_day, order_date) AS day_n,
       count(DISTINCT customer_id) AS active_customers
FROM firsts GROUP BY ALL ORDER BY cohort, day_n;
```

## 13. The fan-out trap

Joining a fact to another table at a finer grain multiplies rows:

```sql
-- WRONG: order-level shipping fee summed over lines
SELECT sum(o.shipping_fee) FROM orders o JOIN order_items i USING (order_id);
```

Aggregate each side to a common grain before joining, or allocate. Always ask "what is
the grain of each input and of the output?" before writing a join.

## 14. NULL semantics cheat list

* `NULL = NULL` is NULL (not TRUE); use `IS NOT DISTINCT FROM` for NULL-safe equality.
* `count(*)` counts rows; `count(col)` skips NULLs; `avg` ignores NULLs.
* `sum` over zero rows is NULL; wrap in `coalesce(..., 0)` (done in the mart).
* `concat` vs `||`: in many engines `'a' || NULL` is NULL; `concat_ws` skips NULLs.
* NULLs sort first or last depending on the engine; specify `NULLS LAST`.

## 15. Warehouse SQL best practices

* CTEs named after what they contain; one transformation step per CTE.
* Explicit column lists in `INSERT` and in production `SELECT` (no `SELECT *` into
  models: a source column addition must not silently change a table).
* Deterministic ordering with tiebreakers in every `row_number()`.
* Filter early (partition pruning), aggregate before joining when possible.
* Parameters bound, never string-formatted (`$run_id` in this repo).

## Check yourself

1. Why can you not write `WHERE row_number() OVER (...) = 1`?
2. RANK vs DENSE_RANK for values 50, 50, 40?
3. What is the default frame when `ORDER BY` is given, and why can it surprise you?
4. Why does the moving-average query build a dense calendar first?
5. Why is `NOT IN` dangerous, and what do you use instead?
6. Write the predicate that joins a fact to the SCD2 version valid at `order_ts`.
7. How does the gaps-and-islands trick identify streaks?

### Answers

1. Window functions are evaluated after `WHERE`; filter in an outer query/CTE or with
   `QUALIFY`.
2. RANK: 1, 1, 3. DENSE_RANK: 1, 1, 2.
3. `RANGE BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW`; rows with equal ordering values
   are peers and are included together, so running totals jump in steps and
   `last_value` returns the current row's value.
4. A `ROWS` frame counts rows; missing days would make "7 rows" span more than 7 days.
5. If the subquery returns a NULL, `NOT IN` evaluates to NULL for every row and returns
   nothing. Use `NOT EXISTS` (or filter NULLs out of the subquery).
6. `c.customer_id = f.customer_id AND f.order_ts >= c.effective_from AND f.order_ts <
   c.effective_to`.
7. Date minus row_number (ordered by date) is constant for consecutive dates and
   changes after a gap, so grouping by it isolates each streak.
