"""Gambar 5 (v3): alokasi CPU rata-rata vs pelanggaran SLO, satu titik per run, 8 controller (60 run). Keluaran 400 dpi.
   python make_figure5_v3.py --runs all_runs.csv --out figs_v3
Sumbu y simlog (linier sampai 1 persen, logaritmik di atasnya); dicantumkan di keterangan gambar."""
import argparse, os
import matplotlib; matplotlib.use("Agg")
import matplotlib.pyplot as plt
import pandas as pd
ap = argparse.ArgumentParser(); ap.add_argument("--runs", default="analysis_out/all_runs.csv"); ap.add_argument("--out", default="analysis_out"); a = ap.parse_args()
plt.rcParams.update({"font.size": 7, "axes.labelsize": 7, "legend.fontsize": 6, "savefig.bbox": "tight"})
M = pd.read_csv(a.runs)
lab = {"static": ("Static 3.0", "black", "s"), "static_240": ("Static 2.4 (right-sized)", "tab:gray", "s"), "reactutil": ("Utilization target", "tab:red", "v"),
       "reactvpa": ("VPA-style", "tab:purple", "X"), "reactive": ("Reactive 1.10", "tab:blue", "o"), "reactive_m125": ("Reactive 1.25", "tab:cyan", "D"),
       "predlin": ("Predictive (ridge)", "tab:olive", "^"), "predrf": ("Predictive (RF)", "tab:green", "P")}
fig, axs = plt.subplots(2, 1, figsize=(3.4, 4.5))
for ax, sc, title in zip(axs, ("spike", "wave"), ("Spike", "Wave")):
    for k, (l, c, m) in lab.items():
        z = M[(M.scenario == sc) & (M.controller == k)]
        ax.scatter(z.mean_cpu_limit, z.slo_viol_window_pct, c=c, marker=m, s=18, label=l, edgecolors="white", linewidths=0.3, alpha=0.9)
    ax.set_xlabel("Mean CPU limit (vCPU)"); ax.set_ylabel("Windows above 500 ms (%)"); ax.set_title(title, fontsize=7, pad=2)
    ax.set_yscale("symlog", linthresh=1.0); ax.set_ylim(-0.2, 80); ax.set_yticks([0, 1, 3, 10, 30, 60]); ax.set_yticklabels(["0", "1", "3", "10", "30", "60"])
    ax.set_xlim(0.7, 3.1); ax.tick_params(labelsize=7)
h, l_ = axs[0].get_legend_handles_labels()
fig.legend(h, l_, loc="lower center", ncol=2, frameon=False, fontsize=6, bbox_to_anchor=(0.5, -0.01))
fig.tight_layout(rect=(0, 0.13, 1, 1))
os.makedirs(a.out, exist_ok=True)
fig.savefig(os.path.join(a.out, "fig_frontier_col.png"), dpi=400); fig.savefig(os.path.join(a.out, "fig_frontier_col.pdf"))
print("ok", len(M), "run")
