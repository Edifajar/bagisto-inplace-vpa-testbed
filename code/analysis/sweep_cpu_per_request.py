"""Biaya CPU per request pada fase sweep (sw*, sw2*, sw3*), dan apakah timeout menjelaskan kenaikannya.
   python sweep_cpu_per_request.py --data data --out analysis_out
   Keluaran: sweep_phases.csv + ringkasan per keadaan fase (sehat / marjinal / runtuh)."""
import glob
import json
import os

import numpy as np
import pandas as pd

from common import base_args

a = base_args(__doc__).parse_args()
os.makedirs(a.out, exist_ok=True)
rows = []
for rd in sorted(glob.glob(os.path.join(a.data, "runs", "sw*_u*"))):
    rid = os.path.basename(rd)
    if "smoke" in rid or not os.path.exists(os.path.join(rd, "requests.csv")):
        continue
    meta = json.load(open(os.path.join(rd, "meta.json")))
    sch = pd.read_csv(os.path.join(rd, "limit_schedule.csv")).sort_values("t_epoch").reset_index(drop=True)
    req = pd.read_csv(os.path.join(rd, "requests.csv")); ds = pd.read_csv(os.path.join(a.data, "dataset", rid + ".csv"))
    t0 = meta["t0_epoch"]; W = meta["params"]["WARMUP_SECONDS"]; users = meta["params"]["MAX_USERS"]
    sch = sch[sch.t_epoch >= t0 + W - 1].reset_index(drop=True); end = req.ts.max() + 1
    for i, r in sch.iterrows():
        if "kind" in sch.columns and r.kind != "test":
            continue
        lo = r.t_epoch + 40; hi = sch.t_epoch.iloc[i + 1] if i + 1 < len(sch) else end
        if hi - lo < 20:
            continue
        w = req[(req.ts >= lo) & (req.ts < hi)]; b = ds[(ds.t_epoch >= lo) & (ds.t_epoch < hi)]
        wp = w.dropna(subset=["vid"]); g = wp.assign(end=wp.ts + wp.rt_ms / 1000).groupby("vid").agg(s=("ts", "min"), e=("end", "max")); pg = (g.e - g.s) * 1000
        nreq = len(w); to = int(((w.rt_ms >= 29000) | (w.status == 0)).sum()); cpu = b.cpu_pct.mean() / 100
        rows.append(dict(run=rid, users=users, limit=r.cpus, cpu=cpu, rps=nreq / (hi - lo), page_p95=pg.quantile(.95), fail_pct=100 * (1 - w.ok.mean()),
                         to_pct=100 * to / nreq, cpu_per_req_ms=1000 * cpu / max(nreq / (hi - lo), 1e-9),
                         thr_pct=100 * b.throttled_periods.sum() / max(1, b.cfs_periods.sum()), queue_max=b.fpm_queue.max()))
d = pd.DataFrame(rows)
d["state"] = np.where(d.page_p95 < 500, "healthy", np.where(d.page_p95 < 3000, "marginal", "collapsed"))
d.to_csv(os.path.join(a.out, "sweep_phases.csv"), index=False)
print(len(d), "fase;", d.state.value_counts().to_dict())
print(d.groupby("state")[["limit", "cpu", "rps", "cpu_per_req_ms", "fail_pct", "to_pct", "thr_pct", "queue_max"]].agg(["mean", "median"]).round(2).T.to_string())
print("\nFase collapse: timeout rata-rata %.2f%%, maksimum %.2f%%" % (d[d.state == "collapsed"].to_pct.mean(), d[d.state == "collapsed"].to_pct.max()))
print("Catatan: ambang keadaan di sini (p95 500 ms dan 3 s) lebih sederhana daripada analyze_sweep.py, jadi jumlah fase per keadaan bisa berbeda tipis dari Tabel I di paper.")
