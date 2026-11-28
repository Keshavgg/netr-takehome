#!/usr/bin/env python3
"""QuickShelf: a fake quick-commerce platform for the Netr take-home.

Run:  python quickshelf_mock.py            (serves http://127.0.0.1:8765)
      python quickshelf_mock.py --port 9000

Python 3.10+, standard library only. Everything here is synthetic.
The API is described in QUICKSHELF_API.md. The server behaves like a real
platform, which means it does not always behave well.
"""
import argparse, json, random, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

PAGE_SIZE = 8
PAGES = 3
DAYS = ["2026-11-%02d" % d for d in range(1, 15)]

def _cfg():
    import base64, zlib
    return json.loads(zlib.decompress(base64.b64decode(_BLOB)))


_BLOB = "eJx1U01vozAQ/SsW5wTZgDH02FO7W61WrbQ9VFE0FCeg8lUDjVDV/77M2LRRSm+2572ZNzPP716vde5dMe+13wY8iLdvwtswrx9ao/v5/enJe+D09Ls1UENzhArweq3xOJpxvojAT0MZbJhSfhxEcrdhSAsQd/Nwz+5gasdhjSVEbFmRihwrRNxtk5cGGjiCWaOpJHI0njhahLjHohz0odRVvsaK04RYahEoEfULpp8LBZIYMg2XOjE1pbMMqm+E0OehTBxDOYK66IcJzg8Du1+VuNJYYoc/FGYkyt+x0YhOfMkVokM/4WqpliLkXzkviv1ZmjpjxColRiqi0DIEJx3Q6EustFCVxE6KIB/cQA5d/y0zT1zmQKYOTvt/hBe41J26zPFuRnpQlYBWe6dhzVZED3ygCav2RHerMYN8n8OEL+RUIba2XQx8GXbxq/Ofc4ZbNu4Pa3ZjX+wPpq3Ps9n+KPRcDlTofD828nKyVTrTDrpsWGYnoef5HSe6febP5o3T37o2cGoQVWjT7oep0/h6kYFi+E2uvvyMqndLbF2urjuSOn/UGobnAljXnvKzZdKM6/aNvnkzVtXHf5iXDH4="
_C = _cfg()
SEED = _C["seed"]
ALIAS = _C["alias"]
STORES = [tuple(s) for s in _C["stores"]]

KEYWORDS = {  # keyword -> monthly searches
    "protein bar": 92000, "peanut butter": 71000, "oats": 64000, "muesli": 38000,
    "whey protein": 33000, "dark chocolate": 29000, "granola": 18000, "energy bar": 16000,
    "protein cookies": 9000, "trail mix": 7000, "protein shake": 6500, "matcha powder": 2400,
}
BRANDS = ["Peakfuel", "Brawn", "Nutrova", "Grainly", "Cocobloom", "FitFolk"]
CAT = {  # keyword -> product types that match it
    "protein bar": ["protein bar"], "energy bar": ["protein bar", "energy bar"],
    "protein cookies": ["cookie"], "peanut butter": ["peanut butter"], "oats": ["oats"],
    "muesli": ["muesli", "granola"], "granola": ["granola", "muesli"], "whey protein": ["whey"],
    "protein shake": ["shake", "whey"], "dark chocolate": ["chocolate"], "trail mix": ["trail mix"],
    "matcha powder": ["matcha"],
}
TYPES = {"protein bar": (60, 120), "energy bar": (40, 90), "cookie": (50, 110), "peanut butter": (180, 420),
         "oats": (90, 260), "muesli": (220, 480), "granola": (240, 520), "whey": (1400, 3200),
         "shake": (60, 140), "chocolate": (90, 320), "trail mix": (150, 380), "matcha": (450, 900)}


def _products():
    r = random.Random(SEED + "|catalogue")
    out, n = [], 0
    for t, (lo, hi) in TYPES.items():
        for b in BRANDS:
            if t == "matcha" and b not in ("Cocobloom", "FitFolk"):
                continue
            for v in range(4 if b in ("Peakfuel", "Brawn") else 3):
                n += 1
                flav = r.choice(["Chocolate", "Almond", "Classic", "Berry", "Coffee", "Honey", "Unsweetened"])
                mrp = r.randrange(lo, hi, 5)
                out.append({"product_id": "P%03d" % n, "brand": b, "type": t,
                            "title": "%s %s %s %s" % (b, flav, t.title(), ["Small", "Regular", "Large", "Family"][v]), "mrp": mrp,
                            "base": r.random() + (0.35 if b == "Peakfuel" else 0) + (0.2 if b == "Brawn" else 0)})
    return out


PRODUCTS = _products()
HERO = next(p for p in PRODUCTS if p["brand"] == "Peakfuel" and p["type"] == _C["hero_type"])


