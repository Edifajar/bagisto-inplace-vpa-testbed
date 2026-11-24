#!/usr/bin/env bash
# Satu putaran skenario (default: ramp, spike, wave) dengan urutan dirotasi (kotak Latin) per ulangan.
# Profil waktu 'ringkas' (default) = skenario yang dipadatkan; LONG=1 = versi panjang awal.
#   PROFILE=p3cpu REP=1 ./run_scenarios.sh ds                        -> ds_<skenario>_r1   (~47 menit)
#   SCENARIOS="ramp" PROFILE=p2cpu REP=1 ./run_scenarios.sh ds2       -> hanya ramp di 2,0 vCPU (~17 menit)
#   SMOKE=1 PROFILE=p3cpu ./run_scenarios.sh smoke                    -> uji pipeline sangat pendek
#   DRYRUN=1 ./run_scenarios.sh x                                     -> hanya cetak parameter, tidak menjalankan apa pun
# Opsional: MAX_NORMAL (80), MAX_STRESS (100), PROJECT_DIR, HOST, INFLUX, THINK_MIN/MAX, COOLDOWN (90)
set -euo pipefail
PREFIX="${1:?prefix}"; REP="${REP:-1}"; PROFILE="${PROFILE:-p3cpu}"
PROJECT_DIR="${PROJECT_DIR:-$HOME/Projects/docker/tesis}"
HOST="${HOST:-http://localhost:8080}"; INFLUX="${INFLUX:-http://localhost:8086}"
MAXN="${MAX_NORMAL:-80}"; MAXS="${MAX_STRESS:-100}"
TMIN="${THINK_MIN:-5}"; TMAX="${THINK_MAX:-15}"; COOL="${COOLDOWN:-90}"
DRY="${DRYRUN:-0}"

if [ "$DRY" != "1" ]; then
  if pmset -g batt | head -1 | grep -qi "Battery Power"; then
    echo "[!] Laptop memakai BATERAI. Colok adaptor daya, atau jalankan ulang dengan FORCE=1."
    [ "${FORCE:-0}" = "1" ] || exit 1
  fi
  curl -sf "$INFLUX/health" >/dev/null || { echo "[!] InfluxDB tidak sehat"; exit 1; }
  [ -x "$PROJECT_DIR/apply_profile.sh" ] || { echo "[!] $PROJECT_DIR/apply_profile.sh tidak ditemukan"; exit 1; }
fi

# Urutan: rotasi siklik daftar skenario menurut nomor ulangan
LIST=(${SCENARIOS:-ramp spike wave}); N=${#LIST[@]}; K=$(( (REP-1) % N ))
ORDER=("${LIST[@]:K}" "${LIST[@]:0:K}")
echo "[info] ulangan $REP, urutan: ${ORDER[*]} (profil $PROFILE)"
OUT="kirim_${PREFIX}_r${REP}"; mkdir -p "$OUT" dataset

TP=ringkas; [ "${LONG:-0}" = "1" ] && TP=panjang; [ "${SMOKE:-0}" = "1" ] && TP=smoke
echo "[info] PROFIL WAKTU: $TP"

params() {   # $1 = skenario -> mengisi P dan WARM
  if [ "${SMOKE:-0}" = "1" ]; then
    WARM=60
    case $1 in
      ramp)  P="SHAPE=ramp MAX_USERS=$MAXN RAMP_SECONDS=150 DURATION=210";;
      spike) P="SHAPE=spike MAX_USERS=$MAXS BASE_USERS=15 SPIKE_AT=90 SPIKE_LEN=60 DURATION=210";;
      wave)  P="SHAPE=wave MAX_USERS=$MAXS WAVE_P1=120 WAVE_P2=60 DURATION=210";;
    esac
  elif [ "${LONG:-0}" = "1" ]; then
    WARM=180
    case $1 in
      ramp)  P="SHAPE=ramp MAX_USERS=$MAXN RAMP_SECONDS=1200 DURATION=1800";;
      spike) P="SHAPE=spike MAX_USERS=$MAXS BASE_USERS=15 SPIKE_AT=600 SPIKE_LEN=300 DURATION=1800";;
      wave)  P="SHAPE=wave MAX_USERS=$MAXS WAVE_P1=1200 WAVE_P2=400 DURATION=2400";;
    esac
  else   # RINGKAS: warm-up 2 menit; ramp 14 mnt, spike 14 mnt, wave 14 mnt (total termasuk warm-up)
    WARM=120
    case $1 in
      ramp)  P="SHAPE=ramp MAX_USERS=$MAXN RAMP_SECONDS=480 DURATION=720";;
      spike) P="SHAPE=spike MAX_USERS=$MAXS BASE_USERS=15 SPIKE_AT=240 SPIKE_LEN=180 DURATION=720";;
      wave)  P="SHAPE=wave MAX_USERS=$MAXS WAVE_P1=360 WAVE_P2=120 DURATION=720";;
    esac
  fi
}

for sc in "${ORDER[@]}"; do
  r="${PREFIX}_${sc}_r${REP}"; params "$sc"
  if [ "$DRY" = "1" ]; then echo "[dry] $r: $P WARMUP_SECONDS=$WARM"; continue; fi
  mkdir -p "results/$r"
  echo "=== $r: kontainer baru dengan profil $PROFILE ($(date +%H:%M:%S)) ==="
  ( cd "$PROJECT_DIR" && ./apply_profile.sh "$PROFILE" ) > "results/$r/apply_profile.log" 2>&1
  sleep 20
  CPUS=$(docker inspect --format '{{.HostConfig.NanoCpus}}' bagisto_core | awk '{printf "%.1f",$1/1e9}')
  PM=$(docker exec bagisto_core printenv PM_MAX_CHILDREN)
  UP=$(docker inspect --format '{{.State.StartedAt}}' bagisto_core)
  echo "[info] cpus=$CPUS pm=$PM container_start=$UP"

  env $P WARMUP_SECONDS=$WARM WARMUP_USERS=10 THINK_MIN=$TMIN THINK_MAX=$TMAX RUN_ID="$r" \
    NOTES="profile=$PROFILE;cpus=$CPUS;pm=$PM;think=$TMIN-$TMAX;rep=$REP;timeprofile=$TP;container_start=$UP;generator_same_host" \
    caffeinate -dimsu locust -f locustfile.py --headless --host "$HOST" --exit-code-on-error 0 \
    > "results/$r/locust.log" 2>&1

  sleep 10    # beri waktu Telegraf/InfluxDB menulis titik data terakhir
  python3 build_dataset.py "results/$r" --influx "$INFLUX" --token CHANGE_ME_INFLUX_TOKEN \
    --org YOUR_ORG --bucket metrics_bucket --out "dataset/$r.csv" | tee "results/$r/dataset_report.txt"
  cp "dataset/$r.csv" "$OUT/${r}.csv"
  cp "results/$r/meta.json" "$OUT/${r}_meta.json"
  cp "results/$r/dataset_report.txt" "$OUT/${r}_report.txt"
  sed -n '/Error report/,$p' "results/$r/locust.log" > "$OUT/${r}_errors.txt"
  sleep "$COOL"   # pendinginan laptop
done
[ "$DRY" = "1" ] || { zip -qr "$OUT.zip" "$OUT" && echo "SELESAI: lampirkan $OUT.zip"; }
