-- Top 3 products per category by net sales.
-- Patterns: aggregate -> window function -> QUALIFY (filter on a window result).
-- RANK leaves gaps after ties (1,1,3); DENSE_RANK does not (1,1,2); ROW_NUMBER breaks ties.
SELECT
    p.category,
    p.product_name,
    sum(f.net_amount)                                              AS net_sales,
    rank() OVER (PARTITION BY p.category ORDER BY sum(f.net_amount) DESC) AS rnk
FROM dw.fact_sales AS f
JOIN dw.dim_product AS p ON p.product_sk = f.product_sk
WHERE f.order_status <> 'RETURNED'
GROUP BY p.category, p.product_name
QUALIFY rnk <= 3
ORDER BY p.category, rnk
