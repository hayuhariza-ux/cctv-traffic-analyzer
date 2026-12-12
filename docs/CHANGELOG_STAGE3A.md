# Stage 3a: Frame Validation (audit F13)

**Date:** 2026-12-12
**Pipeline version:** `1.1.0-stage3a`
**Why:** the first production run (`docs/FIRST_RUN_2026-12-12.md`) stored the JORR_KM_49 player's loading screen ("Your live stream will play automatically…") as an observation with 0 vehicles and density 0, indistinguishable from an empty road.

## What changed

After the existing waits and player-error checks, and before the screenshot, each capture attempt now:

1. **Probes the page for 2 s** (`PROBE_JS`). It watches the largest `<video>` and reports whether its `currentTime` advances, its intrinsic size, its on-screen rectangle, and whether the loading overlay text is visible.
2. Takes the screenshot as before.
3. **Computes image statistics** on a 320-px-wide grayscale copy: share of near-black pixels (< 16), mean, std.
4. **Assesses the frame** (`assess_frame`, a pure function). Rejection reasons:

| Reason | Rule |
|---|---|
| `loading_overlay_visible` | the "live stream will play automatically" text is visible |
| `video_has_no_frames` | a `<video>` exists but `videoWidth` is 0 |
| `video_not_advancing` | `currentTime` advanced < 0.2 s in 2 s |
| `mostly_dark` | near-black share > `MAX_DARK_FRACTION` (default 0.95) |
| `image_unreadable` | the screenshot cannot be decoded |

"Unknown" never rejects: no `<video>` found (it may sit in an iframe), probe error, or the video element replaced during the probe.

**Modes** (`FRAME_VALIDATION`):
- `enforce` (default): a rejected attempt counts as a failed attempt and is retried. The screenshot is kept locally as `*_rejected.png` (included in the run artifact) and is neither uploaded nor inserted.
- `record`: the frame is stored as before; the reasons only appear in `run_summary.json`. Useful for re-calibrating thresholds.
- `off`: Stage 2 behaviour (no probe, no extra 2 s).

`run_summary.json` gains `frame_validation` (settings), per camera `validation` (probe, stats, reasons) and `rejections` (one entry per rejected attempt), and `totals.frames_rejected`. No database schema change.

**Cost:** +2 s per successful attempt (the probe), run concurrently across cameras.

## Evidence used for the thresholds

| Source | Near-black share | Probe |
|---|---|---|
| Real Cawang_KM_0 frame, first production run | **0.314** (black letterbox included) | `time_advance` 2.017 s, `videoWidth` 704, overlay not visible (live page, 2026-12-12 18:3x WIB) |
| JORR_KM_49 loading screen, first production run | **0.987** | overlay visible, no `<video>` element (live page, same session) |

- Image statistics come from 320×180 thumbnails of the stored frames (kept as test fixtures in `tests/fixtures/`).
- Probe results come from running the exact `PROBE_JS` string in a browser on the live pages.
- **`readyState` is recorded but not used.** On the Ant Media player it was 1 while the video was visibly playing in one observation and 4 in another.

## Limitations (not yet handled)

- **Bali Tower pages have not been inspected** (they time out from GitHub and could not be opened from the test browser). For them the image check is the only active rule until their structure is known.
- **A frame frozen at the source** (camera encoder stuck while the player keeps advancing `currentTime`) is not detected. That needs a comparison with the previous frame of the same camera.
- **Night frames:** the 0.95 threshold has not been checked on night images. Watch `validation.stats.dark_fraction` in night runs; use `record` mode if real night frames get rejected.
- Thresholds rest on 2 frames. They are conservative (wide margin on both sides) but not statistically calibrated.

## Tests

47 unit tests pass: 18 new, covering synthetic images, the two real thumbnails, every rule, all three modes, retry after a rejection, probe failure, run totals and config parsing.

## Production check (GitHub Actions run `48962961311`, 2026-12-12 17:23 WIB)

| Camera | Result |
|---|---|
| JORR_KM_49 | **rejected in all 3 attempts** (`loading_overlay_visible`, `mostly_dark`; one attempt also `video_has_no_frames`); nothing uploaded or inserted |
| Cawang_KM_0 | accepted on attempt 1; real road frame (checked visually); stored |
| 6 Bali Tower cameras | `Page.goto` timeout, as before (unrelated to validation) |

Totals: 8 cameras, 1 captured, 7 capture failures, `frames_rejected` = 3, 1 row written. Pipeline 150 s, of which capture 143 s.

New issue seen (not caused by this change): the accepted Cawang frame shows at least one clearly visible car plus smaller distant vehicles, yet YOLO reported **0 vehicles**. That is a detection-recall problem (audit F20: the video fills only part of the 1280×720 screenshot, and the nano model runs at 640 px). It needs Stage 4 (clipping to the video, F14, and evaluation against labels) and is not addressed here.
