-- Clean + standardise + deduplicate the customer delta.
-- Rules: trim everything, lower-case emails, normalise country spellings, upper-case
-- codes, keep only the latest version per business key (defensive dedupe).
CREATE OR REPLACE TABLE staging.stg_customers AS
SELECT
    trim(customer_id)                                   AS customer_id,
    nullif(trim(first_name), '')                        AS first_name,
    nullif(trim(last_name), '')                         AS last_name,
    nullif(lower(trim(email)), '')                      AS email,
    nullif(trim(city), '')                              AS city,
    upper(trim(state))                                  AS state,
    CASE upper(trim(country))
        WHEN 'US' THEN 'US' WHEN 'USA' THEN 'US' WHEN 'UNITED STATES' THEN 'US'
        WHEN 'U.S.' THEN 'US'
        WHEN 'CA' THEN 'CA' WHEN 'CAN' THEN 'CA' WHEN 'CANADA' THEN 'CA'
        ELSE upper(trim(country))
    END                                                 AS country,
    upper(trim(loyalty_tier))                           AS loyalty_tier,
    created_at,
    updated_at,
    _run_id
FROM staging.raw_customers
QUALIFY row_number() OVER (
    PARTITION BY trim(customer_id) ORDER BY updated_at DESC
) = 1;
