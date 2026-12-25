"""Unit tests for scrape_pipeline.py (Stage 2).

No network, browser, database, or YOLO weights are needed: Playwright, Storage,
PostgreSQL and the model are replaced by small fakes.
"""

import asyncio
import json
import os
import sys
from datetime import datetime, timedelta, timezone

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import scrape_pipeline as sp  # noqa: E402


# ── fixtures / fakes ────────────────────────────────────
@pytest.fixture
def cfg(tmp_path):
    return sp.Config(
        supabase_url="https://example.supabase.co", supabase_key="k", bucket_name="b",
        db_host="h", db_password="p", output_dir=str(tmp_path / "caps"),
        summary_path=str(tmp_path / "run_summary.json"),
    )


class FakeLocator:
    def __init__(self, n): self.n = n
    async def count(self): return self.n


PLAYING = {"video_found": True, "video_count": 1, "video_width": 704, "video_height": 576,
           "time_advance": 1.8, "paused": False, "ready_state": 1, "rect": [0, 0, 1280, 720],
           "overlay_visible": False}
LOADING = {"video_found": True, "video_count": 1, "video_width": 0, "video_height": 0,
           "time_advance": 0, "paused": True, "ready_state": 0, "rect": [0, 0, 0, 0],
           "overlay_visible": True}


def write_image(path, kind="road"):
    """kind='road': textured image (~30% dark letterbox, like the real Cawang frame);
    kind='black': loading-screen-like (black with a small white text block)."""
    import numpy as np
    from PIL import Image
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    rng = np.random.default_rng(0)
    if kind == "road":
        a = rng.integers(40, 220, size=(720, 1280), dtype=np.uint8)
        a[:, :200] = 0
        a[:, -200:] = 0
    else:
        a = np.zeros((720, 1280), dtype=np.uint8)
        a[340:380, 440:840] = 255
    Image.fromarray(a).save(path)


class FakePage:
    def __init__(self, texts=(), probe=PLAYING, image="road", probe_raises=False):
        self.texts, self.probe, self.image, self.probe_raises = set(texts), probe, image, probe_raises
        self.evaluated = 0
    async def goto(self, url, timeout, wait_until): pass
    async def wait_for_timeout(self, ms): pass
    def locator(self, sel): return FakeLocator(1 if sel.removeprefix("text=") in self.texts else 0)
    async def evaluate(self, js, arg):
        self.evaluated += 1
        if self.probe_raises:
            raise RuntimeError("Execution context was destroyed")
        return dict(self.probe)
    async def screenshot(self, path, full_page):
        write_image(path, self.image)


class FakeContext:
    def __init__(self, page): self.page = page
    async def new_page(self): return self.page


class FakeBrowser:
    def __init__(self, page, close_raises=False):
        self.page, self.close_raises, self.closed = page, close_raises, False
    async def new_context(self, **kw): return FakeContext(self.page)
    async def close(self):
        self.closed = True
        if self.close_raises:
            raise RuntimeError("close boom")


class FakeChromium:
    def __init__(self, behaviour): self.behaviour = behaviour
    async def launch(self, **kw):
        b = self.behaviour()
        if isinstance(b, Exception):
            raise b
        return b


class FakePW:
    def __init__(self, behaviour): self.chromium = FakeChromium(behaviour)
    async def __aenter__(self): return self
    async def __aexit__(self, *a): return False


def factory(behaviour):
    return lambda: FakePW(behaviour)


async def no_sleep(_):
    pass


# ── config (F31) ────────────────────────────────────────
def test_env_empty_string_uses_default(monkeypatch):
    monkeypatch.setenv("DB_PORT", "")
    assert sp.env("DB_PORT", "5432") == "5432"


def test_env_required_empty_raises(monkeypatch):
    monkeypatch.setenv("DB_HOST", "  ")
    with pytest.raises(sp.ConfigError):
        sp.env("DB_HOST", required=True)


# ── timestamps (F03, F09) ───────────────────────────────
def test_db_timestamp_has_wib_offset():
    ts = datetime(2026, 10, 27, 1, 0, 0, tzinfo=timezone.utc)
    assert sp.db_timestamp(ts) == "2026-10-27T08:00:00+07:00"


def test_db_timestamp_rejects_naive():
    with pytest.raises(ValueError):
        sp.db_timestamp(datetime(2026, 1, 1))


