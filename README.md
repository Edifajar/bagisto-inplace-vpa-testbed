# In-place vertical scaling near the container throttling cliff: testbed, data, and analysis

Code and data for the paper *Balancing CPU Allocation and Latency Near the Container Throttling Cliff*.
The testbed is a Bagisto e-commerce stack (Nginx + PHP-FPM, MariaDB, Redis) in Docker. Its CPU limit is changed in place with `docker update` (median 36 ms) by a controller running next to a Locust closed-loop workload.

## Repository layout

| Path | Content |
|---|---|
| `code/` | Load generator (`locustfile.py`, `shapes.py`), dataset builder, features and models, controllers (`controller.py`), plant simulator, run scripts (`run_*.sh`), per-run metrics (`eval_metrics.py`) |
| `code/analysis/` | Scripts that regenerate the numbers, tables and figure of the paper from `data/` (see below) |
| `infra/` | `docker-compose.yml`, `Dockerfile`, `telegraf.conf`, CPU profiles |
| `data/runs/<run_id>/` | Raw per-run outputs: `requests.csv`, `controller_log.csv`, `limit_schedule.csv`, `meta.json`, `eval_metrics.json`, `persist_metrics.json` (persistence runs only) |
| `data/dataset/<run_id>.csv` | Telegraf/InfluxDB metrics aligned on a 2 s grid (`cpu_pct`, `throttled_periods`, `cfs_periods`, `fpm_queue`, ...) |
| `data/models/` | Cross-validation report of the forecasting models |
| `docs/` | Environment snapshot (`env_info.txt`) |
| `DATA_CARD.md`, `SHA256SUMS` | Data description and checksums |

## Run families (`<run_id>` prefixes)

| Prefix | Purpose |
|---|---|
| `ds_`, `dc_`, `dk_` | Calibration and replicate runs (ramp / spike / wave); `dk_*` pairs and `ds_`/`dc_` pairs are used for the noise floor |
| `sw_`, `sw2_`, `sw3_` | CPU-limit sweeps at fixed user counts: 54 test phases for the cliff analysis (`*smoke*` are dry runs) |
| `ev_<controller>_<scenario>_r<N>` | Controller evaluation, 14 min, scenarios `spike` and `wave` |
| `ev2_static_240_*`, `ev2_reactvpa_*` | Right-sized static 2.4 vCPU and VPA-style baselines |
| `pr_drop_r*`, `pr_control_r*` | Persistence test (fixed 1.3 vCPU, 30 -> 70 -> 30 users) and its control |
| `cal*` | Short calibration runs |

Controllers: `static` (3.0 vCPU), `static_240`, `reactutil`, `reactvpa`, `reactive` (margin 1.10), `reactive_m125`, `predlin` (ridge), `predrf` (random forest). Main evaluation: 60 runs.

`requests.csv` columns: `ts` (request start, epoch s), `rt_ms` (response time), `status` (0 = client-side failure/timeout), `ok` (1/0), `vid` (virtual-user page-view id, empty for non-page requests), plus the request name. A page view is the span from the first request to the end of the last request sharing a `vid`.

## Reproducing the analysis

Python 3.10+, `numpy pandas scipy matplotlib`. No Docker is needed for the analysis; the scripts only read `data/`. Run from `code/analysis/`:

```bash
cd code/analysis
python summarize_eval.py       --data ../../data --out ../../analysis_out   # all_runs.csv, table3.csv, paired_tests.txt  (Table III, paired tests)
python make_figure_frontier.py --runs ../../analysis_out/all_runs.csv --out ../../analysis_out   # frontier figure
python sweep_cpu_per_request.py --data ../../data --out ../../analysis_out  # CPU per request and timeout share per sweep phase
python noise_floor.py          --data ../../data                            # forecasting noise floor (2 / 4 / 10 s windows)
python persist_summary.py      --data ../../data                            # persistence test
python overhead_summary.py     ../../data/overhead_r*.csv                   # monitoring overhead (if the overhead CSVs are included)
```

Expected checkpoints: 60 evaluation runs; Predictive (RF) vs Reactive 1.25, wave scenario, mean CPU limit: lower in 6/6 pairs (exact Wilcoxon p = 0.031), SLO violation not significant (p = 0.25 spike, 0.875 wave); 54 sweep phases; forecasting noise floor about 10-15 CPU points at the 4 s target and 6-9 at 10 s.

Definitions: SLO violation = a 10 s window with page-view p95 > 500 ms; collapse = at least 3 consecutive windows above 3 s. The safe-limit rule is `L = 0.35 + 1.7 * D` vCPU with `D = 0.0116` vCPU per concurrent user.

## Re-running the experiments

See `code/INSTRUKSI_RUN_WAJIB.md` (run order and parameters for the evaluation, persistence and overhead runs). The Bagisto application is **not** included; install it separately (version in `docs/env_info.txt`) and load your own catalog (`catalog.json` holds the product IDs used by the workload).

Secrets were replaced by placeholders: `CHANGE_ME_INFLUX_TOKEN`, `CHANGE_ME` (database / InfluxDB init passwords) and `YOUR_ORG` (InfluxDB organisation). Set your own values in `infra/telegraf.conf`, the compose file and the scripts. Timings depend on the host; the paper's numbers come from one Docker Desktop (Linux VM) host, so absolute latencies will differ on other machines while the cliff shape should remain.

## License and citation

Code: MIT. Data: CC BY 4.0. (Confirm before making the repository public.)
Citation details will be added after the paper is published.
