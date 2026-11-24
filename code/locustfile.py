"""Load generator Bagisto (Locust): alur belanja tamu yang meniru lalu lintas browser hasil rekaman HAR.

Satu 'page view' = 1 request dokumen HTML + beberapa panggilan API paralel (seperti XHR browser).
Aset statis (gambar, CSS, JS, font) SENGAJA tidak diminta (diasumsikan di-cache browser/CDN).

Persiapan : python build_catalog.py --host http://localhost:8080
Contoh    : SHAPE=step STEP_USERS=5 STEP_SECONDS=60 MAX_USERS=80 RUN_ID=cal2_001 \
            locust -f locustfile.py --headless --host http://localhost:8080
Keluaran  : results/<RUN_ID>/requests.csv (kolom view & vid untuk analisis tingkat halaman), meta.json
"""
import csv
import itertools
import json
import os
import random
import sys
import time
from urllib.parse import unquote, urlparse

import gevent
import locust
from locust import HttpUser, LoadTestShape, between, events, task

from shapes import load_params, target, total_duration

PARAMS = load_params()
RUN_ID = os.getenv("RUN_ID", time.strftime("run_%Y%m%d_%H%M%S"))
OUT_DIR = os.path.join(os.getenv("RESULTS_DIR", "results"), RUN_ID)
CATALOG_FILE = os.getenv("CATALOG_FILE", "catalog.json")
THINK_MIN = float(os.getenv("THINK_MIN", "1"))
THINK_MAX = float(os.getenv("THINK_MAX", "3"))
NOTES = os.getenv("NOTES", "")

# Komposisi alur (ASUMSI, bukan data trafik nyata; uji sensitivitasnya di analisis)
W = {k: int(os.getenv(f"W_{k.upper()}", d)) for k, d in
     {"home": 3, "category": 4, "product": 5, "add_to_cart": 2, "checkout": 1}.items()}
# Dari HAR: korsel beranda "category_id:sort:limit" dan ID atribut filter halaman kategori
HOME_CAROUSELS = [tuple(x.split(":")) for x in os.getenv(
    "HOME_CAROUSELS", "4:created_at-desc:10,2:created_at-desc:10,3:price-desc:10,26:name-asc:30").split(",")]
FILTER_ATTR_IDS = [x for x in os.getenv("FILTER_ATTR_IDS", "11,23,24,25").split(",") if x]
SORTS = ["created_at-desc", "price-asc", "price-desc", "name-asc"]

if not os.path.exists(CATALOG_FILE):
    sys.exit(f"{CATALOG_FILE} tidak ditemukan. Jalankan dulu: python build_catalog.py --host <URL>")
with open(CATALOG_FILE) as _f:
    CATALOG = json.load(_f)
CATEGORIES = CATALOG["categories"]
PRODUCTS = CATALOG["products"]
_addable = set(CATALOG.get("addable", []))
ADDABLE = [p for p in PRODUCTS if p["id"] in _addable] or [p for p in PRODUCTS if p.get("type") in (None, "simple", "virtual")]
if not (CATEGORIES and PRODUCTS and ADDABLE):
    sys.exit("catalog.json kosong/tidak lengkap; jalankan ulang build_catalog.py")

STATE = {"writer": None, "fh": None, "rows": 0, "t0": None, "env": None}
VID = itertools.count(1)


def write_meta(extra=None):
    os.makedirs(OUT_DIR, exist_ok=True)   # tick() dapat berjalan sebelum test_start
    meta_path = os.path.join(OUT_DIR, "meta.json")
    meta = {}
    if os.path.exists(meta_path):
        with open(meta_path) as f:
            meta = json.load(f)
    meta.update(extra or {})
    with open(meta_path, "w") as f:
        json.dump(meta, f, indent=2)


