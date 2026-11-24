"""Profil beban sebagai fungsi murni (tanpa dependensi Locust) agar bisa diuji terpisah.

Semua parameter dibaca dari environment variable (lihat DEFAULTS) dan disimpan ke meta.json
oleh locustfile.py, sehingga setiap run bisa direproduksi.
"""
import math
import os

DEFAULTS = {
    "SHAPE": None,            # step | ramp | spike | wave
    "MAX_USERS": 100,         # puncak beban (hasil kalibrasi kapasitas)
    "DURATION": 1800,         # detik (ramp, spike, wave), TIDAK termasuk warm-up
    "WARMUP_SECONDS": 0,      # fase awal beban konstan (cache/opcache hangat); dikecualikan dari pelatihan
    "WARMUP_USERS": 10,
    # step: kalibrasi kapasitas
    "STEP_USERS": 10,
    "STEP_SECONDS": 90,
    # ramp: naik linear dari 1 ke MAX_USERS selama RAMP_SECONDS, lalu tahan sampai DURATION
    "RAMP_SECONDS": 1500,
    # spike: BASE_USERS -> MAX_USERS pada SPIKE_AT selama SPIKE_LEN, lalu kembali ke BASE_USERS
    "BASE_USERS": 10,
    "SPIKE_AT": 300,
    "SPIKE_LEN": 300,
    # wave: dua harmonik; amplitudo sebagai fraksi dari MAX_USERS, periode dalam detik
    "WAVE_MID": 0.5,
    "WAVE_A1": 0.3,
    "WAVE_P1": 1200,
    "WAVE_A2": 0.2,
    "WAVE_P2": 400,
}


def load_params(env=None):
    env = os.environ if env is None else env
    params = {}
    for key, default in DEFAULTS.items():
        raw = env.get(key)
        if raw is None:
            params[key] = default
        elif key == "SHAPE":
            params[key] = raw
        elif isinstance(default, float):
            params[key] = float(raw)
        else:
            params[key] = int(float(raw))
    if params["SHAPE"] not in ("step", "ramp", "spike", "wave", "hold"):
        raise ValueError("Set SHAPE ke salah satu: step, ramp, spike, wave, hold")
    return params


def scenario_duration(p):
    if p["SHAPE"] == "step":
        return math.ceil(p["MAX_USERS"] / p["STEP_USERS"]) * p["STEP_SECONDS"]
    return p["DURATION"]


def total_duration(p):
    return scenario_duration(p) + p["WARMUP_SECONDS"]


def target(t, p):
    """Kembalikan (jumlah_user, spawn_rate) pada detik ke-t, atau None untuk berhenti."""
    if t >= total_duration(p):
        return None
    if t < p["WARMUP_SECONDS"]:
        return p["WARMUP_USERS"], max(1, p["WARMUP_USERS"])
    return _scenario(t - p["WARMUP_SECONDS"], p)


def _scenario(t, p):
    shape, mx = p["SHAPE"], p["MAX_USERS"]

    if shape == "step":
        k = int(t // p["STEP_SECONDS"]) + 1
        return min(mx, k * p["STEP_USERS"]), max(1, p["STEP_USERS"])

    if shape == "ramp":
        start = p["WARMUP_USERS"] if p["WARMUP_SECONDS"] > 0 else 1   # lanjut mulus dari warm-up
        frac = min(1.0, t / p["RAMP_SECONDS"])
        users = start + round((mx - start) * frac)
        spawn = max(1, math.ceil((mx - start) / p["RAMP_SECONDS"] * 2))
        return users, spawn

    if shape == "spike":
        in_spike = p["SPIKE_AT"] <= t < p["SPIKE_AT"] + p["SPIKE_LEN"]
        return (mx if in_spike else p["BASE_USERS"]), mx  # spawn_rate = mx -> lonjakan hampir instan

    if shape == "hold":      # beban konstan MAX_USERS (dipakai limit sweep)
        return mx, max(5, mx // 10)

    # wave
    u = mx * (
        p["WAVE_MID"]
        + p["WAVE_A1"] * math.sin(2 * math.pi * t / p["WAVE_P1"])
        + p["WAVE_A2"] * math.sin(2 * math.pi * t / p["WAVE_P2"])
    )
    return max(1, round(u)), max(2, math.ceil(mx / 20))
