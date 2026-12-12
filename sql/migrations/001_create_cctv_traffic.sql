-- ============================================================================
-- 001_create_cctv_traffic.sql
-- Creates the table that scrape_pipeline.py (v0 and v1) writes to.
--
-- Run once in a NEW Supabase project: Dashboard → SQL Editor → paste → Run.
-- Safe to re-run: every statement is idempotent.
--
-- Column names and types match the INSERT in scrape_pipeline.py exactly, so the
-- original code (baseline/scrape_pipeline_v0.py) and Stage 2 both work against it.
-- Tested on PostgreSQL 16 (insert + ON CONFLICT + constraint checks) on 2026-12-12.
-- ============================================================================

-- 1. Database time zone = WIB.
--    v1 sends timestamps with an explicit +07:00 offset, so it is correct either way.
--    v0 sends naive 'YYYY-MM-DD HH:MM:SS' strings in WIB; with this setting they are
--    also stored as the correct instant (instead of being read as UTC, audit F03).
--    Takes effect for NEW connections. Check with:  show timezone;
alter database postgres set timezone to 'Asia/Jakarta';

-- 2. Observations table
create table if not exists public.cctv_traffic (
    id                  bigint generated always as identity primary key,

    "timestamp"         timestamptz      not null,   -- capture time (v1: just before the screenshot)
    location            text             not null,   -- human-readable camera name, e.g. 'Cawang_KM_0'
    web_url             text             not null,   -- CCTV page that was captured
    image_url           text,                         -- public URL of the raw screenshot
    annotated_image_url text,                         -- public URL of the annotated JPEG (may be NULL)

    traffic_jam_label   boolean          not null,   -- density > 0.20 (audit F23: unvalidated threshold)
    vehicle_count       integer          not null,   -- car + bus + truck ONLY (audit F06)
    density             double precision not null,   -- sum(box area) / full image area, rounded to 4 dp

    car_count           integer          not null default 0,
    motorcycle_count    integer          not null default 0,
    bus_count           integer          not null default 0,
    truck_count         integer          not null default 0,
    bicycle_count       integer          not null default 0,

    created_at          timestamptz      not null default now(),  -- server insert time (not in the INSERT)

    -- Required by "ON CONFLICT (image_url)" in the pipeline (audit F04).
    -- NULLs never conflict in PostgreSQL; v1 never inserts a NULL image_url (F01),
    -- v0 can. image_url stays nullable so v0 runs behave as in the original setup.
    constraint cctv_traffic_image_url_key unique (image_url),

    constraint cctv_traffic_counts_nonneg check (
        car_count >= 0 and motorcycle_count >= 0 and bus_count >= 0
        and truck_count >= 0 and bicycle_count >= 0
    ),
    constraint cctv_traffic_vehicle_count_def check (
        vehicle_count = car_count + bus_count + truck_count
    ),
    constraint cctv_traffic_density_nonneg check (density >= 0)
    -- No upper bound on density: overlapping boxes can push it above 1 (audit F23).
);

create index if not exists cctv_traffic_location_ts_idx on public.cctv_traffic (location, "timestamp");
create index if not exists cctv_traffic_ts_idx          on public.cctv_traffic ("timestamp");

comment on table  public.cctv_traffic is 'One row per stored CCTV frame. Written by scrape_pipeline.py.';
comment on column public.cctv_traffic.vehicle_count is 'car_count + bus_count + truck_count (motorcycles and bicycles excluded)';
comment on column public.cctv_traffic.density is 'sum of vehicle box areas / full screenshot area; boxes may overlap, so values > 1 are possible';
comment on column public.cctv_traffic.traffic_jam_label is 'density > 0.20; threshold not validated';

-- 3. Security: the pipeline connects as the database owner (postgres), which bypasses RLS.
--    Enabling RLS with no policies blocks the public REST API (anon/publishable key)
--    from reading or writing this table.
alter table public.cctv_traffic enable row level security;