def serp(store, keyword, day):
    """Ground truth: the full ranked list (all pages) for one store x keyword x day."""
    store = ALIAS.get(store, store)
    city = next(s[2] for s in STORES if s[0] == store)
    if [keyword, city] in _C["empty"]:
        return []
    r = random.Random("%s|%s|%s|%s" % (SEED, store, keyword, day))
    pool = [p for p in PRODUCTS if p["type"] in CAT[keyword]]
    scored = sorted(pool, key=lambda p: -(p["base"] + r.random() * 0.6))
    organic = scored[: PAGE_SIZE * PAGES]
    push = day >= _C["push_from"] and city == _C["push_city"] and keyword in _C["push_kws"]
    spons_brands = [_C["push_brand"]] * 2 if push else [r.choice(BRANDS[1:]), r.choice(BRANDS)]
    ads = []
    for b in spons_brands:
        cands = [p for p in pool if p["brand"] == b and p not in ads] or [p for p in pool if p not in ads]
        ads.append(r.choice(cands))
    if push:
        rank = {p["product_id"]: i for i, p in enumerate(organic)}
        organic.sort(key=lambda p: rank[p["product_id"]] / 10 + (p["brand"] == "Peakfuel") * 0.5 - (p["brand"] == _C["push_brand"]) * 0.5)
    rows, organic_iter = [], iter([p for p in organic if p not in ads])
    for pos in range(1, PAGE_SIZE * PAGES + 1):
        sp = pos in (1, 5)
        p = ads[0 if pos == 1 else 1] if sp else next(organic_iter, None)
        if p is None:
            break
        oos = r.random() < 0.08
        if p is HERO and store in _C["hero_out"] and day >= _C["hero_from"]:
            oos = True
        price = p["mrp"] if r.random() < 0.6 else int(p["mrp"] * r.choice([0.85, 0.9, 0.95]))
        rows.append({"position": pos, "product_id": p["product_id"], "title": p["title"], "brand": p["brand"],
                     "price": price, "mrp": p["mrp"], "in_stock": not oos, "sponsored": sp})
    return rows


class Bucket:
    def __init__(self, rate=12.0, burst=12):
        self.rate, self.cap, self.tokens, self.t, self.lock = rate, burst, burst, time.monotonic(), threading.Lock()

    def take(self):
        with self.lock:
            now = time.monotonic()
            self.tokens = min(self.cap, self.tokens + (now - self.t) * self.rate)
            self.t = now
            if self.tokens >= 1:
                self.tokens -= 1
                return True
            return False


BUCKET = Bucket()
CHAOS = random.Random()
STATS = {"requests": 0, "429": 0, "errors": 0}
_LOG = {"500": 0, "502": 0, "soft": 0, "slow": 0, "moved": 0}


class H(BaseHTTPRequestHandler):
    server_version = "QuickShelf/1.0"

    def log_message(self, *a):
        pass

    def send(self, code, body, headers=None):
        b = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b)))
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(b)

    def do_GET(self):
        STATS["requests"] += 1
        u = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        if u.path == "/health":
            return self.send(200, {"ok": True, "stats": STATS})
        if not BUCKET.take():
            STATS["429"] += 1
            retry = CHAOS.choice([1, 1, 2, 3])
            return self.send(429, {"error": "rate_limited"}, {"Retry-After": str(retry)})
        if u.path == "/v1/stores":
            return self.send(200, {"stores": [{"store_id": s[0], "name": s[1], "city": s[2], "lat": s[3], "lng": s[4]}
                                              for s in STORES]})
        if u.path == "/v1/keywords":
            return self.send(200, {"keywords": [{"keyword": k, "monthly_searches": v} for k, v in KEYWORDS.items()]})
        if u.path != "/v1/search":
            return self.send(404, {"error": "not_found"})
        store, kw, day = q.get("store"), q.get("keyword"), q.get("day")
        try:
            page = int(q.get("page", "1"))
        except ValueError:
            return self.send(400, {"error": "bad_page"})
        if store not in {s[0] for s in STORES} or kw not in KEYWORDS or day not in DAYS or not 1 <= page <= PAGES:
            return self.send(400, {"error": "bad_request"})
        if store == _C["slow"] and CHAOS.random() < 0.3:
            _LOG["slow"] += 1
            time.sleep(8)
        if day == _C["bad_day"] and store in _C["bad_stores"] and page > 1:
            _LOG["502"] += 1; STATS["errors"] += 1
            return self.send(502, {"error": "upstream_unavailable"})
        if CHAOS.random() < 0.03:
            _LOG["500"] += 1; STATS["errors"] += 1
            return self.send(500, {"error": "internal"})
        if CHAOS.random() < 0.04:
            _LOG["soft"] += 1
            return self.send(200, {"store_id": store, "keyword": kw, "day": day, "page": page,
                                   "has_next": False, "results": []})
        mv = _C.get("moved") or {}
        if mv and day == mv["day"] and store in mv["stores"]:
            _LOG["moved"] += 1
            store = mv["to"]
        rows = serp(store, kw, day)
        chunk = rows[(page - 1) * PAGE_SIZE: page * PAGE_SIZE]
        return self.send(200, {"store_id": store, "keyword": kw, "day": day, "page": page, "total": len(rows),
                               "has_next": page * PAGE_SIZE < len(rows), "results": chunk})


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8765)
    a = ap.parse_args()
    print("QuickShelf on http://127.0.0.1:%d  (Ctrl+C to stop)" % a.port)
    ThreadingHTTPServer(("127.0.0.1", a.port), H).serve_forever()


if __name__ == "__main__":
    main()
