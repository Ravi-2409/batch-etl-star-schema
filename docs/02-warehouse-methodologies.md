# 02 - Warehouse Methodologies: Kimball, Inmon, Data Vault and OBT

> Goal: be able to explain the four main ways to organise an analytical data platform,
> when each wins, and how they combine in a modern lakehouse. This repo implements
> Kimball (plus an OBT mart), but interviewers love to ask "why not Data Vault?".

## 1. The problem every methodology solves

You have many source systems (orders, CRM, inventory, marketing), each with its own
keys, formats and definitions of "customer" and "revenue". You need:

1. **Integration** - one consistent view across sources.
2. **History** - what was true at any point in time.
3. **Usability** - analysts and BI tools can query it correctly and fast.
4. **Agility** - new sources and changing requirements without rebuilding everything.
5. **Auditability** - you can trace any number back to source records.

No single structure maximises all five. The methodologies differ mostly in *which
layer* optimises for which goal.

## 2. Kimball: bottom-up dimensional modeling

Ralph Kimball's approach (The Data Warehouse Toolkit) builds the warehouse as a set of
**star schemas** (one per business process: sales, inventory, returns, ...) connected
by **conformed dimensions** - shared dimensions such as `dim_date`, `dim_customer`,
`dim_product` that mean the same thing in every star.

```
            dim_date   dim_product   dim_store   dim_customer   dim_promotion
               |            |            |            |              |
 fact_sales    X            X            X            X              X
 fact_inventory X           X            X
 fact_returns  X            X            X            X
```

That grid is the **enterprise bus matrix**: rows are business processes (facts), columns
are conformed dimensions. It is Kimball's planning tool: you deliver one process at a
time (bottom-up) yet stay integrated because the dimensions are shared.

**The four-step design process**

1. Select the business process (retail sales).
2. Declare the grain (one row per order line) - see [doc 03](03-dimensional-modeling.md).
3. Identify the dimensions (date, customer, product, store).
4. Identify the facts (quantity, gross, discount, net).

**Strengths**: intuitive for business users, fast for BI, delivers value early, very
well documented patterns (SCDs, junk dimensions, bridge tables...).
**Weaknesses**: the model is shaped by today's questions; integrating a new source that
disagrees about "customer" can force redesigns; history handling lives in each dimension.

**This repo is Kimball**: `sql/ddl/003_dw_tables.sql` defines a sales star with
conformed-ready dimensions and a generated date dimension.

## 3. Inmon: top-down Corporate Information Factory

Bill Inmon defined the data warehouse as "a subject-oriented, integrated, time-variant,
non-volatile collection of data in support of management's decisions". His architecture
builds a **normalized (3NF) enterprise data warehouse (EDW)** first, integrating all
sources into one consistent model, and then derives **data marts** (often dimensional)
for departments.

```
 sources --> staging --> EDW (3NF, integrated, historical) --> marts (stars) --> BI
```

**Strengths**: a single integrated source of truth; flexible because the EDW is not
shaped around specific reports; good for large enterprises with many overlapping sources.
**Weaknesses**: large upfront modeling effort, slow time to first value, 3NF is hard to
query directly so you still build marts.

**Kimball vs Inmon in one sentence**: Kimball integrates through conformed dimensions
and goes straight to stars; Inmon integrates in a normalized EDW first and builds stars
downstream.

## 4. Data Vault 2.0: built for change and auditability

Data Vault (Dan Linstedt) models the integration layer with three table types:

* **Hubs** - one row per unique business key (`hub_customer(customer_hk, customer_id,
  load_ts, record_source)`).
* **Links** - relationships between hubs (`link_order_customer(order_hk, customer_hk)`).
* **Satellites** - descriptive attributes and their history, hanging off a hub or link
  (`sat_customer_details(customer_hk, load_ts, hash_diff, city, tier, ...)`).

```
  hub_customer ----- link_order_customer ----- hub_order
       |                                          |
  sat_customer_crm                          sat_order_details
  sat_customer_web
```

Key ideas:

* **Insert-only.** Nothing is updated; every change is a new satellite row. Perfect
  audit trail and easy parallel loading.
* **Hash keys** (`md5(business key)`) instead of sequences, so hubs, links and
  satellites can be loaded in parallel without lookups.
* **Hash diff** columns (hash of all attributes) to detect change - the same trick this
  repo uses as `row_hash` in `dim_customer`.
* **Raw vault vs business vault**: raw vault stores source data as-is; business rules
  live in a separate layer.
* Consumers never query the vault directly: you build **information marts** (stars or
  OBTs) on top, often as views.

