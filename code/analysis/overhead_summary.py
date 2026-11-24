"""Ringkasan overhead monitoring dari keluaran run_overhead.sh.
   python overhead_summary.py overhead_r2.csv overhead_r3.csv
   Hanya baris saat beban aktif (bagisto_core memakai CPU > 5% dalam jendela 10 s) yang dihitung."""
import sys

import pandas as pd

for f in sys.argv[1:]:
    d = pd.read_csv(f)
    core = d[d.name == "bagisto_core"].set_index("t_epoch").cpu_pct
    act = core.rolling(5, min_periods=1).mean() > 5
    keep = d[d.t_epoch.isin(act[act].index)]
    print(f, f"({len(keep) // 3} sampel beban aktif dari {len(d) // 3})")
    print(keep.groupby("name").agg(cpu_mean=("cpu_pct", "mean"), cpu_p95=("cpu_pct", lambda s: s.quantile(.95)), mem_mb=("mem_mb", "mean")).round(2).to_string(), "\n")
