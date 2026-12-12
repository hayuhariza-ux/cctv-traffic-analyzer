"""Offline benchmark: baseline v0 vs Stage-2 v1, YOLO stage only (audit plan B3).

Runs, on the SAME images, model and machine:
  v0: baseline/scrape_pipeline_v0.py  analyze_image() + second inference to save the annotation
  v1: scrape_pipeline.py              single inference + metrics + vehicle-only annotation

Reports per-image latency of that stage (v0/v1 interleaved to avoid drift bias),
and checks that v1 reproduces v0's stored metrics exactly (count-consistency regression).

Usage:
  python bench/offline_benchmark.py --images path/to/frozen_frames --reps 5 --out bench/results
No credentials are used: v0 is imported with dummy env values and never touches the network.
"""

import argparse
import csv
import glob
import hashlib
import importlib.util
import json
import os
import platform
import statistics
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

METRIC_KEYS = ["vehicle_count", "density", "traffic_jam_label", "bicycle_count",
               "car_count", "motorcycle_count", "bus_count", "truck_count"]


def load_v0():
    for k in ["SUPABASE_URL", "SUPABASE_KEY", "BUCKET_NAME", "DB_HOST", "DB_PASSWORD"]:
        os.environ.setdefault(k, "offline-benchmark-dummy")
    spec = importlib.util.spec_from_file_location("scrape_v0", os.path.join(ROOT, "baseline", "scrape_pipeline_v0.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def sha256(path):
    with open(path, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


def pct(xs, q):
    xs = sorted(xs)
    if not xs:
        return None
    k = (len(xs) - 1) * q
    lo, hi = int(k), min(int(k) + 1, len(xs) - 1)
    return xs[lo] + (xs[hi] - xs[lo]) * (k - lo)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--images", required=True)
    ap.add_argument("--reps", type=int, default=5)
    ap.add_argument("--model", default="yolo26n.pt")
    ap.add_argument("--conf", type=float, default=0.3)
    ap.add_argument("--out", default=os.path.join(ROOT, "bench", "results"))
    args = ap.parse_args()

    images = sorted(p for ext in ("png", "jpg", "jpeg") for p in glob.glob(os.path.join(args.images, f"*.{ext}")))
    if not images:
        sys.exit(f"no images in {args.images}")
    os.makedirs(args.out, exist_ok=True)

    import ultralytics
    import torch
    from ultralytics import YOLO
    import scrape_pipeline as v1

    cwd = os.getcwd()
    tmp = tempfile.mkdtemp(prefix="bench_")
    os.chdir(tmp)                     # v0 creates cctv_captures/ at import
    v0 = load_v0()
    os.chdir(cwd)

    model = YOLO(args.model)
    v1.verify_class_map(model.names)
    model(images[0], conf=args.conf, verbose=False)     # warm-up (excluded)

    def run_v0(img, out):
        m = v0.analyze_image(model, img)
        model(img, conf=args.conf, verbose=False)[0].save(filename=out)
        return m

    def run_v1(img, out):
        r = v1.run_inference(model, img, args.conf)
        m = v1.metrics_from_result(r)
        v1.save_vehicle_annotation(r, out)
        return m

    rows, mismatches = [], []
    lat = {"v0": [], "v1": []}
    for rep in range(args.reps):
        order = [("v0", run_v0), ("v1", run_v1)] if rep % 2 == 0 else [("v1", run_v1), ("v0", run_v0)]
        for img in images:
            got = {}
            for name, fn in order:
                out = os.path.join(tmp, f"{name}_{os.path.basename(img)}_ann.jpg")
                t0 = time.perf_counter()
                got[name] = fn(img, out)
                dt = time.perf_counter() - t0
                lat[name].append(dt)
                rows.append({"rep": rep, "image": os.path.basename(img), "version": name, "seconds": round(dt, 5)})
            if rep == 0:
                diff = {k: (got["v0"][k], got["v1"][k]) for k in METRIC_KEYS if got["v0"][k] != got["v1"][k]}
                if diff:
                    mismatches.append({"image": os.path.basename(img), "diff": diff})

    with open(os.path.join(args.out, "latency_per_image.csv"), "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["rep", "image", "version", "seconds"])
        w.writeheader()
        w.writerows(rows)

    def stats(xs):
        return {"n": len(xs), "median_s": round(statistics.median(xs), 4),
                "p95_s": round(pct(xs, 0.95), 4), "mean_s": round(statistics.mean(xs), 4)}

    paired = [a / b for a, b in zip(lat["v0"], lat["v1"]) if b > 0]
    summary = {
        "what": "YOLO stage only (inference + metrics + annotation save); excludes capture/upload/DB",
        "images": [{"file": os.path.basename(p), "sha256": sha256(p)} for p in images],
        "reps": args.reps,
        "model": args.model, "model_sha256": v1.file_sha256(getattr(model, "ckpt_path", None) or args.model),
        "conf": args.conf,
        "env": {"python": platform.python_version(), "platform": platform.platform(),
                "processor": platform.processor(), "cpu_count": os.cpu_count(),
                "ultralytics": ultralytics.__version__, "torch": torch.__version__,
                "cuda_available": torch.cuda.is_available()},
        "v0": stats(lat["v0"]), "v1": stats(lat["v1"]),
        "median_speedup_v0_over_v1": round(statistics.median(paired), 3) if paired else None,
        "count_consistency": {"images_checked": len(images), "mismatches": mismatches,
                              "identical": not mismatches},
    }
    with open(os.path.join(args.out, "summary.json"), "w") as f:
        json.dump(summary, f, indent=2)
    print(json.dumps({k: summary[k] for k in ("v0", "v1", "median_speedup_v0_over_v1", "count_consistency")}, indent=2))


if __name__ == "__main__":
    main()
