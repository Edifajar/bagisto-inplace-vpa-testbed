"""Ringkas satu run limit sweep: per fase batas CPU -> pemakaian/limit, throttling, latensi halaman, throughput.
    python analyze_sweep.py results/<run>        (butuh requests.csv, limit_schedule.csv, dataset/<run>.csv)
Fase dianalisis setelah SKIP detik pertama (antrean dari fase sebelumnya dikuras).
"""
import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

ap = argparse.ArgumentParser()
ap.add_argument("run_dir"); ap.add_argument("--skip", type=float, default=50.0); ap.add_argument("--dataset")
ap.add_argument("--warm-ratio-slo", type=float, default=3.0, help="lutut: p95 halaman > rasio x acuan")
a = ap.parse_args()
d = Path(a.run_dir); meta = json.load(open(d / "meta.json")); rid = meta["run_id"]
req = pd.read_csv(d / "requests.csv"); sch = pd.read_csv(d / "limit_schedule.csv").sort_values("t_epoch").reset_index(drop=True)
ds = pd.read_csv(a.dataset or f"dataset/{rid}.csv")
W = meta["params"]["WARMUP_SECONDS"]; t0 = meta["t0_epoch"]; users = meta["params"]["MAX_USERS"]
sch = sch[sch.t_epoch >= t0 + W - 1].reset_index(drop=True)      # hanya fase sweep (bukan warm-up)
Dnom = 0.0116 * users                                         # permintaan sehat nominal (vCPU)
end = req.ts.max() + 1
rows = []
for i, r in sch.iterrows():
    if "kind" in sch.columns and r.kind != "test":
        continue
    lo = r.t_epoch + a.skip; hi = sch.t_epoch.iloc[i + 1] if i + 1 < len(sch) else end
    if hi - lo < 20:
        continue
    w = req[(req.ts >= lo) & (req.ts < hi)]
    b = ds[(ds.t_epoch >= lo) & (ds.t_epoch < hi)]
    row = {"users": users, "limit": r.cpus, "L_per_D": r.cpus / Dnom, "n_req": len(w), "rps": len(w) / (hi - lo),
           "cpu_cores": b.cpu_pct.mean() / 100, "util": b.cpu_pct.mean() / (100 * r.cpus),
           "throttled_pct": 100 * b.throttled_periods.sum() / max(1.0, b.cfs_periods.sum()),
           "queue_max": b.fpm_queue.max(), "workers_max": b.fpm_total.max(),
           "req_p95_ms": w.rt_ms.quantile(.95) if len(w) else np.nan, "err_pct": 100 * (1 - w.ok.mean()) if len(w) else np.nan}
    wp = w.dropna(subset=["vid"])
    if len(wp):
        g = wp.assign(end=wp.ts + wp.rt_ms / 1000.0).groupby("vid").agg(s=("ts", "min"), e=("end", "max"))
        pg = (g.e - g.s) * 1000.0
        row.update({"page_p50_ms": pg.median(), "page_p95_ms": pg.quantile(.95), "pages": len(g)})
    rows.append(row)
t = pd.DataFrame(rows).sort_values("L_per_D")
pd.set_option("display.width", 220)
print(f"[sweep] {rid}: beban {users} user, {len(t)} fase analisis (setelah {a.skip:.0f}s awal tiap fase)")
print(t.round({"limit": 2, "L_per_D": 2, "rps": 1, "cpu_cores": 2, "util": 2, "throttled_pct": 1, "req_p95_ms": 0, "err_pct": 2, "page_p50_ms": 0, "page_p95_ms": 0}).to_string(index=False))
out = d / "sweep_table.csv"; t.to_csv(out, index=False)
base = t[t.util < 0.4].page_p95_ms.median() if (t.util < 0.4).any() else t.page_p95_ms.min()
bad = t[t.page_p95_ms > a.warm_ratio_slo * base] if "page_p95_ms" in t else t.iloc[0:0]
if len(bad):
    u = bad.util.min(); good = t[t.util < u]
    print(f"\n[sweep] acuan p95 halaman (util<0,4): {base:.0f} ms; p95 > {a.warm_ratio_slo:.0f}x pada util >= {u:.2f}")
    if len(good):
        ug = good.util.max(); print(f"[sweep] pemakaian aman maks ~{ug:.2f} dari batas -> faktor headroom k = 1/util ~ {1/ug:.2f}")
else:
    print("\n[sweep] tidak ada fase yang melampaui ambang; perluas rentang batas (lebih rendah).")
if "page_p95_ms" in t:
    ok = t[t.page_p95_ms <= max(500, a.warm_ratio_slo * base)]; no = t[t.page_p95_ms > max(500, a.warm_ratio_slo * base)]
    print(f"[sweep] TEBING: rasio limit/permintaan sehat minimum {ok.L_per_D.min() if len(ok) else float('nan'):.2f}; runtuh maksimum {no.L_per_D.max() if len(no) else float('nan'):.2f}")
