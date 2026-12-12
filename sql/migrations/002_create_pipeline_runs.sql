-- ============================================================================
-- 002_create_pipeline_runs.sql
-- One row per pipeline run, written at the end of scrape_pipeline.py (>= 1.2.0).
-- Gives the true denominator for capture success (audit F08) and hourly coverage
-- (docs/B2_ACTIONS_BASELINE.md) without depending on 7-day Actions artifacts.
-- Does not touch cctv_traffic. Safe to re-run.
-- ============================================================================

create table if not exists public.pipeline_runs (
    id                  bigint generated always as identity primary key,
    run_id              text,            -- GITHUB_RUN_ID (NULL for local runs)
    run_attempt         integer,
    event               text,            -- schedule | workflow_dispatch | NULL (local)
    git_sha             text,
    pipeline_version    text,
    slot                timestamptz,     -- hourly sampling slot (WIB hour, floored) the run belongs to
    started_at          timestamptz,
    finished_at         timestamptz,
    cameras_planned     integer not null,  -- cameras attempted in this run (after skipping)
    cameras_skipped     integer not null default 0,  -- already stored earlier in the same slot
    captured            integer not null,
    capture_failures    integer not null,
    frames_rejected     integer not null default 0,
    rows_written        integer not null,
    processing_failures integer not null,
    exit_code           integer,
    summary             jsonb,           -- full run_summary.json (per-camera status, validation, timings)
    recorded_at         timestamptz not null default now()
);

create index if not exists pipeline_runs_slot_idx on public.pipeline_runs (slot);

comment on table public.pipeline_runs is 'One row per scrape_pipeline.py run. Written best-effort at the end of the run.';

alter table public.pipeline_runs enable row level security;
