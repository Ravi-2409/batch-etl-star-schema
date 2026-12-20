# 01 - OLTP vs OLAP, Normalization and Denormalization

> Goal: understand why companies keep two very different kinds of databases, and why
> the warehouse in this repo deliberately "breaks" the normalization rules you learned
> for application databases.

## 1. Two workloads, two designs

Every company that sells something runs at least two kinds of data workloads.

**OLTP - Online Transaction Processing.** The system that runs the business: the
checkout, the order service, the CRM. In our scenario, the till in the Seattle store
inserts an order and its lines; the web store updates a customer's address.

**OLAP - Online Analytical Processing.** The system that *analyses* the business:
"net sales by region and category for the last 8 weeks, compared with last year".

They look similar (both are "databases that speak SQL") but they are optimised for
opposite access patterns:

| Property | OLTP | OLAP |
|---|---|---|
| Typical query | Read/write one order | Scan millions of lines |
| Rows touched | 1 to 100 | Millions to billions |
| Columns touched | Most columns of a row | A few columns of many rows |
| Writes | Many small, concurrent | Few large batch loads |
| Latency target | Milliseconds | Seconds to minutes |
| Schema | Normalized (3NF) | Denormalized (star, OBT) |
| History | Current state only | Full history |
| Storage layout | Row-oriented | Column-oriented |
| Examples | Postgres, MySQL, Oracle | Snowflake, BigQuery, DuckDB |

```
  OLTP: "give me order O0001234"          OLAP: "sum net_amount by region, month"

  +----+------+-----+------+              +----+------+-----+------+
  | id | cust | ... | net  |  <- 1 row    | id | cust | ... | net  |
  +----+------+-----+------+              +----+------+-----+------+
  |####|######|#####|######|              |    |      |     |######|
  +----+------+-----+------+              |    |      |     |######|  <- 1 column,
                                          |    |      |     |######|     all rows
                                          +----+------+-----+------+
```

### Why not run analytics on the OLTP database?

1. **Contention.** A 30-second aggregation over the order table competes for CPU, memory
   and I/O with the checkout. Long-running reads can also hold back vacuum or block
   writes, depending on the engine and isolation level. Analysts can slow down sales.
2. **Wrong physical layout.** Row stores read whole rows from disk even when you need
   one column (see [doc 08](08-columnar-storage-and-performance.md)).
3. **No history.** The OLTP `customers` row says the customer lives in Denver *now*.
   It cannot tell you where they lived when they bought a tent three months ago.
4. **Many sources.** Real analytics joins the order system with marketing, inventory
   and finance systems. No single OLTP database holds all of it.
5. **Hard-to-use schemas.** A normalized model with 300 tables is correct for writes and
   miserable for analysts.

That is why we copy data out of the OLTP into a warehouse with a batch pipeline (this
repo) or a streaming pipeline.

In this repo the OLTP is simulated by `src/retail_dw/generator.py`. It produces five
tables (`customers`, `products`, `stores`, `orders`, `order_items`) that look exactly
like an order-entry schema: narrow, normalized, keyed by business ids, with
`created_at`/`updated_at` audit columns.

## 2. Normalization: the OLTP way

Normalization is a set of rules for removing redundancy so that every fact is stored
once. You will hear about "normal forms":

* **1NF** - every column holds an atomic value; no repeating groups. An order with
  columns `item1, item2, item3` violates 1NF; the fix is a separate `order_items` table.
* **2NF** - 1NF and every non-key column depends on the *whole* key. In
  `order_items(order_id, line_number, order_ts, quantity)` the key is
  `(order_id, line_number)`, but `order_ts` depends only on `order_id` (part of the key),
  so it moves to `orders`.
* **3NF** - 2NF and no non-key column depends on another non-key column (no transitive
  dependency). In `order_items(order_id, line_number, product_id, product_name)`,
  `product_name` depends on `product_id`, which is itself a non-key column, so it moves
  to `products`. Likewise, if `customers` stores `state` and `region`, and region is
  determined by state, region belongs in a `states` table.
