# 04 - Slowly Changing Dimensions: Types 0 to 6 (and 7)

> Goal: know every SCD type well enough to choose one per attribute, implement Type 2
> correctly in plain SQL, and explain its edge cases. The implementation discussed here
> is `sql/dw/dim_customer_scd2.sql`, tested in `tests/test_scd2.py`.

## 1. The problem

Dimension attributes change: a customer moves from Seattle to Denver, a product is
re-categorised, a store is renamed. The source system overwrites the row. The warehouse
must decide, **per attribute**, what history to keep:

* Should last year's Seattle sales now show up under Denver? (Probably not.)
* Should a corrected typo in an email be "history"? (No.)
* Do analysts need "previous region" next to "current region"? (Sometimes.)

"Slowly" changing means changes are occasional relative to fact volume. Attributes that
change very fast (age band, account balance) need other techniques (mini-dimensions,
facts).

## 2. The types at a glance

| Type | What happens on change | History kept |
|---|---|---|
| 0 | Nothing: keep the original value | None (by design) |
| 1 | Overwrite in place | None |
| 2 | Insert a new row version | Full |
| 3 | Move old value to a "previous" column | One prior value |
| 4 | Fast-changing attrs to a mini-dimension | Via the fact |
| 5 | Type 4 + current mini-dim key on base dim | Via fact + current |
| 6 | Type 1 + 2 + 3 combined | Full + current value |
| 7 | Type 2 dim + durable key to current view | Full + current |

Let us take customer C00042: created in Seattle as BRONZE on 2026-01-01, upgraded to
GOLD on 2026-01-05, moved to Denver on 2026-01-09.

### Type 0 - retain original

The attribute never changes after it is first loaded: date of birth, original signup
channel, `first_order_date`. Changes in the source are ignored. Useful for "as
originally recorded" analysis.

### Type 1 - overwrite

```
 customer_sk | customer_id | city   | tier
 317         | C00042      | Denver | GOLD      <- only the latest values survive
```

Simple and small; all history is lost and **historical reports change** when you
re-run them. Right for corrections and for attributes nobody analyses historically.
In this repo: `dim_product` and `dim_store` are Type 1 (`sql/dw/dim_product.sql`,
`sql/dw/dim_store.sql`, implemented with `MERGE`), and in `dim_customer` the
`first_name`, `last_name` and `email` columns are Type 1.

A subtle consequence: our aggregate mart stores `category` from the Type 1 product
dimension. If a product is re-categorised, only days recomputed after the change pick
up the new category. Type 1 + persisted aggregates = restatement work.

### Type 2 - add a new row

```
 sk  | customer_id | city    | tier   | effective_from   | effective_to     | cur | ver
 317 | C00042      | Seattle | BRONZE | 2026-01-01 09:00 | 2026-01-05 14:00 | N   | 1
 402 | C00042      | Seattle | GOLD   | 2026-01-05 14:00 | 2026-01-09 11:00 | N   | 2
 466 | C00042      | Denver  | GOLD   | 2026-01-09 11:00 | 9999-12-31       | Y   | 3
```

Every change creates a new row with a new surrogate key. Facts store the SK valid at
event time, so a sale on 2026-01-07 points to SK 402 (Seattle, GOLD) forever. This is
the workhorse of dimensional history and what `dim_customer` uses for city, state,
country and loyalty tier.

Housekeeping columns:

* `effective_from` / `effective_to`: the validity interval. We use **half-open
  intervals** `[from, to)`: a version is valid when `from <= ts < to`, and the next
  version's `from` equals the previous version's `to`. No gaps, no overlaps, no
  "minus one second" arithmetic.
* `effective_to = 9999-12-31` for the current row (instead of NULL) so range predicates
  need no `coalesce`.
* `is_current`: convenience flag for "latest version" queries (redundant with
  `effective_to = 9999-12-31` but cheap and explicit).
* `version`: 1, 2, 3 ... handy for debugging and tests.
* `row_hash`: md5 of the Type 2 attributes, to detect change with one comparison.

### Type 3 - add a "previous value" column

```
 customer_id | current_region | previous_region | region_changed_on
 C00042      | Mountain       | West            | 2026-01-09
```

Keeps exactly one prior value. Used for "alternate realities", typically after a
reorganisation: report sales by the old *and* the new sales territories side by side.
Not a general history mechanism.

### Type 4 - mini-dimension

Kimball's Type 4 moves rapidly changing attributes (age band, income band, credit score
band) out of a large dimension into a small **mini-dimension** with one row per
*combination* of band values. The fact table gets a second foreign key to the
mini-dimension, captured at event time. This avoids generating a new 50-column
customer version every month when only the age band changed.

Some texts (and many job interviews) use "Type 4" for a different idea: keep the
current row in the dimension and all history in a separate **history table**. Mention
both meanings if asked; clarify which one the interviewer means.

