CREATE OR REPLACE TABLE staging.stg_orders AS
SELECT
    trim(order_id)                                      AS order_id,
    nullif(trim(customer_id), '')                       AS customer_id,  -- NULL = guest
    upper(trim(store_id))                               AS store_id,
    order_ts,
    upper(trim(order_status))                           AS order_status,
    upper(trim(payment_method))                         AS payment_method,
    created_at,
    updated_at,
    _run_id
FROM staging.raw_orders
QUALIFY row_number() OVER (PARTITION BY trim(order_id) ORDER BY updated_at DESC) = 1;
