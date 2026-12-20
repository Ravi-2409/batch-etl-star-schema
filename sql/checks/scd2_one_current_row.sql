-- SCD2 invariant: every customer has exactly one current version.
SELECT customer_id, count(*) FILTER (WHERE is_current) AS current_rows
FROM dw.dim_customer
GROUP BY customer_id
HAVING count(*) FILTER (WHERE is_current) <> 1
