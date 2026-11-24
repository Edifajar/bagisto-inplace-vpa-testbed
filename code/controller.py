"""Controller closed-loop untuk penskalaan vertikal in-place (CPU dan memori) kontainer bagisto_core.

Jenis (--kind):
  static     batas tetap (--cpu, --mem); tidak ada aktuasi
  reactutil  pola umum HPA/VPA: batas = pemakaian terukur / target pemakaian (--target-util), penurunan distabilkan 30 s
  reactive   batas = aturan batas aman(permintaan TERUKUR) + penjaga overload
  predlin    seperti reactive, tetapi permintaan = max(terukur, prakiraan ridge)
  predrf     seperti predlin dengan Random Forest

Aturan batas aman (hasil limit sweep, 37 fase tanpa pelanggaran): L_aman(D) = 0,35 + 1,7 x D (vCPU), D = permintaan CPU (vCPU).
Telemetri dibaca dari InfluxDB (Telegraf, bin 2 s); aktuasi lewat 'docker update' (~40 ms, terukur).

Pemakaian:
  python controller.py --kind predrf --models models --duration 840 --log results/RUN/controller_log.csv
  python controller.py --kind reactive --probe          (baca telemetri sekali dan cetak keputusan; tanpa aktuasi)
  python controller.py --selftest                       (uji logika pada plant simulasi; tanpa Docker/InfluxDB)
"""
import argparse
import csv
import io
import json
import os
import subprocess
import time
from collections import deque

import numpy as np
import pandas as pd

import features as F

CONTAINER = "bagisto_core"
A_SAFE, B_SAFE = 0.35, 1.7


def safe_limit(d_cores):
    return A_SAFE + B_SAFE * float(d_cores)


# ------------------------------------------------------------------ sumber telemetri
FLUX = """
from(bucket: "%(bucket)s") |> range(start: -%(win)ds)
  |> filter(fn: (r) =>
      (r._measurement == "docker_container_cpu" and r.container_name == "%(c)s" and r.cpu == "cpu-total" and
        (r._field == "usage_percent" or r._field == "throttling_periods" or r._field == "throttling_throttled_periods")) or
      (r._measurement == "docker_container_mem" and r.container_name == "%(c)s" and
        (r._field == "active_anon" or r._field == "inactive_anon" or r._field == "usage")) or
      (r._measurement == "phpfpm" and (r._field == "listen_queue" or r._field == "total_processes" or r._field == "active_processes")) or
      (r._measurement == "nginx" and (r._field == "requests" or r._field == "active" or r._field == "waiting")))
  |> map(fn: (r) => ({r with _field: r._measurement + "." + r._field}))
  |> keep(columns: ["_time", "_field", "_value"])
  |> pivot(rowKey: ["_time"], columnKey: ["_field"], valueColumn: "_value")
"""


def to_bin(t):
    return np.ceil(np.asarray(t, dtype=float) / F.BIN - 1e-9) * F.BIN


