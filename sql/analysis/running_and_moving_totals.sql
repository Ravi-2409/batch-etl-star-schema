-- Daily revenue with a running total and a 7-day moving average.
-- ROWS BETWEEN 6 PRECEDING AND CURRENT ROW = a 7-row frame (dense calendar assumed;
-- join to dim_date first if some days have no sales, otherwise the frame spans >7 days).
WITH daily AS (
    SELECT d.full_date, coalesce(sum(m.net_sales_after_returns), 0) AS revenue
    FROM dw.dim_date AS d
    LEFT JOIN mart.agg_daily_sales AS m ON m.date_key = d.date_key
    WHERE d.full_date BETWEEN (SELECT min(order_ts)::DATE FROM dw.fact_sales)
                          AND (SELECT max(order_ts)::DATE FROM dw.fact_sales)
    GROUP BY d.full_date
)
SELECT
    full_date,
    revenue,
    sum(revenue) OVER (ORDER BY full_date
                       ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW) AS running_total,
    round(avg(revenue) OVER (ORDER BY full_date
                             ROWS BETWEEN 6 PRECEDING AND CURRENT ROW), 2) AS moving_avg_7d
FROM daily
ORDER BY full_date