* **BCNF, 4NF, 5NF** - stricter forms that matter for unusual dependency structures;
  most OLTP schemas aim for 3NF/BCNF.

The source schema in this repo is (almost) 3NF:

```
 customers(customer_id PK, first_name, last_name, email, city, state, country, tier)
 products (product_id PK, product_name, category, brand, list_price)
 stores   (store_id PK, store_name, store_type, city, state, region, opened_date)
 orders   (order_id PK, customer_id FK, store_id FK, order_ts, status, payment)
 order_items(order_id FK, line_number, product_id FK, quantity, unit_price, discount)
             PK = (order_id, line_number)
```

(`stores.region` is technically a transitive dependency on `state`; real schemas are
rarely perfectly normalized.)

### Why normalization is right for OLTP

* **No update anomalies.** Change a product name in one row, not in every order line.
* **Small writes.** Inserting an order line writes a few integers and ids.
* **Integrity.** Foreign keys and unique constraints are enforced by the database.
* **Concurrency.** Narrow rows and small transactions mean less locking.

### Why it hurts analytics

To answer "net sales by product category and customer state" on the OLTP schema you
join four tables. With a deeper schema (`categories`, `brands`, `addresses`,
`states`, `regions` ...) it becomes 8-12 joins. Each join costs CPU and memory, and each
is a chance for an analyst to write a fan-out bug (joining at the wrong grain and
double-counting).

## 3. Denormalization: the OLAP way

Denormalization deliberately stores redundant data to make reads simpler and faster.
A dimension table like `dw.dim_product` holds `product_name`, `category` and `brand` in
one row, even though a fully normalized model would usually keep categories and brands
(with their own attributes such as category manager or brand owner) in their own
tables. A One Big
Table (`mart.obt_sales`) goes further and stores every attribute on every fact row.

```
 3NF (OLTP)                                  Star (OLAP)

 order_items -> orders -> customers           fact_sales -> dim_customer
            \          \-> stores                      \-> dim_store
             \-> products -> categories                 \-> dim_product
                         \-> brands                      \-> dim_date
 (chains of joins, many tables)               (one hop from fact to each dimension)
```

Why this is acceptable in a warehouse:

* **Data is written by one controlled process** (the pipeline), not by thousands of
  concurrent users, so update anomalies are managed by code, not by the schema.
* **Storage is cheap** and columnar compression makes repeated values (the string
  "Footwear" on 50 million rows) almost free: dictionary + run-length encoding.
* **Reads dominate.** A table is loaded once a day and queried thousands of times.

### The spectrum

```
 more normalized                                             more denormalized
 <------------------------------------------------------------------------------>
 3NF OLTP     Data Vault     Inmon EDW (3NF)    Snowflake schema   Star   OBT
```

* **Snowflake schema**: a star whose dimensions are themselves normalized
  (`dim_product -> dim_category`). Saves a little storage, costs joins. Usually not
  worth it in a columnar warehouse.
* **Star schema**: facts + denormalized dimensions. The sweet spot for BI tools.
* **OBT**: everything flattened into one table. Fastest and simplest to query, but
  every dimension change means rewriting fact rows (see
  [doc 02](02-warehouse-methodologies.md)).

## 4. History: the second big difference

The OLTP stores the *current state*. When customer C00042 moves from Seattle to Denver,
the row is updated in place. For analytics we often need *what was true at the time*:
sales by the customer's city **at order time**. A warehouse therefore keeps history
explicitly, most commonly with Slowly Changing Dimensions (SCD Type 2): a new row
version per change with `effective_from` / `effective_to`. That is
`dw.dim_customer` in this repo, explained in
[doc 04](04-slowly-changing-dimensions.md).

## 5. Worked example: the same question on both models

Question: *net sales by customer state for January, using the state the customer lived
in when they ordered*.

On the OLTP you cannot answer it: the state has been overwritten. You could answer "by
current state":

