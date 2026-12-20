-- Generated date dimension (a "role-playing" dimension in bigger models: order date,
-- ship date ... all join to the same table). Generated, never extracted.
-- Smart key yyyymmdd: readable and sorts correctly; the one place a meaningful key is OK.
CREATE TABLE IF NOT EXISTS dw.dim_date AS
WITH days AS (
    SELECT CAST(d AS DATE) AS full_date
    FROM generate_series($start::DATE, $end::DATE, INTERVAL 1 DAY) AS g(d)
)
SELECT
    CAST(strftime(full_date, '%Y%m%d') AS INTEGER)         AS date_key,
    full_date,
    year(full_date)                                         AS year,
    quarter(full_date)                                      AS quarter,
    month(full_date)                                        AS month,
    strftime(full_date, '%B')                               AS month_name,
    strftime(full_date, '%Y-%m')                            AS year_month,
    weekofyear(full_date)                                   AS iso_week,
    isodow(full_date)                                       AS day_of_week, -- 1=Mon
    strftime(full_date, '%A')                               AS day_name,
    day(full_date)                                          AS day_of_month,
    dayofyear(full_date)                                    AS day_of_year,
    isodow(full_date) IN (6, 7)                             AS is_weekend,
    strftime(full_date, '%m-%d') IN ('01-01', '07-04', '11-11', '12-25')
                                                            AS is_holiday,
    full_date = last_day(full_date)                         AS is_month_end
FROM days
ORDER BY full_date;