def test_filename_and_column_share_instant(cfg):
    r = asyncio.run(sp.capture_cctv("https://x/cam", "Cam", retries=1, output_dir=cfg.output_dir,
                                    playwright_factory=factory(lambda: FakeBrowser(FakePage()))))
    assert r["status"] == "ok"
    stamp = r["captured_at"].strftime("%Y%m%d_%H%M%S")
    assert stamp in r["filename"]
    assert r["timestamp"] == r["captured_at"].isoformat(timespec="seconds")
    assert r["timestamp"].endswith("+07:00")


# ── counting (F06 semantics unchanged) ──────────────────
def test_compute_metrics_matches_v0_definition():
    # car, motorcycle, motorcycle, bus, person(0), truck, bicycle
    cls = [2, 3, 3, 5, 0, 7, 1]
    boxes = [[0, 0, 10, 10]] * 7          # each 100 px²
    m = sp.compute_metrics(cls, boxes, (100, 100))
    assert m["car_count"] == 1 and m["motorcycle_count"] == 2 and m["bus_count"] == 1
    assert m["truck_count"] == 1 and m["bicycle_count"] == 1
    assert m["vehicle_count"] == 3        # car + bus + truck only
    assert m["density"] == round(600 / 10000, 4)   # person excluded, bicycle/moto included
    assert m["traffic_jam_label"] is False


def test_density_threshold_strictly_greater():
    m = sp.compute_metrics([2], [[0, 0, 20, 100]], (100, 100))   # exactly 0.20
    assert m["density"] == 0.2 and m["traffic_jam_label"] is False


def test_empty_detections():
    m = sp.compute_metrics([], [], (720, 1280))
    assert m["vehicle_count"] == 0 and m["density"] == 0.0


# ── class map (F21) ─────────────────────────────────────
def test_verify_class_map_ok():
    names = {i: f"c{i}" for i in range(80)}
    names.update({1: "bicycle", 2: "car", 3: "motorcycle", 5: "bus", 7: "truck"})
    sp.verify_class_map(names)


def test_verify_class_map_mismatch():
    with pytest.raises(sp.ConfigError):
        sp.verify_class_map({1: "bicycle", 2: "vehicle", 3: "motorcycle", 5: "bus", 7: "truck"})


# ── capture isolation (F10) ─────────────────────────────
def test_launch_failure_isolated_to_one_camera(cfg):
    mapping = {"https://a": "A", "https://b": "B", "https://c": "C"}

    async def capture_fn(url, loc, retries, output_dir, **kw):
        beh = (lambda: RuntimeError("launch boom")) if loc == "B" else (lambda: FakeBrowser(FakePage()))
        return await sp.capture_cctv(url, loc, retries=retries, output_dir=output_dir,
                                     playwright_factory=factory(beh), sleep=no_sleep, **kw)

    res = asyncio.run(sp.capture_all(mapping, cfg, capture_fn=capture_fn))
    assert [r["status"] for r in res] == ["ok", "error", "ok"]
    assert res[1]["attempts"] == cfg.capture_retries
    assert "launch boom" in res[1]["reason"]


def test_unhandled_exception_in_task_does_not_abort_others(cfg):
    async def capture_fn(url, loc, retries, output_dir, **kw):
        if loc == "B":
            raise ValueError("escaped")
        return {"status": "ok", "location": loc, "url": url, "filename": "f"}

    res = asyncio.run(sp.capture_all({"a": "A", "b": "B"}, cfg, capture_fn=capture_fn))
    assert res[0]["status"] == "ok" and res[1]["status"] == "error"


def test_close_failure_does_not_discard_capture(cfg):
    browsers = []

    def beh():
        b = FakeBrowser(FakePage(), close_raises=True)
        browsers.append(b)
        return b

    r = asyncio.run(sp.capture_cctv("https://x", "X", retries=1, output_dir=cfg.output_dir,
                                    playwright_factory=factory(beh)))
    assert r["status"] == "ok" and browsers[0].closed
    assert r["validation"]["rejected_reasons"] == []


def test_player_error_retries_then_fails_and_closes_browser(cfg):
    browsers = []

    def beh():
        b = FakeBrowser(FakePage(texts={"Playback error"}))
        browsers.append(b)
        return b

    r = asyncio.run(sp.capture_cctv("https://x", "X", retries=3, output_dir=cfg.output_dir,
                                    playwright_factory=factory(beh), sleep=no_sleep))
    assert r["status"] == "error" and r["attempts"] == 3 and len(r["reasons"]) == 3
    assert all(b.closed for b in browsers) and len(browsers) == 3


# ── upload (F25, F26) ───────────────────────────────────
class Resp:
    def __init__(self, code): self.status_code, self.text = code, "x"


class FakeHttp:
    def __init__(self, codes): self.codes, self.calls = list(codes), []
    def put(self, url, headers, data, timeout):
        self.calls.append(headers)
        c = self.codes.pop(0)
        if isinstance(c, Exception):
            raise c
        return Resp(c)


