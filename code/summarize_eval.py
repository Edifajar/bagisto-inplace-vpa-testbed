"""Ringkas seluruh run evaluasi:  python summarize_eval.py [--glob 'results/ev_*/eval_metrics.json']
Menampilkan per (skenario, controller): n ulangan, rata-rata, simpangan baku, dan nilai tiap ulangan; serta selisih berpasangan
terhadap 'reactive' dan 'static'. Dengan n=3 TIDAK ada uji signifikansi; laporkan nilai tiap ulangan."""
import argparse
import glob
import json

import numpy as np
import pandas as pd

ap = argparse.ArgumentParser(); ap.add_argument("--glob", default="results/ev_*/eval_metrics.json"); a = ap.parse_args()
rows = [json.load(open(f)) for f in sorted(glob.glob(a.glob))]
if not rows:
    raise SystemExit("tidak ada eval_metrics.json")
df = pd.DataFrame(rows)
M = ["slo_viol_window_pct", "windows_over_1s", "windows_over_3s", "worst_window_p95_ms", "page_over_slo_pct", "collapse_events", "collapse_s", "page_p95_ms", "page_p99_ms", "mean_cpu_limit",
     "saving_vs_static3_pct", "mean_mem_limit_mb", "actuations", "infer_ms_mean"]
order = ["static", "reactutil", "reactive", "predlin", "predrf"]
pd.set_option("display.width", 220); pd.set_option("display.max_columns", 50)
txt = []
for sc, g in df.groupby("scenario"):
    t = g.groupby("controller")[M].agg(["mean", "std"]).round(1)
    t.columns = [f"{m}_{s}" for m, s in t.columns]
    n = g.groupby("controller").size().rename("n")
    t = pd.concat([n, t[[c for c in t.columns if c.endswith("_mean")]].rename(columns=lambda c: c[:-5])], axis=1)
    t = t.reindex([c for c in order if c in t.index] + [c for c in t.index if c not in order])
    txt.append(f"\n===== skenario {sc} (rata-rata per controller; n = jumlah ulangan) =====\n{t.to_string()}")
    sd = g.groupby("controller")[["slo_viol_window_pct", "saving_vs_static3_pct", "collapse_s"]].std().round(1)
    txt.append(f"simpangan baku antar-ulangan:\n{sd.to_string()}")
    per = g.pivot_table(index="controller", columns="rep", values="slo_viol_window_pct").round(1)
    txt.append(f"pelanggaran SLO (% jendela) per ulangan:\n{per.to_string()}")
    for base in ("reactive", "static"):
        if base in set(g.controller):
            piv = g.pivot_table(index="rep", columns="controller", values=["slo_viol_window_pct", "saving_vs_static3_pct"])
            lines = []
            for c in set(g.controller) - {base}:
                try:
                    d1 = (piv["slo_viol_window_pct"][c] - piv["slo_viol_window_pct"][base]).dropna()
                    d2 = (piv["saving_vs_static3_pct"][c] - piv["saving_vs_static3_pct"][base]).dropna()
                    lines.append(f"  {c:10s} vs {base:8s}: selisih SLO {d1.mean():+.1f} poin (lebih baik pada {int((d1 < 0).sum())}/{len(d1)} ulangan); selisih penghematan {d2.mean():+.1f} poin ({int((d2 > 0).sum())}/{len(d2)})")
                except KeyError:
                    pass
            txt.append(f"selisih berpasangan terhadap {base}:\n" + "\n".join(sorted(lines)))
out = "\n".join(txt); print(out)
df.to_csv("eval_summary_all_runs.csv", index=False); open("eval_summary.txt", "w").write(out)
