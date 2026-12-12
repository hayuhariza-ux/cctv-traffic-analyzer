-- =====================================================================
-- CCTV Traffic Analyzer — Baseline audit queries (READ-ONLY)
-- Companion to docs/BASELINE_AUDIT.md, section 7 (B1).
--
-- Every statement is a SELECT/SHOW. Nothing here writes to the database.
-- Run in the Supabase SQL editor (or psql with a read-only role) and
-- save each result set; paste or export them back for the baseline report.
--
-- Assumes the table and column names used by scrape_pipeline.py:
--   cctv_traffic(timestamp, location, web_url, image_url, annotated_image_url,
--                traffic_jam_label, vehicle_count, density,
--                car_count, motorcycle_count, bus_count, truck_count, bicycle_count)
-- =====================================================================


-- ---------------------------------------------------------------------
-- Q1. Actual schema (no schema file exists in the repository)
--     Key question: is "timestamp" timestamptz or timestamp? (finding F03)
-- ---------------------------------------------------------------------
SELECT column_name, data_type, is_nullable, column_default
FROM information_schema.columns
WHERE table_schema = 'public' AND table_name = 'cctv_traffic'
ORDER BY ordinal_position;


-- ---------------------------------------------------------------------
-- Q2. Constraints and indexes
--     Key question: does a UNIQUE constraint/index on image_url exist?
--     ON CONFLICT (image_url) fails without one (finding F04).
-- ---------------------------------------------------------------------
SELECT conname, contype, pg_get_constraintdef(oid) AS definition
FROM pg_constraint
WHERE conrelid = 'public.cctv_traffic'::regclass;

SELECT indexname, indexdef
FROM pg_indexes
WHERE schemaname = 'public' AND tablename = 'cctv_traffic';


-- ---------------------------------------------------------------------
-- Q3. Time-zone settings that decide how naive timestamp strings are read
--     (finding F03). Run while connected as the same user the pipeline uses.
-- ---------------------------------------------------------------------
SHOW TimeZone;

SELECT current_user,
       r.rolconfig AS role_settings
FROM pg_roles r
WHERE r.rolname = current_user;

SELECT d.datname, s.setconfig AS db_role_settings
FROM pg_db_role_setting s
LEFT JOIN pg_database d ON d.oid = s.setdatabase;


-- ---------------------------------------------------------------------
-- Q4. Size and coverage of the dataset
-- ---------------------------------------------------------------------
SELECT count(*)                  AS n_rows,
       count(DISTINCT location)  AS n_locations,
       min("timestamp")          AS first_obs,
       max("timestamp")          AS last_obs
FROM cctv_traffic;


-- ---------------------------------------------------------------------
-- Q5. Integrity: NULL references and NULL metrics (findings F01, F08)
-- ---------------------------------------------------------------------
SELECT count(*)                                                  AS n_rows,
       count(*) FILTER (WHERE image_url IS NULL)                 AS null_image_url,
       count(*) FILTER (WHERE annotated_image_url IS NULL)       AS null_annotated_url,
       count(*) FILTER (WHERE vehicle_count IS NULL)             AS null_vehicle_count,
       count(*) FILTER (WHERE density IS NULL)                   AS null_density,
       count(*) FILTER (WHERE "timestamp" IS NULL)               AS null_timestamp
FROM cctv_traffic;


-- ---------------------------------------------------------------------
-- Q6. vehicle_count definition check (finding F06)
--     Code defines vehicle_count = car + bus + truck (motorcycles and
--     bicycles excluded). Count rows matching each candidate definition.
-- ---------------------------------------------------------------------
SELECT count(*) AS n_rows,
       count(*) FILTER (WHERE vehicle_count = car_count + bus_count + truck_count)
           AS matches_4wheel_def,
       count(*) FILTER (WHERE vehicle_count = car_count + bus_count + truck_count
                                             + motorcycle_count + bicycle_count)
           AS matches_all5_def,
       count(*) FILTER (WHERE vehicle_count IS DISTINCT FROM car_count + bus_count + truck_count)
           AS mismatch_4wheel_def
FROM cctv_traffic;


-- ---------------------------------------------------------------------
-- Q7. Vehicle composition: how much does excluding motorcycles matter?
-- ---------------------------------------------------------------------
SELECT location,
       sum(car_count)        AS cars,
       sum(motorcycle_count) AS motorcycles,
       sum(bus_count)        AS buses,
       sum(truck_count)      AS trucks,
       sum(bicycle_count)    AS bicycles,
       round(sum(motorcycle_count)::numeric
             / nullif(sum(car_count + bus_count + truck_count + motorcycle_count + bicycle_count), 0), 3)
           AS motorcycle_share_of_all_detections
FROM cctv_traffic
GROUP BY ROLLUP (location)
ORDER BY location NULLS LAST;


-- ---------------------------------------------------------------------
-- Q8. Duplicate observations: more than one row per location per clock hour
--     (finding F05 — no natural key; reruns create extra rows)
-- ---------------------------------------------------------------------
SELECT location,
       date_trunc('hour', "timestamp") AS hour_bucket,
       count(*)                        AS n_rows
FROM cctv_traffic
GROUP BY 1, 2
HAVING count(*) > 1
ORDER BY n_rows DESC, hour_bucket DESC
LIMIT 100;

SELECT count(*) AS n_duplicate_groups,
       coalesce(sum(n - 1), 0) AS n_surplus_rows
FROM (SELECT count(*) AS n
      FROM cctv_traffic
      GROUP BY location, date_trunc('hour', "timestamp")
      HAVING count(*) > 1) d;