def _file(tmp_path, name):
    p = tmp_path / name
    p.write_bytes(b"x")
    return str(p)


def test_upload_jpeg_content_type(cfg, tmp_path):
    http = FakeHttp([200])
    url = sp.upload_image(cfg, _file(tmp_path, "a_annotated.jpg"), http=http, sleep=lambda s: None)
    assert http.calls[0]["Content-Type"] == "image/jpeg"
    assert http.calls[0]["apikey"] == "k" and http.calls[0]["Authorization"] == "Bearer k"
    assert url.endswith("/object/public/b/a_annotated.jpg")


def test_upload_retries_on_5xx_and_exception(cfg, tmp_path):
    http = FakeHttp([503, ConnectionError("reset"), 201])
    assert sp.upload_image(cfg, _file(tmp_path, "a.png"), http=http, sleep=lambda s: None)
    assert len(http.calls) == 3


def test_upload_no_retry_on_4xx(cfg, tmp_path):
    http = FakeHttp([403, 200])
    assert sp.upload_image(cfg, _file(tmp_path, "a.png"), http=http, sleep=lambda s: None) is None
    assert len(http.calls) == 1


def test_upload_missing_file(cfg):
    assert sp.upload_image(cfg, "/nope.png") is None


# ── database (F02) ──────────────────────────────────────
class FakeCursor:
    def __init__(self, fail): self.fail = fail
    def __enter__(self): return self
    def __exit__(self, *a): return False
    def execute(self, sql, rec):
        if self.fail:
            raise RuntimeError("no unique constraint")


class FakeConn:
    def __init__(self, fail=False): self.fail, self.closed, self.committed = fail, False, False
    def cursor(self): return FakeCursor(self.fail)
    def commit(self): self.committed = True
    def close(self): self.closed = True


def test_insert_reports_failure_and_closes(cfg):
    conn = FakeConn(fail=True)
    assert sp.insert_full_row(cfg, {}, connect=lambda c: conn) is False
    assert conn.closed and not conn.committed


def test_insert_reports_success(cfg):
    conn = FakeConn()
    assert sp.insert_full_row(cfg, {}, connect=lambda c: conn) is True
    assert conn.committed and conn.closed


# ── per-capture processing (F01) ────────────────────────
class FakeBoxes:
    def __init__(self, cls, xyxy): self._cls, self._xyxy = cls, xyxy
    @property
    def cls(self): return _T(self._cls)
    @property
    def xyxy(self): return _T(self._xyxy)


class _T:
    def __init__(self, v): self.v = v
    def int(self): return self
    def tolist(self): return list(self.v)


class FakeResult:
    def __init__(self):
        self.boxes = FakeBoxes([2, 3], [[0, 0, 10, 10], [0, 0, 10, 10]])
        self.orig_shape = (100, 100)
    def __getitem__(self, idx): return self
    def save(self, filename):
        with open(filename, "wb") as f:
            f.write(b"jpg")


class FakeModel:
    names = {1: "bicycle", 2: "car", 3: "motorcycle", 5: "bus", 7: "truck"}
    def __init__(self): self.calls = 0
    def __call__(self, filename, conf, verbose):
        self.calls += 1
        return [FakeResult()]


def _capture(tmp_path):
    f = _file(tmp_path, "Cam_abc_20261212_080000.png")
    return {"status": "ok", "location": "Cam", "url": "https://x", "filename": f,
            "timestamp": "2026-12-12T08:00:00+07:00"}


def test_single_inference_per_image(cfg, tmp_path):
    model = FakeModel()
    sp.process_capture(cfg, model, _capture(tmp_path),
                       upload_fn=lambda c, f: "u/" + f, insert_fn=lambda c, r: True)
    assert model.calls == 1


def test_raw_upload_failure_writes_no_row(cfg, tmp_path):
    inserted = []
    rep = sp.process_capture(cfg, FakeModel(), _capture(tmp_path),
                             upload_fn=lambda c, f: None, insert_fn=lambda c, r: inserted.append(r) or True)
    assert inserted == [] and rep["row_written"] is False and rep["stage_failed"] == "upload_raw"


def test_annotated_upload_failure_still_writes_row(cfg, tmp_path):
    inserted = []
    up = lambda c, f: None if f.endswith(".jpg") else "https://u/raw.png"  # noqa: E731
    rep = sp.process_capture(cfg, FakeModel(), _capture(tmp_path), upload_fn=up,
                             insert_fn=lambda c, r: inserted.append(r) or True)
    assert rep["row_written"] and inserted[0]["annotated_image_url"] is None
    assert inserted[0]["image_url"] == "https://u/raw.png"
    assert inserted[0]["vehicle_count"] == 1 and inserted[0]["motorcycle_count"] == 1


