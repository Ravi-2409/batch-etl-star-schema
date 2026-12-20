# 03 - Dimensional Modeling: Grain, Facts, Dimensions and Keys

> Goal: design a star schema from scratch and defend every choice. This doc walks
> through the `fact_sales` star in `sql/ddl/003_dw_tables.sql` as the running example.

## 1. Facts and dimensions in one minute

A **fact** is a measurement of a business event: 2 tents sold for 398.00 with a 39.80
discount. A **dimension** is the context of that event: *when* (date), *who*
(customer), *what* (product), *where* (store). Facts are numeric and many; dimensions
are descriptive and comparatively few.

```
 "On 2026-01-03 at the Seattle store, customer C00042 (GOLD, Seattle)
  bought 2 x Northpeak Tent at 199.00 with 39.80 discount."

   when ---> dim_date       who ---> dim_customer
   where --> dim_store      what --> dim_product
   how much: quantity=2, gross=398.00, discount=39.80, net=358.20  (facts)
```

## 2. Grain: the most important decision

The **grain** states exactly what one row in the fact table represents. Declare it
*before* choosing columns. Ours, from the DDL comment:

> `dw.fact_sales` - GRAIN: one row per order line (`order_id` + `line_number`).

Why order line and not order? Because the most atomic grain available answers every
question: product-level questions need lines; order-level questions can always be
answered by aggregating lines (`count(DISTINCT order_id)`). The reverse is impossible:
you cannot recover lines from order totals.

**Rules of grain**

* Prefer the **lowest (atomic) grain** the source provides. Aggregate later.
* **Every fact and dimension must be true at that grain.** An order-level shipping fee
  does not belong on a line-level row unless you *allocate* it to lines (e.g. by line
  value); otherwise summing it over lines multiplies it by the number of lines.
* **Never mix grains in one table.** Daily totals and individual transactions in the
  same table guarantee double counting.
* **Test it.** `sql/checks/fact_grain_unique.sql` asserts there is exactly one row per
  `(order_id, line_number)` after every load.

Grain mistakes are the number one cause of wrong numbers in warehouses: a join at the
wrong grain silently fans out rows (one order joined to its 3 lines makes order-level
values appear 3 times).

## 3. Kinds of fact tables

| Type | One row per | Updated? | Example |
|---|---|---|---|
| Transaction | Event | Rarely | `fact_sales` (order line) |
| Periodic snapshot | Entity per period | No, appended | Daily inventory per SKU/store |
| Accumulating snapshot | Process instance | Yes, as milestones happen | Order lifecycle |
| Factless | Event with no measure | No | Promotion coverage, attendance |

**Transaction facts** record discrete events at the moment they happen. Sparse (a row
only when something happens), usually insert-only. Our fact is one, with one twist:
returns update `order_status` on existing rows (see [doc 06](06-idempotency-backfills-late-data.md)
for the trade-off versus modeling returns as their own negative transactions).

**Periodic snapshot facts** record the state at regular intervals: inventory on hand per
product per store per day, account balance per month. Dense (a row for every entity
every period, even if nothing changed). They are the natural home of semi-additive
measures.

**Accumulating snapshot facts** have one row per instance of a process with a known
start and end, updated as milestones are reached:

```
 order_id | placed_date | paid_date | shipped_date | delivered_date | days_to_ship
 O001     | 20260103    | 20260103  | 20260105     | 20260108       | 2
 O002     | 20260103    | 20260104  | NULL         | NULL           | NULL  (open)
```

Multiple date foreign keys to the same `dim_date` - a **role-playing dimension**.

**Factless facts** record that something happened (or could happen) with no numeric
measure: which products were on promotion in which stores each day. Counting rows is
the measure. Pairing a factless "coverage" table with the sales fact answers "what was
on promotion but did not sell?".

## 4. Additivity of measures

| Measure type | Sum across all dims? | Examples |
|---|---|---|
| Additive | Yes | quantity, gross, net |
| Semi-additive | Not across time | inventory on hand, balance |
| Non-additive | No | unit price, ratios, % margin, distinct counts |

