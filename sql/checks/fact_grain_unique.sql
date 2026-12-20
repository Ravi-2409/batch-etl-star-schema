-- The declared grain must hold: exactly one row per (order_id, line_number).
SELECT order_id, line_number, count(*) AS n
FROM dw.fact_sales
GROUP BY order_id, line_number
HAVING count(*) > 1
