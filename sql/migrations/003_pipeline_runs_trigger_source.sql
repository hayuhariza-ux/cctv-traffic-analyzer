-- ============================================================================
-- 003_pipeline_runs_trigger_source.sql
-- Records who triggered each run (github-cron | cron-job.org | manual | local | ...),
-- so schedulers can be compared on the same data. Required by scrape_pipeline.py >= 1.2.1;
-- older versions keep working (the column is nullable). Safe to re-run.
-- ============================================================================
alter table public.pipeline_runs add column if not exists trigger_source text;
