-- Pipeline state lives IN the warehouse so that data and state commit in one transaction.

-- One row per pipeline run (the audit trail / run log).
CREATE TABLE IF NOT EXISTS etl.etl_run (
    run_id        BIGINT      NOT NULL,
    run_date      DATE        NOT NULL,   -- logical business date being processed
    mode          VARCHAR     NOT NULL,   -- daily | rerun | forced
    status        VARCHAR     NOT NULL,   -- RUNNING | SUCCESS | FAILED
    started_at    TIMESTAMP   NOT NULL,
    finished_at   TIMESTAMP,
    rows_extracted BIGINT,
    rows_rejected  BIGINT,
    fact_rows_written BIGINT,
    message       VARCHAR
);

-- The extract window used per table per run. Re-running a date reuses these windows,
-- which is what makes a re-run reproduce exactly the same input.
CREATE TABLE IF NOT EXISTS etl.extract_log (
    run_id         BIGINT    NOT NULL,
    table_name     VARCHAR   NOT NULL,
    window_low     TIMESTAMP NOT NULL,   -- exclusive
    window_high    TIMESTAMP NOT NULL,   -- exclusive
    rows_extracted BIGINT    NOT NULL,
    max_updated_at TIMESTAMP
);

-- High watermark per source table: the max(updated_at) successfully loaded so far.
CREATE TABLE IF NOT EXISTS etl.watermark (
    table_name     VARCHAR   NOT NULL,
    high_watermark TIMESTAMP NOT NULL,
    last_run_id    BIGINT    NOT NULL,
    updated_at     TIMESTAMP NOT NULL
);

-- Quarantine: rows that failed validation (REJECTED) or passed with a warning (WARNED).
CREATE TABLE IF NOT EXISTS etl.rejected_rows (
    run_id      BIGINT  NOT NULL,
    table_name  VARCHAR NOT NULL,
    rule_name   VARCHAR NOT NULL,
    action      VARCHAR NOT NULL,
    record_key  VARCHAR,
    record      JSON
);

-- Results of post-load data quality checks.
CREATE TABLE IF NOT EXISTS etl.dq_result (
    run_id      BIGINT  NOT NULL,
    check_name  VARCHAR NOT NULL,
    violations  BIGINT  NOT NULL,
    passed      BOOLEAN NOT NULL
);
