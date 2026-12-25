"""
Jakarta Traffic Analysis — Scrape Pipeline (v1, Stage 2)
Scrapes CCTV images, runs YOLO analysis, uploads to Supabase.
Run on schedule via GitHub Actions.

Stage 2 changes relative to baseline/scrape_pipeline_v0.py (see docs/CHANGELOG_STAGE2.md):
  F10  one camera's browser failure no longer aborts the whole run
  F02  insert/upload failures are counted; the process exits non-zero on data loss
  F01  no row is written unless the raw image was uploaded; uploads are retried
  F03  timestamps are sent with an explicit +07:00 offset
  F09  filename time and `timestamp` column come from the same instant
  F17  YOLO runs once per image (was twice)
  F18  annotated image draws only the counted vehicle classes
  F21  class map is checked against model.names at start-up
  F25  annotated JPEG is uploaded as image/jpeg
  F28  dead query_rows() removed (read_pipeline.py has the live copy)
  F31  empty env vars (unset GitHub secrets) fall back to defaults
  +    run_summary.json with per-camera status, timings and model metadata

Unchanged on purpose: database schema, SQL statement, `vehicle_count` definition
(car + bus + truck), density formula, DENSITY_THRESHOLD, YOLO weights and conf.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import platform
import re
import sys
import tempfile
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from urllib.parse import urljoin, urlsplit

import requests
from dotenv import load_dotenv

PIPELINE_VERSION = "1.3.0-stage3c"

# ── Constants ───────────────────────────────────────────
WIB = timezone(timedelta(hours=7))

# CCTV Mapping: url → human-readable location name.
# .m3u8 URLs are read directly (no browser); any other URL is opened with Playwright.
CCTV_MAPPING = {
    # Jakarta toll roads: streaming-cct.co.id player pages
    "https://streaming-cct.co.id/LiveApp/play.html?name=258587986295618618480038": "Cawang_KM_0",
    "https://streaming-cct.co.id/LiveApp/play.html?name=716294693568887939935263": "JORR_KM_49",
    # Jakarta, JORR South: streams listed on the BPJT page https://bpjt.pu.go.id/cctv
    "https://pub2.hk-opt.com/LiveApp/streams/269363542266933731794240.m3u8": "JORRS_KM_22",
    "https://pub2.hk-opt.com/LiveApp/streams/222888349210580537521273.m3u8": "JORRS_KM_24",
    "https://pub2.hk-opt.com/LiveApp/streams/965292045493317236595034.m3u8": "JORRS_KM_27",
    # Yogyakarta intersections, fixed views: city map https://cctv.jogjakota.go.id
    "https://cctvjss.jogjakota.go.id/atcs/ATCS_Simpang_Gondomanan_View_Selatan.stream/playlist.m3u8": "Jogja_Gondomanan_Selatan",
    "https://cctvjss.jogjakota.go.id/atcs/ATCS_Simpang_Wirosaban_View_Utara.stream/playlist.m3u8": "Jogja_Wirosaban_Utara",
    "https://cctvjss.jogjakota.go.id/atcs/ATCS_Simpang_JatiKencana_Fix.stream/playlist.m3u8": "Jogja_Jati_Kencana_Barat",
    # add more url: location pairs here
}

# Not captured. All 6 failed in all 50 runs of 2026-12-12..25: connections from GitHub's
# runners to cctv.balitower.co.id time out. Move a line back to CCTV_MAPPING to use it again
# (e.g. on a self-hosted runner in Indonesia).
UNREACHABLE_CCTV = {
    "https://cctv.balitower.co.id/Gelora-017-700470_2/embed.html": "GBK_Senayan_Park",
    "https://cctv.balitower.co.id/Gelora-004-700047_2/embed.html": "GBK_Sudirman",
    "https://cctv.balitower.co.id/Gelora-005-700048_3/embed.html": "GBK_Asia_Afrika",
    "https://cctv.balitower.co.id/Bendungan-Hilir-003-700014_1/embed.html": "Depan_Gedung_DPR",
    "https://cctv.balitower.co.id/Karet-Tengsin-004-700085_4/embed.html": "Karet",
    "https://cctv.balitower.co.id/Kuningan-Barat-003-705052_2/embed.html": "Kuningan_Barat",
}

VEHICLE_CLASSES   = {1: "bicycle", 2: "car", 3: "motorcycle", 5: "bus", 7: "truck"}
MOTORIZED_4W      = {"car", "bus", "truck"}   # definition of `vehicle_count` (F06: unchanged)
DENSITY_THRESHOLD = 0.20

ERROR_PATTERNS = ["Could not play video", "Code:404", "Playback error"]
LOADING_TEXT   = "Your live stream will play automatically"

# ── Frame validation (Stage 3a, audit F13) ──────────────
# Calibrated on the first production run (2026-12-12): a real Cawang frame had 31.4%
# near-black pixels (letterbox included), the JORR loading screen 98.7%.
VALIDATION_MODES   = ("enforce", "record", "off")
DARK_LEVEL         = 16      # grayscale value below which a pixel counts as near-black
PROBE_INTERVAL_MS  = 2000    # how long to watch video.currentTime
MIN_TIME_ADVANCE_S = 0.2     # currentTime must advance at least this much in the interval

# Runs in the page. Watches the largest <video> for PROBE_INTERVAL_MS and reports
# whether it is actually playing, plus whether the loading overlay is visible.
# readyState is reported but NOT used: on the Ant Media player it stays 1 while playing.
PROBE_JS = """
async (ms) => {
  const pick = () => {
    const vs = [...document.querySelectorAll('video')];
    if (!vs.length) return null;
    return vs.map(v => { const r = v.getBoundingClientRect(); return {v, a: r.width * r.height}; })
             .sort((x, y) => y.a - x.a)[0].v;
  };
  const v0 = pick();
  const t0 = v0 ? v0.currentTime : null;
  await new Promise(r => setTimeout(r, ms));
  const v = pick();
  const re = /live stream will play automatically/i;
  const overlay = [...document.querySelectorAll('body *')].some(e =>
      re.test(e.textContent || '') && ![...e.children].some(c => re.test(c.textContent || '')) &&
      e.getClientRects().length > 0 && getComputedStyle(e).visibility !== 'hidden');
  const n = document.querySelectorAll('video').length;
  if (!v) return {video_found: false, video_count: n, overlay_visible: overlay};
  const r = v.getBoundingClientRect();
  return {video_found: true, video_count: n, video_width: v.videoWidth, video_height: v.videoHeight,
          time_advance: (v === v0 && t0 !== null) ? +(v.currentTime - t0).toFixed(3) : null,
          paused: v.paused, ready_state: v.readyState,
          rect: [r.x, r.y, r.width, r.height].map(Math.round), overlay_visible: overlay};
}
"""

CONTENT_TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg"}

INSERT_SQL = """
    INSERT INTO cctv_traffic (
        timestamp, location, web_url, image_url, annotated_image_url,
        traffic_jam_label, vehicle_count, density,
        car_count, motorcycle_count, bus_count, truck_count, bicycle_count
    ) VALUES (
        %(timestamp)s, %(location)s, %(web_url)s, %(image_url)s, %(annotated_image_url)s,
        %(traffic_jam_label)s, %(vehicle_count)s, %(density)s,
        %(car_count)s, %(motorcycle_count)s, %(bus_count)s, %(truck_count)s, %(bicycle_count)s
    )
    ON CONFLICT (image_url) DO UPDATE SET
        traffic_jam_label   = EXCLUDED.traffic_jam_label,
        vehicle_count       = EXCLUDED.car_count + EXCLUDED.bus_count + EXCLUDED.truck_count,
        density             = EXCLUDED.density,
        annotated_image_url = EXCLUDED.annotated_image_url,
        car_count           = EXCLUDED.car_count,
        motorcycle_count    = EXCLUDED.motorcycle_count,
        bus_count           = EXCLUDED.bus_count,
        truck_count         = EXCLUDED.truck_count,
        bicycle_count       = EXCLUDED.bicycle_count
