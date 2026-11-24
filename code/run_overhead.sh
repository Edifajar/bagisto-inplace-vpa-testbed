#!/usr/bin/env bash
# Overhead monitoring: CPU/memori kontainer telegraf + influxdb SELAMA beban (jalankan paralel dengan run evaluasi, di terminal lain).
#   ./run_overhead.sh 600 overhead.csv     -> sampel tiap 2 s selama 600 s (mulai sesaat setelah run_eval mencapai beban puncak)
# Nilai CPU% docker stats: 100% = 1 core penuh (laptop 10 core). Laporkan rata-rata dan p95 serta jumlah core host.
DUR="${1:-600}"; OUT="${2:-overhead.csv}"
echo "t_epoch,name,cpu_pct,mem_mb" > "$OUT"
END=$(( $(date +%s) + DUR ))
while [ "$(date +%s)" -lt "$END" ]; do
  T=$(python3 -c "import time;print(f'{time.time():.3f}')")
  docker stats --no-stream --format '{{.Name}},{{.CPUPerc}},{{.MemUsage}}' 2>/dev/null | awk -F, -v t="$T" '
    $1 ~ /telegraf|influx|bagisto_core/ { gsub("%","",$2); split($3,m," / "); v=m[1]; u=v; gsub(/[0-9.]/,"",u); gsub(/[A-Za-z]/,"",v);
      mb=(u ~ /GiB/)?v*1024:((u ~ /KiB/)?v/1024:v); printf "%s,%s,%s,%.1f\n", t,$1,$2,mb }' >> "$OUT"
  sleep 1
done
python3 - "$OUT" <<'PY'
import sys, pandas as pd
d = pd.read_csv(sys.argv[1]); print("jumlah core host:", __import__("os").cpu_count())
print(d.groupby("name").agg(cpu_mean=("cpu_pct", "mean"), cpu_p95=("cpu_pct", lambda x: x.quantile(.95)), mem_mean_mb=("mem_mb", "mean"), mem_max_mb=("mem_mb", "max"), n=("cpu_pct", "size")).round(2).to_string())
PY
