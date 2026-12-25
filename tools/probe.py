import re, json, base64, time, requests, collections
from concurrent.futures import ThreadPoolExecutor
import cv2, numpy as np
h = requests.get("https://bpjt.pu.go.id/cctv", timeout=60).text
A = json.JSONDecoder().raw_decode(h[h.index("const allStreams = ") + 19:])[0]
allc = [c for v in A.values() for c in v]
print("OUT ruas", {k: (v[0]["nama_ruas"], len(v), v[0]["tgl_tarik"][:10]) for k, v in A.items() if v})
dk = [c for c in allc if c["nama_ruas"] == "Dalam Kota"]
oth = []
for n in ("Semarang A/B/C", "Surabaya-Gempol", "Belawan-Medan-Tanjung Morawa", "Padalarang-Cileunyi", "JORR W2S (Pondok Ranji-Ulujami-Pondok Pinang)", "Sedyatmo", "Jakarta-Tangerang"):
    oth += [c for c in allc if c["nama_ruas"] == n and "jmlive" in (c["streamhls"] or "")][:3]
sel = dk + oth + [dict(camera_id="JOG", nama_ruas="Yogyakarta", nama_km="Simpang APMD", lat="", lon="", nama_segment="", streamhls="https://cctvjss.jogjakota.go.id/atcs/ATCS_apmd.stream/playlist.m3u8")]
print("OUT selected", len(dk), len(sel))
def grab(c):
    u = c["streamhls"]; t = time.time(); f = first = None; err = ""
    try: r = requests.get(u, timeout=15); err = f"{r.status_code}"
    except Exception as e: return c, None, 0, None, type(e).__name__
    if r.status_code != 200: return c, None, 0, None, err
    cap = cv2.VideoCapture(u, cv2.CAP_FFMPEG, [cv2.CAP_PROP_OPEN_TIMEOUT_MSEC, 20000, cv2.CAP_PROP_READ_TIMEOUT_MSEC, 20000])
    for i in range(30):
        ok, x = cap.read()
        if not ok: break
        f = x; first = x if first is None else first
    cap.release()
    return c, f, round(time.time() - t, 1), None if f is None else round(float(np.abs(f.astype(int) - first.astype(int)).mean()), 2), err
with ThreadPoolExecutor(3) as ex: res = list(ex.map(grab, sel))
from ultralytics import YOLO
m = YOLO("yolo26n.pt"); N = {1: "bicycle", 2: "car", 3: "motorcycle", 5: "bus", 7: "truck"}; tiles = []
for n, (c, f, s, d, err) in enumerate(res):
    o = dict(n=n, id=c["camera_id"], ruas=c["nama_ruas"][:18], km=c["nama_km"], seg=c["nama_segment"], lat=c["lat"][:9], lon=c["lon"][:9], http=err, sec=s, diff=d, url=c["streamhls"], ok=f is not None)
    if f is not None:
        o["shape"] = f.shape[:2]; k = [N[int(x)] for x in m(f, conf=.3, verbose=False)[0].boxes.cls if int(x) in N]; o["det"] = dict(collections.Counter(k))
        t = cv2.resize(f, (400, 225)); cv2.putText(t, str(n), (5, 40), 0, 1.4, (0, 0, 255), 3); tiles.append(t)
    print("CAM", json.dumps(o))
for n in range(0, len(tiles), 20):
    g = tiles[n:n+20]; g += [np.zeros_like(tiles[0])] * (-len(g) % 4)
    s = base64.b64encode(cv2.imencode(".jpg", np.vstack([np.hstack(g[i:i+4]) for i in range(0, len(g), 4)]), [1, 60])[1]).decode()
    for i in range(0, len(s), 4000): print(f"IMG{n//20} {s[i:i+4000]}")
