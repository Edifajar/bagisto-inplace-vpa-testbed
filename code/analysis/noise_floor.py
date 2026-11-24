"""Noise floor prediksi CPU dari pasangan replikasi (skenario identik, kontainer baru).
   Asumsi: derau kedua run independen, berdistribusi sama, dan simetris -> galat terkecil yang mungkin = MAE / akar(2).
   python noise_floor.py --data data
   Jendela rata-rata 2 s (1 bin), 4 s (2 bin, sama dengan target model), 10 s (5 bin)."""
import glob
import os

import numpy as np
import pandas as pd

from common import base_args

a = base_args(__doc__).parse_args()


def load(name):
    f = glob.glob(os.path.join(a.data, "dataset", name + ".csv"))
    if not f:
        return None
    d = pd.read_csv(f[0])
    if "profile" in d and str(d.profile.iloc[0]) != "p3cpu":
        return None
    return d[d.phase == "scenario"].copy() if "phase" in d else d


rows = []
for sc in ("ramp", "spike", "wave"):
    for x, y in ((f"ds_{sc}_r1", f"dc_{sc}_r1"), (f"dk_{sc}_r1", f"dk_{sc}_r2")):
        A, B = load(x), load(y)
        if A is None or B is None:
            continue
        r = {"pasangan": f"{x} vs {y}"}
        for w, nm in ((1, "2s"), (2, "4s"), (5, "10s")):
            s1 = A.set_index(A.t_rel_s.round(0)).cpu_pct; s2 = B.set_index(B.t_rel_s.round(0)).cpu_pct
            s1 = s1[~s1.index.duplicated()].rolling(w, min_periods=w).mean(); s2 = s2[~s2.index.duplicated()].rolling(w, min_periods=w).mean()
            j = pd.concat([s1, s2], axis=1, join="inner").dropna()
            if len(j) == 0:
                continue
            mae = float(np.mean(np.abs(j.iloc[:, 0] - j.iloc[:, 1])))
            r[f"mae_{nm}"] = round(mae, 1); r[f"floor_{nm}"] = round(mae / np.sqrt(2), 1); r["n_bin"] = len(j)
        if "mae_4s" in r:
            rows.append(r)
t = pd.DataFrame(rows)
print(t.to_string(index=False)); print("\nSatuan: poin CPU (100 = satu vCPU). Pasangan tanpa data sejajar dilewati.")
