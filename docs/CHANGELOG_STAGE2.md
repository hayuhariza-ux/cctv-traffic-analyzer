# Stage 2: Fixes for Confirmed Defects

**Date:** 2026-12-12
**Pipeline version:** `1.0.0-stage2` (written into every `run_summary.json`)
**Baseline preserved:** `baseline/scrape_pipeline_v0.py` is the original `scrape_pipeline.py` with only line endings changed (CRLF → LF; the original CRLF file has SHA-256 `77cce4d7…c8be62`, and commit `ebf0e8a` holds it byte-identical). It is kept for the offline comparison (B3) and must not be edited.

Finding IDs refer to `docs/BASELINE_AUDIT.md`.

---

## 1. What did not change (backward compatibility)

- Database schema and the `INSERT … ON CONFLICT (image_url)` statement are character-for-character the same SQL.
- `vehicle_count` still means `car + bus + truck` (F06 is waiting on your decision, Q3).
- The density formula, `DENSITY_THRESHOLD = 0.20`, the `yolo26n.pt` weights and `conf = 0.3` are unchanged.
- The camera list, viewport, waits, retry count and player-error strings are unchanged. Capture *timing behaviour* is the same as v0 (F11 and F12 are not touched yet).
- The storage key format `{location}_{md5[:8]}_{YYYYmmdd_HHMMSS}.png` is unchanged.
- The console log keeps the same lines (`Captured successfully`, `Failed after N attempt(s)`, `PIPELINE TIMING SUMMARY`), so one log parser works for both versions (B2).

## 2. Changes

| ID | Change | Files | Verification |
|---|---|---|---|
| F10 | Browser launch, context and page creation are inside the protected block; `browser.close()` errors are logged, not raised; `gather(return_exceptions=True)` plus a converter, so one camera can never abort the others | `scrape_pipeline.py` | Unit-tested (launch failure, close failure, escaped exception) |
| F02 | `insert_full_row()` returns `True` only after commit. Every stage failure is counted. Exit code: **2** if the DB is unreachable or config is missing, **1** if zero rows were written, any captured frame failed to be stored, or the capture-failure share exceeds `MAX_CAPTURE_FAILURE_RATE` (default 1.0 = off), else **0**. v0 exited 0 in all of these cases | `scrape_pipeline.py` | Unit-tested |
| F01 | No row is written unless the raw image was uploaded. If only the annotated upload fails, the row is written with `annotated_image_url = NULL` and a warning (the raw image is the evidence; the annotation can be regenerated) | `scrape_pipeline.py` | Unit-tested |
| F26 (part) | Upload retry: up to 3 attempts, backoff 1 s then 2 s, on network errors, 5xx and 429. Other 4xx responses are not retried | `scrape_pipeline.py` | Unit-tested |
| F03 | `timestamp` is sent as `2026-12-12T08:00:00+07:00`. A `timestamptz` column now stores the correct instant; a `timestamp` column stores the same wall-clock value as before | `scrape_pipeline.py` | Unit-tested (format). DB behaviour was tested in Stage 1 on PostgreSQL 16 |
| F09 | One instant, taken just before the screenshot, is used for both the filename and the `timestamp` column (v0: attempt start vs. after screenshot, ≥10 s apart) | `scrape_pipeline.py` | Unit-tested |
| F17 | One YOLO inference per image (v0 ran two) | `scrape_pipeline.py` | Unit-tested; measured (section 3) |
| F18 | The annotated JPEG draws only bicycle/car/motorcycle/bus/truck | `scrape_pipeline.py` | Checked visually on `bus.jpg`: people no longer boxed |
| F21 | Start-up check that `model.names` maps 1/2/3/5/7 to the expected labels; mismatch stops the run | `scrape_pipeline.py` | Unit-tested; passes on `yolo26n.pt` |
| F25 | Content type follows the extension (`.jpg` → `image/jpeg`) | `scrape_pipeline.py` | Unit-tested |
| (new) | Upload also sends the key in the `apikey` header, so Supabase's new `sb_secret_` keys work (they are accepted in `Authorization` only when it equals `apikey`); legacy `service_role` keys work as before | `scrape_pipeline.py` | Unit-tested (headers). Not yet run against Supabase |
| F28 | Dead `query_rows()` removed from the scraper. `read_pipeline.py` uses half-open day intervals `[d 00:00, d+1 00:00)` | both | Query parameters checked with a mock |
| F31 | Empty env vars (an unset GitHub secret becomes `""`) fall back to defaults; missing required vars give a clear message and exit 2 | both | Unit-tested |
| F19 (part) | `run_summary.json` records model path, weights SHA-256, conf, imgsz, ultralytics and torch versions; YOLO settings are configurable via env vars | `scrape_pipeline.py` | Checked in an end-to-end run |
| F06 (code only) | One counting function (`compute_metrics`) instead of three copies | `scrape_pipeline.py` | Unit-tested |
| F04 | Schema committed: `sql/migrations/001_create_cctv_traffic.sql` (UNIQUE `image_url`, consistency checks, DB time zone `Asia/Jakarta`, RLS on) plus `sql/verify_setup.sql` | `sql/` | Applied twice on PostgreSQL 16; v1 and v0-style inserts, ON CONFLICT update and CHECK rejection tested |
| F29 | `.gitignore` (`.env`, captures, weights, summaries) and `.env.example` | new files | n/a |
| F32 | Workflow: `concurrency` group; log captured with `pipefail`; `run_summary.json`, `pipeline.log` and the frames uploaded as artifacts (7 days) on every run; failure step prints the totals | `.github/workflows/pipeline.yml` | YAML parses. **Not yet run on GitHub** |
| F30 | CI installs CPU-only torch from `download.pytorch.org` before the requirements; Playwright browsers cached; versions pinned | `pipeline.yml`, `requirements.txt` | **Not yet run on GitHub** (that index is blocked in this workspace, so the install step itself is untested) |
| F33 | 29 unit tests with fakes for Playwright, Storage, PostgreSQL and YOLO; a separate `tests.yml` workflow runs them on push/PR with only `requests`, `python-dotenv`, `pytest` | `tests/`, `requirements-dev.txt`, `.github/workflows/tests.yml` | 29/29 pass locally |

