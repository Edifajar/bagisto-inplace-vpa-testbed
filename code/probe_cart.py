"""Diagnosis HTTP 400 pada POST /api/checkout/cart: tambah tiap produk 'addable' beberapa kali dalam
satu sesi tamu dan cetak status + pesan respons.   python probe_cart.py --host http://localhost:8080"""
import argparse, json
from urllib.parse import unquote
import requests

ap = argparse.ArgumentParser(); ap.add_argument("--host", required=True); ap.add_argument("--catalog", default="catalog.json")
ap.add_argument("--times", type=int, default=4); a = ap.parse_args()
cat = json.load(open(a.catalog)); base = a.host.rstrip("/")
XHR = {"Accept": "application/json", "X-Requested-With": "XMLHttpRequest"}
names = {p["id"]: p.get("name") for p in cat["products"]}
for pid in cat["addable"]:
    s = requests.Session(); s.get(base + "/", timeout=30)
    print(f"\n== produk {pid}: {names.get(pid)}")
    for i in range(1, a.times + 1):
        tok = unquote(s.cookies.get("XSRF-TOKEN", ""))
        r = s.post(base + "/api/checkout/cart", timeout=30, headers={**XHR, "X-XSRF-TOKEN": tok},
                   files={"product_id": (None, str(pid)), "is_buy_now": (None, "0"), "quantity": (None, "1")})
        try:
            j = r.json(); msg = j.get("message") or (j.get("data", {}) or {}).get("items_qty") or str(j)[:120]
        except ValueError:
            msg = r.text[:120]
        print(f"  tambah #{i}: HTTP {r.status_code}  {msg}")
