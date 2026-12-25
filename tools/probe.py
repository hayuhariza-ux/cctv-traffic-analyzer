import sys, json, base64, os; sys.path.insert(0, ".")
from concurrent.futures import ThreadPoolExecutor
import cv2, numpy as np, scrape_pipeline as sp
S = """Jokteng_Wetan ATCS_joktengwetan
Glagahsari ATCS_Glagahsari
Mentri_Supeno ATCS_Lampu_Merah_JlMentriSupeno
Kiai_Mojo_1 ATCS_Lampu_Merah_KyaiMojo
Pingit_1 ATCS_Lampu_Merah_Pingit1
Pingit_2 ATCS_Lampu_Merah_Pingit2
Gambiran_1 ATCS_Lampu_Merah_Gambiran1
Karang_Tunggal ATCS_Lampu_Merah_SopMerah1
Sugeng_Jeroni ATCS_Lampu_Merah_SugengJeroni1
Amongrogo_T ATCS_Simpang_Amongrogo_View_Timur
Demangan_U ATCS_Simpang_Demangan_View_Utara
Demangan_S ATCS_Simpang_Demangan_View_Selatan
DeBritto_U ATCS_Simpang_DeBritto_View_Utara
Terban_U ATCS_Simpang_Terban_View_Utara
Terban_T ATCS_Simpang_Terban_View_Timur
Terban_B ATCS_Simpang_Terban_View_Barat
Balaikota_T ATCS_Simpang_Balaikota_View_Utara
Borobudur_Plaza ATCS_Simpang_Borobudur_Plaza
Gondomanan_S ATCS_Simpang_Gondomanan_View_Selatan
Pasar_Telo_S ATCS_Simpang_Pasar_Telo_View_Selatan
Gambiran_T ATCS_Simpang_Gambiran_View_Timur
Wirosaban_S ATCS_Simpang_Wirosaban_View_Selatan
Wirosaban_U ATCS_Simpang_Wirosaban_View_Utara
Wirosaban_B ATCS_Simpang_Wirosaban_View_Barat
Wirosaban_T ATCS_Simpang_Wirosaban_View_Timur
KS_Tubun_S ATCS_Simpang_Letjen_Suprapto_KS_Tubun_View_Selatan
Mirota_B ATCS_Simpang_Mirota_View_Barat
Jati_Kencana_B ATCS_Simpang_JatiKencana_Fix"""
C = [(a, f"https://cctvjss.jogjakota.go.id/atcs/{b}.stream/playlist.m3u8") for a, b in (l.split() for l in S.splitlines())]
os.makedirs("caps", exist_ok=True)
def go(c):
    try: return c, sp.capture_hls_once(c[1], c[0], "caps", "record")
    except Exception as e: return c, sp.short_error(e)
with ThreadPoolExecutor(4) as ex: res = list(ex.map(go, C))
from ultralytics import YOLO
m = YOLO("yolo26n.pt"); tiles = []
for n, (c, x) in enumerate(res):
    if isinstance(x, str): print("CAM", json.dumps(dict(n=n, k="jog", seg=c[0], ok=False, err=x))); continue
    f = cv2.imread(x[0]); r = sp.metrics_from_result(sp.run_inference(m, x[0], .3))
    print("CAM", json.dumps(dict(n=n, k="jog", seg=c[0], ok=True, err="", shape=f.shape[:2], diff=x[2]["stats"], sec=x[2].get("segment_age_s"), det={k: v for k, v in r.items() if v})))
    t = cv2.resize(f, (400, 225)); cv2.putText(t, str(n), (5, 40), 0, 1.4, (0, 0, 255), 3); tiles.append(t)
for n in range(0, len(tiles), 20):
    g = tiles[n:n+20]; g += [np.zeros_like(tiles[0])] * (-len(g) % 4)
    s = base64.b64encode(cv2.imencode(".jpg", np.vstack([np.hstack(g[i:i+4]) for i in range(0, len(g), 4)]), [1, 60])[1]).decode()
    for i in range(0, len(s), 4000): print(f"IMG{n//20} {s[i:i+4000]}")
