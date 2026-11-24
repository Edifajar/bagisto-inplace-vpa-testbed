"""Ringkas hasil satu run (terutama kalibrasi 'step') per tahap beban.

    python analyze_steps.py results/cal_step_001
    python analyze_steps.py results/cal_step_001 --influx http://localhost:8086 \
        --token CHANGE_ME_INFLUX_TOKEN --org YOUR_ORG --bucket metrics_bucket
"""
import argparse
import io
import json
import math
from pathlib import Path

import numpy as np
import pandas as pd
import requests


def influx_series(a, measurement, field, t0, t1, tags=None):
    flux = (f'from(bucket:"{a.bucket}") |> range(start: {int(t0)}, stop: {int(t1) + 1}) '
            f'|> filter(fn:(r) => r._measurement=="{measurement}" and r._field=="{field}"')
    for k, v in (tags or {}).items():
        flux += f' and r.{k}=="{v}"'
    flux += ') |> group() |> keep(columns:["_time","_value"])'
    r = requests.post(f"{a.influx}/api/v2/query", params={"org": a.org},
                      headers={"Authorization": f"Token {a.token}", "Content-Type": "application/vnd.flux",
                               "Accept": "application/csv"}, data=flux.encode(), timeout=60)
    r.raise_for_status()
    df = pd.read_csv(io.StringIO(r.text), comment="#")
    if df.empty or "_value" not in df:
        return pd.DataFrame(columns=["t", "v"])
    t = (pd.to_datetime(df["_time"], utc=True) - pd.Timestamp("1970-01-01", tz="UTC")).dt.total_seconds()
    return pd.DataFrame({"t": t, "v": df["_value"].astype(float)}).sort_values("t")


def influx_sum(a, measurement, fields, lo, hi, tags=None):
    """Jumlahkan beberapa field dari titik data yang sama (mis. active_anon + inactive_anon)."""
    parts = [influx_series(a, measurement, f, lo, hi, tags).rename(columns={"v": f}) for f in fields]
    m = parts[0]
    for p in parts[1:]:
        m = m.merge(p, on="t", how="inner")
    return pd.DataFrame({"t": m.t, "v": m[list(fields)].sum(axis=1)})


def delta(s):
    return float(s.v.iloc[-1] - s.v.iloc[0]) if len(s) > 1 else float("nan")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("run_dir")
    ap.add_argument("--warmup", type=float, default=0.25, help="fraksi awal tiap tahap yang dibuang")
    ap.add_argument("--container", default="bagisto_core")
    ap.add_argument("--influx"); ap.add_argument("--token"); ap.add_argument("--org"); ap.add_argument("--bucket")
    a = ap.parse_args()

    d = Path(a.run_dir)
    meta = json.load(open(d / "meta.json"))
    df = pd.read_csv(d / "requests.csv")
    p = meta["params"]
    if p["SHAPE"] != "step":
        raise SystemExit("Skrip ini untuk SHAPE=step. Untuk skenario lain pakai jendela waktu dari meta.json.")
    S, su = p["STEP_SECONDS"], p["STEP_USERS"]
    n = math.ceil(p["MAX_USERS"] / su)
    df["users"] = pd.to_numeric(df["users"], errors="coerce")
    df = df.sort_values("ts")
    wall = meta.get("end_epoch", 0) - meta.get("t0_epoch", meta.get("start_epoch", 0))
    if wall > meta.get("planned_duration_s", 0) + 30:
        print(f"[peringatan] durasi nyata {wall:.0f}s > rencana {meta['planned_duration_s']}s: kemungkinan Mac sleep/jeda. "
              "Jendela tahap diambil dari kolom 'users', bukan jam dinding; tahap dengan gap besar ditandai valid=False.")

    rows = []
    for i in range(n):
        u = min(p["MAX_USERS"], (i + 1) * su)
        wa = df[df.users == u]
        if wa.empty:
            rows.append({"step": i + 1, "users": u, "valid": False, "n_req": 0})
            continue
        t_lo, t_hi = wa.ts.min(), wa.ts.max()
        lo, hi = t_lo + a.warmup * (t_hi - t_lo), t_hi
        gap_max = wa.ts.diff().max() if len(wa) > 1 else 0.0
        w = df[(df.ts >= lo) & (df.ts <= hi) & (df.users == u)]
        row = {"step": i + 1, "users": u, "valid": bool(gap_max <= 15), "window_s": hi - lo,
               "gap_max_s": gap_max, "n_req": len(w),
               "rps": len(w) / (hi - lo) if hi > lo else np.nan,
               "p50_ms": w.rt_ms.quantile(.50) if len(w) else np.nan,
               "p95_ms": w.rt_ms.quantile(.95) if len(w) else np.nan,
               "p99_ms": w.rt_ms.quantile(.99) if len(w) else np.nan,
               "err_pct": 100 * (1 - w.ok.mean()) if len(w) else np.nan,
               "http5xx": int((w.status >= 500).sum())}
        if "vid" in w.columns and w.vid.notna().any():
            wp = w.dropna(subset=["vid"])
            g = wp.assign(end=wp.ts + wp.rt_ms / 1000.0).groupby("vid").agg(
                s=("ts", "min"), e=("end", "max"), n=("ts", "size"))
            pg = (g.e - g.s) * 1000.0
            row.update({"pages": len(g), "req_per_page": g.n.mean(),
                        "page_p50_ms": pg.quantile(.50) if len(g) else np.nan,
                        "page_p95_ms": pg.quantile(.95) if len(g) else np.nan})
        if a.influx and row["valid"]:
            try:
                c = {"container_name": a.container}
                cpu = influx_series(a, "docker_container_cpu", "usage_percent", lo, hi, {**c, "cpu": "cpu-total"})
                thr = influx_series(a, "docker_container_cpu", "throttling_throttled_periods", lo, hi, {**c, "cpu": "cpu-total"})
                mem = influx_series(a, "docker_container_mem", "usage", lo, hi, c)
                anon = influx_sum(a, "docker_container_mem", ["active_anon", "inactive_anon"], lo, hi, c)
                fil = influx_sum(a, "docker_container_mem", ["active_file", "inactive_file"], lo, hi, c)
                tot = influx_series(a, "phpfpm", "total_processes", lo, hi)
                dbc = {"container_name": "bagisto_db", "cpu": "cpu-total"}
                dbu = influx_series(a, "docker_container_cpu", "usage_percent", lo, hi, dbc)
                dbt = influx_series(a, "docker_container_cpu", "throttling_throttled_periods", lo, hi, dbc)
                act = influx_series(a, "phpfpm", "active_processes", lo, hi)
                mcr = influx_series(a, "phpfpm", "max_children_reached", lo, hi)
                lq = influx_series(a, "phpfpm", "listen_queue", lo, hi)
                row.update({"cpu_mean": cpu.v.mean(), "cpu_max": cpu.v.max(),
                            "throttled_periods": delta(thr),
                            "throttled_pct": 100 * delta(thr) / ((hi - lo) / 0.1),
                            "mem_max_mb": mem.v.max() / 2**20,
                            "anon_mean_mb": anon.v.mean() / 2**20, "anon_max_mb": anon.v.max() / 2**20,
                            "file_mean_mb": fil.v.mean() / 2**20, "fpm_total_max": tot.v.max() - 1,
                            "db_cpu_mean": dbu.v.mean(), "db_cpu_max": dbu.v.max(),
                            "db_throttled_pct": 100 * delta(dbt) / ((hi - lo) / 0.1),
                            "fpm_active_max": act.v.max() - 1,   # kurangi 1: request /fpm-status milik Telegraf
                            "fpm_max_children_reached": delta(mcr), "fpm_listen_queue_max": lq.v.max()})
            except Exception as e:  # noqa: BLE001
                print(f"[peringatan] query InfluxDB gagal untuk tahap {i + 1}: {e}")
        rows.append(row)

    tbl = pd.DataFrame(rows)
    pd.set_option("display.width", 250)
    print(tbl.to_string(index=False, float_format=lambda x: f"{x:,.1f}"))
    tbl.to_csv(d / "steps_summary.csv", index=False)

    report_knee(tbl)


