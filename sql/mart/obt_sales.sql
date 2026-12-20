-- One Big Table (OBT): the star pre-joined into a single wide, denormalised table.
-- Full refresh with CREATE OR REPLACE: simple and idempotent; fine while it is small.
-- Shows BOTH the customer attributes valid at order time (Type 2 history) and the
-- customer's current attributes (the "Type 6 / hybrid" pattern in one query).
CREATE OR REPLACE TABLE mart.obt_sales AS
SELECT
    f.order_id,
    f.line_number,
    d.full_date            AS order_date,
    d.year_month,
    d.day_name,
    d.is_weekend,
    f.order_ts,
    f.order_status,
    f.payment_method,
    c.customer_id,
    c.city                 AS customer_city_at_order,
    c.loyalty_tier         AS loyalty_tier_at_order,
    cc.city                AS customer_city_current,
    cc.loyalty_tier        AS loyalty_tier_current,
    c.is_inferred          AS customer_is_inferred,
    p.product_id,
    p.product_name,
    p.category,
    p.brand,
    s.store_id,
    s.store_name,
    s.store_type,
    s.region               AS store_region,
    f.quantity,
    f.unit_price,
    f.gross_amount,
    f.discount_amount,
    f.net_amount
FROM dw.fact_sales AS f
JOIN dw.dim_date     AS d  ON d.date_key = f.date_key
JOIN dw.dim_customer AS c  ON c.customer_sk = f.customer_sk
LEFT JOIN dw.dim_customer AS cc ON cc.customer_id = c.customer_id AND cc.is_current
JOIN dw.dim_product  AS p  ON p.product_sk = f.product_sk
JOIN dw.dim_store    AS s  ON s.store_sk = f.store_sk
ORDER BY f.order_ts, f.order_id, f.line_number;
