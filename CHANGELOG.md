# Changelog

## 1.1.0

- Added a **menu-based Options Flow** (`Detection rules`, `Repair strategy & state update`, `Backups & retention`, `Per-sensor threshold overrides`, `Excluded sensors`, `Save & close`) with **Back without saving** on every step.
- Converted the **Config Flow** into a clean 2-step setup wizard with **Back** navigation that preserves entered values.
- Added **per-sensor `max_delta_per_hour` overrides** configurable directly in the UI (e.g. EV charger vs. smart plug).
- Added a read-only **`Scan Energy Dashboard (preview)` button** on the device page.
- Exposed the latest 20 backup summaries (including `backup_id` and `reverted_at`) as attributes on **`Stored backups`**.
- Tracked **`reverted_at`** on backup snapshots after `undo` (excluding reverted backups from LIFO overlap warnings) and added optional **`delete_after_undo`** (default `false`).

## 1.0.0

- Initial release of **Energy Spike & Anomaly Cleaner** (`energy_spike_cleaner`).
- Unit-agnostic anomaly detection for cumulative `has_sum` statistics: negative jumps, transient zero drops, fixed hourly thresholds (with gap scaling), and robust median/IQR outliers.
- Repair strategies: `remove_spike`, `interpolate`, and `accept_reset`.
- Consistent `sum` propagation via Home Assistant's `async_adjust_statistics` plus optional `state` column update.
- Atomic JSON backups under `.storage/energy_spike_cleaner/backups/` with retention pruning and `undo` (including LIFO overlap warnings).
- Admin services: `scan`, `fix` (`dry_run: true` default), `undo` (`dry_run: true` default), and `list_backups`.
- UI Config Flow, Options Flow, diagnostic sensors, and English/German translations.
