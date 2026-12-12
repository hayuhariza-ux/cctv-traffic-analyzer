# Stage 3b: Reliable Hourly Sampling

**Date:** 2026-12-12
**Pipeline version:** `1.2.0-stage3b`
**Why:** in the original deployment only 44.8% of hourly slots got a run, and the 08:00 WIB slot only 13% (`docs/B2_ACTIONS_BASELINE.md`); the workflow was then auto-disabled after 60 days. In the new repo, the first scheduled run had still not fired ~2.5 h after the workflow was pushed.

## Changes

| Change | Where | Verification |
|---|---|---|
| Cron fires twice per hour, at :13 and :43 (away from the busy :00) | `pipeline.yml` | YAML parses; firing **not yet observed** |
| Every run belongs to an hourly **slot** (current WIB hour, floored), recorded in `run_summary.json` and `pipeline_runs` | `scrape_pipeline.py` | unit tests |
| Scheduled runs (`SKIP_DONE_CAMERAS=true`) skip cameras that already have a row in the current slot, so the second trigger only retries what is missing; at most one stored observation per camera per hour. If every camera is done, the run exits 0 without capturing. If the check itself fails, every camera is captured (fail open). Manual runs never skip | `scrape_pipeline.py`, `pipeline.yml` | unit tests; SQL tested on PostgreSQL 16 |
| New table `pipeline_runs`: one row per run (event, slot, timings, per-camera totals, full summary JSON). Gives capture-success denominators and coverage that outlive 7-day artifacts (F08). Written best effort: a failure is logged and does not change the exit code | `sql/migrations/002_create_pipeline_runs.sql` | applied to Supabase `zpwclxylhxxoschknmia`; insert tested on PostgreSQL 16 |
| `Keepalive` workflow (1st and 15th of each month) re-enables `pipeline.yml` and itself through the GitHub API, which restarts the 60-day inactivity count without commits | `.github/workflows/keepalive.yml` | **effect over 60 days not testable now**; the run itself can be triggered manually |
| Coverage queries V8 (share of hourly slots with an observation, per camera) and V9 (runs per slot) | `sql/verify_setup.sql` | run on PostgreSQL 16 |

## How to measure the effect

After ≥ 7 days, run V8 and V9 in `sql/verify_setup.sql`. Compare:
- the share of slots with ≥ 1 run (V9) against **44.8%** in the original deployment;
- the coverage per WIB hour, especially 07:00–09:00, against the per-hour table in `B2_ACTIONS_BASELINE.md`.

Different time periods and repositories are compared, so report it descriptively, not as a controlled experiment.

## If coverage is still poor

Next option: an external trigger (for example a cron service calling the `workflow_dispatch` API with a fine-grained token limited to this repository and "Actions: write"), or a self-hosted runner. Both need a setup step by the repository owner.

## Tests

60 unit tests pass (13 new).