def raw_to_bins(raw, fpm_offset=0.0):
    """raw: DataFrame hasil pivot (kolom '_time' dan 'measurement.field') -> bin 2 s identik dengan build_dataset."""
    t = (pd.to_datetime(raw["_time"], utc=True) - pd.Timestamp("1970-01-01", tz="UTC")).dt.total_seconds().values
    tb = to_bin(t)

    def col(name, how="mean", scale=1.0, minus=0.0):
        if name not in raw:
            return pd.Series(dtype=float)
        s = pd.Series(raw[name].values.astype(float) * scale - minus, index=tb).dropna()
        return s.groupby(level=0).agg(how) if len(s) else s

    anon = pd.Series((raw.get("docker_container_mem.active_anon", np.nan) + raw.get("docker_container_mem.inactive_anon", np.nan)).values / 2**20, index=tb).dropna() \
        if "docker_container_mem.active_anon" in raw else pd.Series(dtype=float)
    parts = {
        "cpu_pct": col("docker_container_cpu.usage_percent"),
        "mem_usage_mb": col("docker_container_mem.usage", scale=1 / 2**20),
        "mem_anon_mb": anon.groupby(level=0).mean() if len(anon) else anon,
        "fpm_total": col("phpfpm.total_processes", minus=fpm_offset),
        "fpm_active": col("phpfpm.active_processes", minus=fpm_offset),
        "fpm_queue": col("phpfpm.listen_queue"),
        "nginx_active": col("nginx.active"),
        "nginx_waiting": col("nginx.waiting"),
    }
    cum = {"nginx_req": col("nginx.requests", "last"), "thr": col("docker_container_cpu.throttling_throttled_periods", "last"),
           "cfs": col("docker_container_cpu.throttling_periods", "last")}
    idx = np.arange(min(s.index.min() for s in list(parts.values()) + list(cum.values()) if len(s)),
                    max(s.index.max() for s in list(parts.values()) + list(cum.values()) if len(s)) + F.BIN, F.BIN)
    d = pd.DataFrame({k: v.reindex(idx) for k, v in parts.items()}, index=idx)
    d["nginx_rps"] = (cum["nginx_req"].reindex(idx).diff().clip(lower=0) / F.BIN - 1.0).clip(lower=0)   # polling Telegraf 1 rps
    d["throttled_periods"] = cum["thr"].reindex(idx).diff().clip(lower=0)
    d["cfs_periods"] = cum["cfs"].reindex(idx).diff().clip(lower=0)
    return d


class InfluxSource:
    def __init__(self, url, token, org, bucket, window_s=70, fpm_offset=0.0):
        import requests
        self.r, self.url, self.org, self.bucket, self.win, self.fpm_offset = requests, url, org, bucket, window_s, fpm_offset
        self.h = {"Authorization": f"Token {token}", "Content-Type": "application/vnd.flux", "Accept": "application/csv"}

    def bins(self, now=None):
        q = FLUX % dict(bucket=self.bucket, win=self.win, c=CONTAINER)
        r = self.r.post(f"{self.url}/api/v2/query", params={"org": self.org}, headers=self.h, data=q.encode(), timeout=5)
        r.raise_for_status()
        raw = pd.read_csv(io.StringIO(r.text), comment="#")
        raw = raw.drop(columns=[c for c in ("result", "table", "Unnamed: 0") if c in raw.columns])
        if raw.empty or "_time" not in raw:
            raise RuntimeError("Telemetri kosong dari InfluxDB")
        return raw_to_bins(raw, self.fpm_offset)


class ReplaySource:
    """Memutar ulang dataset (open-loop) untuk uji logika offline."""
    def __init__(self, df):
        self.df, self.i = df.reset_index(drop=True), 10

    def bins(self, now=None):
        self.i = min(self.i + 1, len(self.df) - 1)
        return self.df.iloc[max(0, self.i - 34):self.i + 1].copy()


# ------------------------------------------------------------------ aktuator
class DockerActuator:
    def __init__(self, container=CONTAINER):
        self.c = container

    def current(self):
        out = subprocess.run(["docker", "inspect", "--format", "{{.HostConfig.NanoCpus}} {{.HostConfig.Memory}}", self.c],
                             capture_output=True, text=True, check=True).stdout.split()
        return int(out[0]) / 1e9, int(out[1]) / 2**20

    def set(self, cpu, mem_mb):
        t0 = time.time()
        cmd = ["docker", "update", "--cpus", f"{cpu:.3f}"]
        if mem_mb is not None:
            cmd += ["--memory", f"{int(mem_mb)}m", "--memory-swap", f"{int(mem_mb)}m"]
        ok = subprocess.run(cmd + [self.c], capture_output=True, text=True).returncode == 0
        return ok, (time.time() - t0) * 1000


class DryActuator:
    def __init__(self, cpu=3.0, mem=1024.0):
        self.cpu, self.mem = cpu, mem

    def current(self):
        return self.cpu, self.mem

    def set(self, cpu, mem_mb):
        self.cpu = cpu
        if mem_mb is not None:
            self.mem = mem_mb
        return True, 0.0


