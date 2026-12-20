-- SCD Type 1 via MERGE: overwrite changed attributes, insert new stores.
-- Surrogate keys: max(sk) + row_number() ordered by the natural key. Deterministic for a
-- single writer (the pipeline). Gaps are fine: a surrogate key carries no meaning.
CREATE OR REPLACE TABLE staging.wrk_store_in AS
SELECT s.*,
       (SELECT coalesce(max(store_sk), 0) FROM dw.dim_store)
         + row_number() OVER (ORDER BY s.store_id) AS new_sk
FROM staging.stg_stores AS s;

MERGE INTO dw.dim_store AS t
USING staging.wrk_store_in AS s
ON t.store_id = s.store_id
WHEN MATCHED
     AND s.updated_at >= coalesce(t.source_updated_at, TIMESTAMP '1900-01-01')  -- no regress
     AND (t.store_name IS DISTINCT FROM s.store_name
          OR t.store_type IS DISTINCT FROM s.store_type
          OR t.city IS DISTINCT FROM s.city
          OR t.state IS DISTINCT FROM s.state
          OR t.region IS DISTINCT FROM s.region
          OR t.opened_date IS DISTINCT FROM s.opened_date)
THEN UPDATE SET
     store_name = s.store_name, store_type = s.store_type, city = s.city,
     state = s.state, region = s.region, opened_date = s.opened_date,
     source_updated_at = s.updated_at, _run_id = $run_id
WHEN NOT MATCHED THEN INSERT
     (store_sk, store_id, store_name, store_type, city, state, region, opened_date,
      source_updated_at, _run_id)
VALUES (s.new_sk, s.store_id, s.store_name, s.store_type, s.city, s.state, s.region,
        s.opened_date, s.updated_at, $run_id);
