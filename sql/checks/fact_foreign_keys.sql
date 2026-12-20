-- Referential integrity: every fact row must point at an existing dimension row.
SELECT 'customer' AS dim, f.order_id, f.line_number
FROM dw.fact_sales AS f
LEFT JOIN dw.dim_customer AS d ON d.customer_sk = f.customer_sk
WHERE d.customer_sk IS NULL
UNION ALL
SELECT 'product', f.order_id, f.line_number
FROM dw.fact_sales AS f
LEFT JOIN dw.dim_product AS d ON d.product_sk = f.product_sk
WHERE d.product_sk IS NULL
UNION ALL
SELECT 'store', f.order_id, f.line_number
FROM dw.fact_sales AS f
LEFT JOIN dw.dim_store AS d ON d.store_sk = f.store_sk
WHERE d.store_sk IS NULL
UNION ALL
SELECT 'date', f.order_id, f.line_number
FROM dw.fact_sales AS f
LEFT JOIN dw.dim_date AS d ON d.date_key = f.date_key
WHERE d.date_key IS NULL
