# Changelog

## 1.0.0

- Initial release of **Energy Spike & Anomaly Cleaner** (`energy_spike_cleaner`).
- Unit-agnostic anomaly detection for cumulative `has_sum` statistics: negative jumps, transient zero drops, fixed hourly thresholds (with gap scaling), and robust median/IQR outliers.
- Repair strategies: `remove_spike`, `interpolate`, and `accept_reset`.
- Consistent `sum` propagation via Home Assistant's `async_adjust_statistics` plus optional `state` column update.
- Atomic JSON backups under `.storage/energy_spike_cleaner/backups/` with retention pruning and `undo` (including LIFO overlap warnings).
- Admin services: `scan`, `fix` (`dry_run: true` default), `undo` (`dry_run: true` default), and `list_backups`.
- UI Config Flow, Options Flow, diagnostic sensors, and English/German translations.