* **Additive**: `quantity`, `gross_amount`, `discount_amount`, `net_amount` in
  `fact_sales`. Summing over any dimension is meaningful.
* **Semi-additive**: inventory on hand is additive across stores and products, but
  summing Monday's and Tuesday's stock is meaningless. Use average, first or last over
  time (`last_value(...)`, or the value on the period-end date).
* **Non-additive**: `unit_price` - never sum it; compute
  `sum(gross_amount) / sum(quantity)` for an average price. Percentages and ratios:
  store the numerator and denominator as additive facts and divide at query time.
* **Distinct counts are non-additive** too. `mart.agg_daily_sales.order_count` is a
  distinct count per day/store/category. Summing it across categories overcounts orders
  that contain items from several categories. The DDL comments this explicitly.

## 5. Dimensions

A dimension table has a surrogate key, the natural key, and many descriptive
attributes used for filtering, grouping and labeling. Good dimensions are **wide and
verbose**: `store_type = 'PHYSICAL'` rather than a code `'P'`; decoded flags such as
`is_weekend` in `dim_date`.

### Special kinds of dimensions

* **Conformed dimension** - shared across facts with the same meaning (see doc 02).
* **Date dimension** - generated, not extracted. `sql/ddl/004_dim_date.sql` uses
  `generate_series` to create one row per day with year, quarter, month name, ISO week,
  weekend and holiday flags. Analysts can group by `is_weekend` without date functions,
  and fiscal calendars or holidays live in one place.
* **Role-playing dimension** - the same physical dimension used in several roles: order
  date, ship date, delivery date all join to `dim_date` (via views or aliases).
* **Degenerate dimension** - a dimension key with no dimension table: `order_id` and
  `line_number` in `fact_sales`. They identify the transaction and allow grouping lines
  into orders, but all order-level attributes already live in other dimensions.
* **Junk dimension** - a small table combining low-cardinality flags and codes (payment
  method, is_gift, channel) into one dimension instead of many tiny ones or fact
  columns. Our `payment_method` sits on the fact as a simple attribute; with more flags
  you would build `dim_order_profile`.
* **Outrigger** - a dimension referenced by another dimension (customer -> first
  purchase date). Use sparingly; it snowflakes the model.
* **Mini-dimension** - fast-changing attributes split out of a huge dimension (customer
  age band, income band) to avoid exploding SCD2 versions.
* **Bridge table** - resolves many-to-many relationships (an account with several
  owners, a patient with several diagnoses) with optional weighting factors.

## 6. Surrogate keys vs natural keys

* **Natural (business) key**: the identifier from the source - `customer_id = 'C00042'`.
* **Surrogate key**: a meaningless integer generated by the warehouse -
  `customer_sk = 317`.

Why the warehouse needs surrogate keys:

1. **History.** With SCD2, customer C00042 has several rows (one per version). The
   natural key is no longer unique; `customer_sk` is. The fact row stores the SK of the
   version valid at order time - that is how history is attached to facts.
2. **Source independence.** Two source systems may reuse the same id for different
   customers, or change their key format. SKs isolate the warehouse.
3. **Special members.** `-1` = Unknown/guest; inferred members get real SKs before their
   details arrive. A natural key cannot express "not applicable" cleanly.
4. **Performance.** Integer joins are smaller and faster than long string joins, and
   compress well.

How SKs are generated here: `max(sk) + row_number() OVER (ORDER BY natural_key)`
inside the load SQL (`sql/dw/dim_customer_scd2.sql`, step 4). This is deterministic for
a single writer, which our tests rely on to prove a rebuild equals an incremental load.
Alternatives:

| Method | Pros | Cons |
|---|---|---|
| Sequence / IDENTITY | Simple, compact | Non-deterministic under parallelism |
| max + row_number | Deterministic | Needs a single writer |
| Hash of NK (+version) | Parallel, no lookup | Wider, collision risk is tiny |

Data Vault and many lakehouse teams use hash keys (`md5(natural_key)`) so different
pipelines can compute the same key independently.

**Smart keys** (keys with meaning) are generally discouraged, with one accepted
exception: `date_key = 20260103` (yyyymmdd). It is readable, sorts correctly and is
stable, because a calendar date never changes.

