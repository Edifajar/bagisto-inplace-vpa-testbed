# Instruksi run tier WAJIB (revisi pembimbing B1, B2, B3, C-overhead)

Total 18 run, sekitar 5,5 jam. Semua dijalankan dari folder `locust/` di laptop (adaptor daya terpasang, Docker Desktop jalan, InfluxDB/Telegraf sehat).
Jangan mengubah profil/parameter lain. Boleh dipecah ke beberapa sesi: run yang selesai (`results/<run>/.done`) dilewati saat perintah diulang.

## 0. Persiapan (sekali)
1. Salin 5 file ini ke folder `locust/` (timpa yang lama): `controller.py`, `run_eval.sh`, `sim_plant.py`, `run_persist.sh`, `analyze_persist.py`, `run_overhead.sh`.
2. Uji logika (tanpa Docker): `python3 controller.py --selftest`  -> harus berakhir "logika lolos pemeriksaan dasar".
3. Cek rencana: `CONTROLLERS="static_240 reactvpa" DRYRUN=1 REP=1 bash run_eval.sh ev2`
4. Cek telemetri: `python3 controller.py --kind reactive --probe` (harus mencetak tabel dan keputusan).

## 1. Pembanding baru: static right-sized (2,4 vCPU) + VPA-style (P90 5 menit x 1,15) -- 12 run, ~3,6 jam
Ulangi untuk REP=1, 2, 3 (urutan acak per ulangan; prefix `ev2` agar tidak bentrok dengan `ev_*` lama):
```
CONTROLLERS="static_240 reactvpa" REP=1 bash run_eval.sh ev2     # ~72 menit, hasil: kirim_ev2_r1.zip
CONTROLLERS="static_240 reactvpa" REP=2 bash run_eval.sh ev2
CONTROLLERS="static_240 reactvpa" REP=3 bash run_eval.sh ev2
```
Catatan: static_240 = 2,4 vCPU tetap (puncak 100 user butuh 2,32 vCPU + sedikit margin). reactvpa = rekomendasi persentil + margin, aktuasi in-place, tanpa overload guard.

## 2. Uji persistensi / beban turun -- 6 run, ~1,8 jam
Batas tetap 1,3 vCPU. `drop` = 30 user -> 70 user (3 menit) -> 30 user lagi (7 menit). `control` = 30 user konstan, kontainer baru.
```
REP=1 bash run_persist.sh pr     # 2 run (drop + control), ~36 menit, hasil: kirim_pr_r1.zip
REP=2 bash run_persist.sh pr
REP=3 bash run_persist.sh pr
```
Di akhir tiap run, ringkasan tercetak (`metastable: true/false`, `recovery_s_after_drop`). Apa pun hasilnya, kirim apa adanya; jika tidak bertahan, klaim "metastable" akan saya ubah menjadi "hysteresis/overload".

## 3. Overhead monitoring (paralel, tanpa run tambahan)
Saat run dari langkah 1 (REP=1) sudah berjalan beban puncak (sekitar menit 4 setelah run dimulai), buka terminal LAIN:
```
cd locust && bash run_overhead.sh 600 overhead_r1.csv
```
Selesai 10 menit, ringkasan tercetak (CPU% dan memori telegraf/influxdb/bagisto_core). Kirim `overhead_r1.csv` + teks ringkasan.

## 4. Yang dikirim balik
- `kirim_ev2_r1.zip`, `kirim_ev2_r2.zip`, `kirim_ev2_r3.zip`  (berisi eval_metrics, requests.csv, controller_log, dataset)
- `kirim_pr_r1.zip`, `kirim_pr_r2.zip`, `kirim_pr_r3.zip`
- `overhead_r1.csv` + ringkasannya
- Dari hasil LAMA (bukan seluruh folder results): semua `kirim_ev_r*.zip` (36 run lama) dan zip sweep (`kirim_sw*.zip`, terutama `*_requests.csv`).
Tidak perlu mengirim folder `results/` utuh, `dataset/` utuh, atau log Locust mentah.

Jika ada run gagal/terputus: jalankan ulang perintah yang sama (resume), lalu kirim pesan error-nya.
