#!/usr/bin/env bash
# Blok evaluasi closed-loop: satu ulangan = semua kombinasi (controller x skenario), urutan diacak (seed = nomor ulangan), dengan RESUME.
#   PROFILE=p3cpu REP=1 ./run_eval.sh ev                    -> 8 run, sekitar 2,1 jam
#   REP=1 SCENARIOS="spike" ./run_eval.sh ev                 -> hanya spike (~1 jam); lanjutkan dengan SCENARIOS="wave"
#   CONTROLLERS="static reactive predlin predrf reactutil" ./run_eval.sh ev     -> tambah pembanding
#   DRYRUN=1 REP=1 ./run_eval.sh ev                          -> hanya cetak rencana
# Resume: run yang sudah selesai (results/<run>/.done) dilewati bila skrip dijalankan ulang.
set -euo pipefail
if [ -z "${CAFFEINATED:-}" ] && command -v caffeinate >/dev/null 2>&1 && [ "${DRYRUN:-0}" != "1" ]; then
  exec env CAFFEINATED=1 caffeinate -dimsu "$(cd "$(dirname "$0")" && pwd)/$(basename "$0")" "$@"
fi
PREFIX="${1:?prefix}"; REP="${REP:-1}"; PROFILE="${PROFILE:-p3cpu}"
PROJECT_DIR="${PROJECT_DIR:-$HOME/Projects/docker/tesis}"
HOST="${HOST:-http://localhost:8080}"; INFLUX="${INFLUX:-http://localhost:8086}"
CONTROLLERS="${CONTROLLERS:-static reactive predlin predrf}"; SCEN="${SCENARIOS:-spike wave}"
TMIN="${THINK_MIN:-5}"; TMAX="${THINK_MAX:-15}"; COOL="${COOLDOWN:-90}"; DRY="${DRYRUN:-0}"
WARM=120; TOTAL=840

if [ "$DRY" != "1" ]; then
  if pmset -g batt | head -1 | grep -qi "Battery Power"; then
    echo "[!] Laptop memakai BATERAI. Colok adaptor daya, atau jalankan ulang dengan FORCE=1."
    [ "${FORCE:-0}" = "1" ] || exit 1
  fi
  curl -sf "$INFLUX/health" >/dev/null || { echo "[!] InfluxDB tidak sehat"; exit 1; }
  [ -x "$PROJECT_DIR/apply_profile.sh" ] || { echo "[!] $PROJECT_DIR/apply_profile.sh tidak ditemukan"; exit 1; }
  case " $CONTROLLERS " in *" predlin "*|*" predrf "*) [ -f models/cpu_fut_rf.joblib ] || { echo "[!] models/ belum ada: jalankan train_models.py"; exit 1; };; esac
  python3 controller.py --kind reactive --probe > /dev/null || { echo "[!] controller --probe gagal (telemetri InfluxDB tidak terbaca). Kirim pesan error."; exit 1; }
fi

# Urutan acak deterministik atas SELURUH kombinasi (seed = ulangan), lalu disaring ke SCENARIOS
ORDER=$(python3 - "$REP" "$CONTROLLERS" "$SCEN" <<'PY'
import sys, random, itertools
rep, ctr, sc = int(sys.argv[1]), sys.argv[2].split(), sys.argv[3].split()
c = [f"{k}:{s}" for k, s in itertools.product(ctr, sc)]
random.Random(1000 + rep).shuffle(c); print(" ".join(c))
PY
)
echo "[info] ulangan $REP, ${PREFIX}: urutan = $ORDER (profil $PROFILE)"
OUT="kirim_${PREFIX}_r${REP}"; mkdir -p "$OUT" dataset

