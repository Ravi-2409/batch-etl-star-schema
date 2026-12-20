-- Reconciliation: the aggregate mart must add up to the fact table, per day.
WITH f AS (
    SELECT date_key, sum(net_amount) AS net, sum(quantity) AS units
    FROM dw.fact_sales GROUP BY date_key
), m AS (
    SELECT date_key, sum(net_amount) AS net, sum(units_sold) AS units
    FROM mart.agg_daily_sales GROUP BY date_key
)
SELECT coalesce(f.date_key, m.date_key) AS date_key, f.net AS fact_net, m.net AS mart_net
FROM f FULL OUTER JOIN m ON f.date_key = m.date_key
WHERE f.net IS DISTINCT FROM m.net OR f.units IS DISTINCT FROM m.units
