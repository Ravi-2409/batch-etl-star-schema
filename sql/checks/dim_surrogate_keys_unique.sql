SELECT 'dim_customer' AS dim, customer_sk AS sk FROM dw.dim_customer
GROUP BY customer_sk HAVING count(*) > 1
UNION ALL
SELECT 'dim_product', product_sk FROM dw.dim_product GROUP BY product_sk HAVING count(*) > 1
UNION ALL
SELECT 'dim_store', store_sk FROM dw.dim_store GROUP BY store_sk HAVING count(*) > 1