**Strengths**: absorbs new sources and schema changes without redesign, fully auditable,
highly parallel loads, good for regulated industries and many-source enterprises.
**Weaknesses**: many tables and joins, needs automation tooling (dbtvault/AutomateDV,
WhereScape), and you still need a dimensional layer for consumption. Overkill for a
single-source analytics project like this one.

## 5. One Big Table (OBT)

An OBT is a single wide denormalized table at the fact grain with all dimension
attributes flattened in: `mart.obt_sales` in this repo (`sql/mart/obt_sales.sql`).

**Strengths**: no joins for consumers, great for columnar engines (unused columns cost
nothing to read), simple for BI tools, ML feature extraction and ad-hoc analysis.
**Weaknesses**:

* Every dimension change requires rewriting fact rows (or accepting staleness).
* Grain mixing is tempting and dangerous (adding order-level columns to a line-level OBT
  invites double counting when someone sums them).
* Duplicated logic if many OBTs are built independently from raw data.

**Modern practice**: build the star as the governed core, then publish OBTs *from* the
star for specific consumers. That is exactly what this repo does: the OBT is a full
refresh derived from `fact_sales` + dimensions, so its logic lives in one place.

## 6. Comparison table

| Aspect | Kimball | Inmon | Data Vault |
|---|---|---|---|
| Core model | Star schemas | 3NF EDW | Hubs/links/sats |
| Direction | Bottom-up | Top-down | Integration layer |
| Time to value | Fast | Slow | Medium |
| Change tolerance | Medium | Medium | High |
| Query-friendly | Yes | No (needs marts) | No (needs marts) |
| Auditability | Medium | High | Very high |
| Best for | BI, focused teams | Large enterprises | Many sources, regulation |

OBT is less a methodology than a *serving pattern*: simplest to query, hardest to
maintain as the single source of truth.

## 7. How they map to a modern lakehouse (medallion)

Lakehouse teams often describe layers as **bronze / silver / gold**:

```
 bronze (raw, as ingested) -> silver (cleaned, conformed) -> gold (business-ready)
```

The methodologies slot into these layers:

| Layer | This repo | Common choices |
|---|---|---|
| Bronze | `staging.raw_*` | Raw files, CDC logs |
| Silver | `staging.stg_*` + `dw.dim_*` | 3NF, Data Vault, cleaned |
| Gold | `dw.fact_*`, `mart.*` | Stars, OBTs, aggregates |

A typical large company might use Data Vault in silver (absorbing dozens of sources),
Kimball stars in gold (for BI), and OBTs for ML features and dashboards. These are
complementary, not rival religions.

## 8. Choosing: a decision guide

* **One or few sources, BI is the main consumer, small team** -> Kimball stars,
  optionally OBTs on top. (This repo.)
* **Dozens of sources, frequent source changes, strict audit requirements** -> Data
  Vault integration layer + Kimball marts.
* **Enterprise-wide single version of truth mandated, strong central data team** ->
  Inmon-style integrated layer + marts.
* **One consumer needing speed and simplicity (dashboard, ML feature table)** -> OBT
  derived from a governed model.

## 9. Pitfalls

* **Calling any denormalized table a "Kimball model".** Kimball requires a declared
  grain, conformed dimensions and correct fact additivity.
* **Data Vault without automation.** Hand-writing hundreds of hubs/links/satellites is
  error-prone.
* **OBT as the only layer.** Every new question means a new wide table built from raw
  data with copy-pasted logic; numbers stop matching across dashboards.
* **Non-conformed dimensions.** Two "customer" dimensions with different keys make
  cross-process analysis (sales vs returns per customer) impossible.

## Check yourself

1. What is a conformed dimension and why is it central to Kimball?
2. What are the three Data Vault table types and what does each store?
3. Why does Data Vault use hash keys rather than sequence-generated surrogate keys?
4. Give one situation where Inmon's approach is preferable to Kimball's.
5. What two risks come with an OBT, and how does this repo reduce them?
6. Map `staging.raw_*`, `dw.dim_customer` and `mart.obt_sales` to medallion layers.

### Answers

1. A dimension shared with identical keys, attributes and meaning by multiple fact
   tables (business processes). It lets you combine processes (drill across) and is the
   integration mechanism of the bottom-up bus architecture.
2. Hubs: unique business keys. Links: relationships between business keys (and
   transactions). Satellites: descriptive attributes with their history over time.
3. Hash keys are computed deterministically from the business key, so every table can
   be loaded in parallel without looking up a sequence value in another table; the same
   key is generated in any environment or system.
4. A large enterprise with many overlapping sources and a mandate for one integrated,
   normalized source of truth reused by many marts and applications.
5. Dimension changes force fact rewrites (or staleness), and mixed-grain/duplicated
   logic. Here the OBT is derived from the star (logic in one place) and is fully
   rebuilt each run so it is never stale relative to the star.
6. Bronze, silver, gold respectively.
