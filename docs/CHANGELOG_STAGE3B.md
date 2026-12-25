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

## Checked on GitHub (2026-12-12, 17:49 WIB)

- Manual pipeline run `48965194891`: success, and a row in `pipeline_runs` with slot `17:00 WIB`, 8 cameras planned, 1 captured, 7 capture failures, 3 frames rejected, 1 row written, exit 0, 2 min 30 s.
- Keepalive run `48965196865`: success. `gh workflow list` afterwards shows all three workflows `active`, so the `actions: write` token is sufficient.
- **Scheduled triggers: none observed yet.** By 17:49 WIB, about 3.5 h after the first push, no `schedule` event had run, so the 18:13 and 18:43 WIB triggers are the first real test.

## Scheduled triggers: first check (2026-12-12, 19:28 WIB)

**No scheduled run has fired.** Every run so far is `workflow_dispatch` (manual) or `push` (Tests). `pipeline_runs` holds a single row, the manual run at 17:50 WIB.

- Expected triggers since the workflow reached `main`: the hourly cron at 16:00 and 17:00 WIB (08:19–10:49 UTC), then 18:13, 18:43 and 19:13 WIB after the switch to `13,43 * * * *`. That is **5 expected, 0 fired**.
- Repository-side causes ruled out: default branch `main`; workflow state `active`; the cron in the file on GitHub is `13,43 * * * *`; the repository is public and neither archived nor disabled.
- Interpretation: GitHub's scheduler is not starting this repository's schedule (best-effort service). This matches the original deployment (44.8% of slots, `B2_ACTIONS_BASELINE.md`), but here it is worse: 0 of 5 in the first hours. New repositories sometimes see an initial delay; that alone is not a reliable basis for data collection.
- Next step, needing a decision by the repository owner: trigger runs from outside GitHub's scheduler, either (a) an external cron service calling the `workflow_dispatch` API with a fine-grained token limited to this repository and "Actions: write", or (b) a self-hosted runner with system cron. Option (b) on a machine in Indonesia would also address the suspected geoblocking of Bali Tower, JakCCTV and Bina Marga (`docs/CAMERA_SOURCES.md`).

## Trigger source and API-triggered runs (2026-12-12, 19:41–19:48 WIB)

Version 1.2.1 records the trigger in `pipeline_runs.trigger_source` (migration 003, applied). The workflow accepts a `source` input, so an external scheduler can call the `workflow_dispatch` API, and any source other than `manual` behaves like a scheduled run. Guide and comparison design: `docs/SCHEDULING_OPTIONS.md`; query V10.

Live check with two API-triggered runs (`source = api-test`) in the same slot:

| Run | Started (WIB) | Cameras planned / skipped | Rows written | Exit |
|---|---|---|---|---|
| `48975314985` | 19:41 | 8 / 0 | 1 (Cawang) | 0 |
| `48975322498` | 19:44 (waited for the first: concurrency group) | 7 / **1** (Cawang already stored) | 0 | **1** |

- **Per-slot skipping works in production**: the second run did not re-capture Cawang.
- **Bug found and fixed (1.2.2):** the second run exited 1 ("data loss") because it wrote 0 new rows, although the slot already held data. Exit 1 for zero rows now applies only when no camera is stored for the slot. Regression tests added (64 pass). The `exit_code = 1` row for `48975322498` in `pipeline_runs` is kept as recorded under 1.2.1.

## How to measure the effect

After ≥ 7 days, run V8 and V9 in `sql/verify_setup.sql`. Compare:
- the share of slots with ≥ 1 run (V9) against **44.8%** in the original deployment;
- the coverage per WIB hour, especially 07:00–09:00, against the per-hour table in `B2_ACTIONS_BASELINE.md`.

Different time periods and repositories are compared, so report it descriptively, not as a controlled experiment.

## If coverage is still poor

Next option: an external trigger (for example a cron service calling the `workflow_dispatch` API with a fine-grained token limited to this repository and "Actions: write"), or a self-hosted runner. Both need a setup step by the repository owner.

## Tests

60 unit tests pass (13 new).

## Source outages are no longer reported as pipeline failures (1.2.3, 2026-12-25)

**Seen live:** 18 scheduled runs between 2026-12-17 23:04 and 2026-12-21 09:36 UTC ended red (for example `50179381717`). In all of them the database, model and workflow worked, but no camera delivered video: the 6 Bali Tower pages timed out (as in all 50 runs so far), and Cawang and JORR showed only the player's loading screen on all three attempts (in `50179381717` they timed out too). Cawang came back by itself on 2026-12-21 19:24 UTC, without a code change.

| Situation, no row stored | Before | 1.2.3 |
|---|---|---|
| Every camera failed on the source side; last row <= `MAX_DATA_GAP_HOURS` (24) old | exit 1 | exit 0 + GitHub warning |
| Same, but last row older than that, or its age unknown | exit 1 | exit 1 |
| Any fault on our side (browser launch, YOLO, upload, insert) | exit 1 | exit 1 |

- `run_summary.json` (and `pipeline_runs.summary`) gain `source_outage` and, during an outage, `data_gap_hours`. **For reliability analysis use `rows_written` or `source_outage`, not `exit_code` alone:** the meaning of `exit_code` changed in this version.
- Every run with unavailable cameras now shows a warning listing them, so a green run with 1 of 8 cameras is visible as such.
- Applied to the history above, the rule would leave 8 of the 18 runs green (with warning) and 10 red. This is a calculation from run times, not a measurement.
- Not fixed by this change: Bali Tower remains unreachable from GitHub-hosted runners (`CAMERA_SOURCES.md`, project docs). No extra data is collected.
