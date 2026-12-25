import asyncio, time, requests
from concurrent.futures import ThreadPoolExecutor
U = """https://cctv.jogjakota.go.id/home
https://cctvjss.jogjakota.go.id/atcs/ATCS_apmd.stream/playlist.m3u8
https://cctv.jogjaprov.go.id/
https://pantausemar.semarangkota.go.id/
https://livepantau.semarangkota.go.id/
https://ccroom-dishub.surakarta.go.id/
https://atcs-dishub.bandung.go.id/
https://pelindung.bandung.go.id/
https://atcs.tasikmalayakota.go.id/
https://atcs.bandungbaratkab.go.id/
https://cctv.malangkota.go.id/
https://atcsdishub.medan.go.id/
https://cctv.palembang.go.id/
https://cctv.bandaacehkota.go.id/
https://bpjt.pu.go.id/cctv
https://binamarga.pu.go.id/contents/cctv_tol
https://mudik.kemenhub.go.id/cctv
https://streaming-cct.co.id/
https://cctv.balitower.co.id/""".split()
def go(u):
    t = time.time()
    try:
        r = requests.get(u, timeout=25); return f"NET {u} {r.status_code} {len(r.content)}B {time.time()-t:.1f}s {r.text[:60]!r}"
    except Exception as e: return f"NET {u} FAIL {type(e).__name__} {str(e)[-110:]} {time.time()-t:.1f}s"
with ThreadPoolExecutor(6) as ex:
    for x in ex.map(go, U): print(x)
from playwright.async_api import async_playwright
async def main():
    async with async_playwright() as p:
        b = await p.chromium.launch(); pg = await b.new_page()
        pg.on("response", lambda r: print("RESP", r.status, r.url[:120]) if "jogjakota" in r.url else None)
        pg.on("requestfailed", lambda r: print("RFAIL", r.failure, r.url[:120]))
        try: await pg.goto("https://cctv.jogjakota.go.id/home", timeout=60000, wait_until="domcontentloaded")
        except Exception as e: print("GOTO", str(e)[:150])
        await pg.wait_for_timeout(20000); print("TITLE", await pg.title(), "PINS", await pg.locator(".leaflet-marker-icon").count())
        await b.close()
asyncio.run(main())