"""


# ── Configuration ───────────────────────────────────────
class ConfigError(RuntimeError):
    pass


def env(name: str, default: str | None = None, required: bool = False) -> str | None:
    """Read an env var, treating "" (an unset GitHub secret) as missing (F31)."""
    value = os.environ.get(name)
    if value is None or value.strip() == "":
        if required:
            raise ConfigError(f"Required environment variable {name} is not set")
        return default
    return value.strip()


@dataclass(frozen=True)
class Config:
    supabase_url: str
    supabase_key: str
    bucket_name: str
    db_host: str
    db_port: str = "5432"
    db_name: str = "postgres"
    db_user: str = "postgres"
    db_password: str = ""
    model_path: str = "yolo26n.pt"
    conf: float = 0.3
    capture_retries: int = 3
    upload_retries: int = 3
    max_capture_failure_rate: float = 1.0   # >this share of cameras failing → exit 1
    frame_validation: str = "enforce"       # enforce | record | off  (F13)
    max_dark_fraction: float = 0.95         # reject frames with more near-black pixels than this
    output_dir: str = "cctv_captures"
    summary_path: str = "run_summary.json"
    max_data_gap_hours: float = 24.0        # source outage tolerated (exit 0 + warning) up to this gap; 0 = never
    skip_done_cameras: bool = False          # scheduled runs: skip cameras already stored this hour
    record_runs: bool = True                 # write one row per run to pipeline_runs (migration 002)


def load_config() -> Config:
    load_dotenv()
    return Config(
        supabase_url=env("SUPABASE_URL", required=True).rstrip("/"),
        supabase_key=env("SUPABASE_KEY", required=True),
        bucket_name=env("BUCKET_NAME", required=True),
        db_host=env("DB_HOST", required=True),
        db_port=env("DB_PORT", "5432"),
        db_name=env("DB_NAME", "postgres"),
        db_user=env("DB_USER", "postgres"),
        db_password=env("DB_PASSWORD", required=True),
        model_path=env("YOLO_MODEL", "yolo26n.pt"),
        conf=float(env("YOLO_CONF", "0.3")),
        capture_retries=int(env("CAPTURE_RETRIES", "3")),
        upload_retries=int(env("UPLOAD_RETRIES", "3")),
        max_capture_failure_rate=float(env("MAX_CAPTURE_FAILURE_RATE", "1.0")),
        frame_validation=_validation_mode(env("FRAME_VALIDATION", "enforce")),
        max_dark_fraction=float(env("MAX_DARK_FRACTION", "0.95")),
        output_dir=env("OUTPUT_DIR", "cctv_captures"),
        summary_path=env("RUN_SUMMARY_PATH", "run_summary.json"),
        max_data_gap_hours=float(env("MAX_DATA_GAP_HOURS", "24")),
        skip_done_cameras=_bool(env("SKIP_DONE_CAMERAS", "false")),
        record_runs=_bool(env("RECORD_RUNS", "true")),
    )


def _bool(value: str) -> bool:
    v = value.strip().lower()
    if v in ("1", "true", "yes", "on"):
        return True
    if v in ("0", "false", "no", "off"):
        return False
    raise ConfigError(f"expected a boolean, got {value!r}")


def _validation_mode(value: str) -> str:
    value = value.lower()
    if value not in VALIDATION_MODES:
        raise ConfigError(f"FRAME_VALIDATION must be one of {VALIDATION_MODES}, got {value!r}")
    return value


def log(msg: str) -> None:
    print(msg, flush=True)


def short_error(e: BaseException, limit: int = 200) -> str:
    return f"{type(e).__name__}: {str(e)[:limit]}"


# ── Time helpers (F03, F09) ─────────────────────────────
def now_wib() -> datetime:
    return datetime.now(WIB)


def db_timestamp(ts: datetime) -> str:
    """ISO-8601 with explicit offset, e.g. 2026-10-27T08:00:00+07:00.
    timestamptz columns store the correct instant; timestamp (no tz) columns
    ignore the offset and store the same wall-clock value as before."""
    if ts.tzinfo is None:
        raise ValueError("timestamp must be timezone-aware")
    return ts.astimezone(WIB).isoformat(timespec="seconds")


def build_filename(output_dir: str, location: str, url: str, ts: datetime, ext: str = ".png") -> str:
    url_hash = hashlib.md5(url.encode()).hexdigest()[:8]
    return f"{output_dir}/{location}_{url_hash}_{ts.astimezone(WIB).strftime('%Y%m%d_%H%M%S')}{ext}"


# ── Counting (single definition; F06 semantics unchanged) ─
def compute_metrics(class_ids, boxes_xyxy, orig_shape, threshold: float = DENSITY_THRESHOLD) -> dict:
    """Pure function reproducing the v0 arithmetic exactly.

    class_ids:  iterable of int class ids, in model output order
    boxes_xyxy: iterable of [x1, y1, x2, y2] floats, same order
    orig_shape: (height, width)
    """
    image_h, image_w = orig_shape
    total_image_area = image_w * image_h

    counts = {label: 0 for label in VEHICLE_CLASSES.values()}
    covered_area = 0
    for cls_id, (x1, y1, x2, y2) in zip(class_ids, boxes_xyxy):
        cls_id = int(cls_id)
        if cls_id not in VEHICLE_CLASSES:
            continue
        counts[VEHICLE_CLASSES[cls_id]] += 1
        covered_area += (x2 - x1) * (y2 - y1)

    density = round(covered_area / total_image_area, 4)
    return {
        "vehicle_count":     four_wheel_total(counts),
        "density":           density,
        "traffic_jam_label": density > threshold,
        "bicycle_count":     counts["bicycle"],
        "car_count":         counts["car"],
        "motorcycle_count":  counts["motorcycle"],
        "bus_count":         counts["bus"],
        "truck_count":       counts["truck"],
    }


def four_wheel_total(counts: dict) -> int:
    return sum(v for k, v in counts.items() if k in MOTORIZED_4W)


# ── YOLO ────────────────────────────────────────────────
def verify_class_map(names) -> None:
    """F21: fail fast if the weights' class ids don't match VEHICLE_CLASSES."""
    names = dict(names) if not isinstance(names, dict) else names
    mismatches = {i: (lbl, names.get(i)) for i, lbl in VEHICLE_CLASSES.items() if names.get(i) != lbl}
    if mismatches:
        raise ConfigError(f"Model class map mismatch (id: expected, got): {mismatches}")


def run_inference(model, filename: str, conf: float):
    """Single inference (F17). Same call signature as v0."""
    return model(filename, conf=conf, verbose=False)[0]


def metrics_from_result(result) -> dict:
    boxes = result.boxes
    return compute_metrics(
        boxes.cls.int().tolist(),
        boxes.xyxy.tolist(),
        result.orig_shape,
    )


def save_vehicle_annotation(result, out_path: str) -> None:
    """F18: draw only the classes that are counted."""
    cls_ids = result.boxes.cls.int().tolist()
    keep = [i for i, c in enumerate(cls_ids) if c in VEHICLE_CLASSES]
    result[keep].save(filename=out_path)


def file_sha256(path: str | None) -> str | None:
    if not path or not os.path.exists(path):
        return None
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def model_metadata(model, cfg: Config) -> dict:
    meta = {"model_path": cfg.model_path, "conf": cfg.conf, "imgsz": 640, "iou": "ultralytics-default"}
    ckpt = getattr(model, "ckpt_path", None) or cfg.model_path
    meta["model_sha256"] = file_sha256(ckpt)
    try:
        import ultralytics
        meta["ultralytics_version"] = ultralytics.__version__
    except Exception:
        pass
    try:
        import torch
        meta["torch_version"] = torch.__version__
    except Exception:
        pass
    return meta


# ── Frame validation (F13) ──────────────────────────────
class SourceUnavailable(RuntimeError):
    """The CCTV server did not deliver usable video (as opposed to a fault on our side)."""


class FrameRejected(RuntimeError):
    def __init__(self, reasons: list[str], validation: dict):
        super().__init__("frame rejected: " + ",".join(reasons))
        self.reasons, self.validation = reasons, validation


def frame_stats(path: str, dark_level: int = DARK_LEVEL, width: int = 320) -> dict | None:
    """Grayscale statistics on a downscaled copy of the screenshot. None if unreadable."""
    try:
        import numpy as np
        from PIL import Image
        with Image.open(path) as im:
            g = im.convert("L")
            g = g.resize((width, max(1, round(g.height * width / g.width))), Image.BILINEAR)
        a = np.asarray(g, dtype=np.float32)
        return {"dark_fraction": round(float((a < dark_level).mean()), 4),
                "mean": round(float(a.mean()), 2), "std": round(float(a.std()), 2)}
    except Exception:
        return None


def assess_frame(probe: dict | None, stats: dict | None,
                 max_dark_fraction: float = 0.95, min_advance: float = MIN_TIME_ADVANCE_S) -> list[str]:
    """Return rejection reasons (empty list = frame accepted). Pure function.

    probe: result of PROBE_JS, or None if the page could not be probed (not a reason to reject).
    stats: result of frame_stats, or None if the image could not be read.
    """
    reasons = []
    if probe:
        if probe.get("overlay_visible"):
            reasons.append("loading_overlay_visible")
        if probe.get("video_found"):
            if not probe.get("video_width"):
                reasons.append("video_has_no_frames")
            elif probe.get("time_advance") is not None and probe["time_advance"] < min_advance:
                reasons.append("video_not_advancing")
    if stats is None:
        reasons.append("image_unreadable")
    elif stats["dark_fraction"] > max_dark_fraction:
        reasons.append("mostly_dark")
    return reasons


async def probe_page(page, interval_ms: int = PROBE_INTERVAL_MS) -> dict | None:
    try:
        return await page.evaluate(PROBE_JS, interval_ms)
    except Exception as e:
        return {"probe_error": short_error(e, 120)}


# ── Direct HLS capture (Stage 3c) ───────────────────────
HLS_HEADERS   = {"User-Agent": "cctv-traffic-analyzer (+https://github.com/hayuhariza-ux/cctv-traffic-analyzer)"}
HLS_MAX_BYTES = 40_000_000
HLS_MAX_AGE_S = 300     # a newest segment older than this means the stream has stopped


def is_hls(url: str) -> bool:
    return urlsplit(url).path.endswith(".m3u8")


def fetch_hls_segment(url: str, http=requests) -> tuple[bytes, datetime | None]:
    """Download the newest media segment of a live HLS stream (TLS verified).
    Returns (bytes, server Last-Modified or None)."""
    def get(u):
        try:
            resp = http.get(u, headers=HLS_HEADERS, timeout=(10, 30))
        except requests.RequestException as e:
            raise SourceUnavailable(f"HLS request failed: {short_error(e, 120)}") from e
        if resp.status_code != 200:
            raise SourceUnavailable(f"HLS HTTP {resp.status_code}")
        return resp

    for _ in range(3):                       # master playlist → variant playlist → segment
        resp = get(url)
        if not resp.text.lstrip().startswith("#EXTM3U"):
            raise SourceUnavailable("HLS response is not a playlist")
        entries = [ln.strip() for ln in resp.text.splitlines() if ln.strip() and not ln.startswith("#")]
        if not entries:
            raise SourceUnavailable("HLS playlist is empty")
        target = urljoin(resp.url, entries[-1])
        if is_hls(target):
            url = target
            continue
        init = re.search(r'#EXT-X-MAP:URI="([^"]+)"', resp.text)
        head = get(urljoin(resp.url, init.group(1))).content if init else b""
        seg = get(target)
        if len(seg.content) > HLS_MAX_BYTES:
            raise SourceUnavailable("HLS segment too large")
        try:
            modified = parsedate_to_datetime(seg.headers["Last-Modified"])
        except (KeyError, TypeError, ValueError):
            modified = None
        return head + seg.content, modified
    raise SourceUnavailable("HLS playlists nested too deeply")


def decode_last_frame(data: bytes, out_path: str) -> dict:
    """Decode a media segment and save its last frame at native resolution."""
    import cv2
    fd, tmp = tempfile.mkstemp(suffix=".ts")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        cap = cv2.VideoCapture(tmp)
        frame, n = None, 0
        while True:
            ok, img = cap.read()
            if not ok:
                break
            frame, n = img, n + 1
        cap.release()
    finally:
        os.unlink(tmp)
    if frame is None:
        raise SourceUnavailable("HLS segment has no decodable frame")
    if not cv2.imwrite(out_path, frame, [cv2.IMWRITE_JPEG_QUALITY, 95]):
        raise RuntimeError(f"could not write {out_path}")
    return {"frames_in_segment": n, "width": frame.shape[1], "height": frame.shape[0]}


def capture_hls_once(url: str, location: str, output_dir: str, validation: str = "enforce",
                     max_dark_fraction: float = 0.95, fetch=fetch_hls_segment,
                     decode=decode_last_frame) -> tuple[str, datetime, dict]:
    data, modified = fetch(url)
    captured_at = now_wib()
    # JPEG: the source is already lossy H.264, and a 720p PNG is several times larger.
    # YOLO reads this same file, so the stored image is exactly what was analysed.
    filename = build_filename(output_dir, location, url, captured_at, ".jpg")
    info = {"mode": validation, "method": "hls", "stream": decode(data, filename)}
    if modified is not None:
        info["segment_age_s"] = round((captured_at - modified).total_seconds(), 1)
    if validation != "off":
        stats = frame_stats(filename)
        rejected = assess_frame(None, stats, max_dark_fraction)
        if info.get("segment_age_s", 0) > HLS_MAX_AGE_S:
            rejected.append("stream_stale")
        info.update(stats=stats, rejected_reasons=rejected)
        if rejected:
            log(f"  🚫 [{location}] Frame invalid: {', '.join(rejected)}"
                + ("" if validation == "enforce" else " (record mode: kept)"))
            if validation == "enforce":
                kept = filename.replace(".jpg", "_rejected.jpg")
                os.replace(filename, kept)
                info["rejected_file"] = kept
                raise FrameRejected(rejected, info)
    return filename, captured_at, info


# ── Capture (F10) ───────────────────────────────────────
def _default_playwright():
    from playwright.async_api import async_playwright
    return async_playwright()


async def _capture_once(p, url: str, location: str, output_dir: str,
                        validation: str = "enforce", max_dark_fraction: float = 0.95
                        ) -> tuple[str, datetime, dict]:
    browser = None
    try:
        browser = await p.chromium.launch(
            headless=True, args=["--no-sandbox", "--disable-setuid-sandbox"]
        )
        context = await browser.new_context(
            viewport={"width": 1280, "height": 720},
            user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
        )
        page = await context.new_page()

        await page.goto(url, timeout=45000, wait_until="domcontentloaded")
        log(f"  📄 [{location}] Page loaded, waiting 10s for stream...")
        await page.wait_for_timeout(10000)
        if await page.locator(f"text={LOADING_TEXT}").count() > 0:
            log(f"  ⏳ [{location}] Stream still loading, waiting 5s more...")
            await page.wait_for_timeout(5000)

        for pattern in ERROR_PATTERNS:
            if await page.locator(f"text={pattern}").count() > 0:
                raise RuntimeError(f"player error text: {pattern!r}")

        probe = await probe_page(page) if validation != "off" else None

        captured_at = now_wib()
        filename = build_filename(output_dir, location, url, captured_at)
        log(f"  📸 [{location}] Taking screenshot...")
        await page.screenshot(path=filename, full_page=False)

        info = {"mode": validation}
        if validation != "off":
            stats = frame_stats(filename)
            rejected = assess_frame(probe, stats, max_dark_fraction)
            info.update(probe=probe, stats=stats, rejected_reasons=rejected)
            if rejected:
                log(f"  🚫 [{location}] Frame invalid: {', '.join(rejected)}"
                    + ("" if validation == "enforce" else " (record mode: kept)"))
                if validation == "enforce":
                    kept = filename.replace(".png", "_rejected.png")   # kept locally for audit (artifact)
                    os.replace(filename, kept)
                    info["rejected_file"] = kept
                    raise FrameRejected(rejected, info)
        return filename, captured_at, info
    finally:
        if browser is not None:
            try:
                await browser.close()
            except Exception as e:  # closing must never mask the real outcome
                log(f"  ⚠️  [{location}] browser.close() failed — {short_error(e, 80)}")


async def capture_cctv(url: str, location: str, retries: int = 3, output_dir: str = "cctv_captures",
                       playwright_factory=_default_playwright, sleep=asyncio.sleep,
                       validation: str = "enforce", max_dark_fraction: float = 0.95) -> dict:
    t_start = time.monotonic()
    reasons = []
    rejections = []   # validation info of every rejected attempt
    for attempt in range(1, retries + 1):
        log(f"  🔄 [{location}] Retry attempt {attempt}..." if attempt > 1
            else f"  🌐 [{location}] Navigating to page...")
        try:
            if is_hls(url):          # direct stream: no browser needed
                filename, captured_at, info = await asyncio.to_thread(
                    capture_hls_once, url, location, output_dir, validation, max_dark_fraction)
            else:
                async with playwright_factory() as p:
                    filename, captured_at, info = await _capture_once(
                        p, url, location, output_dir, validation, max_dark_fraction)
            log(f"  ✅ [{location}] Captured successfully")
            return {
                "status": "ok", "location": location, "url": url,
                "captured_at": captured_at, "timestamp": db_timestamp(captured_at),
                "filename": filename, "attempts": attempt, "reasons": reasons,
                "capture_s": round(time.monotonic() - t_start, 3),
                "validation": info, "rejections": rejections,
            }
        except Exception as e:
            if isinstance(e, FrameRejected):
                rejections.append(e.validation)
            reasons.append(short_error(e))
            if attempt == retries:
                log(f"  ❌ [{location}] Failed after {retries} attempt(s) — {short_error(e, 80)}")
                break
            log(f"  ⚠️  [{location}] Attempt {attempt} failed, retrying in 2s...")
            await sleep(2)

    return {
        "status": "error", "location": location, "url": url,
        "reason": reasons[-1] if reasons else "unknown", "reasons": reasons,
        "timestamp": db_timestamp(now_wib()), "filename": None,
        "attempts": retries, "capture_s": round(time.monotonic() - t_start, 3),
        "rejections": rejections,
    }


async def capture_all(mapping: dict, cfg: Config, capture_fn=capture_cctv) -> list[dict]:
    tasks = [capture_fn(url, loc, retries=cfg.capture_retries, output_dir=cfg.output_dir,
                        validation=cfg.frame_validation, max_dark_fraction=cfg.max_dark_fraction)
             for url, loc in mapping.items()]
    raw = await asyncio.gather(*tasks, return_exceptions=True)
    results = []
    for (url, loc), r in zip(mapping.items(), raw):
        if isinstance(r, BaseException):   # should not happen, but never lose other cameras
            results.append({"status": "error", "location": loc, "url": url,
                            "reason": f"unhandled {short_error(r)}", "filename": None,
                            "attempts": None, "capture_s": None})
        else:
            results.append(r)
    return results


# ── Storage (F01, F25, F26 retry) ───────────────────────
def upload_image(cfg: Config, filename: str, retries: int | None = None,
                 http=requests, sleep=time.sleep) -> str | None:
    if not filename or not os.path.exists(filename):
        return None
    retries = retries or cfg.upload_retries
    storage_path = os.path.basename(filename)
    ext = os.path.splitext(filename)[1].lower()
    upload_url = f"{cfg.supabase_url}/storage/v1/object/{cfg.bucket_name}/{storage_path}"
    headers = {
        # Both headers carry the same key: legacy service_role JWTs work as before, and
        # new sb_secret_ keys are only accepted in Authorization when it equals apikey.
        "apikey":        cfg.supabase_key,
        "Authorization": f"Bearer {cfg.supabase_key}",
        "Content-Type":  CONTENT_TYPES.get(ext, "application/octet-stream"),
        "x-upsert":      "true",
    }

    for attempt in range(1, retries + 1):
        retryable = True
        try:
            with open(filename, "rb") as f:
                response = http.put(upload_url, headers=headers, data=f, timeout=30)
            if response.status_code in (200, 201):
                return f"{cfg.supabase_url}/storage/v1/object/public/{cfg.bucket_name}/{storage_path}"
            retryable = response.status_code >= 500 or response.status_code == 429
            log(f"❌ Upload failed ({response.status_code}) {storage_path}: {response.text[:100]}")
        except Exception as e:
            log(f"❌ Upload error {storage_path}: {short_error(e, 100)}")
        if not retryable or attempt == retries:
            break
        sleep(2 ** (attempt - 1))
    return None


# ── Database (F02) ──────────────────────────────────────
def get_db_conn(cfg: Config):
    import psycopg2
    return psycopg2.connect(
        host=cfg.db_host, port=cfg.db_port, dbname=cfg.db_name,
        user=cfg.db_user, password=cfg.db_password, sslmode="require",
    )


def insert_full_row(cfg: Config, record: dict, connect=get_db_conn) -> bool:
    """Upsert one row. Returns True only if the transaction committed."""
    conn = None
    try:
        conn = connect(cfg)
        with conn.cursor() as cur:
            cur.execute(INSERT_SQL, record)
        conn.commit()
        return True
    except Exception as e:
        log(f"❌ Database insert failed: {short_error(e)}")
        return False
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass


def build_record(capture: dict, metrics: dict, image_url: str, annotated_image_url: str | None) -> dict:
    return {
        "timestamp":           capture["timestamp"],
        "location":            capture["location"],
        "web_url":             capture["url"],
        "image_url":           image_url,
        "annotated_image_url": annotated_image_url,
        "traffic_jam_label":   metrics["traffic_jam_label"],
        "density":             metrics["density"],
        "car_count":           metrics["car_count"],
        "motorcycle_count":    metrics["motorcycle_count"],
        "bus_count":           metrics["bus_count"],
        "truck_count":         metrics["truck_count"],
        "bicycle_count":       metrics["bicycle_count"],
        "vehicle_count":       metrics["vehicle_count"],
    }


# ── Per-capture processing ──────────────────────────────
def process_capture(cfg: Config, model, capture: dict,
                    upload_fn=upload_image, insert_fn=insert_full_row) -> dict:
    """YOLO → upload → insert for one successful capture. Returns a camera report."""
    rep = {"location": capture["location"], "stage_failed": None, "row_written": False}

    t0 = time.monotonic()
    try:
        result = run_inference(model, capture["filename"], cfg.conf)
        metrics = metrics_from_result(result)
        annotated_filename = os.path.splitext(capture["filename"])[0] + "_annotated.jpg"
        save_vehicle_annotation(result, annotated_filename)
    except Exception as e:
        rep.update(stage_failed="yolo", reason=short_error(e), yolo_s=round(time.monotonic() - t0, 3))
        log(f"❌ [{capture['location']}] YOLO failed — {short_error(e, 80)}")
        return rep
    rep["yolo_s"] = round(time.monotonic() - t0, 3)
    rep["metrics"] = metrics

    t0 = time.monotonic()
    image_url = upload_fn(cfg, capture["filename"])
    annotated_image_url = upload_fn(cfg, annotated_filename) if image_url else None
    rep["upload_s"] = round(time.monotonic() - t0, 3)
    if not image_url:
        rep.update(stage_failed="upload_raw", reason="raw image upload failed; row not written")
        log(f"❌ [{capture['location']}] raw image upload failed — row NOT written (F01)")
        return rep
    if not annotated_image_url:
        rep["warning"] = "annotated image upload failed; annotated_image_url is NULL"
        log(f"⚠️  [{capture['location']}] annotated upload failed — writing row with NULL annotated_image_url")

    t0 = time.monotonic()
    ok = insert_fn(cfg, build_record(capture, metrics, image_url, annotated_image_url))
    rep["insert_s"] = round(time.monotonic() - t0, 3)
    rep["row_written"] = ok
    if not ok:
        rep.update(stage_failed="insert", reason="database insert failed")

    icon = "🔴" if metrics["traffic_jam_label"] else "🟢"
    status = "✅ saved" if ok else "❌ NOT saved"
    log(f"   {icon} density={metrics['density']*100:.1f}% | vehicles={metrics['vehicle_count']} | {status}")
    return rep


# ── Scheduling: hourly slots and run records (Stage 3b) ─
def slot_start(ts: datetime) -> datetime:
    """The hourly sampling slot an instant belongs to (WIB hour, floored)."""
    return ts.astimezone(WIB).replace(minute=0, second=0, microsecond=0)


def cameras_done_in_slot(cfg: Config, slot: datetime, connect=None) -> set[str] | None:
    """Locations that already have a row in this hourly slot. None if the check failed
    (the caller then captures every camera: failing open never loses an observation)."""
    connect = connect or get_db_conn
    conn = None
    try:
        conn = connect(cfg)
        with conn.cursor() as cur:
            cur.execute('SELECT DISTINCT location FROM cctv_traffic WHERE "timestamp" >= %s AND "timestamp" < %s',
                        (slot, slot + timedelta(hours=1)))
            return {r[0] for r in cur.fetchall()}
    except Exception as e:
        log(f"⚠️  slot check failed, capturing all cameras — {short_error(e)}")
        return None
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass


# ── Source outages (1.2.3) ──────────────────────────────
def is_source_failure(reason: str | None) -> bool:
    """True if a capture failed because the CCTV site did not deliver video (page unreachable,
    player error, no valid frame), as opposed to a fault on our side (e.g. browser launch)."""
    r = reason or ""
    return (r.startswith(("FrameRejected:", "SourceUnavailable:")) or "Page.goto" in r or "player error text" in r)


def is_source_outage(summary: dict) -> bool:
    """Every camera tried in this run failed, on every attempt, on the source side."""
    t = summary["totals"]
    cams = summary["cameras"]
    return (bool(cams) and t["captured"] == 0 and t["capture_failures"] == len(cams)
            and all(c.get("reasons") and all(is_source_failure(x) for x in c["reasons"]) for c in cams))


def hours_since_last_row(cfg: Config, now: datetime, connect=None) -> float | None:
    """Age of the newest stored observation. None if there is none or the check failed."""
    connect = connect or get_db_conn
    conn = None
    try:
        conn = connect(cfg)
        with conn.cursor() as cur:
            cur.execute('SELECT EXTRACT(EPOCH FROM (%s - max("timestamp"))) / 3600 '
                        'FROM cctv_traffic WHERE "timestamp" <= %s', (now, now))
            row = cur.fetchone()
        return None if not row or row[0] is None else round(float(row[0]), 2)
    except Exception as e:
        log(f"⚠️  data-gap check failed — {short_error(e)}")
        return None
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass


def github_warning(summary: dict) -> str | None:
    """One-line GitHub annotation, so a green run never hides cameras that gave no data."""
    failed = [c["location"] for c in summary["cameras"] if c.get("status") != "ok"]
    if not failed:
        return None
    t = summary["totals"]
    gap = summary.get("data_gap_hours")
    title = "CCTV sources offline" if summary.get("source_outage") else "Some cameras unavailable"
    text = f"{t['captured']} of {t['cameras']} cameras captured; no data from: {', '.join(failed)}"
    if gap is not None:
        text += f". Last stored observation: {gap:.1f} h ago"
    return f"::warning title={title}::{text}"


RUN_INSERT_SQL = """
    INSERT INTO pipeline_runs (
        run_id, run_attempt, event, trigger_source, git_sha, pipeline_version, slot, started_at, finished_at,
        cameras_planned, cameras_skipped, captured, capture_failures, frames_rejected,
        rows_written, processing_failures, exit_code, summary
    ) VALUES (
        %(run_id)s, %(run_attempt)s, %(event)s, %(trigger_source)s, %(git_sha)s, %(pipeline_version)s, %(slot)s,
        %(started_at)s, %(finished_at)s, %(cameras_planned)s, %(cameras_skipped)s, %(captured)s,
        %(capture_failures)s, %(frames_rejected)s, %(rows_written)s, %(processing_failures)s,
        %(exit_code)s, %(summary)s
    )