# ── end-to-end run + exit policy (F02) ──────────────────
def _run(cfg, mapping, fail_locs=(), insert_ok=True, connect_ok=True):
    async def capture_fn(url, loc, retries, output_dir, **kw):
        beh = (lambda: RuntimeError("down")) if loc in fail_locs else (lambda: FakeBrowser(FakePage()))
        return await sp.capture_cctv(url, loc, retries=retries, output_dir=output_dir,
                                     playwright_factory=factory(beh), sleep=no_sleep, **kw)

    def connect(c):
        if not connect_ok:
            raise RuntimeError("db down")
        return FakeConn()

    return asyncio.run(sp.run(cfg, mapping=mapping, model=FakeModel(), connect=connect,
                              capture_fn=capture_fn, upload_fn=lambda c, f: "https://u/" + os.path.basename(f),
                              insert_fn=lambda c, r: insert_ok))


MAP = {"https://a": "A", "https://b": "B", "https://c": "C"}


def test_partial_capture_failure_exits_zero_by_default(cfg):
    s = _run(cfg, MAP, fail_locs={"B"})
    assert s["totals"]["rows_written"] == 2 and s["totals"]["capture_failures"] == 1
    assert sp.decide_exit_code(s, cfg) == 0
    assert {c["location"]: c["status"] for c in s["cameras"]} == {"A": "ok", "B": "error", "C": "ok"}


def test_capture_failure_rate_threshold(cfg):
    strict = sp.Config(**{**cfg.__dict__, "max_capture_failure_rate": 0.25})
    s = _run(strict, MAP, fail_locs={"B"})
    assert sp.decide_exit_code(s, strict) == 1


def test_insert_failures_exit_nonzero(cfg):
    s = _run(cfg, MAP, insert_ok=False)
    assert s["totals"]["rows_written"] == 0 and s["totals"]["processing_failures"] == 3
    assert sp.decide_exit_code(s, cfg) == 1


def test_all_cameras_fail_exit_nonzero(cfg):
    s = _run(cfg, MAP, fail_locs=set(MAP.values()))
    assert sp.decide_exit_code(s, cfg) == 1


def test_db_connect_failure_exit_two(cfg):
    s = _run(cfg, MAP, connect_ok=False)
    assert sp.decide_exit_code(s, cfg) == 2


def test_summary_is_json_serialisable(cfg):
    import json
    s = _run(cfg, MAP, fail_locs={"C"})
    sp.write_summary(cfg.summary_path, s)
    data = json.load(open(cfg.summary_path))
    assert data["pipeline_version"] == sp.PIPELINE_VERSION and len(data["cameras"]) == 3


# ── frame validation (Stage 3a, F13) ────────────────────
def test_frame_stats_separates_road_from_loading_screen(tmp_path):
    road, black = str(tmp_path / "road.png"), str(tmp_path / "black.png")
    write_image(road, "road")
    write_image(black, "black")
    r, b = sp.frame_stats(road), sp.frame_stats(black)
    assert 0.25 < r["dark_fraction"] < 0.40          # letterbox only
    assert b["dark_fraction"] > 0.95


def test_frame_stats_on_real_thumbnails():
    """Thumbnails (320x180) of the two frames from the first production run, 2026-12-12."""
    here = os.path.join(os.path.dirname(__file__), "fixtures")
    real = sp.frame_stats(os.path.join(here, "cawang_real_320.png"))
    loading = sp.frame_stats(os.path.join(here, "jorr_loading_320.png"))
    assert sp.assess_frame(None, real) == []
    assert sp.assess_frame(None, loading) == ["mostly_dark"]
    assert real["dark_fraction"] < 0.5 and loading["dark_fraction"] > 0.95


def test_frame_stats_unreadable(tmp_path):
    p = tmp_path / "bad.png"
    p.write_bytes(b"not an image")
    assert sp.frame_stats(str(p)) is None
    assert sp.assess_frame(None, None) == ["image_unreadable"]


GOOD_STATS = {"dark_fraction": 0.31, "mean": 60.0, "std": 79.0}


