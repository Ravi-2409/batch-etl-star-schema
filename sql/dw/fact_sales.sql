-- =====================================================================================
-- fact_sales: one row per order line. Idempotent "delete-insert by business key".
-- =====================================================================================
-- Step 1. Assemble the batch at the fact grain and resolve surrogate keys.
--   * date_key comes from order_ts (EVENT time), not from the load date, so a late order
--     lands in the right day.
--   * customer_sk is the dimension version VALID AT order_ts (point-in-time lookup).
--     DuckDB/Snowflake also offer ASOF JOIN for this; the range join below is portable.
--   * missing/guest keys map to the Unknown member (-1), never to NULL.
CREATE OR REPLACE TABLE staging.wrk_fact_sales AS
WITH lines AS (
    SELECT i.order_id, i.line_number, o.customer_id, o.store_id, o.order_ts,
           o.order_status, o.payment_method, i.product_id, i.quantity, i.unit_price,
           i.discount_amount, greatest(o.updated_at, i.updated_at) AS source_updated_at
    FROM staging.stg_order_items AS i
    JOIN staging.stg_orders AS o ON o.order_id = i.order_id
),
resolved AS (
    SELECT l.*,
           c.customer_sk  AS pit_customer_sk,
           c1.customer_sk AS first_customer_sk
    FROM lines AS l
    LEFT JOIN dw.dim_customer AS c
           ON c.customer_id = l.customer_id
          AND l.order_ts >= c.effective_from AND l.order_ts < c.effective_to
    -- fallback: order placed before the first version's effective_from (clock skew)
    LEFT JOIN dw.dim_customer AS c1
           ON c1.customer_id = l.customer_id AND c1.version = 1
)
SELECT
    r.order_id,
    r.line_number,
    CAST(strftime(r.order_ts, '%Y%m%d') AS INTEGER)               AS date_key,
    coalesce(r.pit_customer_sk, r.first_customer_sk, -1)          AS customer_sk,
    coalesce(p.product_sk, -1)                                    AS product_sk,
    coalesce(st.store_sk, -1)                                     AS store_sk,
    r.order_ts,
    r.order_status,
    r.payment_method,
    r.quantity,
    r.unit_price,
    CAST(r.quantity * r.unit_price AS DECIMAL(12,2))              AS gross_amount,
    CAST(r.discount_amount AS DECIMAL(12,2))                      AS discount_amount,
    CAST(r.quantity * r.unit_price - r.discount_amount AS DECIMAL(12,2)) AS net_amount,
    r.source_updated_at,
    $run_id::BIGINT                                               AS _run_id
FROM resolved AS r
LEFT JOIN dw.dim_product AS p ON p.product_id = r.product_id
LEFT JOIN dw.dim_store   AS st ON st.store_id = r.store_id
-- replay guard: never overwrite a fact row with an OLDER version of the source data
WHERE NOT EXISTS (
    SELECT 1 FROM dw.fact_sales AS f
    WHERE f.order_id = r.order_id AND f.line_number = r.line_number
      AND f.source_updated_at > r.source_updated_at
);

-- Step 2. Dates touched by this run (for the incremental mart refresh). Computed BEFORE
-- the delete so that a line moving between days would refresh both days.
CREATE OR REPLACE TABLE staging.wrk_affected_dates AS
SELECT date_key FROM staging.wrk_fact_sales
UNION
SELECT f.date_key
FROM dw.fact_sales AS f
JOIN staging.stg_orders AS o ON o.order_id = f.order_id;

-- Step 3. Delete-insert by business key: running this twice yields the same table.
DELETE FROM dw.fact_sales AS f
USING staging.wrk_fact_sales AS w
WHERE f.order_id = w.order_id AND f.line_number = w.line_number;

INSERT INTO dw.fact_sales
SELECT order_id, line_number, date_key, customer_sk, product_sk, store_sk, order_ts,
       order_status, payment_method, quantity, unit_price, gross_amount, discount_amount,
       net_amount, source_updated_at, _run_id
FROM staging.wrk_fact_sales
ORDER BY date_key, order_id, line_number;

-- Step 4. Header-only changes (e.g. an order RETURNED days later arrives without its
-- lines): update the status on the existing fact rows.
UPDATE dw.fact_sales AS f
SET order_status = o.order_status, source_updated_at = o.updated_at, _run_id = $run_id
FROM staging.stg_orders AS o
WHERE f.order_id = o.order_id
  AND f.order_status IS DISTINCT FROM o.order_status
  AND o.updated_at > f.source_updated_at;