# ------------------------------------------------------------------ logika controller
class Controller:
    def __init__(self, kind, models_dir="models", cap=3.0, floor=0.6, mem_min=384.0, mem_max=1024.0,
                 margin=1.10, target_util=0.5, fixed_cpu=3.0, fixed_mem=1024.0, interval=2.0, guard=True):
        self.kind, self.cap, self.floor, self.mem_min, self.mem_max = kind, cap, floor, mem_min, mem_max
        self.margin, self.target_util, self.fixed_cpu, self.fixed_mem, self.interval = margin, target_util, fixed_cpu, fixed_mem, interval
        self.guard = guard and kind not in ("reactutil", "reactvpa")
        self.hist_d = deque(maxlen=int(60 / interval))        # permintaan sehat 60 s terakhir (untuk pemulihan)
        self.hist_rec = deque(maxlen=int(30 / interval))      # rekomendasi 30 s (stabilisasi penurunan ala HPA)
        self.hist_mem = deque(maxlen=int(60 / interval))
        self.vpa_win_s, self.vpa_pct, self.vpa_min_s = 300.0, 90.0, 120.0     # pembanding ala VPA: P90 pemakaian 5 menit terakhir
        self.hist_vpa = deque(maxlen=int(self.vpa_win_s / interval))
        self.last_up, self.last_mem_dn = -1e9, -1e9
        self.m_now = self.m_fut = None
        if kind in ("predlin", "predrf"):
            import joblib
            tag = "ridge" if kind == "predlin" else "rf"
            self.m_now = joblib.load(os.path.join(models_dir, f"cpu_now_{tag}.joblib"))
            self.m_fut = joblib.load(os.path.join(models_dir, f"cpu_fut_{tag}.joblib"))

    def decide(self, bins, cur_cpu, cur_mem, now):
        t0 = time.time()
        f = F.featurize(bins).iloc[-1]
        last = bins.ffill(limit=3).iloc[-1]
        cpu_obs = float(f.cpu_5) / 100.0
        util = cpu_obs / max(cur_cpu, 1e-6)
        thr, q = float(f.throttle_frac_5), float(f.queue_5)
        overload = (q >= 25) or (thr >= 0.6) or (util >= 0.9)
        info = dict(cpu_obs=cpu_obs, util=util, thr=thr, queue=q, rps_2=float(f.rps_2), rps_5=float(f.rps_5),
                    fpm_total=float(f.fpm_total_5), d_now=np.nan, d_fut=np.nan, infer_ms=0.0)

        if self.kind == "static":
            return dict(cpu=self.fixed_cpu, mem=self.fixed_mem, mode="static", **info)

        if self.kind == "reactvpa":
            # Pembanding ala Kubernetes VPA (rekomendasi berbasis persentil + margin), diaktuasi di tempat (in-place):
            # batas = P90(pemakaian CPU 5 menit terakhir) x margin (default 1,15); tanpa model permintaan, tanpa overload guard.
            # Sebelum riwayat >= vpa_min_s (selaras warm-up 120 s) batas dipertahankan. Catatan: pemakaian yang terobservasi
            # terpotong oleh batas (throttling), kelemahan yang memang melekat pada pendekatan berbasis pemakaian ini.
            self.hist_vpa.append(cpu_obs)
            if len(self.hist_vpa) * self.interval < self.vpa_min_s:
                return dict(cpu=cur_cpu, mem=self.mem_policy(last, cur_mem, now, None), mode="vpa_warm", **info)
            rec = float(np.percentile(np.asarray(self.hist_vpa), self.vpa_pct)) * self.margin
            new = float(np.clip(rec, self.floor, self.cap))
            return dict(cpu=new, mem=self.mem_policy(last, cur_mem, now, None), mode="vpa", **info)

        # ---- permintaan referensi D_ref (vCPU)
        if self.kind == "reactutil":
            rec = float(np.clip(cpu_obs / self.target_util, self.floor, self.cap))
            self.hist_rec.append(rec)
            new = max(self.hist_rec) if rec < cur_cpu else rec      # naik segera, turun distabilkan (maks 30 s)
            return dict(cpu=new, mem=self.mem_policy(last, cur_mem, now, None), mode="reactutil", **info)

        d_ref = cpu_obs if not overload else 0.0
        if self.m_fut is not None and not overload:
            ti = time.time()
            x = pd.DataFrame([f[F.ALL_FEATURES].values.astype(float)], columns=F.ALL_FEATURES)
            d_now = float(np.clip(self.m_now.predict(x)[0] / 100.0, 0, 1.8)); d_fut = float(np.clip(self.m_fut.predict(x)[0] / 100.0, 0, 1.8))
            info.update(d_now=d_now, d_fut=d_fut, infer_ms=(time.time() - ti) * 1000)
            d_ref = max(d_ref, d_now, d_fut)
        if not overload:
            self.hist_d.append(d_ref)
        target = float(np.clip(safe_limit(d_ref) * self.margin, self.floor, self.cap))

        mode = "normal"
        if overload and self.guard:               # pemulihan: butuh batas > aman (histeresis); pakai permintaan sehat terakhir
            d_hold = max(self.hist_d) if self.hist_d else cpu_obs
            target = float(np.clip(max(1.5 * cur_cpu, safe_limit(d_hold) * 1.3), self.floor, self.cap))
            mode = "guard"
            self.last_up = now
        new = target
        if target < cur_cpu:                      # penurunan: tidak tepat setelah kenaikan, deadband 8%, maks 15% per langkah
            new = cur_cpu if (now - self.last_up < 20 or target > 0.92 * cur_cpu) else max(target, cur_cpu * 0.85)
            mode = mode if mode == "guard" else "down"
        elif target > cur_cpu:
            self.last_up = now
            mode = "guard" if mode == "guard" else "up"
        mem = self.mem_policy(last, cur_mem, now, info.get("d_fut"))
        if mode == "guard":                       # overload: worker menumpuk dan memori melonjak (anon ~280 MB); jangan menekan memori
            mem = max(mem, min(self.mem_max, 512.0))
        return dict(cpu=float(np.clip(new, self.floor, self.cap)), mem=mem, mode=mode, **info)

    def mem_policy(self, last, cur_mem, now, _):
        anon = float(last.get("mem_anon_mb", np.nan))
        use = float(last.get("mem_usage_mb", np.nan))
        if not np.isfinite(anon):
            return cur_mem
        self.hist_mem.append(anon)
        ref = max(self.hist_mem)
        target = float(np.clip(1.5 * ref + 64.0, self.mem_min, self.mem_max))
        if np.isfinite(use):
            target = max(target, 1.25 * use)       # jangan di bawah pemakaian saat ini (cegah OOM)
        target = float(np.clip(target, self.mem_min, self.mem_max))
        if target < cur_mem:                       # turun lambat: maks 10% per 30 s
            if now - self.last_mem_dn < 30:
                return cur_mem
            self.last_mem_dn = now
            return max(target, cur_mem * 0.9)
        return target