## 7. Unknown, not-applicable and inferred members

A fact foreign key should never be NULL: NULLs drop out of inner joins and silently
lose revenue in reports. Instead:

* **Unknown member (SK -1)**: inserted once by `003_dw_tables.sql`. Guest checkouts
  (`customer_id` NULL) and unresolvable keys map to -1 via
  `coalesce(..., -1)` in `sql/dw/fact_sales.sql`.
* **Inferred member**: the order references customer C00512, but the CRM sync has not
  delivered C00512 yet. `sql/dw/inferred_members.sql` inserts a placeholder row with a
  *new real SK*, attributes `'Unknown'`, `is_inferred = TRUE`. When the customer
  arrives, the SCD2 load updates that same row in place, so facts loaded earlier
  automatically show the right attributes. Details in [doc 06](06-idempotency-backfills-late-data.md).

## 8. Putting it together: the design of this repo

```
 Business process : retail sales
 Grain            : one row per order line
 Dimensions       : date (generated), customer (SCD2), product (SCD1), store (SCD1)
 Degenerate dims  : order_id, line_number
 Facts            : quantity, gross_amount, discount_amount, net_amount (additive)
                    unit_price (non-additive, kept for analysis)
 Status attribute : order_status (COMPLETED / RETURNED)
```

Why `customer_sk` is resolved **as of `order_ts`**: so a sale made while the customer
was BRONZE in Seattle stays attributed to BRONZE/Seattle even after they become GOLD in
Denver. The lookup is a range join on `effective_from <= order_ts < effective_to`.

Why `date_key` comes from `order_ts` and not the load date: a late-arriving order (till
synced the next morning) must count towards the day it happened.

## 9. Common pitfalls

* Declaring the grain after designing the columns, then discovering half the columns
  are at another grain.
* Storing order-level amounts (shipping fee, order total) on line-level rows.
* Summing non-additive measures (unit price, distinct counts, percentages).
* Using natural keys as fact foreign keys in a model that needs history.
* NULL foreign keys instead of Unknown members.
* Building a "fact" table with mostly text columns - usually a dimension in disguise.
* Too many tiny dimensions instead of a junk dimension.

## 10. Best practices

* Write the grain as a comment in the DDL and as a uniqueness test.
* Keep measures additive; store numerators and denominators, compute ratios at query
  time.
* Make dimension attributes human-readable; decode codes in the dimension.
* Generate `dim_date`; never derive calendar attributes ad hoc in every query.
* Keep the bus matrix in the repo docs as the model grows.

## Check yourself

1. Why is order line a better grain than order for `fact_sales`?
2. Classify: quantity, unit price, account balance, count of distinct customers.
3. What is a degenerate dimension? Give the example from this repo.
4. When would you build an accumulating snapshot instead of a transaction fact?
5. Give three reasons for surrogate keys.
6. Why is `date_key = 20260103` an acceptable "smart key"?
7. What goes wrong if a guest order has `customer_sk = NULL` in the fact table?
8. A shipping fee is charged per order. How do you put it into a line-grain fact?

### Answers

1. It is the atomic grain: it answers product-level questions and can be aggregated to
   orders, while an order grain cannot be broken back down into lines.
2. Additive; non-additive; semi-additive (not across time); non-additive.
3. A transaction identifier stored on the fact with no dimension table behind it:
   `order_id` and `line_number`.
4. When the business process has a defined lifecycle with milestones (order placed,
   paid, shipped, delivered) and users ask about durations and pipeline status.
5. Supporting SCD2 history, isolation from source key changes/collisions, special
   members (unknown/inferred), and compact fast joins.
6. Dates never change meaning, the key is stable, readable, and sorts chronologically.
7. Inner joins to `dim_customer` drop the row, so revenue silently disappears from
   customer-based reports. Use the Unknown member (-1) instead.
8. Either keep it in an order-grain fact (`fact_order_header`) or allocate it to lines
   (e.g. proportional to line net amount) so that summing lines reproduces the fee
   exactly once.
