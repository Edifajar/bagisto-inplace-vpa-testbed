"""Latih dan bandingkan model prakiraan permintaan (CPU) dan memori anon dari fitur sisi-server.

    python train_models.py --data "dataset/ds_*_r1.csv" "dataset/dc_*_r1.csv" "dataset/dk_*_r*.csv" --out models

Keluaran: models/report.txt, models/cv_results.csv, models/*.joblib (model akhir dilatih pada seluruh run),
          models/meta.json. Evaluasi: leave-one-run-out (LORO) dan leave-one-scenario-out (LOSO).
Penting: hanya data fase 'skenario' di platform p3cpu (tidak tersensor) yang dipakai; sweep TIDAK dipakai untuk model permintaan.
"""
import argparse
import glob
import json
import os
import re
import warnings
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingRegressor, RandomForestRegressor
from sklearn.linear_model import Ridge
from sklearn.metrics import mean_absolute_error, mean_squared_error, r2_score
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

import features as F

warnings.filterwarnings("ignore")


def load(paths):
    runs = {}
    for p in sorted({q for pat in paths for q in glob.glob(pat)}):
        d = pd.read_csv(p)
        if "nginx_rps" not in d.columns or d.profile.iloc[0] != "p3cpu":
            continue
        m = re.match(r"([a-z]+)_(ramp|spike|wave)_r(\d+)", Path(p).stem)
        if not m:
            continue
        fe, tg = F.featurize(d), F.targets(d)
        z = pd.concat([d[["t_rel_s", "phase"]], fe, tg], axis=1)
        z = z[z.phase == "scenario"].dropna(subset=F.ALL_FEATURES + ["y_cpu_now", "y_cpu_fut", "y_mem_fut"])
        z["run"] = Path(p).stem; z["scenario"] = m.group(2); z["family"] = m.group(1)
        runs[Path(p).stem] = z
    return runs


def models():
    return {
        "ridge": lambda: make_pipeline(StandardScaler(), Ridge(alpha=1.0)),
        "rf": lambda: RandomForestRegressor(n_estimators=100, min_samples_leaf=5, max_features=0.6, n_jobs=-1, random_state=0),
        "gbm": lambda: HistGradientBoostingRegressor(max_depth=4, learning_rate=0.08, max_iter=150, random_state=0),
    }


def metrics(y, p):
    return dict(mae=mean_absolute_error(y, p), rmse=float(np.sqrt(mean_squared_error(y, p))), r2=r2_score(y, p))


