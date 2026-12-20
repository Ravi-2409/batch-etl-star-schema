-- order_items is append-only at the source, so the extract can contain exact duplicates
-- (e.g. a retried insert). Dedupe on the line's business key, keep the latest.
CREATE OR REPLACE TABLE staging.stg_order_items AS
SELECT
    trim(order_id)                                      AS order_id,
    line_number,
    nullif(trim(product_id), '')                        AS product_id,
    quantity,
    unit_price,
    coalesce(discount_amount, 0)                        AS discount_amount,
    created_at,
    updated_at,
    _run_id
FROM staging.raw_order_items
QUALIFY row_number() OVER (
    PARTITION BY trim(order_id), line_number ORDER BY updated_at DESC
) = 1;