# ------------------------------------------------------------------ loop utama
LOG_COLS = ["t_epoch", "kind", "cur_cpu", "cur_mem", "new_cpu", "new_mem", "mode", "actuated", "act_ms", "loop_ms", "infer_ms",
            "cpu_obs", "util", "thr", "queue", "rps_2", "rps_5", "fpm_total", "d_now", "d_fut"]


def run(ctrl, src, act, duration, log_path, interval, dry=False, clock=time.time, sleep=time.sleep):
    cur_cpu, cur_mem = act.current()
    os.makedirs(os.path.dirname(log_path) or ".", exist_ok=True)
    fh = open(log_path, "w", newline=""); w = csv.DictWriter(fh, fieldnames=LOG_COLS); w.writeheader()
    t_start = clock(); n_err = 0
    w.writerow({"t_epoch": f"{t_start:.3f}", "kind": ctrl.kind, "cur_cpu": cur_cpu, "cur_mem": cur_mem, "new_cpu": cur_cpu, "new_mem": cur_mem, "mode": "start", "actuated": 0})
    while clock() - t_start < duration:
        t_loop = clock()
        row = {"t_epoch": f"{t_loop:.3f}", "kind": ctrl.kind, "cur_cpu": cur_cpu, "cur_mem": cur_mem, "actuated": 0, "act_ms": 0}
        try:
            bins = src.bins(t_loop)
            dec = ctrl.decide(bins, cur_cpu, cur_mem, t_loop)
            new_cpu, new_mem = dec["cpu"], dec["mem"]
            chg_cpu = abs(new_cpu - cur_cpu) >= max(0.05, 0.05 * cur_cpu)
            chg_mem = abs(new_mem - cur_mem) >= max(32.0, 0.05 * cur_mem)   # ambang < langkah 10% (bug float sebelumnya)
            if (chg_cpu or chg_mem) and not dry:
                ok, ms = act.set(new_cpu if chg_cpu else cur_cpu, new_mem if chg_mem else None)
                if ok:
                    cur_cpu = new_cpu if chg_cpu else cur_cpu
                    cur_mem = new_mem if chg_mem else cur_mem
                row.update(actuated=int(ok), act_ms=f"{ms:.1f}")
            row.update({k: dec.get(k, "") for k in ("mode", "infer_ms", "cpu_obs", "util", "thr", "queue", "rps_2", "rps_5", "fpm_total", "d_now", "d_fut")})
            row.update(new_cpu=f"{new_cpu:.3f}", new_mem=f"{new_mem:.0f}")
        except Exception as e:      # noqa: BLE001  telemetri gagal: pertahankan batas, catat
            n_err += 1
            row.update(mode=f"error:{type(e).__name__}", new_cpu=cur_cpu, new_mem=cur_mem)
        row["loop_ms"] = f"{(clock() - t_loop) * 1000:.1f}"
        w.writerow(row); fh.flush()
        sleep(max(0.0, interval - (clock() - t_loop)))
    fh.close()
    return n_err


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--kind", choices=["static", "reactutil", "reactive", "reactvpa", "predlin", "predrf"], default="reactive")
    ap.add_argument("--models", default="models"); ap.add_argument("--cap", type=float, default=3.0); ap.add_argument("--floor", type=float, default=0.6)
    ap.add_argument("--cpu", type=float, default=3.0); ap.add_argument("--mem", type=float, default=1024.0)
    ap.add_argument("--margin", type=float, default=1.10); ap.add_argument("--target-util", type=float, default=0.5)
    ap.add_argument("--interval", type=float, default=2.0); ap.add_argument("--duration", type=float, default=840)
    ap.add_argument("--log", default="controller_log.csv"); ap.add_argument("--dry", action="store_true", help="tidak melakukan aktuasi")
    ap.add_argument("--probe", action="store_true", help="baca telemetri sekali, cetak fitur dan keputusan")
    ap.add_argument("--selftest", action="store_true")
    ap.add_argument("--fpm-offset", type=float, default=0.0, help="1.0 hanya bila status FPM dilayani pool utama (sebelum pm.status_listen)")
    ap.add_argument("--mem-min", type=float, default=384.0)
    ap.add_argument("--influx", default="http://localhost:8086"); ap.add_argument("--token", default="CHANGE_ME_INFLUX_TOKEN")
    ap.add_argument("--org", default="YOUR_ORG"); ap.add_argument("--bucket", default="metrics_bucket")
    a = ap.parse_args()
    if a.selftest:
        import sim_plant
        return sim_plant.selftest(a.models)
    ctrl = Controller(a.kind, a.models, a.cap, a.floor, mem_min=a.mem_min, margin=a.margin, target_util=a.target_util, fixed_cpu=a.cpu, fixed_mem=a.mem, interval=a.interval)
    src = InfluxSource(a.influx, a.token, a.org, a.bucket, fpm_offset=a.fpm_offset)
    act = DockerActuator()
    if a.probe:
        bins = src.bins()
        pd.set_option("display.width", 220)
        print(bins.tail(8).round(2).to_string())
        cpu, mem = act.current()
        print("\nbatas saat ini:", cpu, "vCPU;", mem, "MB")
        print("keputusan (tanpa aktuasi):", json.dumps({k: (round(v, 3) if isinstance(v, float) else v) for k, v in ctrl.decide(bins, cpu, mem, time.time()).items()}))
        return 0
    n_err = run(ctrl, src, act, a.duration, a.log, a.interval, dry=a.dry)
    print(f"[controller] selesai; kesalahan telemetri: {n_err}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
