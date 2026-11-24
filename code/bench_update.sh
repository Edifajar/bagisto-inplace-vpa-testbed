#!/usr/bin/env bash
# Ukur latensi aktuasi 'docker update' (CPU dan memori) dan verifikasi perubahan efektif di cgroup.
# JALANKAN SAAT IDLE (tanpa beban), setelah:  ./apply_profile.sh p2cpu
#   ./bench_update.sh 30
# Catatan: waktu 'efektif' mencakup overhead 'docker exec' untuk membaca cgroup (puluhan ms), jadi batas atas.
set -euo pipefail
N="${1:-30}"; C=bagisto_core
cg() { docker exec "$C" cat "$1"; }
ms() { python3 -c 'import time;print(int(time.time()*1000))'; }
START_NANO=$(docker inspect --format '{{.HostConfig.NanoCpus}}' $C); START_MEM=$(docker inspect --format '{{.HostConfig.Memory}}' $C)
START_CPUS=$(python3 -c "print($START_NANO/1e9)")
echo "[awal] cpus=$START_CPUS memory=$START_MEM | cpu.max=$(cg /sys/fs/cgroup/cpu.max) memory.max=$(cg /sys/fs/cgroup/memory.max)"
OUT="bench_update_$(date +%Y%m%d_%H%M%S).csv"; echo "iter,kind,target,t_update_ms,t_effective_ms,ok" > "$OUT"

for i in $(seq 1 "$N"); do
  for tgt in 0.5 1.5; do
    want=$(python3 -c "print(int(float('$tgt')*100000))")
    t0=$(ms); docker update --cpus "$tgt" $C >/dev/null; t1=$(ms); t2=$t1; ok=0
    for _ in $(seq 1 100); do
      cur=$(cg /sys/fs/cgroup/cpu.max | awk '{print $1}')
      if [ "$cur" = "$want" ]; then t2=$(ms); ok=1; break; fi; sleep 0.02
    done
    echo "$i,cpu,$tgt,$((t1-t0)),$((t2-t0)),$ok" >> "$OUT"
  done
done
for i in $(seq 1 10); do
  for mem in 512 256; do
    want=$((mem*1024*1024)); t0=$(ms); docker update --memory "${mem}m" --memory-swap "${mem}m" $C >/dev/null; t1=$(ms); t2=$t1; ok=0
    for _ in $(seq 1 100); do
      cur=$(cg /sys/fs/cgroup/memory.max)
      if [ "$cur" = "$want" ]; then t2=$(ms); ok=1; break; fi; sleep 0.02
    done
    echo "$i,mem,$mem,$((t1-t0)),$((t2-t0)),$ok" >> "$OUT"
  done
done
# kembalikan konfigurasi awal
docker update --cpus "$START_CPUS" --memory "$START_MEM" --memory-swap "$START_MEM" $C >/dev/null
echo "[akhir] cpu.max=$(cg /sys/fs/cgroup/cpu.max) memory.max=$(cg /sys/fs/cgroup/memory.max)"
echo "[oom] restart/oomkill: $(docker inspect --format 'RestartCount={{.RestartCount}} OOMKilled={{.State.OOMKilled}}' $C)"
python3 - "$OUT" <<'PY'
import sys, pandas as pd
d = pd.read_csv(sys.argv[1]); print()
for k, g in d.groupby("kind"):
    print(f"{k}: n={len(g)} efektif={g.ok.mean()*100:.0f}% | docker update: median {g.t_update_ms.median():.0f} ms, p95 {g.t_update_ms.quantile(.95):.0f} ms | efektif di cgroup: median {g.t_effective_ms.median():.0f} ms, p95 {g.t_effective_ms.quantile(.95):.0f} ms, maks {g.t_effective_ms.max():.0f} ms")
PY
echo "Berkas: $OUT"
