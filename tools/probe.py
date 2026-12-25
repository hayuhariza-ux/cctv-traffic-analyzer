import re, requests, collections
h = requests.get("https://bpjt.pu.go.id/cctv", timeout=40).text
u = re.findall(r"https?:[^\s\"'<>]+?\.m3u8[^\s\"'<>]*", h.replace("\\/", "/"))
print("OUT bpjt m3u8", len(u), collections.Counter(re.sub(r"https?://([^/]+).*", r"\1", x) for x in u).most_common(25))
i = h.find(".m3u8"); print("OUT ctx", repr(h[max(0, i-1500):i+500]))
for m in list(re.finditer(r"(?i)cawang|semanggi|kuningan|tomang", h))[:6]: print("OUT jkt", repr(h[max(0, m.start()-300):m.start()+400]))
b = requests.get("https://binamarga.pu.go.id/contents/cctv_tol", timeout=40).text
print("OUT bm links", sorted(set(re.findall(r'(?:href|src|data-[a-z]+)="([^"]*(?:cctv|m3u8)[^"]*)"', b)))[:80])
g = requests.get("https://cctv.jogjakota.go.id/home", timeout=40).text
k = g.find("getdata"); print("OUT jogja", repr(g[max(0, k-1500):k+3500]))
r = requests.get("https://cctvjss.jogjakota.go.id/robots.txt", timeout=20); print("OUT robots jss", r.status_code, repr(r.text[:200]))
for s in ("https://bpjt.pu.go.id/robots.txt", "https://cctv.jogjakota.go.id/robots.txt"):
    r = requests.get(s, timeout=20); print("OUT robots", s, r.status_code, repr(r.text[:300]))