@pytest.mark.parametrize("probe,expected", [
    (PLAYING, []),
    (LOADING, ["loading_overlay_visible", "video_has_no_frames"]),
    ({**PLAYING, "time_advance": 0.0}, ["video_not_advancing"]),
    ({**PLAYING, "time_advance": None}, []),                       # element replaced: unknown, not a reason
    ({"video_found": False, "video_count": 0, "overlay_visible": False}, []),   # e.g. video in an iframe
    ({"probe_error": "x"}, []),                                     # probe failed: unknown, not a reason
    (None, []),
])
def test_assess_frame_probe_rules(probe, expected):
    assert sp.assess_frame(probe, GOOD_STATS) == expected


def test_assess_frame_dark_threshold_is_strict():
    assert sp.assess_frame(None, {**GOOD_STATS, "dark_fraction": 0.95}) == []
    assert sp.assess_frame(None, {**GOOD_STATS, "dark_fraction": 0.951}) == ["mostly_dark"]


def test_enforce_rejects_loading_screen_retries_and_keeps_file(cfg):
    pages = []

    def beh():
        pg = FakePage(probe=LOADING, image="black")
        pages.append(pg)
        return FakeBrowser(pg)

    r = asyncio.run(sp.capture_cctv("https://x", "JORR", retries=3, output_dir=cfg.output_dir,
                                    playwright_factory=factory(beh), sleep=no_sleep))
    assert r["status"] == "error" and r["filename"] is None
    assert len(r["rejections"]) == 3 and "FrameRejected" in r["reason"]
    assert "mostly_dark" in r["rejections"][0]["rejected_reasons"]
    kept = r["rejections"][-1]["rejected_file"]
    assert kept.endswith("_rejected.png") and os.path.exists(kept)
    assert not any(f.endswith(".png") and not f.endswith("_rejected.png") for f in os.listdir(cfg.output_dir))


def test_enforce_accepts_after_a_rejected_attempt(cfg):
    seq = iter([FakePage(probe=LOADING, image="black"), FakePage()])
    r = asyncio.run(sp.capture_cctv("https://x", "Cam", retries=3, output_dir=cfg.output_dir,
                                    playwright_factory=factory(lambda: FakeBrowser(next(seq))),
                                    sleep=no_sleep))
    assert r["status"] == "ok" and r["attempts"] == 2 and len(r["rejections"]) == 1
    assert r["validation"]["rejected_reasons"] == []


def test_record_mode_keeps_invalid_frame_but_reports_it(cfg):
    r = asyncio.run(sp.capture_cctv("https://x", "JORR", retries=1, output_dir=cfg.output_dir,
                                    playwright_factory=factory(lambda: FakeBrowser(FakePage(probe=LOADING, image="black"))),
                                    validation="record"))
    assert r["status"] == "ok" and os.path.exists(r["filename"])
    assert "mostly_dark" in r["validation"]["rejected_reasons"]


def test_off_mode_skips_probe(cfg):
    pg = FakePage(probe=LOADING, image="black")
    r = asyncio.run(sp.capture_cctv("https://x", "X", retries=1, output_dir=cfg.output_dir,
                                    playwright_factory=factory(lambda: FakeBrowser(pg)), validation="off"))
    assert r["status"] == "ok" and pg.evaluated == 0 and r["validation"] == {"mode": "off"}


def test_probe_failure_does_not_reject_good_image(cfg):
    r = asyncio.run(sp.capture_cctv("https://x", "X", retries=1, output_dir=cfg.output_dir,
                                    playwright_factory=factory(lambda: FakeBrowser(FakePage(probe_raises=True)))))
    assert r["status"] == "ok"
    assert "probe_error" in r["validation"]["probe"]


def test_run_counts_rejected_frames(cfg):
    async def capture_fn(url, loc, retries, output_dir, **kw):
        pg = FakePage(probe=LOADING, image="black") if loc == "B" else FakePage()
        return await sp.capture_cctv(url, loc, retries=retries, output_dir=output_dir,
                                     playwright_factory=factory(lambda: FakeBrowser(pg)), sleep=no_sleep, **kw)

    class C:
        def close(self): pass

    s = asyncio.run(sp.run(cfg, mapping=MAP, model=FakeModel(), connect=lambda c: C(), capture_fn=capture_fn,
                           upload_fn=lambda c, f: "https://u/" + os.path.basename(f), insert_fn=lambda c, r: True))
    assert s["totals"]["frames_rejected"] == cfg.capture_retries
    assert s["totals"]["rows_written"] == 2 and s["totals"]["capture_failures"] == 1
    assert s["frame_validation"]["mode"] == "enforce"


