#!/usr/bin/env bash
# Limit sweep v2: beban KONSTAN, batas CPU = rasio x permintaan, urutan acak, dengan fase reset di antaranya.
#   Platform evaluasi: PROFILE=p3cpu LIMIT_CAP=3.0 LOADS="40 80 100" RATIOS="1.5 1.8 2.0 2.2 2.5 3.0" ./run_limit_sweep.sh sw3
# Tujuan: memetakan respons (pemakaian/limit -> throttling -> latensi) dan mengkalibrasi faktor headroom.
#   PROFILE=p2cpu ./run_limit_sweep.sh sw2                        -> sw2_u15, sw2_u30, sw2_u60 (~60 menit)
#   SMOKE=1 LOADS="40" ./run_limit_sweep.sh swsmoke               -> uji pipeline (~8 menit)
# Opsional: LOADS="40 60 80", PHASE_SECONDS=150, PROJECT_DIR, HOST, INFLUX
set -euo pipefail
PREFIX="${1:?prefix}"; PROFILE="${PROFILE:-p2cpu}"
PROJECT_DIR="${PROJECT_DIR:-$HOME/Projects/docker/tesis}"
HOST="${HOST:-http://localhost:8080}"; INFLUX="${INFLUX:-http://localhost:8086}"
LOADS="${LOADS:-15 30 60}"; PHASE="${PHASE_SECONDS:-120}"; RESET="${RESET_SECONDS:-45}"; WARM=120; COOL="${COOLDOWN:-90}"
CAP="${LIMIT_CAP:-2.0}"                      # batas atas dan batas fase reset (3.0 untuk platform evaluasi p3cpu)
RATIOS="${RATIOS:-1.7 2.0 2.2 2.4 2.7 3.2}"   # batas = rasio x permintaan sehat (0,0116 vCPU per user)
TMIN="${THINK_MIN:-5}"; TMAX="${THINK_MAX:-15}"
SKIP_ARG="--skip 40"; [ "${SMOKE:-0}" = "1" ] && { PHASE=40; RESET=15; WARM=60; COOL=30; SKIP_ARG="--skip 15"; }
if pmset -g batt | head -1 | grep -qi "Battery Power"; then
  echo "[!] Laptop memakai BATERAI. Colok adaptor daya, atau jalankan ulang dengan FORCE=1."
  [ "${FORCE:-0}" = "1" ] || exit 1
fi
curl -sf "$INFLUX/health" >/dev/null || { echo "[!] InfluxDB tidak sehat"; exit 1; }
OUT="kirim_${PREFIX}"; mkdir -p "$OUT" dataset

for U in $LOADS; do
  r="${PREFIX}_u${U}"; mkdir -p "results/$r"
  # Daftar batas = rasio x permintaan sehat (~0,0116 vCPU per user, hasil kalibrasi). Urutan diacak (seed = U).
  LIMITS=$(python3 - "$U" "$RATIOS" "$CAP" <<'PY'
import sys, random
U = int(sys.argv[1]); D = 0.0116 * U; R = [float(x) for x in sys.argv[2].split()]; CAP = float(sys.argv[3])
L = sorted({min(CAP, max(0.2, round(D * r / 0.05) * 0.05)) for r in R})
L = [x for x in L if x < CAP] or L
random.Random(U).shuffle(L); print(" ".join(f"{x:.2f}" for x in L))
PY
)
  N=$(echo $LIMITS | wc -w)
  echo "=== $r: beban konstan $U user; batas (urutan): $LIMITS ($(date +%H:%M:%S)) ==="
  ( cd "$PROJECT_DIR" && ./apply_profile.sh "$PROFILE" ) > "results/$r/apply_profile.log" 2>&1
  sleep 20
  CPUS=$(docker inspect --format '{{.HostConfig.NanoCpus}}' bagisto_core | awk '{printf "%.1f",$1/1e9}')
  PM=$(docker exec bagisto_core printenv PM_MAX_CHILDREN)
  SCHED="results/$r/limit_schedule.csv"; echo "t_epoch,cpus,kind" > "$SCHED"

  # Penjadwal batas: menunggu jam skenario mulai (t0_epoch di meta.json), lalu ubah batas tiap PHASE detik
  (
    until [ -f "results/$r/meta.json" ] && grep -q t0_epoch "results/$r/meta.json"; do sleep 0.5; done
    T0=$(python3 -c "import json;print(json.load(open('results/$r/meta.json'))['t0_epoch'])")
    echo "$T0,$CPUS,warmup" >> "$SCHED"   # fase warm-up memakai batas awal profil
    python3 -c "import time;time.sleep(max(0,$T0+$WARM-time.time()))"
    for L in $LIMITS; do
      docker update --cpus "$L" bagisto_core >/dev/null
      python3 -c "import time;print(f'{time.time():.3f},$L,test')" >> "$SCHED"
      sleep "$PHASE"
      if [ "$RESET" -gt 0 ]; then       # fase reset: batas 2,0 menguras antrean sebelum fase uji berikutnya
        docker update --cpus "$CAP" bagisto_core >/dev/null
        python3 -c "import time;print(f'{time.time():.3f},$CAP,reset')" >> "$SCHED"
        sleep "$RESET"
      fi
    done
  ) &
  SCHED_PID=$!

  env SHAPE=hold MAX_USERS=$U DURATION=$((N*(PHASE+RESET))) WARMUP_SECONDS=$WARM WARMUP_USERS=10 THINK_MIN=$TMIN THINK_MAX=$TMAX RUN_ID="$r" \
    NOTES="profile=$PROFILE;cpus=$CPUS;pm=$PM;think=$TMIN-$TMAX;sweep=1;limits=$(echo $LIMITS | tr ' ' '/');phase_s=$PHASE;reset_s=$RESET;ratios=$(echo $RATIOS | tr ' ' '/');generator_same_host" \
    caffeinate -dimsu locust -f locustfile.py --headless --host "$HOST" --exit-code-on-error 0 \
    > "results/$r/locust.log" 2>&1
  wait $SCHED_PID || true

  sleep 10
  python3 build_dataset.py "results/$r" --limit-schedule "$SCHED" --influx "$INFLUX" --token CHANGE_ME_INFLUX_TOKEN \
    --org YOUR_ORG --bucket metrics_bucket --out "dataset/$r.csv" | tee "results/$r/dataset_report.txt"
  python3 analyze_sweep.py "results/$r" $SKIP_ARG | tee "results/$r/sweep_report.txt"
  cp "dataset/$r.csv" "$OUT/${r}.csv"; cp "results/$r/meta.json" "$OUT/${r}_meta.json"; cp "$SCHED" "$OUT/${r}_limit_schedule.csv"
  cp "results/$r/dataset_report.txt" "$OUT/${r}_report.txt"; cp "results/$r/sweep_report.txt" "$OUT/${r}_sweep.txt"
  cp "results/$r/requests.csv" "$OUT/${r}_requests.csv"
  sed -n '/Error report/,$p' "results/$r/locust.log" > "$OUT/${r}_errors.txt"
  sleep "$COOL"
done
zip -qr "$OUT.zip" "$OUT" && echo "SELESAI: lampirkan $OUT.zip"
