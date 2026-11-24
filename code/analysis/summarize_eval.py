"""Tabel hasil evaluasi (Tabel III di paper), CI bootstrap, dan uji berpasangan.
   python summarize_eval.py --data data --out analysis_out
   Keluaran: all_runs.csv, table3.csv, paired_tests.txt"""
import os
import sys

import numpy as np
import pandas as pd
from scipy import stats

from common import base_args, boot_ci, load_eval

a = base_args(__doc__).parse_args()
os.makedirs(a.out, exist_ok=True)
d = load_eval(a.data)
d.to_csv(os.path.join(a.out, "all_runs.csv"), index=False)
print(len(d), "run;", d.groupby(["scenario", "controller"]).size().unstack(0).to_string())
NAMES = {"static": "Static 3.0", "static_240": "Static 2.4", "reactutil": "Util. target", "reactvpa": "VPA-style", "reactive": "Reactive 1.10",
         "reactive_m125": "Reactive 1.25", "predlin": "Pred. (ridge)", "predrf": "Pred. (RF)"}
rows = []
for sc in ("spike", "wave"):
    for k, lab in NAMES.items():
        z = d[(d.scenario == sc) & (d.controller == k)]
        if z.empty:
            continue
        lo, hi = boot_ci(z.slo_viol_window_pct)
        cpu = z.mean_cpu_limit.mean()
        rows.append(dict(scenario=sc, controller=lab, n=len(z), viol_mean=z.slo_viol_window_pct.mean(), viol_min=z.slo_viol_window_pct.min(), viol_max=z.slo_viol_window_pct.max(),
                         viol_ci_lo=lo, viol_ci_hi=hi, worst_p95_s=z.worst_window_p95_ms.mean() / 1000, cpu_mean=cpu, save_vs_3_0=100 * (1 - cpu / 3.0),
                         save_vs_2_4=100 * (1 - cpu / 2.4), pages_per_s=z.pages_per_s.mean(), err_pct=z.err_pct.mean(), collapse_s_max=z.collapse_s.max()))
t = pd.DataFrame(rows).round(2)
t.to_csv(os.path.join(a.out, "table3.csv"), index=False)
print(t.to_string())

out = ["Uji berpasangan Predictive (RF) vs Reactive 1.25 (selisih = RF - reactive; Wilcoxon signed-rank eksak; CI = bootstrap 95% dari rata-rata selisih)"]
for sc in ("spike", "wave"):
    for m in ("slo_viol_window_pct", "mean_cpu_limit", "worst_window_p95_ms"):
        p = d[d.scenario == sc].pivot_table(index="rep", columns="controller", values=m)
        if not {"reactive_m125", "predrf"} <= set(p.columns):
            continue
        pp = p[["reactive_m125", "predrf"]].dropna()
        diff = pp.predrf - pp.reactive_m125
        pval = stats.wilcoxon(diff, method="exact").pvalue if (diff != 0).any() else 1.0
        lo, hi = boot_ci(diff)
        out.append(f"{sc:5s} {m:22s} n={len(pp)} diff={diff.mean():+.3f} CI[{lo:+.3f},{hi:+.3f}] RF lebih rendah pada {int((diff < 0).sum())}/{len(diff)} pasangan, p={pval:.3f}")
open(os.path.join(a.out, "paired_tests.txt"), "w").write("\n".join(out))
print("\n".join(out))
