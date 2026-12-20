-- Aggregate mart. GRAIN: one row per day x store x product category.
-- Maintained incrementally with partition delete-insert on date_key.
CREATE TABLE IF NOT EXISTS mart.agg_daily_sales (
    date_key          INTEGER NOT NULL,
    store_sk          BIGINT  NOT NULL,
    category          VARCHAR NOT NULL,
    order_count       BIGINT  NOT NULL,  -- distinct count: NOT additive across rows!
    line_count        BIGINT  NOT NULL,
    units_sold        BIGINT  NOT NULL,
    gross_amount      DECIMAL(14,2) NOT NULL,
    discount_amount   DECIMAL(14,2) NOT NULL,
    net_amount        DECIMAL(14,2) NOT NULL,  -- all lines incl. returned
    returned_amount   DECIMAL(14,2) NOT NULL,
    net_sales_after_returns DECIMAL(14,2) NOT NULL,
    _run_id           BIGINT  NOT NULL
);
-- mart.obt_sales (One Big Table) is rebuilt each run with CREATE OR REPLACE.