### Type 5 - Type 4 + Type 1 outrigger

Type 4 plus a Type 1 column in the base dimension holding the *current* mini-dimension
key. You can then analyse facts by the profile at event time (via the fact's key) or by
the customer's current profile (via the base dimension).

### Type 6 - hybrid of 1 + 2 + 3

A Type 2 dimension that also carries `current_*` columns overwritten (Type 1) on all
versions of the entity:

```
 sk  | customer_id | city (hist) | current_city | effective_from | effective_to | cur
 317 | C00042      | Seattle     | Denver       | 2026-01-01     | 2026-01-09   | N
 466 | C00042      | Denver      | Denver       | 2026-01-09     | 9999-12-31   | Y
```

One join answers both "as it was" (`city`) and "as it is" (`current_city`). The cost:
every change rewrites `current_city` on all versions of that customer.

### Type 7 - dual keys

The fact carries both the Type 2 surrogate key and the **durable natural key**. Join by
SK for history, or by durable key to a "current rows" view for current values. Same
result as Type 6 without rewriting historical rows. This repo uses exactly this
technique in `sql/mart/obt_sales.sql`: `customer_city_at_order` comes through the SK,
`customer_city_current` through `customer_id` joined to the current row, and
`dw.dim_customer_current` is the current-row view.

## 3. Choosing per attribute

| Attribute | Type | Reason |
|---|---|---|
| email, name | 1 | Corrections; no analytical history needed |
| city, state, country | 2 | Regional sales must stay where they happened |
| loyalty_tier | 2 | "Revenue while GOLD" is a key business question |
| product price | 1 here | Actual sale price is captured on the fact |
| store name | 1 | Renames are cosmetic |

Note how product list price can safely be Type 1: the price actually paid is captured
in `fact_sales.unit_price`. **Capture volatile values as facts at transaction time**
and many SCD2 needs disappear.

## 4. The Type 2 algorithm in this repo

`sql/dw/dim_customer_scd2.sql` runs four statements per batch, inside the run's
transaction. Step 0 classifies each incoming (staged) customer against its *current*
dimension row:

```
 incoming customer
        |
        v
 current row exists? --no--> NEW        : insert version 1
        | yes
 current is inferred? --yes-> INFERRED  : complete placeholder in place
        | no
 incoming older than applied? --yes-> STALE : ignore (replay / out of order)
        | no
 Type 2 hash differs? --yes-> CHANGED   : expire current, insert version n+1
        | no
 UNCHANGED : apply Type 1 overwrites only (name/email) if they differ
```

1. **Inferred**: `UPDATE ... SET <all attributes>, is_inferred = FALSE` on the
   placeholder row. The SK and the open validity interval (1900-01-01 to 9999-12-31)
   are kept, so facts that arrived before the customer now show real attributes.
2. **Type 1 overwrite** on *all* versions for CHANGED and UNCHANGED customers.
3. **Expire**: `effective_to = incoming.updated_at, is_current = FALSE` for CHANGED.
4. **Insert** new versions for NEW and CHANGED, with
   `customer_sk = max(sk) + row_number()`, `version = previous + 1`,
   `effective_from = updated_at` (or `created_at` for version 1).

Why classify first? Because after step 3 the "current row" has changed and later
statements would see a different world. Freezing the classification in
`staging.wrk_customer_in` makes the multi-statement routine behave like one atomic
decision per customer.

### Why it is idempotent

Run the same batch twice (`tests/test_scd2.py::test_reapplying_same_input_is_a_noop`):

* NEW customers now have a current row with the same hash -> UNCHANGED -> no-op.
* CHANGED customers now have a current version with the incoming hash -> UNCHANGED.
* INFERRED rows are no longer inferred, hash equal -> UNCHANGED.
* Type 1 updates only fire when values differ (`IS DISTINCT FROM`, which is NULL-safe).

### The replay guard (STALE)

`source_updated_at` on the current row stores the latest source change applied. If an
older change arrives later (a forced re-run of an old day, or out-of-order delivery),
it is classified STALE and ignored instead of reopening history with outdated values.
`tests/test_scd2.py::test_stale_change_is_ignored` proves it.

This guard protects the *current* state. It cannot insert a missed change into the
*middle* of history (that would require splitting an existing interval). For that,
this repo's answer is `retail-dw rebuild`: replay all days in order.

## 5. The same thing with MERGE

Many warehouses implement SCD2 with one `MERGE` using the "union trick": feed changed
rows twice - once to match and expire the current row, once with a NULL merge key so
they fall into `WHEN NOT MATCHED` and get inserted:

```sql
MERGE INTO dim_customer t
USING (
    SELECT s.customer_id AS merge_key, s.* FROM stg s          -- expire / new
    UNION ALL
    SELECT NULL AS merge_key, s.* FROM stg s                    -- insert new version
    JOIN dim_customer d ON d.customer_id = s.customer_id AND d.is_current
    WHERE d.row_hash <> s.row_hash
) src
ON t.customer_id = src.merge_key AND t.is_current
WHEN MATCHED AND t.row_hash <> src.row_hash THEN
    UPDATE SET is_current = FALSE, effective_to = src.updated_at
WHEN NOT MATCHED THEN
    INSERT (customer_id, city, ..., effective_from, effective_to, is_current)
    VALUES (src.customer_id, src.city, ..., src.updated_at, '9999-12-31', TRUE);
```

It is compact, but the explicit multi-step version is easier to read, extend (inferred
members, stale guard, Type 1 columns) and debug, and it runs in one transaction anyway.
Tools implement the same logic for you: **dbt snapshots** (`strategy: timestamp` or
`check`), Delta Lake / Iceberg `MERGE`, Databricks `APPLY CHANGES INTO` (SCD type 2).

## 6. Edge cases and pitfalls

* **Multiple changes in one batch.** Our extract keeps only the latest version per key
  inside the window (watermark semantics), so two changes on the same day collapse into
  one. If every intermediate version matters, use CDC and apply versions in order
  (sort by `updated_at`, use `lead()` to compute each version's `effective_to`).
* **Hash collisions and delimiters.** Hash `concat_ws('||', ...)` with `coalesce` per
  column. Without a delimiter, `('ab','c')` and `('a','bc')` hash the same; without
  `coalesce`, NULLs can vanish from the concatenation.
* **Comparing with `<>` on NULLable columns.** `NULL <> 'x'` is NULL, not TRUE: changes
  from or to NULL are missed. Use `IS DISTINCT FROM` or hashes with coalesce.
* **Effective dates from load time.** Using `now()` instead of the source `updated_at`
  makes history depend on when the pipeline ran, breaks reruns and backfills, and
  misattributes facts during delays. Use business/source time.
* **Closed intervals.** `BETWEEN from AND to` with `to = next_from` matches two
  versions at the boundary instant. Use half-open intervals.
* **Time zones.** Store timestamps in UTC; convert at presentation.
* **Late-arriving changes.** A change effective in the past but arriving now. Either
  ignore for history (our STALE guard plus rebuild), or implement interval splitting
  and re-point affected facts (expensive and rarely worth it).
* **Version explosion.** Tracking a fast-changing attribute (last_login_at) as Type 2
  creates a version per login. Exclude it from the hash or move it to a fact/mini-dim.
* **Deletes.** A hard delete in the source is invisible to a watermark extract. Use
  soft deletes (`is_deleted`) in the source, CDC, or periodic full-key comparisons, and
  close the current version with an `is_deleted` flag rather than deleting rows.

## 7. Invariants you should test

`sql/checks/` encodes the SCD2 invariants checked after every load:

* exactly one current row per natural key (`scd2_one_current_row.sql`),
* versions tile the timeline: no gaps, no overlaps, non-empty intervals, only the last
  version open-ended (`scd2_no_gaps_or_overlaps.sql`, using `lead()`),
* surrogate keys unique (`dim_surrogate_keys_unique.sql`),
* every fact's customer version covers the fact's `order_ts`
  (`tests/test_star_schema.py`).

## Check yourself

1. Which SCD type would you use for (a) date of birth, (b) loyalty tier, (c) a typo fix
   in a name, (d) old vs new sales territory after a reorganisation?
2. Why must facts store the surrogate key rather than the natural key in a Type 2 model?
3. Why are half-open intervals preferable to `BETWEEN`?
4. What is the difference between Type 6 and Type 7? Which does this repo's OBT use?
5. A customer changed city twice on the same day. How many versions does this pipeline
   create, and why?
6. Why does the SCD2 routine classify rows into a work table before updating?
7. What does the STALE rule protect against, and what can it not fix?

### Answers

1. (a) Type 0, (b) Type 2, (c) Type 1, (d) Type 3.
2. The natural key is shared by all versions; only the surrogate key identifies the
   version valid when the event happened.
3. With `[from, to)` and `next.from = prev.to`, each instant falls in exactly one
   version; `BETWEEN` is inclusive on both ends and matches two versions at the
   boundary.
4. Type 6 stores current-value columns on every row (overwritten on change); Type 7
   keeps a durable key on the fact and joins to a current view. The OBT uses Type 7
   (join through `customer_id` to the current row).
5. One new version: the watermark extract sees only the latest state at the end of the
   window. CDC would be needed to capture both.
6. Later statements change the current rows (expire/insert). Freezing the decision first
   keeps each customer's action consistent and makes the routine idempotent.
7. It stops an older change (replayed or out of order) from overwriting newer current
   state. It cannot insert a missed change into the middle of history; that needs a
   rebuild or interval splitting.
