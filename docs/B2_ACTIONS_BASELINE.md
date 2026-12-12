# B2: Operational Baseline from GitHub Actions History

**Date collected:** 2026-12-12
**Repository:** [`mmalik17/cctv-traffic-analyzer`](https://github.com/mmalik17/cctv-traffic-analyzer) (public; owner Muchammad Malik)
**Source:** GitHub REST API, unauthenticated, read-only (`/actions/runs`, `/actions/runs/{id}/jobs`, `/commits`, `/actions/workflows`). Raw run list: `data/actions_runs_mmalik17.csv` (646 rows).

This settles audit question **Q1** and provides part of baseline **B2**. Everything below is computed from the API data. Nothing is estimated.

---

## 1. Repository identity (Q1)

- The local folder `cctv-traffic-analyzer-main/` is **byte-identical** to `main` at commit **`11aeb41`** (15 Jun 2026). SHA-256 matches for all 5 files (`scrape_pipeline.py` = `77cce4d7…c8be62`).
- The repo belongs to **mmalik17**, not to `hayuhariza-ux`, which has no public repositories.
- 9 commits, all on 15 Jun 2026. **No `.env` or other secret file was ever committed** (every commit's file list checked). F29 is a prevention issue only; no key rotation is needed on that account.

## 2. The pipeline is not running

The workflow state is **`disabled_inactivity`**. GitHub automatically disables scheduled workflows in a public repository after 60 days with no repository activity. The last commit was 15 Jun and the last run was **14 Aug 2026 14:49 UTC**. **No data has been collected for about 4 months.**

## 3. Runs

| | Count |
|---|---|
| All runs | 646 (645 `schedule`, 1 `workflow_dispatch`) |
| Period | 15 Jun 2026 15:45 UTC to 14 Aug 2026 14:49 UTC (60 days) |
| Commit | `11aeb41` (645 runs), `34f0277` (1 run) |
| Conclusion `success` | 642 (99.4%) |
| Ended at the 15-minute job timeout | 4 (2 reported `failure`, 2 `cancelled`; 2 of the 4 never got a runner) |
| Re-runs | 0 |

**Caveat (F02):** `success` only means the process exited 0. The original code exits 0 even when captures, uploads or inserts fail, so this number says nothing about data actually written.

## 4. Scheduling: the "hourly" pipeline ran in fewer than half the hours

The cron is `0 * * * *` (every hour). Over the 60 days:

| Metric | Value |
|---|---|
| Hourly slots in the period | 1,440 |
| Slots with a run | **645 (44.8%)** |
| Slots with no run | 795 (55.2%) |
| Slots with more than one run | 0 |
| Gap between consecutive runs | median 1.99 h, p90 3.73 h, p99 5.45 h, max 6.49 h |
| Start minute within the hour | median 28, p90 56 (runs start anywhere in the hour, not at :00) |
| Runs per week | 44, 59, 63, 71, 85, 77, 73, 94, 79 (rising, but never close to 168) |

### Coverage is uneven by hour of day, worst at the morning peak

Share of the 60 days on which the slot for that WIB hour had a run:

| WIB hour | 00 | 01 | 02 | 03 | 04 | 05 | 06 | 07 | 08 | 09 | 10 | 11 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| Runs | 36 | 26 | 37 | 35 | 43 | 41 | 42 | 17 | **8** | 23 | 14 | 16 |
| Coverage | 60% | 43% | 62% | 58% | 72% | 68% | 70% | 28% | **13%** | 38% | 23% | 27% |

| WIB hour | 12 | 13 | 14 | 15 | 16 | 17 | 18 | 19 | 20 | 21 | 22 | 23 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| Runs | 23 | 22 | 17 | 22 | 23 | 29 | 29 | 21 | 33 | 23 | 40 | 25 |
| Coverage | 38% | 37% | 28% | 37% | 38% | 48% | 48% | 35% | 55% | 38% | 67% | 42% |

**Research implication:** the dataset over-represents the night (04:00–06:00 WIB, about 70%) and under-represents the morning rush (08:00 WIB, 13%: 8 runs in 60 days). Hourly averages and "peak hour" patterns from this data are biased by **when GitHub ran the job**, not only by traffic. 07:00–08:00 WIB is 00:00–01:00 UTC, a slot where GitHub's scheduler is known to be busy. This is a measured fact about the runs; that the cause is scheduler load is an interpretation.

## 5. Job duration

Only runs from **30 Jul to 14 Aug 2026 (n = 207)** have a usable duration. For older runs, `updated_at` was rewritten in Dec 2026 when GitHub deleted their logs. Job start/end for a systematic sample of 21 of these runs (every 10th) agrees with the run-level values.

| | Minutes |
|---|---|
| p5 | 4.47 |
| Median | **4.77** |
| p95 | 5.41 |
| Max | 15.05 (timeout) |

This is the whole job (checkout, dependency install, pipeline). **Per-step times are no longer available**, because step details and logs have expired (GitHub keeps logs for 90 days).

## 6. What B2 cannot provide anymore

- **Per-camera capture success** and the `PIPELINE TIMING SUMMARY` lines were only in the logs, and the logs are deleted. Capture success must come from the database (`sql/baseline_audit_queries.sql`, Q9 proxy) or from new runs that write `run_summary.json` (Stage 2).
- **Install vs. pipeline time split (F30).** Same reason.

## 7. Consequences for the plan

1. **Deployment needs a repository you control.** Stage 2 cannot be pushed to `mmalik17/cctv-traffic-analyzer` without the owner's permission. Options: (a) fork or copy into your own account with your own Supabase project and secrets; (b) the owner adds you as a collaborator. If the data must go into the **same** Supabase database, you need its credentials from the owner.
2. **The scheduler is now the biggest data-quality problem**, bigger than any single code bug: more than half of the hours are missing and the morning peak is the least sampled. Options to evaluate: an external trigger (a cron service calling the `workflow_dispatch` API), a self-hosted runner, or a small VM with system cron. Each run should record its intended slot so coverage can be measured.
3. **Keep-alive:** a scheduled workflow in a public repo stops after 60 days without commits. The chosen setup must avoid this (a private repo, an external trigger, or periodic activity).
4. Any analysis of the existing June–August data should weight or stratify by hour and report per-hour sample sizes.
