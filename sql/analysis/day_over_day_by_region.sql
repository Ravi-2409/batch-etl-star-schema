-- Day-over-day change per store region with LAG.
WITH daily AS (
    SELECT s.region, m.date_key, sum(m.net_sales_after_returns) AS revenue
    FROM mart.agg_daily_sales AS m
    JOIN dw.dim_store AS s ON s.store_sk = m.store_sk
    GROUP BY s.region, m.date_key
)
SELECT
    region,
    date_key,
    revenue,
    lag(revenue) OVER (PARTITION BY region ORDER BY date_key)              AS prev_revenue,
    round(100.0 * (revenue - lag(revenue) OVER (PARTITION BY region ORDER BY date_key))
          / nullif(lag(revenue) OVER (PARTITION BY region ORDER BY date_key), 0), 1)
                                                                           AS pct_change
FROM daily
ORDER BY region, date_key