-- ---------------------------------------------------------------------
-- Q9. Historical capture-success PROXY per camera
--     Denominator = clock hours in which ANY camera produced a row
--     (i.e. runs that wrote at least one record). Runs in which every
--     camera failed are invisible here; Q9 therefore OVERSTATES success.
--     The true denominator comes from GitHub Actions run history (B2).
-- ---------------------------------------------------------------------
WITH run_hours AS (
    SELECT DISTINCT date_trunc('hour', "timestamp") AS h FROM cctv_traffic
),
loc_hours AS (
    SELECT DISTINCT location, date_trunc('hour', "timestamp") AS h FROM cctv_traffic
),
loc_span AS (
    SELECT location, min(h) AS first_h, max(h) AS last_h FROM loc_hours GROUP BY location
)
SELECT s.location,
       s.first_h,
       s.last_h,
       (SELECT count(*) FROM loc_hours lh WHERE lh.location = s.location)              AS hours_with_row,
       (SELECT count(*) FROM run_hours rh WHERE rh.h BETWEEN s.first_h AND s.last_h)   AS run_hours_in_span,
       round((SELECT count(*) FROM loc_hours lh WHERE lh.location = s.location)::numeric
             / nullif((SELECT count(*) FROM run_hours rh WHERE rh.h BETWEEN s.first_h AND s.last_h), 0), 3)
           AS success_proxy
FROM loc_span s
ORDER BY success_proxy;


-- ---------------------------------------------------------------------
-- Q10. Hour-of-day distribution of stored timestamps (finding F03)
--      If values are stored as WIB wall-clock, the hourly cron produces
--      roughly uniform counts across 0–23. A shift is only detectable
--      together with Q1/Q3 and Q11.
-- ---------------------------------------------------------------------
SELECT extract(hour FROM "timestamp")::int AS hour_as_stored,
       count(*) AS n_rows
FROM cctv_traffic
GROUP BY 1
ORDER BY 1;


-- ---------------------------------------------------------------------
-- Q11. Capture-duration proxy and timestamp consistency (findings F03, F09)
--      image_url ends in  <location>_<hash8>_<YYYYMMDD_HHMMSS>.png
--      That time is WIB at the START of the successful attempt; the
--      "timestamp" column is WIB AFTER the screenshot. Their difference
--      approximates the duration of the successful capture attempt.
--      A difference near ±7 h indicates a time-zone shift.
--      The ::timestamp cast renders timestamptz in the session TimeZone (Q3).
-- ---------------------------------------------------------------------
WITH x AS (
    SELECT location,
           "timestamp"::timestamp AS ts_column,
           to_timestamp(substring(image_url FROM '_([0-9]{8}_[0-9]{6})\.png$'),
                        'YYYYMMDD_HH24MISS')::timestamp AS ts_filename
    FROM cctv_traffic
    WHERE image_url ~ '_[0-9]{8}_[0-9]{6}\.png$'
)
SELECT location,
       count(*) AS n,
       percentile_cont(0.5)  WITHIN GROUP (ORDER BY extract(epoch FROM ts_column - ts_filename)) AS median_lag_s,
       percentile_cont(0.95) WITHIN GROUP (ORDER BY extract(epoch FROM ts_column - ts_filename)) AS p95_lag_s,
       min(extract(epoch FROM ts_column - ts_filename)) AS min_lag_s,
       max(extract(epoch FROM ts_column - ts_filename)) AS max_lag_s
FROM x
GROUP BY ROLLUP (location)
ORDER BY location NULLS LAST;


-- ---------------------------------------------------------------------
-- Q12. Zero-detection frames and density distribution (findings F13, F23)
--      A high all-zero rate at a busy location suggests blank/loading
--      frames are being stored as genuine "no traffic" observations.
-- ---------------------------------------------------------------------
SELECT location,
       count(*) AS n,
       round(avg((car_count + bus_count + truck_count + motorcycle_count + bicycle_count = 0)::int)::numeric, 3)
           AS share_all_classes_zero,
       round(avg(traffic_jam_label::int)::numeric, 3) AS share_labelled_jam,
       round(percentile_cont(0.5)  WITHIN GROUP (ORDER BY density)::numeric, 4) AS density_p50,
       round(percentile_cont(0.9)  WITHIN GROUP (ORDER BY density)::numeric, 4) AS density_p90,
       round(percentile_cont(0.99) WITHIN GROUP (ORDER BY density)::numeric, 4) AS density_p99,
       max(density) AS density_max,
       count(*) FILTER (WHERE density > 1) AS n_density_gt_1
FROM cctv_traffic
GROUP BY ROLLUP (location)
ORDER BY location NULLS LAST;


-- ---------------------------------------------------------------------
-- Q13. Frozen evaluation image set (B3): deterministic stratified sample
--      2 frames per location per 3-hour block of the day (≈ 8 × 8 × 2 = 128).
--      Ordering by md5(image_url) makes the selection reproducible.
--      Export as CSV; the image files are then downloaded once and
--      checksummed (manifest with SHA-256).
-- ---------------------------------------------------------------------
SELECT location, "timestamp", image_url, annotated_image_url,
       vehicle_count, car_count, motorcycle_count, bus_count, truck_count, bicycle_count,
       density, traffic_jam_label
FROM (
    SELECT *,
           row_number() OVER (
               PARTITION BY location, floor(extract(hour FROM "timestamp") / 3)
               ORDER BY md5(image_url)
           ) AS rn
    FROM cctv_traffic
    WHERE image_url IS NOT NULL
) s
WHERE rn <= 2
ORDER BY location, "timestamp";
