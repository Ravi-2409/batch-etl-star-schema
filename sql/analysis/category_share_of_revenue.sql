-- Percent of total: a window over the whole result (OVER ()) next to a GROUP BY.
SELECT
    category,
    sum(net_sales_after_returns)                                         AS revenue,
    round(100.0 * sum(net_sales_after_returns)
          / sum(sum(net_sales_after_returns)) OVER (), 2)                AS pct_of_total
FROM mart.agg_daily_sales
GROUP BY category
ORDER BY revenue DESC