@events.test_start.add_listener
def on_test_start(environment, **kwargs):
    os.makedirs(OUT_DIR, exist_ok=True)
    with open(os.path.join(OUT_DIR, "catalog.json"), "w") as f:
        json.dump(CATALOG, f)
    STATE["env"] = environment
    STATE["fh"] = open(os.path.join(OUT_DIR, "requests.csv"), "w", newline="")
    STATE["writer"] = csv.writer(STATE["fh"])
    STATE["writer"].writerow(["ts", "name", "method", "path", "status", "rt_ms", "bytes", "ok", "users", "view", "vid"])
    write_meta({
        "run_id": RUN_ID, "host": environment.host, "params": PARAMS, "think": [THINK_MIN, THINK_MAX],
        "weights": W, "home_carousels": HOME_CAROUSELS, "filter_attr_ids": FILTER_ATTR_IDS,
        "n_categories": len(CATEGORIES), "n_products": len(PRODUCTS), "n_addable": len(ADDABLE),
        "locust_version": locust.__version__, "notes": NOTES,
        "planned_duration_s": total_duration(PARAMS), "start_epoch": time.time(),
    })


@events.request.add_listener
def on_request(request_type=None, name=None, response_time=0, response_length=0, response=None,
               exception=None, start_time=None, url=None, context=None, **kwargs):
    w = STATE["writer"]
    if w is None:
        return
    status = response.status_code if response is not None else 0
    ts = start_time if start_time else time.time() - response_time / 1000.0
    runner = STATE["env"].runner if STATE["env"] else None
    ctx = context or {}
    w.writerow([f"{ts:.3f}", name, request_type, urlparse(url).path if url else name, status,
                f"{response_time:.1f}", response_length, int(exception is None),
                runner.user_count if runner else "", ctx.get("view", ""), ctx.get("vid", "")])
    STATE["rows"] += 1
    if STATE["rows"] % 200 == 0:
        STATE["fh"].flush()


@events.test_stop.add_listener
def on_test_stop(environment, **kwargs):
    STATE["writer"] = None            # request yang selesai setelah stop tidak lagi ditulis
    if STATE["fh"]:
        STATE["fh"].flush()
        STATE["fh"].close()
        STATE["fh"] = None
    write_meta({"end_epoch": time.time(), "requests_logged": STATE["rows"],
                "wall_elapsed_s": time.time() - STATE["t0"] if STATE["t0"] else None})
    print(f"[selesai] {STATE['rows']} request tercatat di {OUT_DIR}/requests.csv")


