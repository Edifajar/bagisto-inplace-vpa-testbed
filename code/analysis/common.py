"""Fungsi bersama untuk skrip analisis. Tata letak data yang diharapkan (sama dengan paket rilis):
   <data>/runs/<run_id>/{eval_metrics.json, meta.json, requests.csv, controller_log.csv, limit_schedule.csv, persist_metrics.json}
   <data>/dataset/<run_id>.csv"""
import argparse
import glob
import json
import os

import numpy as np
import pandas as pd

RNG = np.random.default_rng(0)


def base_args(desc):
    ap = argparse.ArgumentParser(description=desc)
    ap.add_argument("--data", default="data", help="folder data (berisi runs/ dan dataset/)")
    ap.add_argument("--out", default="analysis_out", help="folder keluaran")
    return ap


def load_eval(data):
    """Semua eval_metrics.json run evaluasi (ev_*, ev2_*), satu baris per run."""
    rows = []
    for f in sorted(glob.glob(os.path.join(data, "runs", "ev*_*", "eval_metrics.json"))):
        rows.append(json.load(open(f)))
    d = pd.DataFrame(rows).drop_duplicates("run_id")
    d["rep"] = d["rep"].astype(int)
    d = d[(d.rep >= 1) & ~d.run_id.str.contains("smoke")].reset_index(drop=True)  # buang run uji asap (rep 0)
    return d


def boot_ci(x, n=5000, alpha=0.05):
    x = np.asarray(x, float)
    if len(x) < 2:
        return (np.nan, np.nan)
    b = [RNG.choice(x, len(x)).mean() for _ in range(n)]
    return tuple(np.percentile(b, [100 * alpha / 2, 100 * (1 - alpha / 2)]))