### New per-run output: `run_summary.json`

For each camera it holds status, attempts, every failure reason, capture/YOLO/upload/insert seconds, metrics, whether the row was written, and which stage failed. It also holds run totals, the exit code, the model metadata and `GITHUB_RUN_ID` / `GITHUB_SHA`. Uploaded as a workflow artifact, this gives the **true denominator** for capture success that the database cannot provide (F08), without a schema change.

## 3. Measurements

### 3.1 Offline YOLO-stage benchmark: smoke test only, **not the baseline**

`bench/offline_benchmark.py` runs v0 (`analyze_image` + second inference + save) and v1 (single inference + metrics + vehicle-only save) on the same images, alternating the order each repetition.

| | v0 | v1 |
|---|---|---|
| Median latency per image | 0.128 s | 0.064 s |
| p95 | 0.136 s | 0.075 s |
| Paired median ratio v0/v1 | | 1.96× |
| Stored metrics identical? | | **Yes** (all 8 fields, both images) |

Conditions: 2 images (`bus.jpg`, `zidane.jpg` from Ultralytics, **not Jakarta CCTV frames**), 10 repetitions, cloud workspace with 2 CPU cores, Python 3.13, ultralytics 8.4.234, torch 2.15.0 (CPU execution), `yolo26n.pt` SHA-256 `9b09cc8b…4fef`.

Interpretation: the roughly 2× figure is what removing one of two identical inferences predicts, and it applies to the YOLO stage only. The audit estimated this stage at about 1 s per run against capture times of tens of seconds, so **the effect on total run time is expected to be small**. It has not been measured on GitHub runners or on CCTV frames. The real B3 result needs the frozen Q13 frame set.

### 3.2 Not measured yet

Capture success rate, total run time on GitHub, install-step duration (F30), memory. All of these need either the B2 Actions history or runs of this version on GitHub.

## 4. How to run

```bash
pip install -r requirements-dev.txt && python -m pytest -q tests          # unit tests, no credentials
python bench/offline_benchmark.py --images <frozen_frames_dir> --reps 5    # B3, needs ultralytics
python scrape_pipeline.py                                                  # needs .env (see .env.example)
```

## 5. Risks and things to watch after deploying

1. **The job will now turn red** when data is lost. That is intended. If one camera is often down, the job stays green by default (`MAX_CAPTURE_FAILURE_RATE=1.0`); lower it once B2 shows normal failure rates.
2. **Timestamp mixing (F03).** Only relevant when writing into the original (mmalik17) database: if its `timestamp` is `timestamptz`, rows written by v1 are correct while older rows are 7 h late, so run Q1/Q3 of `sql/baseline_audit_queries.sql` first. A **new** database created with `sql/migrations/001_create_cctv_traffic.sql` is not affected (column `timestamptz`, database time zone `Asia/Jakarta`).
3. **Rows without a raw image are no longer written (F01).** Row counts can drop slightly compared with v0; those rows had no evidence image.
4. **CPU torch install (F30)** is untested here. If the first GitHub run fails at "Install dependencies", remove the `--index-url` line; everything else still works.
5. **Baseline order.** The audit planned ≥48 runs of the original code before behavioural fixes. The original deployment's Actions logs, which could have served instead, have expired (see `docs/B2_ACTIONS_BASELINE.md`), so in a new deployment the fair live comparison is v0 and v1 run in the same repo and database, over matched hours. The offline comparison (B3) is unaffected, because v0 is kept in `baseline/`.

## 6. Next (Stage 3 candidates)

- F11/F12: one browser per run, readiness check on the `<video>` element instead of fixed waits (measure before/after with `run_summary.json`).
- F13/F14: frame validation (dark/uniform/frozen) and screenshot clipped to the video element.
- Schema migrations (after B1 results): failure records, `total_detections`, model metadata columns, natural key.
