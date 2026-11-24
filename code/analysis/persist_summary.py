"""Ringkasan uji persistensi (run pr_drop_* dan pr_control_*).  python persist_summary.py --data data"""
import glob
import json
import os

from common import base_args

a = base_args(__doc__).parse_args()
for f in sorted(glob.glob(os.path.join(a.data, "runs", "pr_*", "persist_metrics.json"))):
    m = json.load(open(f))
    if m["kind"] == "drop":
        print(f"{m['run_id']:14s} pemicu p95 median {m['pemicu']['p95_median_ms']:.0f} ms | pasca p95 median {m['pasca']['p95_median_ms']:.0f} ms | "
              f"metastable={m['metastable']} | pulih {m['recovery_s_after_drop']} s setelah beban turun")
    else:
        print(f"{m['run_id']:14s} kontrol p95 median {m['pra']['p95_median_ms']:.0f} ms")
