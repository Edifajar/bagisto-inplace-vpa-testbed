"""Fitur SISI SERVER per bin 2 detik (yang dapat diamati controller di produksi) + target.
Dipakai bersama oleh train_models.py (pelatihan) dan controller.py (online) agar identik.
Semua jendela bersifat kausal (hanya data sampai bin saat ini).
"""
import numpy as np
import pandas as pd

BIN = 2.0
SERVER_COLS = ["nginx_rps", "nginx_active", "nginx_waiting", "fpm_total", "fpm_active", "fpm_queue",
               "cpu_pct", "throttled_periods", "cfs_periods", "mem_anon_mb"]
LOAD_FEATURES = ["rps_2", "rps_5", "rps_10", "rps_slope", "rps_max5"]
STATE_FEATURES = ["active_5", "waiting_5", "fpm_total_5", "fpm_active_5", "queue_5", "cpu_5", "throttle_frac_5"]
ALL_FEATURES = LOAD_FEATURES + STATE_FEATURES
H_BINS = 5          # horizon prakiraan: target = rata-rata bin i+4..i+5 (sekitar 8-10 detik ke depan)


def featurize(d):
    """d: DataFrame bin berurutan dengan kolom SERVER_COLS (NaN diisi maju maksimum 3 bin)."""
    x = d.reindex(columns=SERVER_COLS).astype(float).ffill(limit=3)
    f = pd.DataFrame(index=d.index)
    r = x.nginx_rps
    f["rps_2"] = r.rolling(2, min_periods=1).mean()
    f["rps_5"] = r.rolling(5, min_periods=1).mean()
    f["rps_10"] = r.rolling(10, min_periods=1).mean()
    f["rps_slope"] = f.rps_2 - f.rps_10
    f["rps_max5"] = r.rolling(5, min_periods=1).max()
    f["active_5"] = x.nginx_active.rolling(5, min_periods=1).mean()
    f["waiting_5"] = x.nginx_waiting.rolling(5, min_periods=1).mean()
    f["fpm_total_5"] = x.fpm_total.rolling(5, min_periods=1).max()
    f["fpm_active_5"] = x.fpm_active.rolling(5, min_periods=1).mean()
    f["queue_5"] = x.fpm_queue.rolling(5, min_periods=1).max()
    f["cpu_5"] = x.cpu_pct.rolling(5, min_periods=1).mean()
    thr = x.throttled_periods.rolling(5, min_periods=1).sum()
    cfs = x.cfs_periods.rolling(5, min_periods=1).sum()
    f["throttle_frac_5"] = (thr / cfs.replace(0, np.nan)).fillna(0.0)
    return f


def targets(d):
    """Target CPU (poin %, 100 = 1 vCPU) dan memori anon (MB): sekarang dan H_BINS bin ke depan (rata-rata 2 bin)."""
    cpu2 = d.cpu_pct.astype(float).rolling(2, min_periods=1).mean()
    mem2 = d.mem_anon_mb.astype(float).rolling(2, min_periods=1).mean()
    return pd.DataFrame({"y_cpu_now": cpu2, "y_cpu_fut": cpu2.shift(-H_BINS),
                         "y_mem_now": mem2, "y_mem_fut": mem2.shift(-H_BINS)}, index=d.index)
