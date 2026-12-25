-- ============================================================================
-- verify_setup.sql — run in Supabase SQL Editor after the first pipeline runs.
-- Read-only. Each query is independent; run them one at a time or all together.
-- ============================================================================

-- V1. Time zone should be Asia/Jakarta (set by migration 001)
show timezone;

-- V2. Table, constraints and RLS are in place
select conname, pg_get_constraintdef(oid) as definition
from pg_constraint where conrelid = 'public.cctv_traffic'::regclass order by conname;

select relrowsecurity as rls_enabled from pg_class where oid = 'public.cctv_traffic'::regclass;

-- V3. Rows written so far, per camera
select location,
       count(*)                                   as rows,
       min("timestamp")                           as first_obs,
       max("timestamp")                           as last_obs,
       count(*) filter (where image_url is null)  as null_image_url,
       count(*) filter (where annotated_image_url is null) as null_annotated_url
from public.cctv_traffic
group by location order by location;

-- V4. Latest 20 observations (timestamps shown in WIB)
select "timestamp", location, vehicle_count, car_count, motorcycle_count, bus_count,
       truck_count, bicycle_count, density, traffic_jam_label, created_at
from public.cctv_traffic order by "timestamp" desc limit 20;

-- V5. Capture time vs. insert time (should be seconds to a few minutes)
select location, "timestamp", created_at, created_at - "timestamp" as lag
from public.cctv_traffic order by created_at desc limit 20;

-- V6. Storage use of the image bucket. Free plan includes 1 GB of file storage.
--     Change 'cctv-images' if you used another bucket name.
select count(*)                                                    as files,
       pg_size_pretty(sum((metadata->>'size')::bigint))            as total_size,
       pg_size_pretty(avg((metadata->>'size')::bigint)::bigint)    as avg_file_size,
       count(*) filter (where name not like '%\_annotated.jpg')     as raw_images,
       count(*) filter (where name like '%_annotated.jpg')         as annotated_jpg
from storage.objects where bucket_id = 'cctv-images';

-- V7. Database size (free plan: 500 MB per project)
select pg_size_pretty(pg_database_size(current_database())) as database_size;

-- V8. Hourly coverage: share of hourly slots with at least one stored observation per camera
--     (adjust the period). Compare with 44.8% of slots that had any run in the original deployment.
with slots as (
    select generate_series(date_trunc('hour', now() - interval '7 days'), date_trunc('hour', now()) - interval '1 hour',
                           interval '1 hour') as slot
), cams as (select distinct location from public.cctv_traffic),
obs as (select distinct location, date_trunc('hour', "timestamp") as slot from public.cctv_traffic)
select c.location,
       count(o.slot)                                       as slots_with_obs,
       count(*)                                            as slots_total,
       round(100.0 * count(o.slot) / count(*), 1)          as coverage_pct
from slots s cross join cams c
left join obs o on o.location = c.location and o.slot = s.slot
group by c.location order by c.location;

-- V9. Runs per hourly slot (needs migration 002)
select slot, count(*) as runs, sum(rows_written) as rows_written, sum(capture_failures) as capture_failures,
       sum(frames_rejected) as frames_rejected, string_agg(event, ',') as events
from public.pipeline_runs group by slot order by slot desc limit 48;

-- V10. Scheduler comparison (needs migration 003): per trigger source, how many hourly slots it
--      started a run in, and how late runs start within the hour (minute of started_at, WIB).
select coalesce(trigger_source, event)                                        as trigger_source,
       count(*)                                                              as runs,
       count(distinct slot)                                                  as slots_with_run,
       percentile_cont(0.5)  within group (order by extract(epoch from started_at - slot) / 60) as median_start_minute,
       percentile_cont(0.95) within group (order by extract(epoch from started_at - slot) / 60) as p95_start_minute,
       sum(case when exit_code = 0 then 1 else 0 end)                        as exit_0,
       sum(rows_written)                                                     as rows_written
from public.pipeline_runs
group by 1 order by 1;
