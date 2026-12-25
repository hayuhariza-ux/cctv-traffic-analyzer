# Stage 3c: Replacement Cameras and Direct Stream Capture

**Date:** 2026-12-25 · **Pipeline version:** `1.3.0-stage3c`
**Why:** the 6 Bali Tower cameras failed in all 50 runs of 12-25 Dec; GitHub's runners cannot connect to the server.

## Cameras

| Removed (kept in `UNREACHABLE_CCTV`) | Added | Published on |
|---|---|---|
| GBK_Senayan_Park, GBK_Sudirman, GBK_Asia_Afrika | JORRS_KM_22, JORRS_KM_24, JORRS_KM_27 (Jakarta, JORR South toll road) | bpjt.pu.go.id/cctv |
| Depan_Gedung_DPR, Karet, Kuningan_Barat | Jogja_Gondomanan_Selatan, Jogja_Wirosaban_Utara, Jogja_Jati_Kencana_Barat (Yogyakarta intersections) | cctv.jogjakota.go.id |

`Cawang_KM_0` and `JORR_KM_49` are unchanged. The new cameras have new `location` names; no schema change.
The kilometre in the BPJT list and in the picture can differ slightly (list 22+400, picture 22+050).

## Reachability from a GitHub-hosted runner (one test each, 2026-12-25 about 20:00-20:10 WIB)

| Source | Frames obtained / tested |
|---|---|
| Yogyakarta city, fixed-view intersections | 28 / 28 |
| JORR South | 16 / 16 |
| Tanjung Priok access | 14 / 14 |
| JORR W1 | 6 / 7 |
| 6 Tol Dalam Kota | 7 / 8 |
| Becakayu | 8 / 10 |
| Jasa Marga entries of the BPJT list (47, incl. Dalam Kota) | 0 / 47 (HTTP 404; list dated 2026-05-11) |
| Bali Tower | connection timeout |

One test at one time of day says nothing about long-term availability; use V8 in `sql/verify_setup.sql` after some days.

## Code

- `.m3u8` URLs are read directly with `requests` (TLS verified) and decoded with OpenCV: newest segment, last frame, native resolution. No browser, no waiting time. Other URLs still use Playwright.
- Frames from direct streams are checked for darkness and for age (`stream_stale` if the newest segment is > 300 s old, when the server reports it; the Yogyakarta server does not).
- They are stored as JPEG (quality 95); YOLO reads the same file.

## Consequences for the research

- **Do not pool cameras without a site effect:** toll roads (no motorcycles) and city intersections (red-light queues, many motorcycles) have different density levels, resolutions and view angles. The 0.20 congestion threshold is not calibrated for any of them.
- In the night test pictures YOLO counted far fewer motorcycles than are visible at intersections. Not quantified yet; it needs annotated frames (Stage 4).
- The dataset no longer covers Jakarta only.
- Terms of use of the BPJT and Yogyakarta streams for automated research use have **not** been confirmed. Ask the operators before publishing images.
- Cameras labelled ANPR (licence plate reading) in Yogyakarta were left out on purpose.