```sql
SELECT c.state, sum(i.quantity * i.unit_price - i.discount_amount) AS net
FROM order_items i
JOIN orders o    ON o.order_id = i.order_id
JOIN customers c ON c.customer_id = o.customer_id
WHERE o.order_ts >= '2026-01-01' AND o.order_ts < '2026-02-01'
GROUP BY c.state;
```

On the star schema, the fact row already points at the customer *version* that was valid
at order time, so the historical answer is a simple join:

```sql
SELECT c.state, sum(f.net_amount) AS net
FROM dw.fact_sales f
JOIN dw.dim_customer c ON c.customer_sk = f.customer_sk   -- version at order time
JOIN dw.dim_date d     ON d.date_key = f.date_key
WHERE d.year_month = '2026-01'
GROUP BY c.state;
```

And `sql/analysis/customer_tier_at_order_vs_now.sql` shows both answers side by side.

## 6. HTAP and the blurring line

Modern systems blur the boundary: HTAP databases (for example TiDB, SingleStore,
AlloyDB's columnar engine) keep a row store for transactions and a column store for
analytics in one product, and Postgres extensions add columnar storage. They reduce
the need for a separate pipeline for simple operational analytics, but most companies
still build a warehouse/lakehouse because of *multiple sources*, *history* and
*governed, modeled data*. Knowing why the separation exists lets you argue when HTAP is
enough.

## 7. Common pitfalls

* **Querying the production primary for reports.** Use a read replica at minimum, and
  ideally a warehouse.
* **Copying the OLTP schema 1:1 into the warehouse and calling it done.** You get the
  same join pain and no history. Staging copies are fine as a layer, not as the model.
* **Over-normalizing the warehouse (snowflaking every dimension).** Extra joins, no
  real benefit in columnar engines.
* **Over-denormalizing too early (OBT for everything).** Changing a dimension attribute
  then means rewriting billions of fact rows; conformed reporting across subject areas
  becomes hard.
* **Forgetting history.** If the business will ever ask "as of then", design for SCD2
  from the start; history you did not capture cannot be recovered later.

## 8. Best practices

* Extract from a replica or via CDC, never with heavy queries on the primary.
* Keep a raw/staging copy that mirrors the source (cheap to keep, invaluable for
  debugging and replay).
* Model the presentation layer as stars for BI and add OBTs/aggregates where specific
  consumers need speed or simplicity.
* Decide, per attribute, whether history matters (SCD type per column).

## Check yourself

1. Name three reasons not to run analytical queries on the OLTP primary database.
2. In `order_items(order_id, line_number, order_ts, product_id, product_name)`, which
   normal forms are violated and why?
3. Why is storing "Footwear" on millions of rows cheap in a columnar warehouse?
4. What is the difference between a star schema and a snowflake schema?
5. Which question in this repo can the OLTP not answer at all, and which table makes it
   answerable?
6. When could an HTAP database replace a separate warehouse, and when not?

### Answers

1. Resource contention with transactional traffic (and possible lock/vacuum
   interference), row-oriented layout that is inefficient for scans, no history, data
   spread over many systems, and schemas that are hard for analysts to use.
2. 2NF is violated by `order_ts`: it depends on `order_id`, only part of the composite
   key `(order_id, line_number)`, so it belongs in `orders`. 3NF is violated by
   `product_name`: it depends on `product_id`, a non-key column (a transitive
   dependency), so it belongs in `products`.
3. Columnar formats compress each column separately; low-cardinality strings use
   dictionary encoding (store "Footwear" once, then small integer codes) and run-length
   encoding when values repeat consecutively.
4. In a star, dimensions are denormalized single tables one join away from the fact. In
   a snowflake, dimensions are normalized into sub-tables (product -> category), adding
   joins.
5. "Sales by the customer's state/tier at the time of the order". The OLTP overwrote
   the old values; `dw.dim_customer` (SCD2) keeps every version and `fact_sales` points
   at the version valid at order time.
6. When analytics is simple, operational, mostly on one application's data and current
   state. Not when you need many sources integrated, long history, conformed business
   definitions and heavy, unpredictable analytical workloads isolated from production.