def test_validation_mode_config(monkeypatch):
    for k, v in {"SUPABASE_URL": "u", "SUPABASE_KEY": "k", "BUCKET_NAME": "b", "DB_HOST": "h",
                 "DB_PASSWORD": "p"}.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setenv("FRAME_VALIDATION", "")
    assert sp.load_config().frame_validation == "enforce"
    monkeypatch.setenv("FRAME_VALIDATION", "Record")
    assert sp.load_config().frame_validation == "record"
    monkeypatch.setenv("FRAME_VALIDATION", "strict")
    with pytest.raises(sp.ConfigError):
        sp.load_config()


# ── scheduling: hourly slots and run records (Stage 3b) ─
def test_slot_start_floors_to_wib_hour():
    ts = datetime(2026, 12, 12, 10, 59, 59, tzinfo=timezone.utc)      # 17:59:59 WIB
    assert sp.slot_start(ts).isoformat() == "2026-12-12T17:00:00+07:00"


class SlotConn(FakeConn):
    """Fake connection whose SELECT returns the given locations."""
    def __init__(self, done=(), fail=False):
        super().__init__(fail)
        self.done = list(done)
        self.executed = []
    def cursor(self):
        conn = self
        class Cur(FakeCursor):
            def execute(self, sql, params):
                if conn.fail:
                    raise RuntimeError("db down")
                conn.executed.append((sql, params))
            def fetchall(self):
                return [(d,) for d in conn.done]
        return Cur(False)


def _run_with(cfg, done, fail_locs=()):
    async def capture_fn(url, loc, retries, output_dir, **kw):
        beh = (lambda: RuntimeError("down")) if loc in fail_locs else (lambda: FakeBrowser(FakePage()))
        return await sp.capture_cctv(url, loc, retries=retries, output_dir=output_dir,
                                     playwright_factory=factory(beh), sleep=no_sleep, **kw)
    captured = []
    async def wrapped(url, loc, **kw):
        captured.append(loc)
        return await capture_fn(url, loc, **kw)
    s = asyncio.run(sp.run(cfg, mapping=MAP, model=FakeModel(), connect=lambda c: SlotConn(done),
                           capture_fn=wrapped, upload_fn=lambda c, f: "https://u/" + os.path.basename(f),
                           insert_fn=lambda c, r: True))
    return s, captured


def test_skip_done_cameras_only_captures_missing(cfg):
    c = sp.Config(**{**cfg.__dict__, "skip_done_cameras": True})
    s, captured = _run_with(c, done=["A", "C"])
    assert captured == ["B"]
    assert s["totals"]["cameras_skipped"] == 2 and s["totals"]["cameras"] == 1
    assert s["slot"].endswith(":00:00+07:00")
    assert sp.decide_exit_code(s, c) == 0


def test_slot_complete_exits_zero_without_capturing(cfg):
    c = sp.Config(**{**cfg.__dict__, "skip_done_cameras": True})
    s, captured = _run_with(c, done=["A", "B", "C"])
    assert captured == [] and s["slot_already_complete"]
    assert s["totals"]["rows_written"] == 0 and sp.decide_exit_code(s, c) == 0


def test_skip_disabled_captures_everything(cfg):
    s, captured = _run_with(cfg, done=["A", "B", "C"])           # skip_done_cameras defaults to False
    assert sorted(captured) == ["A", "B", "C"] and s["totals"]["cameras_skipped"] == 0


def test_slot_check_failure_captures_everything(cfg):
    c = sp.Config(**{**cfg.__dict__, "skip_done_cameras": True})
    assert sp.cameras_done_in_slot(c, sp.slot_start(sp.now_wib()), connect=lambda x: SlotConn(fail=True)) is None


def test_slot_query_uses_one_hour_window(cfg):
    conn = SlotConn(done=["A"])
    slot = sp.slot_start(sp.now_wib())
    assert sp.cameras_done_in_slot(cfg, slot, connect=lambda x: conn) == {"A"}
    (sql, (lo, hi)), = conn.executed
    assert "cctv_traffic" in sql and hi - lo == timedelta(hours=1) and lo == slot


def test_record_run_builds_row_and_survives_db_error(cfg):
    s, _ = _run_with(cfg, done=[], fail_locs={"B"})
    s["exit_code"] = sp.decide_exit_code(s, cfg)
    row = sp.run_record(s)
    assert row["cameras_planned"] == 3 and row["capture_failures"] == 1 and row["rows_written"] == 2
    assert row["slot"] == s["slot"] and json.loads(row["summary"])["pipeline_version"] == sp.PIPELINE_VERSION
    ok = FakeConn()
    assert sp.record_run(cfg, s, connect=lambda c: ok) is True and ok.committed
    assert sp.record_run(cfg, s, connect=lambda c: FakeConn(fail=True)) is False


@pytest.mark.parametrize("value,expected", [("true", True), ("True", True), ("1", True), ("false", False),
                                            ("0", False), ("", False)])