"""


def run_record(summary: dict) -> dict:
    t = summary["totals"]
    return {
        "run_id": summary.get("run_id"), "run_attempt": summary.get("run_attempt"),
        "event": summary.get("event"), "trigger_source": summary.get("trigger_source"),
        "git_sha": summary.get("git_sha"),
        "pipeline_version": summary.get("pipeline_version"), "slot": summary.get("slot"),
        "started_at": summary.get("started_at"), "finished_at": summary.get("finished_at"),
        "cameras_planned": t["cameras"], "cameras_skipped": t.get("cameras_skipped", 0),
        "captured": t["captured"], "capture_failures": t["capture_failures"],
        "frames_rejected": t["frames_rejected"], "rows_written": t["rows_written"],
        "processing_failures": t["processing_failures"], "exit_code": summary.get("exit_code"),
        "summary": json.dumps(summary, default=str),
    }


def record_run(cfg: Config, summary: dict, connect=None) -> bool:
    """Best effort: a failure here is logged but does not change the exit code."""
    connect = connect or get_db_conn
    conn = None
    try:
        conn = connect(cfg)
        with conn.cursor() as cur:
            cur.execute(RUN_INSERT_SQL, run_record(summary))
        conn.commit()
        return True
    except Exception as e:
        log(f"⚠️  could not record run in pipeline_runs — {short_error(e)}")
        return False
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass


# ── Exit policy (F02) ───────────────────────────────────
def decide_exit_code(summary: dict, cfg: Config) -> int:
    t = summary["totals"]
    if t["db_connect_failed"]:
        return 2
    if summary.get("slot_already_complete"):
        return 0          # scheduled re-run found every camera already stored this hour
    if t["rows_written"] == 0 and not t.get("cameras_skipped"):
        # Nothing stored for this slot. If the CCTV sites themselves delivered no video and the
        # last observation is recent, this is an outage to record, not a pipeline fault.
        # A long gap, an unknown gap, or any fault on our side is still a failure.
        gap = summary.get("data_gap_hours")
        tolerated = (summary.get("source_outage") and gap is not None and gap <= cfg.max_data_gap_hours
                     and t["capture_failures"] / t["cameras"] <= cfg.max_capture_failure_rate)
        return 0 if tolerated else 1
    # (a scheduled retry that adds nothing to a slot already holding data is not data loss;
    #  its remaining cameras simply stayed unavailable — see the capture-failure rule below)
    if t["processing_failures"] > 0:
        return 1
    if t["cameras"] and t["capture_failures"] / t["cameras"] > cfg.max_capture_failure_rate:
        return 1
    return 0


def print_timing_summary(timing: dict, total: float) -> None:
    # Same layout as v0 so the B2 log parser works on both versions.
    print("\n" + "═" * 50)
    print("  PIPELINE TIMING SUMMARY")
    print("═" * 50)
    for step, seconds in timing.items():
        pct = (seconds / total * 100) if total > 0 else 0
        print(f"  {step:<40s} {seconds:7.2f}s  ({pct:4.1f}%)")
    print("═" * 50)
    print(f"  TOTAL PIPELINE TIME: {total:.2f}s ({total/60:.2f} min)")
    print("═" * 50)


def write_summary(path: str, summary: dict) -> None:
    try:
        with open(path, "w", encoding="utf-8") as f:
            json.dump(summary, f, indent=2, default=str)
    except Exception as e:
        log(f"⚠️  could not write {path}: {short_error(e)}")


# ── Main ────────────────────────────────────────────────
async def run(cfg: Config, mapping: dict = CCTV_MAPPING, model=None,
              connect=get_db_conn, capture_fn=capture_cctv,
              upload_fn=upload_image, insert_fn=insert_full_row) -> dict:
    t_total = time.monotonic()
    os.makedirs(cfg.output_dir, exist_ok=True)
    summary = {
        "pipeline_version": PIPELINE_VERSION,
        "run_id": os.environ.get("GITHUB_RUN_ID"),
        "run_attempt": int(os.environ["GITHUB_RUN_ATTEMPT"]) if os.environ.get("GITHUB_RUN_ATTEMPT", "").isdigit() else None,
        "git_sha": os.environ.get("GITHUB_SHA"),
        "event": os.environ.get("GITHUB_EVENT_NAME"),
        # who asked for this run: github-cron | cron-job.org | manual | ... (set by the workflow)
        "trigger_source": env("TRIGGER_SOURCE", "local"),
        "started_at": now_wib().isoformat(timespec="seconds"),
        "python": platform.python_version(),
        "cameras": [],
        "timing": {},
        "totals": {"cameras": len(mapping), "captured": 0, "capture_failures": 0,
                   "rows_written": 0, "processing_failures": 0, "db_connect_failed": False,
                   "frames_rejected": 0, "cameras_skipped": 0},
        "frame_validation": {"mode": cfg.frame_validation, "max_dark_fraction": cfg.max_dark_fraction,
                             "dark_level": DARK_LEVEL, "probe_interval_ms": PROBE_INTERVAL_MS,
                             "min_time_advance_s": MIN_TIME_ADVANCE_S},
    }

    log("🔌 Testing database connection...")
    try:
        connect(cfg).close()
        log("✅ Database connected")
    except Exception as e:
        log(f"❌ Database connection failed: {short_error(e)}")
        summary["totals"]["db_connect_failed"] = True
        summary["finished_at"] = now_wib().isoformat(timespec="seconds")
        return summary

    slot = slot_start(now_wib())
    summary["slot"] = slot.isoformat(timespec="seconds")
    if cfg.skip_done_cameras:
        done = cameras_done_in_slot(cfg, slot, connect)
        if done:
            mapping = {u: loc for u, loc in mapping.items() if loc not in done}
            summary["totals"]["cameras_skipped"] = len(done)
            summary["totals"]["cameras"] = len(mapping)
            log(f"⏭️  slot {slot:%Y-%m-%d %H:00} WIB: {len(done)} camera(s) already stored, "
                f"{len(mapping)} left")
        if not mapping:
            log("✅ every camera already stored for this hour — nothing to do")
            summary["slot_already_complete"] = True
            summary["finished_at"] = now_wib().isoformat(timespec="seconds")
            return summary

    if model is None:
        log("🤖 Loading YOLO model...")
        from ultralytics import YOLO
        model = YOLO(cfg.model_path)
    verify_class_map(model.names)
    summary["model"] = model_metadata(model, cfg)

    # 1. Capture
    t0 = time.monotonic()
    log(f"📷 Scraping {len(mapping)} cameras in parallel:")
    for loc in mapping.values():
        log(f"     → {loc}")
    captures = await capture_all(mapping, cfg, capture_fn=capture_fn)
    timing = {"1. Scrape CCTV": time.monotonic() - t0}
    print(f"⏱️  1. Scrape CCTV: {timing['1. Scrape CCTV']:.2f}s")

    # 2-4. YOLO + Upload + Insert
    t_yolo = t_upload = t_insert = 0.0
    for c in captures:
        cam = {k: c.get(k) for k in ("location", "status", "attempts", "capture_s", "reasons", "timestamp",
                                     "validation", "rejections")}
        summary["totals"]["frames_rejected"] += len(c.get("rejections") or [])
        if c["status"] != "ok":
            summary["totals"]["capture_failures"] += 1
            cam["reason"] = c.get("reason")
            log(f"⏭️  {c['location']} skipped — {c.get('reason')}")
            summary["cameras"].append(cam)
            continue
        summary["totals"]["captured"] += 1
        log(f"🔍 Analyzing {c['location']}...")
        rep = process_capture(cfg, model, c, upload_fn=upload_fn, insert_fn=insert_fn)
        t_yolo += rep.get("yolo_s") or 0
        t_upload += rep.get("upload_s") or 0
        t_insert += rep.get("insert_s") or 0
        if rep["row_written"]:
            summary["totals"]["rows_written"] += 1
        else:
            summary["totals"]["processing_failures"] += 1
        cam.update(rep)
        summary["cameras"].append(cam)

    summary["source_outage"] = is_source_outage(summary)
    if summary["source_outage"]:
        summary["data_gap_hours"] = hours_since_last_row(cfg, now_wib(), connect)

    timing["2. YOLO inference + annotation"] = t_yolo
    timing["3. Upload images to Supabase"] = t_upload
    timing["4. Insert rows to Supabase (upsert)"] = t_insert
    for step in list(timing)[1:]:
        print(f"⏱️  {step}: {timing[step]:.2f}s")
    total = time.monotonic() - t_total
    print(f"⏱️  5. TOTAL PIPELINE: {total:.2f}s")
    print_timing_summary(timing, total)

    summary["timing"] = {k: round(v, 3) for k, v in timing.items()}
    summary["timing"]["total"] = round(total, 3)
    summary["finished_at"] = now_wib().isoformat(timespec="seconds")
    return summary


def main() -> int:
    try:
        cfg = load_config()
    except ConfigError as e:
        log(f"❌ {e}")
        return 2
    summary = asyncio.run(run(cfg))
    code = decide_exit_code(summary, cfg)
    summary["exit_code"] = code
    write_summary(cfg.summary_path, summary)
    if cfg.record_runs and not summary["totals"]["db_connect_failed"]:
        record_run(cfg, summary)
    t = summary["totals"]
    log(f"\n📊 cameras={t['cameras']} captured={t['captured']} capture_failures={t['capture_failures']} "
        f"rows_written={t['rows_written']} processing_failures={t['processing_failures']} "
        f"frames_rejected={t['frames_rejected']}")
    if os.environ.get("GITHUB_ACTIONS") == "true" and (warning := github_warning(summary)):
        log(warning)
    if code == 0 and summary.get("source_outage"):
        log("⚠️  Pipeline OK, but no CCTV source delivered video — nothing stored for this slot")
    else:
        log("✅ Pipeline complete" if code == 0 else f"❌ Pipeline finished with data loss (exit {code})")
    return code


if __name__ == "__main__":
    sys.exit(main())
