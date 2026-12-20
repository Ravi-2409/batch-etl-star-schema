CREATE OR REPLACE TABLE staging.stg_stores AS
SELECT
    upper(trim(store_id))                               AS store_id,
    trim(store_name)                                    AS store_name,
    upper(trim(store_type))                             AS store_type,
    trim(city)                                          AS city,
    upper(trim(state))                                  AS state,
    trim(region)                                        AS region,
    opened_date,
    created_at,
    updated_at,
    _run_id
FROM staging.raw_stores
QUALIFY row_number() OVER (PARTITION BY upper(trim(store_id)) ORDER BY updated_at DESC) = 1;
