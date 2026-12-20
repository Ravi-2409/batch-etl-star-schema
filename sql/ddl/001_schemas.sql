-- Layered warehouse: one schema per responsibility.
--   etl     : pipeline state (runs, watermarks, extract windows, rejected rows, DQ results)
--   staging : per-run working tables (raw extract -> cleaned stg_* -> wrk_* helpers)
--   dw      : the Kimball star schema (conformed dimensions + facts)
--   mart    : consumer-facing aggregates and a One Big Table (OBT)
CREATE SCHEMA IF NOT EXISTS etl;
CREATE SCHEMA IF NOT EXISTS staging;
CREATE SCHEMA IF NOT EXISTS dw;
CREATE SCHEMA IF NOT EXISTS mart;
