"""Bangun tabel dataset satu run (bin 2 detik): fitur beban dari log Locust + telemetri dari InfluxDB.

    python build_dataset.py results/<run> --influx http://localhost:8086 --token ... --org YOUR_ORG \
        --bucket metrics_bucket --out dataset/<run>.csv

Penyelarasan: baris bertanda waktu t memuat telemetri pada t dan fitur beban pada interval (t-2, t]
(beban yang mendahului sampel telemetri). Ketidakpastian alignment +-1 detik adalah keterbatasan.
"""
import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

import analyze_steps as A

BIN = 2.0
VIEWS = ["home", "category", "product", "add_to_cart", "cart_page", "onepage"]


def parse_notes(s):
    return dict(kv.split("=", 1) for kv in (s or "").split(";") if "=" in kv)


def to_bin(t):
    return np.ceil(np.asarray(t, dtype=float) / BIN - 1e-9) * BIN


def workload(df):
    df = df.sort_values("ts").copy()
    df["tb"] = to_bin(df.ts)
    df["users"] = pd.to_numeric(df["users"], errors="coerce")
    g = df.groupby("tb")
    w = pd.DataFrame({
        "users": g.users.max(),
        "n_req": g.size(),
        "bytes_kb": g.bytes.sum() / 1024.0,
        "rt_mean_ms": g.rt_ms.mean(),
        "rt_p95_ms": g.rt_ms.quantile(.95),
        "err_n": g.ok.apply(lambda x: int((x == 0).sum())),
    })
    w["rps"] = w.n_req / BIN
    w["kb_per_s"] = w.bytes_kb / BIN
    w["avg_resp_kb"] = w.bytes_kb / w.n_req
    first = df.dropna(subset=["vid"]).groupby("vid").agg(ts=("ts", "min"), view=("view", "first"))
    first["tb"] = to_bin(first.ts)
    w["pages_per_s"] = first.groupby("tb").size().reindex(w.index).fillna(0) / BIN
    for v in VIEWS:
        w[f"pv_{v}"] = first[first.view == v].groupby("tb").size().reindex(w.index).fillna(0)
    # grid penuh tanpa lubang (bin tanpa request = beban nol, bukan data hilang)
    grid = np.arange(w.index.min(), w.index.max() + BIN, BIN)
    w = w.reindex(grid)
    cnt = ["n_req", "bytes_kb", "rps", "kb_per_s", "pages_per_s", "err_n"] + [f"pv_{v}" for v in VIEWS]
    w[cnt] = w[cnt].fillna(0)
    w["users"] = w.users.ffill()
    return w


def series_to_bin(s, how="mean"):
    if s.empty:
        return pd.Series(dtype=float)
    # ceil (bukan round): sampel pada detik ganjil dan genap bergantian (Telegraf docker vs phpfpm bergeser 1 s);
    # round() pada nilai .5 memetakan sampel ganjil berurutan ke bin yang sama dan meninggalkan lubang selang-seling.
    return s.assign(tb=to_bin(s.t.values)).groupby("tb").v.agg(how)


