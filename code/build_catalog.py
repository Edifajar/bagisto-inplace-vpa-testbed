"""Bangun catalog.json dari API Bagisto (kategori + produk) dan uji produk mana yang bisa dimasukkan
ke keranjang sebagai tamu. Jalankan SEKALI sebelum load test:

    python build_catalog.py --host http://localhost:8080

Catatan: pengujian add-to-cart membuat beberapa keranjang tamu di database (data uji, aman dihapus).
Jika skema JSON berbeda dari dugaan, skrip mencetak contoh respons mentah; kirim ke saya untuk disesuaikan.
"""
import argparse
import json
import sys
from urllib.parse import unquote, urlparse

import requests

XHR = {"Accept": "application/json, text/plain, */*", "X-Requested-With": "XMLHttpRequest"}


def items_of(j):
    if isinstance(j, dict):
        j = j.get("data", [])
    return j if isinstance(j, list) else []


def path_of(item):
    u = item.get("url") or ""
    if u:
        p = urlparse(u).path
        return p if p.startswith("/") else "/" + p
    for k in ("slug", "url_key"):
        if item.get(k):
            return "/" + str(item[k]).lstrip("/")
    return None


def get_json(s, base, path, **params):
    tok = unquote(s.cookies.get("XSRF-TOKEN", ""))   # seperti browser: token XSRF ikut di header XHR
    r = s.get(base + path, params=params, timeout=30,
              headers={**XHR, **({"X-XSRF-TOKEN": tok} if tok else {})})
    try:
        return r.status_code, r.json(), r.text
    except ValueError:
        return r.status_code, None, r.text


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", required=True)
    ap.add_argument("--out", default="catalog.json")
    ap.add_argument("--max-depth", type=int, default=3)
    ap.add_argument("--per-category", type=int, default=30)
    ap.add_argument("--max-validate", type=int, default=60)
    a = ap.parse_args()
    base = a.host.rstrip("/")
    s = requests.Session()
    s.get(base + "/", timeout=30)  # cookie sesi + XSRF

    # --- kategori (rekursif dari parent_id=1, seperti yang dipanggil browser) ---
    cats, seen = [], set()

    def walk(parent_id, depth):
        st, j, txt = get_json(s, base, "/api/categories", parent_id=parent_id, limit=100, sort="asc")
        if depth == 1 and not items_of(j):
            print(f"[!] /api/categories status={st}; respons mentah: {txt[:500]}")
        for it in items_of(j):
            cid = it.get("id")
            if cid is None or cid in seen:
                continue
            seen.add(cid)
            cats.append({"id": cid, "path": path_of(it), "name": it.get("name")})
            if depth < a.max_depth:
                walk(cid, depth + 1)

    walk(1, 1)
    print(f"[kategori] {len(cats)} ditemukan; contoh: {cats[:2]}")

    # --- produk per kategori ---
    prods, pseen, sample = [], set(), None
    for c in cats:
        st, j, txt = get_json(s, base, "/api/products", category_id=c["id"], limit=a.per_category)
        for it in items_of(j):
            sample = sample or it
            pid = it.get("id")
            if pid is None or pid in pseen:
                continue
            pseen.add(pid)
            prods.append({"id": pid, "path": path_of(it), "type": it.get("type"), "name": it.get("name")})
    print(f"[produk] {len(prods)} unik; kunci item contoh: {sorted(sample.keys())[:30] if sample else None}")
    if not prods:
        print("[!] Tidak ada produk terbaca. Kirim contoh respons /api/products agar parser disesuaikan.")
        sys.exit(2)

    # --- uji add-to-cart (sesi tamu baru per produk) ---
    cand = [p for p in prods if p["type"] in (None, "simple", "virtual")][: a.max_validate]
    addable = []
    for p in cand:
        t = requests.Session()
        t.get(base + "/", timeout=30)
        tok = unquote(t.cookies.get("XSRF-TOKEN", ""))
        files = {"product_id": (None, str(p["id"])), "is_buy_now": (None, "0"), "quantity": (None, "1")}
        r = t.post(base + "/api/checkout/cart", files=files, timeout=30,
                   headers={**XHR, **({"X-XSRF-TOKEN": tok} if tok else {})})
        if r.status_code == 200 and '"data"' in r.text:
            addable.append(p["id"])
    print(f"[keranjang] {len(addable)} dari {len(cand)} kandidat bisa ditambahkan")

    cat_ok = [c for c in cats if c["path"]]
    prod_ok = [p for p in prods if p["path"]]
    print(f"[halaman] kategori ber-path: {len(cat_ok)}, produk ber-path: {len(prod_ok)}")
    json.dump({"base": base, "categories": cat_ok, "products": prod_ok, "addable": addable},
              open(a.out, "w"), indent=2)
    print(f"[selesai] ditulis ke {a.out}")


if __name__ == "__main__":
    main()