for combo in $ORDER; do
  K="${combo%%:*}"; sc="${combo##*:}"; r="${PREFIX}_${K}_${sc}_r${REP}"
  WU=10                       # beban warm-up; gelombang dimulai di 50 user, jadi warm-up 50 agar tidak ada lompatan buatan di awal
  [ "$sc" = "wave" ] && WU=50
  case $sc in
    spike) P="SHAPE=spike MAX_USERS=100 BASE_USERS=15 SPIKE_AT=240 SPIKE_LEN=180 DURATION=720";;
    wave)  P="SHAPE=wave MAX_USERS=100 WAVE_P1=360 WAVE_P2=120 DURATION=720";;
    ramp)  P="SHAPE=ramp MAX_USERS=80 RAMP_SECONDS=480 DURATION=720";;
  esac
  if [ "$DRY" = "1" ]; then echo "[dry] $r: controller=$K $P WARMUP_SECONDS=$WARM WARMUP_USERS=$WU"; continue; fi
  if [ -f "results/$r/.done" ]; then echo "[lewati] $r sudah selesai"; continue; fi
  # Cek sumber daya SEBELUM setiap run (bukan hanya di awal blok): berhenti bila adaptor dicabut; lanjutkan dengan menjalankan ulang (resume)
  if pmset -g batt | head -1 | grep -qi "Battery Power" && [ "${FORCE:-0}" != "1" ]; then
    echo "[!] Adaptor daya terlepas sebelum $r. Colok kembali lalu jalankan ulang perintah yang sama (run selesai akan dilewati)."; exit 1
  fi
  mkdir -p "results/$r"
  pmset -g batt | head -2 > "results/$r/power_start.txt"
  echo "=== $r: kontainer baru, profil $PROFILE ($(date +%H:%M:%S)) ==="
  ( cd "$PROJECT_DIR" && ./apply_profile.sh "$PROFILE" ) > "results/$r/apply_profile.log" 2>&1
  sleep 20
  UP=$(docker inspect --format '{{.State.StartedAt}}' bagisto_core)

  KIND="$K"; EXTRA=""; CPU0=3.0   # varian: reactive_m125 = reactive margin 1,25; static_240 = batas tetap 2,4 vCPU; reactvpa = pembanding ala VPA
  case "$K" in
    reactive_m*) KIND=reactive; EXTRA="--margin $(python3 -c "print(int('${K#reactive_m}')/100)")";;
    static_*)    KIND=static; CPU0=$(python3 -c "print(int('${K#static_}')/100)");;
    reactvpa)    EXTRA="--margin 1.15";;
  esac
  python3 controller.py --kind "$KIND" $EXTRA --models models --cpu $CPU0 --duration $((TOTAL+90)) --interval 2 \
      --log "results/$r/controller_log.csv" > "results/$r/controller.out" 2>&1 &
  CPID=$!
  sleep 6      # beri waktu riwayat telemetri terisi sebelum beban dimulai

  env $P WARMUP_SECONDS=$WARM WARMUP_USERS=$WU THINK_MIN=$TMIN THINK_MAX=$TMAX RUN_ID="$r" \
    NOTES="controller=$K;profile=$PROFILE;cpus=$CPU0;pm=36;think=$TMIN-$TMAX;rep=$REP;timeprofile=ringkas;container_start=$UP;generator_same_host" \
    caffeinate -dimsu locust -f locustfile.py --headless --host "$HOST" --exit-code-on-error 0 \
    > "results/$r/locust.log" 2>&1

  pmset -g batt | head -2 > "results/$r/power_end.txt"
  kill "$CPID" 2>/dev/null || true; wait "$CPID" 2>/dev/null || true
  docker inspect --format '{"OOMKilled":{{.State.OOMKilled}},"RestartCount":{{.RestartCount}}}' bagisto_core > "results/$r/docker_state.json" || true
  sleep 10
  python3 build_dataset.py "results/$r" --influx "$INFLUX" --token CHANGE_ME_INFLUX_TOKEN --org YOUR_ORG \
      --bucket metrics_bucket --out "dataset/$r.csv" > "results/$r/dataset_report.txt" 2>&1 || true
  python3 eval_metrics.py "results/$r" --dataset "dataset/$r.csv" | tee "results/$r/eval_report.txt" | egrep "controller|slo_viol|collapse_events|collapse_s|mean_cpu_limit|saving_vs|actuations|ctrl_errors"
  for f in meta.json controller_log.csv eval_metrics.json eval_report.txt dataset_report.txt docker_state.json power_start.txt power_end.txt requests.csv; do cp "results/$r/$f" "$OUT/${r}_$f" 2>/dev/null || true; done
  cp "dataset/$r.csv" "$OUT/${r}_dataset.csv" 2>/dev/null || true
  sed -n '/Error report/,$p' "results/$r/locust.log" > "$OUT/${r}_errors.txt"
  touch "results/$r/.done"
  sleep "$COOL"
done
[ "$DRY" = "1" ] || { zip -qr "$OUT.zip" "$OUT" && echo "SELESAI: lampirkan $OUT.zip"; }
