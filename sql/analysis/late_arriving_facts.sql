-- How late do facts arrive? Event time (order_ts) vs arrival time (source_updated_at).
-- Use this to choose a lookback window / how many days to reprocess.
SELECT
    date_diff('hour', order_ts, source_updated_at) // 6 * 6     AS hours_late_bucket,
    count(*)                                                     AS fact_rows
FROM dw.fact_sales
WHERE order_status <> 'RETURNED'
GROUP BY ALL
ORDER BY hours_late_bucket
