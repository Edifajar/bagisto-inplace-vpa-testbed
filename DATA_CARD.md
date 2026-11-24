# Data card
- Unit: one run = one container, one scenario; dataset rows are 2 s bins (columns documented in `code/build_dataset.py`).
- Workload: synthetic closed-loop virtual users derived from a recorded browser session; no personal data. Assumed page mix and think time (see paper).
- Run families: `ds`/`dc` (long profile), `dk` (compact profile), `sw*` (limit sweeps; per-phase CPU limits in `limit_schedule.csv`), `ev*` (closed-loop evaluation; `controller_log.csv` has every decision; `ev2*` = right-sized static and VPA-style baselines; repetitions 4 to 6 exist only for reactive_m125 and predrf), `pr*` (persistence test at a fixed 1.3 vCPU limit).
- Known caveats: single laptop (Apple M4, heterogeneous cores), Docker Desktop VM; FPM worker counts before the status-pool change were offset by one (`--fpm-offset`); telemetry holes of 2 to 5 percent are single bins.
