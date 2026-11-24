# Headroom-aware in-place vertical scaling testbed: code and data
Contents: `code/` (load generator, dataset builder, models, controllers, evaluation), `infra/` (Docker, Telegraf, profiles), `data/` (per-run datasets, sweep tables, evaluation metrics, controller logs), `docs/` (environment snapshot).
Secrets were replaced by `CHANGE_ME_INFLUX_TOKEN`; set your own token in `telegraf.conf` and in the scripts, or pass it as a parameter.
The Bagisto application itself is NOT included; install it separately (version recorded in `docs/env_info.txt`).
License: TODO (suggest code: MIT or Apache-2.0; data: CC BY 4.0).
