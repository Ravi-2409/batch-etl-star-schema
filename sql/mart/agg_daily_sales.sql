-- Incremental aggregate: partition delete-insert on date_key.
-- Only the days touched by this run are recomputed FROM THE FACT TABLE (never by adding
-- deltas to old totals), so re-running is safe and late data fixes old days correctly.
DELETE FROM mart.agg_daily_sales
WHERE date_key IN (SELECT date_key FROM staging.wrk_affected_dates);

INSERT INTO mart.agg_daily_sales
SELECT
    f.date_key,
    f.store_sk,
    p.category,
    count(DISTINCT f.order_id)                                        AS order_count,
    count(*)                                                          AS line_count,
    sum(f.quantity)                                                   AS units_sold,
    sum(f.gross_amount)                                               AS gross_amount,
    sum(f.discount_amount)                                            AS discount_amount,
    sum(f.net_amount)                                                 AS net_amount,
    coalesce(sum(f.net_amount) FILTER (WHERE f.order_status = 'RETURNED'), 0)
                                                                      AS returned_amount,
    coalesce(sum(f.net_amount) FILTER (WHERE f.order_status <> 'RETURNED'), 0)
                                                                      AS net_sales_after_returns,
    $run_id::BIGINT                                                   AS _run_id
FROM dw.fact_sales AS f
JOIN dw.dim_product AS p ON p.product_sk = f.product_sk
WHERE f.date_key IN (SELECT date_key FROM staging.wrk_affected_dates)
GROUP BY f.date_key, f.store_sk, p.category
ORDER BY f.date_key, f.store_sk, p.category;
