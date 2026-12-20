-- SCD2 invariant: versions tile the timeline. Each version must end exactly where the
-- next one starts (no gap, no overlap), intervals must be non-empty, and only the last
-- version may be open-ended.
WITH ordered AS (
    SELECT customer_id, version, effective_from, effective_to, is_current,
           lead(effective_from) OVER (PARTITION BY customer_id ORDER BY version)
               AS next_from
    FROM dw.dim_customer
)
SELECT *
FROM ordered
WHERE effective_from >= effective_to
   OR (next_from IS NOT NULL AND next_from <> effective_to)
   OR (next_from IS NULL AND (NOT is_current OR effective_to <> TIMESTAMP '9999-12-31'))
