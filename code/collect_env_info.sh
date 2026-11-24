#!/usr/bin/env bash
# Kumpulkan metadata lingkungan eksperimen (untuk Bab III dan reproduksibilitas) ke env_snapshot/ dan env_snapshot.zip.
#   PROJECT_DIR=$HOME/Projects/docker/tesis ./collect_env_info.sh
# Tidak menyimpan rahasia: hanya kunci .env non-rahasia dan hash berkas.
set -uo pipefail
PROJECT_DIR="${PROJECT_DIR:-$HOME/Projects/docker/tesis}"
OUT=env_snapshot; rm -rf "$OUT"; mkdir -p "$OUT/files"
I="$OUT/env_info.txt"
sec() { printf '\n===== %s =====\n' "$1" | tee -a "$I" >/dev/null; }
run() { printf '$ %s\n' "$*" >> "$I"; ( "$@" 2>&1 || true ) >> "$I"; }
sh_() { printf '$ %s\n' "$1" >> "$I"; ( bash -c "$1" 2>&1 || true ) >> "$I"; }

echo "waktu: $(date '+%Y-%m-%d %H:%M:%S %z')" > "$I"
sec "PERANGKAT KERAS DAN OS"
sh_ "system_profiler SPHardwareDataType | egrep 'Model Name|Model Identifier|Chip|Total Number of Cores|Memory'"
run sw_vers
sh_ "pmset -g batt | head -2"
sec "DOCKER"
run docker version --format 'client={{.Client.Version}} server={{.Server.Version}}'
sh_ "docker info 2>/dev/null | egrep 'CPUs|Total Memory|Operating System|Kernel Version|Cgroup'"
run docker compose version
sh_ "docker ps --format '{{.Names}}\t{{.Image}}\t{{.Status}}'"
for c in bagisto_core bagisto_db influxdb_tesis telegraf_agent; do
  sh_ "docker inspect --format '$c: NanoCpus={{.HostConfig.NanoCpus}} Memory={{.HostConfig.Memory}} MemorySwap={{.HostConfig.MemorySwap}} Started={{.State.StartedAt}} Image={{.Config.Image}}' $c"
done
sec "VERSI PERANGKAT LUNAK DI KONTAINER"
sh_ "docker exec bagisto_core php -v | head -1"
sh_ "docker exec bagisto_core nginx -v"
sh_ "docker exec bagisto_core php -m | egrep -i 'opcache|pdo_mysql|intl|gd' | tr '\n' ' '"
sh_ "docker exec bagisto_core composer show bagisto/bagisto 2>/dev/null | egrep 'name|versions'"
sh_ "docker exec bagisto_core grep -E '^(APP_ENV|APP_DEBUG|LOG_LEVEL|SESSION_DRIVER|CACHE_STORE|QUEUE_CONNECTION|DB_CONNECTION)=' .env"
sh_ "docker exec bagisto_core php-fpm -tt 2>&1 | egrep 'pm\\.|pm =' | head -12"
sh_ "docker exec bagisto_core printenv PM_MAX_CHILDREN"
sh_ "docker exec bagisto_core cat /sys/fs/cgroup/cpu.max /sys/fs/cgroup/memory.max"
sh_ "docker exec bagisto_db mariadb --version"
sh_ "docker exec telegraf_agent telegraf --version"
sh_ "docker exec influxdb_tesis influxd version"
sec "DATA KATALOG (jumlah baris)"
sh_ "docker exec -e MYSQL_PWD=bagisto bagisto_db mariadb -ubagisto bagisto -N -e \"SELECT 'products',COUNT(*) FROM products UNION ALL SELECT 'categories',COUNT(*) FROM categories UNION ALL SELECT 'sessions',COUNT(*) FROM sessions UNION ALL SELECT 'orders',COUNT(*) FROM orders\""
sec "PERANGKAT LUNAK DI MAC"
run python3 --version
sh_ "locust --version"
sh_ "python3 -c 'import pandas,numpy,sklearn;print(\"pandas\",pandas.__version__,\"numpy\",numpy.__version__,\"sklearn\",sklearn.__version__)'"
sec "HASH BERKAS (versi eksperimen)"
FILES=("$PROJECT_DIR/docker-compose.yml" "$PROJECT_DIR/Dockerfile" "$PROJECT_DIR/telegraf.conf" "$PROJECT_DIR/apply_profile.sh"
       "$PROJECT_DIR/docker/nginx.conf" "$PROJECT_DIR/docker/php-fpm-pool.conf" "$PROJECT_DIR/docker/php.ini" "$PROJECT_DIR/docker/supervisord.conf"
       "$PROJECT_DIR"/profiles/*.env locustfile.py shapes.py build_catalog.py build_dataset.py analyze_steps.py run_scenarios.sh run_steps.sh catalog.json
       features.py train_models.py controller.py sim_plant.py eval_metrics.py summarize_eval.py run_eval.sh run_limit_sweep.sh analyze_sweep.py
       models/meta.json models/cpu_fut_ridge.joblib models/cpu_fut_rf.joblib models/cpu_now_ridge.joblib models/cpu_now_rf.joblib models/mem_fut_ridge.joblib models/mem_fut_rf.joblib)
for f in "${FILES[@]}"; do
  if [ -f "$f" ]; then shasum -a 256 "$f" >> "$I"; cp "$f" "$OUT/files/$(echo "$f" | sed "s#^$PROJECT_DIR/##; s#/#__#g")"; else echo "(tidak ada) $f" >> "$I"; fi
done
zip -qr env_snapshot.zip "$OUT" && echo "SELESAI: lampirkan env_snapshot.zip" && tail -n +1 "$I" | head -60
