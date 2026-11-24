"""Analisis uji persistensi:  python analyze_persist.py results/<run>
Per jendela 10 s: p95 latensi halaman, % request gagal/timeout, request/s, jumlah user. Fase: warmup | pra (30 user) | pemicu (70 user) | pasca (30 user lagi).
Metastable terbukti bila p95 halaman pada fase 'pasca' tetap > 3 s (>= 3 jendela berturut-turut) padahal beban = fase 'pra' yang sehat.
Pulih = p95 < 500 ms pada >= 3 jendela berturut-turut setelah beban turun (waktu pulih dilaporkan; None bila tidak pulih)."""
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

d = Path(sys.argv[1]); meta = json.load(open(d / "meta.json")); P = meta["params"]
notes = dict(kv.split("=", 1) for kv in meta.get("notes", "").split(";") if "=" in kv)
t0 = meta["t0_epoch"]; W = P.get("WARMUP_SECONDS", 0); ts0 = t0 + W; ts1 = meta.get("end_epoch", t0 + meta["planned_duration_s"])
req = pd.read_csv(d / "requests.csv"); req = req[(req.ts >= ts0) & (req.ts < ts1)].copy()
is_drop = notes.get("persist") == "drop"
a, b = (P["SPIKE_AT"], P["SPIKE_AT"] + P["SPIKE_LEN"]) if is_drop else (1e9, 1e9)
req["to"] = (req.rt_ms >= 29000) | (req.status == 0)               # timeout klien 30 s / koneksi gagal
wp = req.dropna(subset=["vid"])
g = wp.assign(end=wp.ts + wp.rt_ms / 1000.0).groupby("vid").agg(s=("ts", "min"), e=("end", "max"))
g["ms"] = (g.e - g.s) * 1000.0; g["t"] = g.s - ts0; g["win"] = (g.t // 10).astype(int)
w = g.groupby("win").ms.agg(p95=lambda x: x.quantile(.95), n="size")
req["t"] = req.ts - ts0; req["win"] = (req.t // 10).astype(int)
q = req.groupby("win").agg(rps=("ts", lambda x: len(x) / 10.0), fail_pct=("ok", lambda x: 100 * (1 - x.mean())), to_pct=("to", lambda x: 100 * x.mean()), users=("users", "median"))
w = w.join(q, how="outer"); w["t0"] = w.index * 10
w["phase"] = np.where(w.t0 < a, "pra", np.where(w.t0 < b, "pemicu", "pasca")) if is_drop else "pra"


def run_len(mask):
    best = cur = 0
    for v in mask:
        cur = cur + 1 if v else 0; best = max(best, cur)
    return best


ok = w.n.fillna(0) >= 5
out = {"run_id": meta["run_id"], "kind": notes.get("persist"), "limit": float(notes.get("limit", "nan")), "rep": notes.get("rep")}
for ph in (["pra", "pemicu", "pasca"] if is_drop else ["pra"]):
    s = w[(w.phase == ph) & ok]
    out[ph] = {"windows": int(len(s)), "p95_median_ms": float(s.p95.median()), "p95_max_ms": float(s.p95.max()), "windows_over_500": int((s.p95 > 500).sum()),
               "windows_over_3s": int((s.p95 > 3000).sum()), "max_consecutive_over_3s": run_len((s.p95 > 3000).values), "rps_mean": float(s.rps.mean()),
               "fail_pct_mean": float(s.fail_pct.mean()), "timeout_pct_mean": float(s.to_pct.mean()), "users_median": float(s.users.median())}
if is_drop:
    post = w[(w.phase == "pasca") & ok]
    out["metastable"] = bool(run_len((post.p95 > 3000).values) >= 3)
    rec = post[(post.p95 < 500)]
    ok_run = [i for i in range(len(post) - 2) if (post.p95.iloc[i:i + 3] < 500).all()]
    out["recovery_s_after_drop"] = float(post.t0.iloc[ok_run[0]] - b) if ok_run else None
    out["post_last60s_p95_ms"] = float(post.p95.tail(6).median())
json.dump(out, open(d / "persist_metrics.json", "w"), indent=2)
pd.set_option("display.width", 160)
print(json.dumps(out, indent=2))
print(w[["phase", "users", "n", "p95", "rps", "fail_pct", "to_pct"]].round(1).to_string())
