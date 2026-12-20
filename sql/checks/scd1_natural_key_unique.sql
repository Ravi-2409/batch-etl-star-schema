-- SCD1 dimensions hold exactly one row per natural key.
SELECT 'dim_product' AS dim, product_id AS natural_key FROM dw.dim_product
GROUP BY product_id HAVING count(*) > 1
UNION ALL
SELECT 'dim_store', store_id FROM dw.dim_store GROUP BY store_id HAVING count(*) > 1
