-- =====================================================================================
-- dim_customer: SCD Type 2 (city, state, country, loyalty_tier) + Type 1 (name, email)
-- =====================================================================================
-- Step 0. Classify every incoming customer against its CURRENT dimension row.
--   NEW       : natural key never seen                -> insert version 1
--   INFERRED  : current row is a placeholder          -> complete it in place
--   STALE     : incoming change is older than applied -> ignore (replay/out-of-order)
--   CHANGED   : Type 2 attributes differ (hash)       -> expire current + insert new
--   UNCHANGED : Type 2 attributes equal               -> maybe Type 1 overwrite only
-- Every step below is written so that re-applying the same input is a no-op.
CREATE OR REPLACE TABLE staging.wrk_customer_in AS
WITH incoming AS (
    SELECT s.*,
           md5(concat_ws('||', coalesce(s.city, ''), coalesce(s.state, ''),
                         coalesce(s.country, ''), coalesce(s.loyalty_tier, ''))) AS row_hash
    FROM staging.stg_customers AS s
)
SELECT i.*,
       c.customer_sk       AS cur_sk,
       c.version           AS cur_version,
       c.effective_from    AS cur_effective_from,
       CASE
           WHEN c.customer_sk IS NULL                 THEN 'NEW'
           WHEN c.is_inferred                         THEN 'INFERRED'
           WHEN i.updated_at < c.source_updated_at    THEN 'STALE'
           WHEN i.row_hash <> c.row_hash
                AND i.updated_at > c.effective_from   THEN 'CHANGED'
           ELSE 'UNCHANGED'
       END AS action
FROM incoming AS i
LEFT JOIN dw.dim_customer AS c
       ON c.customer_id = i.customer_id AND c.is_current;

-- Step 1. Inferred members: fill in the real attributes, keep the SK and the open-ended
-- validity (1900-01-01 .. 9999-12-31) so facts already pointing at it stay correct.
UPDATE dw.dim_customer AS d
SET first_name = i.first_name, last_name = i.last_name, email = i.email,
    city = i.city, state = i.state, country = i.country, loyalty_tier = i.loyalty_tier,
    row_hash = i.row_hash, is_inferred = FALSE, source_updated_at = i.updated_at,
    _run_id = $run_id
FROM staging.wrk_customer_in AS i
WHERE i.action = 'INFERRED' AND d.customer_sk = i.cur_sk;

-- Step 2. Type 1 attributes are overwritten on EVERY version of the customer
-- (a corrected email is correct for all of history).
UPDATE dw.dim_customer AS d
SET first_name = i.first_name, last_name = i.last_name, email = i.email,
    _run_id = $run_id
FROM staging.wrk_customer_in AS i
WHERE i.action IN ('CHANGED', 'UNCHANGED')
  AND d.customer_id = i.customer_id
  AND (d.first_name IS DISTINCT FROM i.first_name
       OR d.last_name IS DISTINCT FROM i.last_name
       OR d.email IS DISTINCT FROM i.email);

-- Remember the latest source change applied to the current row (replay guard).
UPDATE dw.dim_customer AS d
SET source_updated_at = i.updated_at
FROM staging.wrk_customer_in AS i
WHERE i.action = 'UNCHANGED' AND d.customer_sk = i.cur_sk
  AND d.source_updated_at < i.updated_at;

-- Step 3. Expire the current version of changed customers. Half-open interval:
-- [effective_from, effective_to) so the old row ends exactly where the new one starts.
UPDATE dw.dim_customer AS d
SET effective_to = i.updated_at, is_current = FALSE, _run_id = $run_id
FROM staging.wrk_customer_in AS i
WHERE i.action = 'CHANGED' AND d.customer_sk = i.cur_sk;

-- Step 4. Insert version 1 for new customers and version n+1 for changed ones.
INSERT INTO dw.dim_customer
    (customer_sk, customer_id, first_name, last_name, email, city, state, country,
     loyalty_tier, row_hash, effective_from, effective_to, is_current, version,
     is_inferred, source_updated_at, _run_id)
SELECT
    (SELECT coalesce(max(customer_sk), 0) FROM dw.dim_customer)
        + row_number() OVER (ORDER BY i.customer_id)          AS customer_sk,
    i.customer_id, i.first_name, i.last_name, i.email, i.city, i.state, i.country,
    i.loyalty_tier, i.row_hash,
    CASE WHEN i.action = 'NEW' THEN least(i.created_at, i.updated_at)
         ELSE i.updated_at END                                AS effective_from,
    TIMESTAMP '9999-12-31'                                    AS effective_to,
    TRUE                                                      AS is_current,
    coalesce(i.cur_version, 0) + 1                            AS version,
    FALSE                                                     AS is_inferred,
    i.updated_at                                              AS source_updated_at,
    $run_id                                                   AS _run_id
FROM staging.wrk_customer_in AS i
WHERE i.action IN ('NEW', 'CHANGED');
