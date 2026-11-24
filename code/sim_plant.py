"""Plant SIMULASI kasar untuk menguji LOGIKA controller tanpa Docker/InfluxDB (python controller.py --selftest).
BUKAN hasil penelitian: plant meniru tebing (L < 0,35 + 1,7 D -> runtuh, pemulihan butuh L > 1,2 x aman) dan
kebisingan kedatangan, hanya untuk mendeteksi bug (batas, osilasi, kesalahan parsing) sebelum run nyata."""
import os
import tempfile

import numpy as np
import pandas as pd

import controller as C
import features as F
import shapes

SPECS = {
    "spike": {"SHAPE": "spike", "MAX_USERS": "100", "BASE_USERS": "15", "SPIKE_AT": "240", "SPIKE_LEN": "180", "DURATION": "720", "WARMUP_SECONDS": "120"},
    "wave": {"SHAPE": "wave", "MAX_USERS": "100", "WAVE_P1": "360", "WAVE_P2": "120", "DURATION": "720", "WARMUP_SECONDS": "120"},
}


class SimPlant:
    def __init__(self, scenario, cpu0=3.0, mem0=1024.0, seed=0):
        self.p = shapes.load_params(SPECS[scenario])
        self.T = shapes.total_duration(self.p)
        self.rng = np.random.default_rng(seed)
        self.t = 0.0; self.L = cpu0; self.mem = mem0
        self.state = "healthy"; self.ok_since = 0.0; self.noise = 0.0
        self.rows = []; self.lat = []; self.alloc = []; self.memlog = []
        self.thr_cum = 0.0; self.cfs_cum = 0.0; self.req_cum = 1000.0
        self.t0 = 1_800_000_000.0

    def users(self):
        r = shapes.target(self.t, self.p)
        return r[0] if r else self.p["MAX_USERS"]

    def step(self):
        self.t += F.BIN
        u = self.users(); self.noise = 0.7 * self.noise + 0.3 * self.rng.normal(0, 0.25)
        rps0 = 0.56 * u * np.exp(self.noise); D = 0.0195 * rps0 + 0.01
        E = C.safe_limit(0.0116 * u)
        if self.state == "healthy":
            if self.L < 0.9 * E or (self.L < E and self.rng.random() < 0.3):
                self.state, self.ok_since = "collapsed", 0.0
        else:
            self.ok_since = self.ok_since + F.BIN if self.L >= 1.2 * E else 0.0
            if self.ok_since >= 10.0:
                self.state = "healthy"
        if self.state == "healthy":
            rps, cpu = rps0, min(D, 0.98 * self.L); queue = self.rng.integers(0, 4); total = min(35, 3 + rps0 / 8)
            thr = 20 * float(np.clip((D / self.L - 0.3) * 0.6, 0, 0.5)); p95 = 180 * (1 + 3 * max(0.0, D / self.L - 0.33))
            if self.L < E:
                p95 = 600.0
        else:
            rps, cpu = 0.25 * rps0, self.L; queue = 40 + self.rng.integers(0, 20); total = 35.0; thr = 20.0; p95 = 8000.0
        anon = 70 + 5.9 * total
        self.req_cum += (rps + 1.0) * F.BIN; self.thr_cum += thr; self.cfs_cum += 20
        te = self.t0 + self.t
        self.rows.append({"nginx_rps": rps, "nginx_active": rps * 0.1 + 2, "nginx_waiting": 2.0, "fpm_total": total, "fpm_active": total * 0.6,
                          "fpm_queue": queue, "cpu_pct": 100 * cpu, "throttled_periods": thr, "cfs_periods": 20.0,
                          "mem_anon_mb": anon, "mem_usage_mb": anon + 40, "t_epoch": te})
        self.lat.append(p95); self.alloc.append(self.L); self.memlog.append((self.mem, anon + 40))

    def bins(self, now=None):
        self.step()
        return pd.DataFrame(self.rows[-35:])

    def current(self):
        return self.L, self.mem

    def set(self, cpu, mem_mb):
        self.L = cpu
        if mem_mb is not None:
            self.mem = mem_mb
        return True, 40.0


def evaluate(kind, scenario, models_dir, fixed_cpu=3.0, seed=0):
    pl = SimPlant(scenario, cpu0=3.0, seed=seed)
    ctrl = C.Controller(kind, models_dir, fixed_cpu=fixed_cpu)
    if kind == "static" and fixed_cpu != 3.0:
        pl.L = fixed_cpu
    clock = lambda: pl.t
    log = os.path.join(tempfile.gettempdir(), f"sim_{kind}_{scenario}.csv")
    n_err = C.run(ctrl, pl, pl, pl.T - 120 - 2, log, F.BIN, clock=clock, sleep=lambda s: None)
    z = slice(int(120 / F.BIN), None)
    lat = np.array(pl.lat)[z]; al = np.array(pl.alloc)[z]; mm = np.array(pl.memlog)[z]
    lg = pd.read_csv(log)
    return dict(kind=kind if kind != "static" else f"static{fixed_cpu:g}", scenario=scenario, err=n_err,
                slo_viol_pct=100 * np.mean(lat > 500), collapse_s=F.BIN * np.sum(lat > 3000), mean_cpu=al.mean(), min_cpu=al.min(), max_cpu=al.max(),
                saving_vs_3_pct=100 * (1 - al.mean() / 3.0), mean_mem=mm[:, 0].mean(), mem_ok=bool((mm[:, 0] >= mm[:, 1]).all()), actuations=int(lg.actuated.sum()), floor_ok=bool(al.min() >= 0.6 - 1e-9 and al.max() <= 3.0 + 1e-9))


def selftest(models_dir="models"):
    rows = []
    kinds = [("static", 3.0), ("static", 2.4), ("reactutil", 3.0), ("reactive", 3.0), ("reactvpa", 3.0)]
    if os.path.exists(os.path.join(models_dir, "cpu_fut_rf.joblib")):
        kinds += [("predlin", 3.0), ("predrf", 3.0)]
    for sc in ("spike", "wave"):
        for k, c in kinds:
            rows.append(evaluate(k, sc, models_dir, c))
    t = pd.DataFrame(rows)
    pd.set_option("display.width", 200)
    print(t.round(1).to_string(index=False))
    assert (t.err == 0).all(), "ada kesalahan telemetri pada plant simulasi"
    assert t.floor_ok.all(), "batas CPU melanggar [0,6; 3,0]"
    assert t[t.kind == "static3"].actuations.eq(0).all(), "static tidak boleh melakukan aktuasi"
    assert t.mem_ok.all(), "batas memori di bawah pemakaian (risiko OOM)"
    assert (t[~t.kind.str.startswith("static")].mean_mem < 1000).all(), "batas memori tidak pernah berubah (bug ambang)"
    print("\n[selftest] logika lolos pemeriksaan dasar (bukan hasil penelitian: plant simulasi kasar).")
    return 0