def test_bool_config(monkeypatch, value, expected):
    for k, v in {"SUPABASE_URL": "u", "SUPABASE_KEY": "k", "BUCKET_NAME": "b", "DB_HOST": "h",
                 "DB_PASSWORD": "p"}.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setenv("SKIP_DONE_CAMERAS", value)
    assert sp.load_config().skip_done_cameras is expected


def test_trigger_source_recorded(cfg, monkeypatch):
    monkeypatch.setenv("TRIGGER_SOURCE", "cron-job.org")
    s, _ = _run_with(cfg, done=[])
    assert s["trigger_source"] == "cron-job.org"
    assert sp.run_record(s)["trigger_source"] == "cron-job.org"
    assert "trigger_source" in sp.RUN_INSERT_SQL and "%(trigger_source)s" in sp.RUN_INSERT_SQL


def test_trigger_source_defaults_to_local(cfg, monkeypatch):
    monkeypatch.delenv("TRIGGER_SOURCE", raising=False)
    s, _ = _run_with(cfg, done=[])
    assert s["trigger_source"] == "local"


def test_retry_run_adding_nothing_to_filled_slot_is_not_data_loss(cfg):
    """Seen live (run 48975322498): second trigger in a slot, Cawang already stored, the other
    cameras all down -> 0 new rows. The slot holds data, so this must not be exit 1."""
    c = sp.Config(**{**cfg.__dict__, "skip_done_cameras": True})
    s, captured = _run_with(c, done=["A"], fail_locs={"B", "C"})
    assert captured == ["B", "C"] and s["totals"]["rows_written"] == 0
    assert s["totals"]["cameras_skipped"] == 1
    assert sp.decide_exit_code(s, c) == 0


def test_empty_slot_with_all_failures_is_still_data_loss(cfg):
    c = sp.Config(**{**cfg.__dict__, "skip_done_cameras": True})
    s, _ = _run_with(c, done=[], fail_locs={"A", "B", "C"})
    assert sp.decide_exit_code(s, c) == 1


# ── source outages vs. pipeline faults (1.2.3) ──────────
GOTO_TIMEOUT = "TimeoutError: Page.goto: Timeout 45000ms exceeded."


class GapConn(FakeConn):
    """Fake connection whose data-gap query returns `gap` hours."""
    def __init__(self, gap):
        super().__init__()
        self.gap = gap
    def cursor(self):
        conn = self
        class Cur(FakeCursor):
            def execute(self, sql, params): pass
            def fetchone(self): return (conn.gap,)
        return Cur(False)


def _run_outage(cfg, gap, reasons=(GOTO_TIMEOUT,) * 3):
    async def capture_fn(url, loc, **kw):
        return {"status": "error", "location": loc, "url": url, "reason": reasons[-1],
                "reasons": list(reasons), "filename": None, "attempts": 3, "capture_s": 1.0}
    return asyncio.run(sp.run(cfg, mapping=MAP, model=FakeModel(), connect=lambda c: GapConn(gap),
                              capture_fn=capture_fn))


@pytest.mark.parametrize("gap,expected", [(3.4, 0), (24.0, 0), (24.1, 1), (None, 1)])
def test_source_outage_tolerated_only_while_data_is_recent(cfg, gap, expected):
    s = _run_outage(cfg, gap)
    assert s["source_outage"] and s["data_gap_hours"] == gap and s["totals"]["rows_written"] == 0
    assert sp.decide_exit_code(s, cfg) == expected


def test_loading_screen_on_every_camera_is_a_source_outage(cfg):
    assert _run_outage(cfg, 1.0, ("FrameRejected: frame rejected: loading_overlay_visible",) * 3)["source_outage"]


def test_fault_on_our_side_is_never_a_source_outage(cfg):
    s = _run_outage(cfg, 1.0, (GOTO_TIMEOUT, "Error: BrowserType.launch: Executable doesn't exist"))
    assert not s["source_outage"] and sp.decide_exit_code(s, cfg) == 1


def test_source_outage_tolerance_can_be_disabled(cfg):
    for override in ({"max_data_gap_hours": 0.0}, {"max_capture_failure_rate": 0.5}):
        c = sp.Config(**{**cfg.__dict__, **override})
        assert sp.decide_exit_code(_run_outage(c, 1.0), c) == 1


def test_gap_check_failure_returns_none(cfg):
    assert sp.hours_since_last_row(cfg, sp.now_wib(), connect=lambda c: FakeConn(fail=True)) is None


