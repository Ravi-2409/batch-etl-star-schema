-- Late-arriving dimensions ("early-arriving facts"): an order references a customer or
-- product the warehouse has never seen (e.g. the CRM sync lags the POS by a day).
-- Instead of dropping the fact or pointing it at "Unknown" forever, we insert an
-- INFERRED placeholder row with a real surrogate key. When the real record arrives,
-- dim_customer_scd2.sql / dim_product.sql complete the same row in place.
INSERT INTO dw.dim_customer
    (customer_sk, customer_id, first_name, last_name, email, city, state, country,
     loyalty_tier, row_hash, effective_from, effective_to, is_current, version,
     is_inferred, source_updated_at, _run_id)
SELECT
    (SELECT coalesce(max(customer_sk), 0) FROM dw.dim_customer)
        + row_number() OVER (ORDER BY m.customer_id),
    m.customer_id, NULL, NULL, NULL, 'Unknown', 'Unknown', 'Unknown', 'Unknown', NULL,
    TIMESTAMP '1900-01-01', TIMESTAMP '9999-12-31', TRUE, 1, TRUE, NULL, $run_id
FROM (
    SELECT DISTINCT o.customer_id
    FROM staging.stg_orders AS o
    WHERE o.customer_id IS NOT NULL
      AND NOT EXISTS (SELECT 1 FROM dw.dim_customer AS d WHERE d.customer_id = o.customer_id)
) AS m;

INSERT INTO dw.dim_product
    (product_sk, product_id, product_name, category, brand, list_price, is_inferred,
     source_updated_at, _run_id)
SELECT
    (SELECT coalesce(max(product_sk), 0) FROM dw.dim_product)
        + row_number() OVER (ORDER BY m.product_id),
    m.product_id, 'Unknown', 'Unknown', 'Unknown', NULL, TRUE, NULL, $run_id
FROM (
    SELECT DISTINCT i.product_id
    FROM staging.stg_order_items AS i
    WHERE i.product_id IS NOT NULL
      AND NOT EXISTS (SELECT 1 FROM dw.dim_product AS d WHERE d.product_id = i.product_id)
) AS m;
