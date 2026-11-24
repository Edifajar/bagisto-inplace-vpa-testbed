#!/usr/bin/env bash
# Terapkan profil sumber daya ke kontainer aplikasi:  ./apply_profile.sh p2cpu
# PERINGATAN: 'docker compose up' tanpa --env-file akan mengembalikan nilai bawaan (1.0 vCPU / 12 worker).
set -euo pipefail
P="${1:?pemakaian: ./apply_profile.sh <nama profil, tanpa .env>}"
cd "$(dirname "$0")"
[ -f "profiles/$P.env" ] || { echo "profiles/$P.env tidak ada"; exit 1; }
docker compose --env-file "profiles/$P.env" up -d --force-recreate bagisto_app
sleep 10
echo "== batas efektif (profil $P) =="
docker inspect --format 'NanoCpus={{.HostConfig.NanoCpus}}  Memory={{.HostConfig.Memory}}  MemorySwap={{.HostConfig.MemorySwap}}' bagisto_core
docker exec bagisto_core php-fpm -tt 2>&1 | grep -E "pm.max_children|pm\.start|^\[www\]|pm =" | head -5 || true
curl -s http://localhost:8080/fpm-status | sed -n '1,4p;9,10p'
echo "profil=$P" > .profil_aktif
