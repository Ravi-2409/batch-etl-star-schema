-- Point-in-time ("as-of") query on an SCD2 dimension: how many customers were in each
-- tier at a given moment? Edit the timestamp in the params CTE.
WITH params AS (SELECT TIMESTAMP '2026-01-07 12:00:00' AS as_of)
SELECT d.loyalty_tier, count(*) AS customers
FROM dw.dim_customer AS d, params
WHERE d.customer_sk <> -1
  AND NOT d.is_inferred
  AND params.as_of >= d.effective_from
  AND params.as_of <  d.effective_to
GROUP BY d.loyalty_tier
ORDER BY d.loyalty_tier