def test_github_warning_lists_unavailable_cameras(cfg):
    w = sp.github_warning(_run(cfg, MAP, fail_locs={"B"}))
    assert w.startswith("::warning") and "2 of 3" in w and w.endswith("no data from: B")
    assert "3.4 h ago" in sp.github_warning(_run_outage(cfg, 3.4))
    assert sp.github_warning(_run(cfg, MAP)) is None


# ── direct HLS capture (Stage 3c) ───────────────────────
class HlsResp:
    def __init__(self, url, body=b"", status=200, headers=None):
        self.url, self.status_code, self.headers = url, status, headers or {}
        self.content = body
        self.text = body.decode("latin-1")


class HlsHttp:
    def __init__(self, pages): self.pages, self.seen = pages, []
    def get(self, url, headers, timeout):
        self.seen.append(url)
        page = self.pages.get(url)
        if isinstance(page, Exception):
            raise page
        return HlsResp(url, *page) if page else HlsResp(url, status=404)


HLS_URL = "https://cam/x.stream/playlist.m3u8"


def test_hls_follows_variant_and_takes_newest_segment():
    http = HlsHttp({
        HLS_URL: (b"#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=1\nchunk.m3u8\n",),
        "https://cam/x.stream/chunk.m3u8": (b"#EXTM3U\n#EXTINF:2,\na1.ts\n#EXTINF:2,\na2.ts\n",),
        "https://cam/x.stream/a2.ts": (b"DATA", 200, {"Last-Modified": "Fri, 25 Dec 2026 13:04:55 GMT"}),
    })
    data, modified = sp.fetch_hls_segment(HLS_URL, http=http)
    assert data == b"DATA" and modified == datetime(2026, 12, 25, 13, 4, 55, tzinfo=timezone.utc)
    assert "https://cam/x.stream/a1.ts" not in http.seen


@pytest.mark.parametrize("page", [None, (b"<html>blocked</html>",), (b"#EXTM3U\n",),
                                  sp.requests.ConnectionError("no route")])
def test_hls_problems_are_source_failures(page):
    with pytest.raises(sp.SourceUnavailable) as e:
        sp.fetch_hls_segment(HLS_URL, http=HlsHttp({HLS_URL: page} if page else {}))
    assert sp.is_source_failure(sp.short_error(e.value))


def _hls_once(cfg, kind="road", age_s=5):
    def decode(data, path):
        write_image(path, kind)
        return {"frames_in_segment": 1}
    return sp.capture_hls_once(HLS_URL, "Cam", cfg.output_dir, decode=decode,
                               fetch=lambda u: (b"x", sp.now_wib() - timedelta(seconds=age_s)))


def test_hls_capture_accepts_live_frame(cfg):
    filename, ts, info = _hls_once(cfg)
    assert filename.endswith(".jpg") and os.path.exists(filename)
    assert info["method"] == "hls" and info["rejected_reasons"] == []


@pytest.mark.parametrize("kw,reason", [({"kind": "black"}, "mostly_dark"), ({"age_s": 3600}, "stream_stale")])
def test_hls_capture_rejects_bad_frames(cfg, kw, reason):
    with pytest.raises(sp.FrameRejected) as e:
        _hls_once(cfg, **kw)
    assert reason in e.value.reasons and os.path.exists(e.value.validation["rejected_file"])


def test_hls_url_never_starts_a_browser(cfg, monkeypatch):
    monkeypatch.setattr(sp, "capture_hls_once", lambda *a: ("f.jpg", sp.now_wib(), {"method": "hls"}))
    def no_browser():
        raise AssertionError("browser started")
    c = asyncio.run(sp.capture_cctv(HLS_URL, "Cam", output_dir=cfg.output_dir, playwright_factory=no_browser))
    assert c["status"] == "ok" and c["filename"] == "f.jpg"


def test_jpeg_capture_does_not_overwrite_raw_with_annotation(cfg, tmp_path):
    raw = str(tmp_path / "cam.jpg")
    write_image(raw)
    uploaded = []
    sp.process_capture(cfg, FakeModel(), {"filename": raw, "location": "Cam", "url": HLS_URL,
                                          "timestamp": sp.db_timestamp(sp.now_wib())},
                       upload_fn=lambda c, f: uploaded.append(f) or "https://u/" + os.path.basename(f),
                       insert_fn=lambda c, rec: True)
    assert uploaded == [raw, str(tmp_path / "cam_annotated.jpg")]


def test_camera_names_are_unique_and_disabled_cameras_not_captured():
    names = list(sp.CCTV_MAPPING.values())
    assert len(set(names)) == len(names) and not set(sp.UNREACHABLE_CCTV) & set(sp.CCTV_MAPPING)