class Shopper(HttpUser):
    """Pengunjung tamu: beranda, kategori, produk, tambah ke keranjang, dan checkout (sampai ringkasan)."""
    wait_time = between(THINK_MIN, THINK_MAX)

    # ---------- util ----------
    def _ctx(self, view):
        return {"view": view, "vid": f"{id(self) & 0xffff:x}-{next(VID)}"}

    def _api_headers(self):
        h = {"Accept": "application/json, text/plain, */*", "X-Requested-With": "XMLHttpRequest"}
        try:
            tok = self.client.cookies.get("XSRF-TOKEN")
        except Exception:  # noqa: BLE001  (cookie ganda antar-domain)
            tok = None
        if tok:
            h["X-XSRF-TOKEN"] = unquote(tok)
        return h

    def _req(self, method, path, name, ctx, headers=None, **kw):
        with self.client.request(method, path, name=name, context=ctx, headers=headers,
                                 catch_response=True, timeout=30, **kw) as r:
            if r.status_code == 0 or r.status_code >= 400:
                detail = (r.text or "")[:90].replace("\n", " ") if r.status_code >= 400 else ""
                r.failure(f"HTTP {r.status_code} {detail}".strip())
            else:
                r.success()
            return r

    def _doc(self, path, ctx):
        return self._req("GET", path, f"doc:{ctx['view']}", ctx, headers={"Accept": "text/html,application/xhtml+xml"})

    def _burst(self, ctx, calls):
        """Panggilan API paralel setelah dokumen dimuat (seperti XHR browser)."""
        hdr = self._api_headers()
        jobs = [gevent.spawn(self._req, "GET", p, f"api:{n}", ctx, hdr) for n, p in calls]
        gevent.joinall(jobs, timeout=60)

    # ---------- page view ----------
    def _home(self):
        ctx = self._ctx("home")
        self._doc("/", ctx)
        calls = [("cart", "/api/checkout/cart"), ("categories", "/api/categories?parent_id=1&sort=asc&limit=10")]
        calls += [("products", f"/api/products?category_id={c}&sort={s}&limit={l}") for c, s, l in HOME_CAROUSELS]
        self._burst(ctx, calls)

    def _category(self):
        c = random.choice(CATEGORIES)
        ctx = self._ctx("category")
        self._doc(c["path"], ctx)
        calls = [("cart", "/api/checkout/cart"),
                 ("cat_attributes", f"/api/categories/attributes?category_id={c['id']}"),
                 ("products", f"/api/products?category_id={c['id']}&sort={random.choice(SORTS)}&limit=12"),
                 ("max_price", f"/api/categories/max-price/{c['id']}")]
        calls += [("attr_options", f"/api/categories/attributes/{a}/options?page=1&search=") for a in FILTER_ATTR_IDS]
        self._burst(ctx, calls)

    def _product(self, p=None):
        p = p or random.choice(PRODUCTS)
        ctx = self._ctx("product")
        self._doc(p["path"], ctx)
        self._burst(ctx, [("cart", "/api/checkout/cart")])
        return p

    def _add_to_cart(self):
        # Satu sesi tidak menambah produk yang sama dua kali: produk 129 hanya berstok 1 (probe_cart.py),
        # sehingga penambahan kedua selalu HTTP 400 "Jumlah yang diminta tidak tersedia".
        cart = self.__dict__.setdefault("_cart", set())
        choices = [p for p in ADDABLE if p["id"] not in cart]
        p = self._product(random.choice(choices) if choices else random.choice(ADDABLE))
        if not choices:          # keranjang sudah berisi semua produk yang bisa ditambahkan
            return
        ctx = self._ctx("add_to_cart")
        files = {"product_id": (None, str(p["id"])), "is_buy_now": (None, "0"), "quantity": (None, "1")}
        r = self._req("POST", "/api/checkout/cart", "api:cart_add", ctx, headers=self._api_headers(), files=files)
        if r.status_code == 200:
            cart.add(p["id"])
        self._req("GET", "/api/checkout/cart", "api:cart", ctx, headers=self._api_headers())

    def _checkout(self):
        self._add_to_cart()
        ctx = self._ctx("cart_page")
        self._doc("/checkout/cart", ctx)
        self._burst(ctx, [("cart", "/api/checkout/cart"), ("cross_sell", "/api/checkout/cart/cross-sell")])
        ctx = self._ctx("onepage")
        self._doc("/checkout/onepage", ctx)
        self._burst(ctx, [("onepage_summary", "/api/checkout/onepage/summary"),
                          ("countries", "/api/core/countries"), ("states", "/api/core/states")])
        self.client.cookies.clear()   # pengunjung baru berikutnya; keranjang tidak menumpuk
        self.__dict__["_cart"] = set()

    # ---------- tugas ----------
    @task(W["home"])
    def t_home(self):
        self._home()

    @task(W["category"])
    def t_category(self):
        self._category()

    @task(W["product"])
    def t_product(self):
        self._product()

    @task(W["add_to_cart"])
    def t_add_to_cart(self):
        self._add_to_cart()

    @task(W["checkout"])
    def t_checkout(self):
        self._checkout()


class Shape(LoadTestShape):
    def tick(self):
        t = self.get_run_time()
        if STATE["t0"] is None:
            STATE["t0"] = time.time() - t
            write_meta({"t0_epoch": STATE["t0"]})
        return target(t, PARAMS)
