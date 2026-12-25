import re, json, base64, time, requests, collections
from concurrent.futures import ThreadPoolExecutor
import cv2, numpy as np
h = requests.get("https://bpjt.pu.go.id/cctv", timeout=60).text
A = json.JSONDecoder().raw_decode(h[h.index("const allStreams = ") + 19:])[0]
allc = [c for v in A.values() for c in v]
print("OUT ruas", {k: (v[0]["nama_ruas"], len(v), v[0]["tgl_tarik"][:10]) for k, v in A.items() if v})
JKT = {"atp":14,"jorrs":16,"jiut":3,"becakayu":10,"jorrw1":7,"6td":9,"jorrw2utara":5,"desari":3,"cijago":4,"cct":10}
sel=[];seen=set()
for k,v in A.items():
    q = JKT.get(k, 0 if k.isdigit() else 2); v=[c for c in v if (c.get("streamhls") or c.get("stream") or "").find(".m3u8")>0]
    step = max(1, len(v)//q) if q else 1
    for c in (v[::step][:q] if q else []):
        c["streamhls"] = c.get("streamhls") or c.get("stream")
        if c["streamhls"] not in seen: seen.add(c["streamhls"]); c["k"]=k; sel.append(c)
sel.append(dict(k="jog", camera_id="", nama_km="", nama_segment="APMD", lat="", lon="", streamhls="https://cctvjss.jogjakota.go.id/atcs/ATCS_apmd.stream/playlist.m3u8"))
print("OUT selected", len(sel))
j="https://cctvjss.jogjakota.go.id/atcs/ATCS_apmd.stream/"; r=requests.get(j+"playlist.m3u8",timeout=20); print("OUT jog", repr(r.text)); 
ck=[l for l in r.text.splitlines() if l and l[0]!="#"][0]; r=requests.get(j+ck,timeout=20); print("OUT jogchunk", r.status_code, repr(r.text[:300]))
import tempfile, os
from urllib.parse import urljoin
def seg(u):
    for _ in range(3):
        r = requests.get(u, timeout=(10, 20)); r.raise_for_status()
        if "#EXTM3U" not in r.text[:200]: raise RuntimeError("not a playlist")
        l = [x.strip() for x in r.text.splitlines() if x.strip() and x[0] != "#"]
        if not l: raise RuntimeError("empty playlist")
        n = urljoin(r.url, l[-1])
        if ".m3u8" not in n:
            init = re.search(r'#EXT-X-MAP:URI="([^"]+)"', r.text)
            h = requests.get(urljoin(r.url, init[1]), timeout=20).content if init else b""
            v = requests.get(n, timeout=(10, 30)); v.raise_for_status(); return h + v.content, v.headers.get("Last-Modified")
        u = n
def grab(c):
    t = time.time()
    try: data, lm = seg(c["streamhls"].strip())
    except Exception as e: return c, None, round(time.time()-t, 1), None, f"{type(e).__name__} {str(e)[-60:]}"
    with tempfile.NamedTemporaryFile(suffix=".ts", delete=False) as fh: fh.write(data)
    cap = cv2.VideoCapture(fh.name); f = first = None
    while True:
        ok, x = cap.read()
        if not ok: break
        first = x if first is None else first; f = x
    cap.release(); os.unlink(fh.name)
    return c, f, round(time.time()-t, 1), None if f is None else round(float(np.abs(f.astype(int)-first.astype(int)).mean()), 2), f"{len(data)}B {lm}"
with ThreadPoolExecutor(6) as ex: res = list(ex.map(grab, sel))
from ultralytics import YOLO
m = YOLO("yolo26n.pt"); N = {1: "bicycle", 2: "car", 3: "motorcycle", 5: "bus", 7: "truck"}; tiles = []
for n, (c, f, s, d, err) in enumerate(res):
    o = dict(n=n, k=c["k"], id=c["camera_id"], km=str(c["nama_km"])[:50], seg=str(c["nama_segment"])[:30], lat=str(c["lat"])[:8], lon=str(c["lon"])[:8], sec=s, diff=d, err=err, url=c["streamhls"], ok=f is not None)
    if f is not None:
        o["shape"] = f.shape[:2]; k = [N[int(x)] for x in m(f, conf=.3, verbose=False)[0].boxes.cls if int(x) in N]; o["det"] = dict(collections.Counter(k))
        t = cv2.resize(f, (400, 225)); cv2.putText(t, str(n), (5, 40), 0, 1.4, (0, 0, 255), 3); tiles.append(t)
    print("CAM", json.dumps(o))
for n in range(0, len(tiles), 20):
    g = tiles[n:n+20]; g += [np.zeros_like(tiles[0])] * (-len(g) % 4)
    s = base64.b64encode(cv2.imencode(".jpg", np.vstack([np.hstack(g[i:i+4]) for i in range(0, len(g), 4)]), [1, 60])[1]).decode()
    for i in range(0, len(s), 4000): print(f"IMG{n//20} {s[i:i+4000]}")
