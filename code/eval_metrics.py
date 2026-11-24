"""Metrik satu run evaluasi closed-loop.
    python eval_metrics.py results/<run> [--dataset dataset/<run>.csv] [--slo-ms 500] [--collapse-ms 3000]
Butuh: requests.csv, meta.json, controller_log.csv (+ dataset CSV opsional untuk pemakaian CPU aktual dan docker_state.json).
Definisi (disepakati): pelanggaran SLO = jendela 10 s dengan p95 latensi HALAMAN > 500 ms (min. 5 halaman);
runtuh = p95 halaman > 3 s pada >= 3 jendela berturut-turut (30 s).
"""
import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

ap = argparse.ArgumentParser()
ap.add_argument("run_dir"); ap.add_argument("--dataset"); ap.add_argument("--slo-ms", type=float, default=500.0)
ap.add_argument("--collapse-ms", type=float, default=3000.0); ap.add_argument("--win", type=float, default=10.0)
a = ap.parse_args()
d = Path(a.run_dir); meta = json.load(open(d / "meta.json")); rid = meta["run_id"]
notes = dict(kv.split("=", 1) for kv in meta.get("notes", "").split(";") if "=" in kv)
W = meta["params"].get("WARMUP_SECONDS", 0); t0 = meta["t0_epoch"]; ts0 = t0 + W; ts1 = meta.get("end_epoch", t0 + meta["planned_duration_s"])
req = pd.read_csv(d / "requests.csv"); req = req[(req.ts >= ts0) & (req.ts < ts1)]

# ---- latensi tingkat halaman (dokumen + API paralel)
wp = req.dropna(subset=["vid"])
g = wp.assign(end=wp.ts + wp.rt_ms / 1000.0).groupby("vid").agg(s=("ts", "min"), e=("end", "max"), n=("ts", "size"))
g["ms"] = (g.e - g.s) * 1000.0
g["win"] = np.floor((g.s - ts0) / a.win).astype(int)
w = g.groupby("win").ms.agg(p95=lambda x: x.quantile(.95), n="size")
w = w[w.n >= 5]
viol = w.p95 > a.slo_ms
# kejadian runtuh: >= 3 jendela berturut-turut (30 s) dengan p95 halaman > ambang; jendela hilang dianggap tidak runtuh
full = pd.Series(False, index=range(int(w.index.min()), int(w.index.max()) + 1)) if len(w) else pd.Series(dtype=bool)
if len(w):
    full.loc[w.index[w.p95 > a.collapse_ms]] = True
runs, cur = [], 0
for v in list(full.values) + [False]:
    if v:
        cur += 1
    else:
        if cur >= 3:
            runs.append(cur)
        cur = 0

# ---- alokasi dari log controller (batas berlaku per baris)
cl = pd.read_csv(d / "controller_log.csv"); cl = cl[cl["mode"] != "start"].copy()
cl["t"] = cl.t_epoch.astype(float)
cl = cl[(cl.t >= ts0) & (cl.t < ts1)].sort_values("t")
dt = cl.t.diff().shift(-1).fillna(cl.t.diff().median()).clip(upper=10)
mean_cpu = float(np.average(cl.cur_cpu.astype(float), weights=dt)); mean_mem = float(np.average(cl.cur_mem.astype(float), weights=dt))
dur = float(dt.sum())
act = cl[cl.actuated == 1]; actms = pd.to_numeric(act.act_ms, errors="coerce")
out = {
    "run_id": rid, "controller": notes.get("controller", "?"), "scenario": meta["params"]["SHAPE"], "rep": notes.get("rep", "?"),
    "window_s": round(dur, 1), "pages": int(len(g)), "pages_per_s": len(g) / max(dur, 1),
    "slo_viol_window_pct": float(100 * viol.mean()) if len(viol) else np.nan, "windows": int(len(w)),
    "page_over_slo_pct": float(100 * (g.ms > a.slo_ms).mean()) if len(g) else np.nan,
    "collapse_events": len(runs), "collapse_s": float(a.win * sum(runs)),
    "windows_over_1s": int((w.p95 > 1000).sum()), "windows_over_3s": int((w.p95 > 3000).sum()), "worst_window_p95_ms": float(w.p95.max()) if len(w) else np.nan,
    "page_p50_ms": float(g.ms.median()), "page_p95_ms": float(g.ms.quantile(.95)), "page_p99_ms": float(g.ms.quantile(.99)),
    "req_p95_ms": float(req.rt_ms.quantile(.95)), "req_p99_ms": float(req.rt_ms.quantile(.99)), "err_pct": float(100 * (1 - req.ok.mean())),
    "mean_cpu_limit": mean_cpu, "saving_vs_static3_pct": 100 * (1 - mean_cpu / 3.0), "vcpu_seconds": mean_cpu * dur,
    "mean_mem_limit_mb": mean_mem, "mem_saving_vs_1024_pct": 100 * (1 - mean_mem / 1024.0),
    "actuations": int(len(act)), "act_ms_mean": float(actms.mean()) if len(actms) else 0.0, "act_ms_p95": float(actms.quantile(.95)) if len(actms) else 0.0,
    "loop_ms_mean": float(pd.to_numeric(cl.loop_ms, errors="coerce").mean()), "infer_ms_mean": float(pd.to_numeric(cl.infer_ms, errors="coerce").mean()),
    "ctrl_errors": int(cl["mode"].astype(str).str.startswith("error").sum()),
}
ds_path = Path(a.dataset) if a.dataset else Path(f"dataset/{rid}.csv")
if ds_path.exists():
    ds = pd.read_csv(ds_path); ds = ds[(ds.t_epoch >= ts0) & (ds.t_epoch < ts1)]
    out["cpu_used_mean"] = float(ds.cpu_pct.mean() / 100); out["cpu_util_of_limit"] = out["cpu_used_mean"] / mean_cpu
    out["mem_anon_max_mb"] = float(ds.mem_anon_mb.max())
if (d / "docker_state.json").exists():
    st = json.load(open(d / "docker_state.json")); out.update({"oom_killed": st.get("OOMKilled"), "restart_count": st.get("RestartCount")})
json.dump(out, open(d / "eval_metrics.json", "w"), indent=2)
pd.set_option("display.width", 160)
print(pd.Series(out).to_string())