def telemetry(a, lo, hi, fpm_offset=0.0):
    c = {"container_name": "bagisto_core"}
    cc = {**c, "cpu": "cpu-total"}
    dc = {"container_name": "bagisto_db", "cpu": "cpu-total"}
    q = lambda m, f, tags=None: A.influx_series(a, m, f, lo, hi, tags)
    out = {}
    out["cpu_pct"] = series_to_bin(q("docker_container_cpu", "usage_percent", cc))
    out["db_cpu_pct"] = series_to_bin(q("docker_container_cpu", "usage_percent", dc))
    for name, f in (("throttled_periods", "throttling_throttled_periods"), ("cfs_periods", "throttling_periods")):
        s = series_to_bin(q("docker_container_cpu", f, cc), "last")
        out[name] = s.diff().clip(lower=0)
    out["mem_usage_mb"] = series_to_bin(q("docker_container_mem", "usage", c)) / 2**20
    out["mem_anon_mb"] = series_to_bin(A.influx_sum(a, "docker_container_mem", ["active_anon", "inactive_anon"], lo, hi, c)) / 2**20
    out["mem_file_mb"] = series_to_bin(A.influx_sum(a, "docker_container_mem", ["active_file", "inactive_file"], lo, hi, c)) / 2**20
    out["fpm_active"] = series_to_bin(q("phpfpm", "active_processes")) - fpm_offset   # offset 1 hanya untuk data SEBELUM pm.status_listen
    out["fpm_idle"] = series_to_bin(q("phpfpm", "idle_processes"))
    out["fpm_total"] = series_to_bin(q("phpfpm", "total_processes")) - fpm_offset
    out["fpm_queue"] = series_to_bin(q("phpfpm", "listen_queue"))
    out["fpm_maxchild_reached"] = series_to_bin(q("phpfpm", "max_children_reached"), "last").diff().clip(lower=0)
    # Fitur SISI SERVER (yang dapat diamati controller di produksi; 'users' dan 'pv_*' hanya ada di generator beban)
    # Telegraf memanggil /fpm-status dan /nginx-status tiap 2 s: ikut terhitung (0,5 rps FPM; 1,0 rps Nginx) -> dikurangi.
    out["fpm_accept_rps"] = (series_to_bin(q("phpfpm", "accepted_conn"), "last").diff().clip(lower=0) / BIN - 0.5).clip(lower=0)
    out["nginx_rps"] = (series_to_bin(q("nginx", "requests"), "last").diff().clip(lower=0) / BIN - 1.0).clip(lower=0)
    for f in ("active", "reading", "writing", "waiting"):
        out[f"nginx_{f}"] = series_to_bin(q("nginx", f))
    return pd.DataFrame(out)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("run_dir")
    ap.add_argument("--out")
    ap.add_argument("--fpm-offset", type=float, default=0.0, help="1.0 untuk run sebelum pm.status_listen (status dilayani pool utama)")
    ap.add_argument("--limit-schedule", help="CSV t_epoch,cpus (limit sweep): batas CPU per waktu")
    ap.add_argument("--influx", required=True); ap.add_argument("--token", required=True)
    ap.add_argument("--org", required=True); ap.add_argument("--bucket", required=True)
    a = ap.parse_args()

    d = Path(a.run_dir)
    meta = json.load(open(d / "meta.json"))
    notes = parse_notes(meta.get("notes"))
    p = meta["params"]
    req = pd.read_csv(d / "requests.csv")
    w = workload(req)
    lo, hi = w.index.min() - 10, w.index.max() + 10
    tel = telemetry(a, lo, hi, a.fpm_offset)
    ds = w.join(tel, how="left")
    ds.index.name = "t_epoch"
    ds = ds.reset_index()

    t0 = meta.get("t0_epoch", meta["start_epoch"])
    ds["t_rel_s"] = ds.t_epoch - t0
    ds["phase"] = np.where(ds.t_rel_s < p.get("WARMUP_SECONDS", 0), "warmup", "scenario")
    cpus = float(notes.get("cpus", "nan"))
    ds["cpu_limit_cores"] = cpus
    if a.limit_schedule:
        sch = pd.read_csv(a.limit_schedule).sort_values("t_epoch")
        m = pd.merge_asof(ds[["t_epoch"]].sort_values("t_epoch"), sch.rename(columns={"t_epoch": "t_chg"}),
                          left_on="t_epoch", right_on="t_chg", direction="backward")
        ds["cpu_limit_cores"] = m.cpus.values
        ds["since_change_s"] = (m.t_epoch - m.t_chg).values
        ds["limit_phase"] = m.t_chg.rank(method="dense").values
        if "kind" in m.columns:
            ds["phase_kind"] = m.kind.values
        cpus = float("nan")      # batas tidak tunggal; sensor dihitung per baris
        ds["censored"] = ds.cpu_pct >= 0.97 * ds.cpu_limit_cores * 100
        ds["util_limit"] = ds.cpu_pct / (100 * ds.cpu_limit_cores)
    else:
        ds["censored"] = (ds.cpu_pct >= 0.97 * cpus * 100) if cpus == cpus else np.nan
    ds["run_id"] = meta["run_id"]; ds["scenario"] = p["SHAPE"]
    ds["profile"] = notes.get("profile", "?"); ds["pm_max_children"] = notes.get("pm", "?")
    out = Path(a.out or f"dataset/{meta['run_id']}.csv"); out.parent.mkdir(parents=True, exist_ok=True)
    ds.to_csv(out, index=False)

    # ---- laporan mutu ----
    sc = ds[ds.phase == "scenario"]
    wall = meta.get("end_epoch", 0) - t0
    print(f"[dataset] {out}: {len(ds)} baris ({len(sc)} fase skenario), skenario={p['SHAPE']}, profil={notes.get('profile')}")
    print(f"[dataset] durasi nyata {wall:.0f}s vs rencana {meta['planned_duration_s']}s" +
          ("  <-- PERIKSA: kemungkinan sleep/jeda" if wall > meta["planned_duration_s"] + 30 else ""))
    tcols = ["cpu_pct", "mem_anon_mb", "fpm_total", "fpm_queue"]
    print("[dataset] telemetri kosong (%):", {c: round(float(100 * ds[c].isna().mean()), 1) for c in tcols})
    gaps = np.diff(req.sort_values("ts").ts.values)
    print(f"[dataset] gap request terbesar {gaps.max():.1f}s | pengguna maks {ds.users.max():.0f} | rps maks {ds.rps.max():.1f} | cpu maks {ds.cpu_pct.max():.0f}% | anon maks {ds.mem_anon_mb.max():.0f} MB")
    if cpus == cpus:
        print(f"[dataset] baris CPU tersensor (>=97% batas {cpus} vCPU): {100 * sc.censored.mean():.1f}%")


if __name__ == "__main__":
    main()
