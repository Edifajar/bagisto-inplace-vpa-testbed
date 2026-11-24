#!/usr/bin/env bash
# Jalankan N step test berurutan, analisis, dan kemas hasilnya.
#   PROFILE=p2cpu ./run_steps.sh cal5 3 100          (prefix, jumlah run, MAX_USERS)
# Opsional: STEP_USERS (5), STEP_SECONDS (60), THINK_MIN/MAX (5/15), HOST, INFLUX
set -euo pipefail
PREFIX="${1:?prefix}"; N="${2:?jumlah run}"; MAX="${3:?MAX_USERS}"
SU="${STEP_USERS:-5}"; SS="${STEP_SECONDS:-60}"; TMIN="${THINK_MIN:-5}"; TMAX="${THINK_MAX:-15}"
PROFILE="${PROFILE:-tidak_dicatat}"; HOST="${HOST:-http://localhost:8080}"; INFLUX="${INFLUX:-http://localhost:8086}"

if pmset -g batt | head -1 | grep -qi "Battery Power"; then
  echo "[!] Laptop memakai BATERAI. Colok adaptor daya, atau jalankan ulang dengan FORCE=1."
  [ "${FORCE:-0}" = "1" ] || exit 1
fi
curl -sf "$INFLUX/health" >/dev/null || { echo "[!] InfluxDB tidak sehat"; exit 1; }
echo "[info] profil=$PROFILE; kapasitas aplikasi:"; docker inspect --format 'NanoCpus={{.HostConfig.NanoCpus}} Memory={{.HostConfig.Memory}}' bagisto_core
OUT="kirim_${PREFIX}"; mkdir -p "$OUT"
for i in $(seq 1 "$N"); do
  r="${PREFIX}_00$i"; mkdir -p "results/$r"
  echo "=== $r mulai $(date +%H:%M:%S) ==="
  SHAPE=step STEP_USERS=$SU STEP_SECONDS=$SS MAX_USERS=$MAX THINK_MIN=$TMIN THINK_MAX=$TMAX RUN_ID=$r \
  NOTES="profile=$PROFILE;think=$TMIN-$TMAX;generator_same_host" \
    caffeinate -dimsu locust -f locustfile.py --headless --host "$HOST" --exit-code-on-error 0 \
    > "results/$r/locust.log" 2>&1
  python3 analyze_steps.py "results/$r" --influx "$INFLUX" --token CHANGE_ME_INFLUX_TOKEN \
    --org YOUR_ORG --bucket metrics_bucket | tee "results/$r/analysis.txt"
  cp "results/$r/steps_summary.csv" "$OUT/${r}_steps_summary.csv"
  cp "results/$r/meta.json"         "$OUT/${r}_meta.json"
  cp "results/$r/analysis.txt"      "$OUT/${r}_analysis.txt"
  cp "results/$r/requests.csv"      "$OUT/${r}_requests.csv"
  sed -n '/Error report/,$p' "results/$r/locust.log" > "$OUT/${r}_errors.txt"
  [ "$i" -lt "$N" ] && sleep 120
done
zip -qr "$OUT.zip" "$OUT" && echo "SELESAI: lampirkan $OUT.zip"
