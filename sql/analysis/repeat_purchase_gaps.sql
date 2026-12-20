-- Days between consecutive orders per customer (LAG on an order-level CTE) and each
-- customer's first purchase date (MIN as a window) -> basis for cohort analysis.
WITH orders AS (
    SELECT DISTINCT c.customer_id, f.order_id, f.order_ts
    FROM dw.fact_sales AS f
    JOIN dw.dim_customer AS c ON c.customer_sk = f.customer_sk
    WHERE c.customer_id <> '-1'
),
gaps AS (
    SELECT
        customer_id,
        order_id,
        order_ts,
        min(order_ts) OVER (PARTITION BY customer_id)                        AS first_order_ts,
        row_number() OVER (PARTITION BY customer_id ORDER BY order_ts)       AS order_seq,
        date_diff('day',
                  lag(order_ts) OVER (PARTITION BY customer_id ORDER BY order_ts),
                  order_ts)                                                  AS days_since_prev
    FROM orders
)
SELECT order_seq, count(*) AS orders, round(avg(days_since_prev), 2) AS avg_days_since_prev
FROM gaps
GROUP BY order_seq
ORDER BY order_seq
LIMIT 10