def report_knee(tbl):
    """Lutut keras (runtuh): p95 > 3x acuan, error > 1%, atau antrean listen PHP-FPM >= 50 (burst XHR paralel membuat antrean < 50 sesaat pada beban rendah).
    Peringatan dini: > 25% periode CFS ter-throttle. Acuan = nilai terkecil dari 2 tahap pertama."""
    if "valid" in tbl:
        bad = tbl[~tbl.valid.astype(bool)]
        if len(bad):
            print("Tahap tidak valid (gap > 15 s atau kosong), dikeluarkan dari penentuan lutut: step",
                  ", ".join(str(int(x)) for x in bad.step))
        tbl = tbl[tbl.valid.astype(bool)].reset_index(drop=True)
    col = "page_p95_ms" if "page_p95_ms" in tbl else "p95_ms"
    base = tbl[col].iloc[:2].min()
    hard = (tbl[col] > 3 * base) | (tbl.err_pct > 1)
    if "fpm_listen_queue_max" in tbl:
        hard |= tbl.fpm_listen_queue_max.fillna(0) >= 50
    warn = tbl.throttled_pct.fillna(0) > 25 if "throttled_pct" in tbl else pd.Series(False, index=tbl.index)
    print(f"\nAcuan {col} (min 2 tahap pertama): {base:.1f} ms")
    if warn.any():
        k = tbl[warn].iloc[0]
        print(f"Peringatan dini (throttling > 25%): step {int(k.step)} ({int(k.users)} user)")
    if not hard.any():
        print("Belum ada tahap runtuh: naikkan MAX_USERS dan ulangi.")
        return
    k = tbl[hard].iloc[0]
    print(f"Lutut kapasitas (runtuh): step {int(k.step)} ({int(k.users)} user)")
    prev = tbl[tbl.step < k.step]
    if len(prev):
        h = prev.iloc[-1]
        print(f"Tahap sehat terakhir: step {int(h.step)} ({int(h.users)} user, {h.rps:.1f} rps)")
        print(f"Saran MAX_USERS untuk skenario: {int(0.8 * h.users)}-{int(h.users)} user (80-100% tahap sehat terakhir)")
    if "fpm_max_children_reached" in tbl and tbl.fpm_max_children_reached.fillna(0).gt(0).any():
        print("Catatan: pm.max_children tercapai pada step",
              ", ".join(str(int(x)) for x in tbl[tbl.fpm_max_children_reached.fillna(0) > 0].step))


if __name__ == "__main__":
    main()
