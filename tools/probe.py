import asyncio, base64, json, re, time
from concurrent.futures import ThreadPoolExecutor
import cv2, numpy as np
from playwright.async_api import async_playwright
async def listing():
    async with async_playwright() as p:
        b = await p.chromium.launch(); pg = await b.new_page()
        async with pg.expect_response(lambda r: "getdata" in r.url, timeout=60000) as ri:
            await pg.goto("https://cctv.jogjakota.go.id/home", timeout=60000)
        d = await (await ri.value).json(); await b.close(); return d
rows = asyncio.run(listing())
print("ROWS", len(rows), "KEYS", list(rows[0]))
c = [r for r in rows if str(r.get("cctv_status")) == "0" and ".m3u8" in (r.get("cctv_link") or "")
     and "PTZ" not in r["cctv_title"] and re.search(r"SIMPANG|^JL\.|NOL KM|GARDENA", r["cctv_title"])]
print("CANDIDATES", len(c))
def grab(r):
    t = time.time(); cap = cv2.VideoCapture(r["cctv_link"], cv2.CAP_FFMPEG,
        [cv2.CAP_PROP_OPEN_TIMEOUT_MSEC, 20000, cv2.CAP_PROP_READ_TIMEOUT_MSEC, 20000])
    f = None; first = None; diff = None
    if cap.isOpened():
        for i in range(30):
            ok, x = cap.read()
            if not ok: break
            f = x; first = x if first is None else first
        if f is not None: diff = float(np.abs(f.astype(int) - first.astype(int)).mean())
    cap.release(); return r, f, round(time.time() - t, 1), diff
with ThreadPoolExecutor(3) as ex: res = list(ex.map(grab, c))
from ultralytics import YOLO
m = YOLO("yolo26n.pt"); N = {1:"bicycle",2:"car",3:"motorcycle",5:"bus",7:"truck"}
tiles = []
for r, f, s, d in res:
    o = dict(id=r["cctv_id"], title=r["cctv_title"], url=r["cctv_link"], sec=s, diff=d, ok=f is not None)
    if f is not None:
        o["shape"] = f.shape[:2]; o["mean"] = round(float(f.mean()), 1)
        k = [N[int(x)] for x in m(f, conf=.3, verbose=False)[0].boxes.cls if int(x) in N]
        o["det"] = {n: k.count(n) for n in set(k)}
        t = cv2.resize(f, (400, 225)); cv2.putText(t, f"{r['cctv_id']}", (5, 28), 0, 1, (0, 255, 255), 2); tiles.append(t)
    print("CAM", json.dumps(o))
for n in range(0, len(tiles), 20):
    g = tiles[n:n+20]; g += [np.zeros_like(tiles[0])] * (-len(g) % 4)
    im = np.vstack([np.hstack(g[i:i+4]) for i in range(0, len(g), 4)])
    s = base64.b64encode(cv2.imencode(".jpg", im, [1, 60])[1]).decode()
    for i in range(0, len(s), 4000): print(f"IMG{n//20} {s[i:i+4000]}")