def noise_floor(runs):
    """MAE antar replikasi skenario identik (rata-rata 2 bin = 4 s) dan perkiraan lantai = MAE/sqrt(2)."""
    out = []
    for sc in ("ramp", "spike", "wave"):
        for ka, kb in ((f"ds_{sc}_r1", f"dc_{sc}_r1"), (f"dk_{sc}_r1", f"dk_{sc}_r2")):
            if ka in runs and kb in runs:
                A, B = runs[ka].set_index("t_rel_s").y_cpu_now, runs[kb].set_index("t_rel_s").y_cpu_now
                A.index = A.index.round(0); B.index = B.index.round(0)
                A = A[~A.index.duplicated()]; B = B[~B.index.duplicated()]
                j = pd.concat([A, B], axis=1, join="inner").dropna()
                if len(j) > 50:
                    mae = float(np.mean(np.abs(j.iloc[:, 0] - j.iloc[:, 1])))
                    out.append(dict(scenario=sc, pair=f"{ka} vs {kb}", n=len(j), mae_replicate=mae, floor_est=mae / np.sqrt(2)))
    return pd.DataFrame(out)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", nargs="+", required=True); ap.add_argument("--out", default="models")
    ap.add_argument("--quick", action="store_true", help="evaluasi LORO hanya pada 3 run (uji cepat); model akhir tetap seluruh data")
    a = ap.parse_args()
    runs = load(a.data)
    if len(runs) < 4:
        raise SystemExit(f"Hanya {len(runs)} run p3cpu terbaca; periksa --data")
    Z = pd.concat(runs.values(), ignore_index=True)
    out = Path(a.out); out.mkdir(parents=True, exist_ok=True)
    rep = [f"[data] {len(runs)} run, {len(Z)} baris (bin 2 s, fase skenario, p3cpu)",
           "[data] run: " + ", ".join(sorted(runs)), f"[data] std CPU (poin %): {Z.y_cpu_fut.std():.1f}"]
    featsets = {"load": F.LOAD_FEATURES, "load+state": F.ALL_FEATURES}
    rows = []
    for target, ycol in (("cpu_fut", "y_cpu_fut"), ("cpu_now", "y_cpu_now"), ("mem_fut", "y_mem_fut")):
        for cv in ("LORO", "LOSO"):
            groups = Z.run if cv == "LORO" else Z.scenario
            for g in sorted(groups.unique()):
                if a.quick and cv == "LORO" and not g.startswith("dk_") or (a.quick and cv == "LORO" and g.endswith("_r2")):
                    continue
                tr, te = Z[groups != g], Z[groups == g]
                base = te.y_cpu_now if target.startswith("cpu") else te.y_mem_now
                rows.append(dict(target=target, cv=cv, fold=g, model="persistence", feats="-", n=len(te), **metrics(te[ycol], base)))
                for fs_name, fs in featsets.items():
                    if target != "cpu_fut" and fs_name == "load":
                        continue          # ablasi fitur hanya untuk prakiraan CPU
                    for mname, mk in models().items():
                        m = mk().fit(tr[fs], tr[ycol]); p = m.predict(te[fs])
                        rows.append(dict(target=target, cv=cv, fold=g, model=mname, feats=fs_name, n=len(te), **metrics(te[ycol], p)))
    R = pd.DataFrame(rows); R.to_csv(out / "cv_results.csv", index=False)
    pd.set_option("display.width", 200)
    for target in ("cpu_now", "cpu_fut", "mem_fut"):
        for cv in ("LORO", "LOSO"):
            t = R[(R.target == target) & (R.cv == cv)].groupby(["model", "feats"]).agg(mae=("mae", "mean"), rmse=("rmse", "mean"), r2=("r2", "mean")).round(3)
            rep.append(f"\n== {target} | {cv} (rata-rata lipatan; MAE/RMSE dalam {'poin %CPU' if target.startswith('cpu') else 'MB'}) ==\n{t.to_string()}")
    # regim beban pada prakiraan CPU (LORO, model terbaik per keluarga)
    reg = []
    for g in sorted(Z.run.unique()):
        if a.quick and (not g.startswith("dk_") or g.endswith("_r2")):
            continue
        tr, te = Z[Z.run != g], Z[Z.run == g]
        te = te.assign(reg=pd.cut(te.y_cpu_fut, [-1, 30, 100, 1e9], labels=["rendah(<30)", "menengah(30-100)", "tinggi(>100)"]))
        preds = {"persistence": te.y_cpu_now.values}
        for mname, mk in models().items():
            preds[mname] = mk().fit(tr[F.ALL_FEATURES], tr.y_cpu_fut).predict(te[F.ALL_FEATURES])
        for k, p in preds.items():
            for r_, gg in te.assign(p=p).groupby("reg"):
                if len(gg):
                    reg.append(dict(model=k, regim=r_, n=len(gg), mae=mean_absolute_error(gg.y_cpu_fut, gg.p)))
    reg = pd.DataFrame(reg).groupby(["model", "regim"]).apply(lambda x: pd.Series({"n": x.n.sum(), "mae": np.average(x.mae, weights=x.n)})).round(2)
    rep.append("\n== MAE prakiraan CPU per regim beban (LORO, fitur load+state) ==\n" + reg.to_string())
    nf = noise_floor(runs)
    if len(nf):
        rep.append("\n== Lantai kebisingan (replikasi identik, MAE/sqrt2: perkiraan dengan asumsi derau independen setara) ==\n" + nf.round(2).to_string(index=False))
    # model akhir (seluruh run)
    meta = {"features": F.ALL_FEATURES, "H_BINS": F.H_BINS, "bin_s": F.BIN, "runs": sorted(runs), "n_rows": int(len(Z))}
    for tname, ycol in (("cpu_fut", "y_cpu_fut"), ("cpu_now", "y_cpu_now"), ("mem_fut", "y_mem_fut")):
        for mname in ("ridge", "rf"):
            joblib.dump(models()[mname]().fit(Z[F.ALL_FEATURES], Z[ycol]), out / f"{tname}_{mname}.joblib")
    json.dump(meta, open(out / "meta.json", "w"), indent=2)
    (out / "report.txt").write_text("\n".join(rep))
    print("\n".join(rep)); print(f"\n[selesai] model dan laporan di {out}/")


if __name__ == "__main__":
    main()
