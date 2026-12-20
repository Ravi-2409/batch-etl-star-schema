-- Kimball star schema.
-- Note: like Snowflake/BigQuery/Redshift we do NOT rely on enforced PK/FK constraints.
-- Uniqueness and referential integrity are TESTED after every load (sql/checks/).

-- Customer dimension: SCD Type 2 on address + loyalty tier, Type 1 on name/email.
CREATE TABLE IF NOT EXISTS dw.dim_customer (
    customer_sk       BIGINT    NOT NULL,  -- surrogate key (meaningless integer)
    customer_id       VARCHAR   NOT NULL,  -- natural/business key from the OLTP
    first_name        VARCHAR,             -- Type 1 (overwrite on all versions)
    last_name         VARCHAR,             -- Type 1
    email             VARCHAR,             -- Type 1
    city              VARCHAR,             -- Type 2 (new version on change)
    state             VARCHAR,             -- Type 2
    country           VARCHAR,             -- Type 2
    loyalty_tier      VARCHAR,             -- Type 2
    row_hash          VARCHAR,             -- md5 of the Type 2 attributes
    effective_from    TIMESTAMP NOT NULL,  -- inclusive
    effective_to      TIMESTAMP NOT NULL,  -- exclusive; 9999-12-31 for the current row
    is_current        BOOLEAN   NOT NULL,
    version           INTEGER   NOT NULL,
    is_inferred       BOOLEAN   NOT NULL,  -- placeholder created by a late-arriving fact
    source_updated_at TIMESTAMP,           -- latest source change applied (replay guard)
    _run_id           BIGINT
);

-- Product dimension: SCD Type 1 (current values only).
CREATE TABLE IF NOT EXISTS dw.dim_product (
    product_sk        BIGINT  NOT NULL,
    product_id        VARCHAR NOT NULL,
    product_name      VARCHAR,
    category          VARCHAR,
    brand             VARCHAR,
    list_price        DECIMAL(10,2),
    is_inferred       BOOLEAN NOT NULL,
    source_updated_at TIMESTAMP,
    _run_id           BIGINT
);

-- Store dimension: SCD Type 1.
CREATE TABLE IF NOT EXISTS dw.dim_store (
    store_sk          BIGINT  NOT NULL,
    store_id          VARCHAR NOT NULL,
    store_name        VARCHAR,
    store_type        VARCHAR,
    city              VARCHAR,
    state             VARCHAR,
    region            VARCHAR,
    opened_date       DATE,
    source_updated_at TIMESTAMP,
    _run_id           BIGINT
);

-- Sales fact. GRAIN: one row per order line (order_id + line_number).
CREATE TABLE IF NOT EXISTS dw.fact_sales (
    order_id          VARCHAR   NOT NULL,  -- degenerate dimension
    line_number       INTEGER   NOT NULL,  -- degenerate dimension
    date_key          INTEGER   NOT NULL,  -- FK dim_date (yyyymmdd of the ORDER, not load)
    customer_sk       BIGINT    NOT NULL,  -- FK dim_customer (version valid at order_ts)
    product_sk        BIGINT    NOT NULL,  -- FK dim_product
    store_sk          BIGINT    NOT NULL,  -- FK dim_store
    order_ts          TIMESTAMP NOT NULL,
    order_status      VARCHAR   NOT NULL,
    payment_method    VARCHAR,
    quantity          INTEGER   NOT NULL,  -- additive
    unit_price        DECIMAL(10,2) NOT NULL, -- non-additive
    gross_amount      DECIMAL(12,2) NOT NULL, -- additive
    discount_amount   DECIMAL(12,2) NOT NULL, -- additive
    net_amount        DECIMAL(12,2) NOT NULL, -- additive
    source_updated_at TIMESTAMP NOT NULL,
    _run_id           BIGINT    NOT NULL
);

-- Unknown members (surrogate key -1): facts never point at NULL.
INSERT INTO dw.dim_customer
SELECT -1, '-1', NULL, NULL, NULL, 'Unknown', 'Unknown', 'Unknown', 'Unknown', NULL,
       TIMESTAMP '1900-01-01', TIMESTAMP '9999-12-31', TRUE, 1, FALSE, NULL, 0
WHERE NOT EXISTS (SELECT 1 FROM dw.dim_customer WHERE customer_sk = -1);

INSERT INTO dw.dim_product
SELECT -1, '-1', 'Unknown', 'Unknown', 'Unknown', NULL, FALSE, NULL, 0
WHERE NOT EXISTS (SELECT 1 FROM dw.dim_product WHERE product_sk = -1);

INSERT INTO dw.dim_store
SELECT -1, '-1', 'Unknown', 'Unknown', 'Unknown', 'Unknown', 'Unknown', NULL, NULL, 0
WHERE NOT EXISTS (SELECT 1 FROM dw.dim_store WHERE store_sk = -1);

-- Convenience view: only current customer versions (what most dashboards want).
CREATE OR REPLACE VIEW dw.dim_customer_current AS
SELECT * FROM dw.dim_customer WHERE is_current;
