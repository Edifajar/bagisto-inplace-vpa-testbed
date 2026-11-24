#!/usr/bin/env bash
# Uji persistensi (bukti klaim "metastable"): batas CPU TETAP 1,3 vCPU.
#   drop    : 30 user (240 s) -> 70 user (180 s, pemicu) -> 30 user lagi (420 s). Runtuh yang bertahan setelah beban turun = metastable.
#   control : 30 user konstan 840 s pada batas yang sama, kontainer baru (kontrol: 30 user sehat pada 1,3 vCPU).
#   REP=1 ./run_persist.sh pr          -> 2 run (drop, control) urutan acak, ~35 menit
#   DRYRUN=1 REP=1 ./run_persist.sh pr -> hanya cetak rencana
# Resume: run dengan results/<run>/.done dilewati.
set -euo pipefail
if [ -z "${CAFFEINATED:-}" ] && command -v caffeinate >/dev/null 2>&1 && [ "${DRYRUN:-0}" != "1" ]; then
  exec env CAFFEINATED=1 caffeinate -dimsu "$(cd "$(dirname "$0")" && pwd)/$(basename "$0")" "$@"
fi
PREFIX="${1:?prefix}"; REP="${REP:-1}"; PROFILE="${PROFILE:-p3cpu}"; LIM="${LIMIT:-1.3}"
PROJECT_DIR="${PROJECT_DIR:-$HOME/Projects/docker/tesis}"
HOST="${HOST:-http://localhost:8080}"; INFLUX="${INFLUX:-http://localhost:8086}"
TMIN="${THINK_MIN:-5}"; TMAX="${THINK_MAX:-15}"; COOL="${COOLDOWN:-90}"; DRY="${DRYRUN:-0}"
WARM=120; LOW="${LOW_USERS:-30}"; HIGH="${HIGH_USERS:-70}"
ORDER=$(python3 -c "import random;c=['drop','control'];random.Random(2000+$REP).shuffle(c);print(' '.join(c))")
echo "[info] ulangan $REP, ${PREFIX}: urutan = $ORDER; batas tetap $LIM vCPU; $LOW -> $HIGH -> $LOW user"
OUT="kirim_${PREFIX}_r${REP}"; mkdir -p "$OUT" dataset
if [ "$DRY" != "1" ]; then
  if pmset -g batt | head -1 | grep -qi "Battery Power"; then echo "[!] Laptop memakai BATERAI. Colok adaptor atau FORCE=1."; [ "${FORCE:-0}" = "1" ] || exit 1; fi
  curl -sf "$INFLUX/health" >/dev/null || { echo "[!] InfluxDB tidak sehat"; exit 1; }
fi
for K in $ORDER; do
  r="${PREFIX}_${K}_r${REP}"
  case $K in
    drop)    P="SHAPE=spike MAX_USERS=$HIGH BASE_USERS=$LOW SPIKE_AT=240 SPIKE_LEN=180 DURATION=840";;
    control) P="SHAPE=hold MAX_USERS=$LOW DURATION=840";;
  esac
  if [ "$DRY" = "1" ]; then echo "[dry] $r: limit=$LIM $P WARMUP_SECONDS=$WARM WARMUP_USERS=$LOW"; continue; fi
  [ -f "results/$r/.done" ] && { echo "[lewati] $r"; continue; }
  mkdir -p "results/$r"; pmset -g batt | head -2 > "results/$r/power_start.txt"
  echo "=== $r: kontainer baru ($(date +%H:%M:%S)) ==="
  ( cd "$PROJECT_DIR" && ./apply_profile.sh "$PROFILE" ) > "results/$r/apply_profile.log" 2>&1
  sleep 20
  docker update --cpus "$LIM" bagisto_core >/dev/null          # batas tetap, tanpa controller
  SCHED="results/$r/limit_schedule.csv"; echo "t_epoch,cpus,kind" > "$SCHED"
  python3 -c "import time;print(f'{time.time():.3f},$LIM,fixed')" >> "$SCHED"
  UP=$(docker inspect --format '{{.State.StartedAt}}' bagisto_core)
  sleep 5
  env $P WARMUP_SECONDS=$WARM WARMUP_USERS=$LOW THINK_MIN=$TMIN THINK_MAX=$TMAX RUN_ID="$r" \
    NOTES="persist=$K;limit=$LIM;low=$LOW;high=$HIGH;profile=$PROFILE;pm=36;think=$TMIN-$TMAX;rep=$REP;container_start=$UP;generator_same_host" \
    caffeinate -dimsu locust -f locustfile.py --headless --host "$HOST" --exit-code-on-error 0 > "results/$r/locust.log" 2>&1
  pmset -g batt | head -2 > "results/$r/power_end.txt"
  docker inspect --format '{"OOMKilled":{{.State.OOMKilled}},"RestartCount":{{.RestartCount}}}' bagisto_core > "results/$r/docker_state.json" || true
  sleep 10
  python3 build_dataset.py "results/$r" --limit-schedule "$SCHED" --influx "$INFLUX" --token CHANGE_ME_INFLUX_TOKEN --org YOUR_ORG \
      --bucket metrics_bucket --out "dataset/$r.csv" > "results/$r/dataset_report.txt" 2>&1 || true
  python3 analyze_persist.py "results/$r" | tee "results/$r/persist_report.txt"
  for f in meta.json persist_metrics.json persist_report.txt dataset_report.txt docker_state.json power_start.txt power_end.txt requests.csv limit_schedule.csv; do cp "results/$r/$f" "$OUT/${r}_$f" 2>/dev/null || true; done
  cp "dataset/$r.csv" "$OUT/${r}_dataset.csv" 2>/dev/null || true
  sed -n '/Error report/,$p' "results/$r/locust.log" > "$OUT/${r}_errors.txt"
  touch "results/$r/.done"; sleep "$COOL"
done
[ "$DRY" = "1" ] || { zip -qr "$OUT.zip" "$OUT" && echo "SELESAI: lampirkan $OUT.zip"; }
