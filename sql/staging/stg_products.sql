CREATE OR REPLACE TABLE staging.stg_products AS
SELECT
    trim(product_id)                                    AS product_id,
    trim(product_name)                                  AS product_name,
    coalesce(nullif(trim(category), ''), 'Uncategorized') AS category,
    trim(brand)                                         AS brand,
    list_price,
    created_at,
    updated_at,
    _run_id
FROM staging.raw_products
QUALIFY row_number() OVER (PARTITION BY trim(product_id) ORDER BY updated_at DESC) = 1;
