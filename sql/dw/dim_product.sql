-- SCD Type 1 via MERGE. An inferred member (placeholder created by a late-arriving
-- fact) is simply completed in place when the real product shows up.
CREATE OR REPLACE TABLE staging.wrk_product_in AS
SELECT s.*,
       (SELECT coalesce(max(product_sk), 0) FROM dw.dim_product)
         + row_number() OVER (ORDER BY s.product_id) AS new_sk
FROM staging.stg_products AS s;

MERGE INTO dw.dim_product AS t
USING staging.wrk_product_in AS s
ON t.product_id = s.product_id
WHEN MATCHED
     AND s.updated_at >= coalesce(t.source_updated_at, TIMESTAMP '1900-01-01')
     AND (t.is_inferred
          OR t.product_name IS DISTINCT FROM s.product_name
          OR t.category IS DISTINCT FROM s.category
          OR t.brand IS DISTINCT FROM s.brand
          OR t.list_price IS DISTINCT FROM s.list_price)
THEN UPDATE SET
     product_name = s.product_name, category = s.category, brand = s.brand,
     list_price = s.list_price, is_inferred = FALSE,
     source_updated_at = s.updated_at, _run_id = $run_id
WHEN NOT MATCHED THEN INSERT
     (product_sk, product_id, product_name, category, brand, list_price, is_inferred,
      source_updated_at, _run_id)
VALUES (s.new_sk, s.product_id, s.product_name, s.category, s.brand, s.list_price,
        FALSE, s.updated_at, $run_id);
