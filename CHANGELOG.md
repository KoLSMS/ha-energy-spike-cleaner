# Changelog

## 1.6.0

- **Home Assistant 2027.1 compatibility (dual schema `v1` & `v2`):**
  - Automatically extracts Energy Dashboard statistics from both the legacy `v1` (`<= 2026.12`: `energy_sources`, `device_consumption*` including `device_consumption_gas`) and the new `v2` (`>= 2027.1`: `sources` with `resource`, flat `meter`/`production`, directional `storage`, and `devices`) schemas.
  - Added **heat / district heating** (`resource: "heat"`) support for `v2` sources and devices.
  - Added directional battery statistics (`stat_energy_from_grid`, `stat_energy_from_solar`, `stat_energy_to_home`, `stat_energy_to_grid`; excluding `stat_soc`) for both `v1` (HA 2026.12+) and `v2`.
  - Deliberately skips `electricity`/`home` and `fixed_costs`.
- **Hardened writes, DB verification & crash-safe undo:**
  - Strict `1e-7` post-write sum verification (`min(1e-7, abs(adjustment) / 100.0)`) with bounded polling across recorder `commit_interval`.
  - Persists explicit pending write intents and expected before/after values before every `sum` and `state` write (for both `fix` and `undo`), backwards-compatible with older backup snapshots.
  - Two-phase LIFO `undo`: waits for shielded in-flight state tasks and the recorder queue, resolves all `pending`/`ambiguous` entries and checks regularly applied `sum`/`state` rows (`NULL`-safe) for external conflicts **before** any mutation runs, and reverts newest timestamps first.
  - Restores post-fix sum expectations cleanly after a failed `undo_sum`, preventing false conflicts on retry.
  - Blocks accidental double `undo` and fails loudly on missing `state` rows during both `fix` and `undo`.
  - Handles `asyncio.CancelledError` explicitly, shields in-flight state executor tasks from repeated cancellation, and protects unresolved (`pending`/`ambiguous`) or overlapping backups from pruning and `delete_after_undo`.
- **CI & test coverage:** Updated workflows to Python `3.14` with dual HA testing; **48/48 tests passing** on both HA `2026.12.4` and HA `2027.1.0b0`.

## 1.6.0-beta.6 (HA 2027.1 Beta compatibility)

- Added strict `1e-7` sum verification (`min(1e-7, abs(adjustment) / 100.0)`) after `async_wait_recorder(hass)` with bounded polling across recorder `commit_interval` so delayed SQLite commits are not misclassified as no-ops and tiny no-ops (e.g. `-0.005 kWh`) are reliably rejected.
- Persisted explicit pending write intents **before** every `sum` and `state` write (for both `fix` and `undo`), storing expected before/after values (`pending_op`, `expected_before_sum`, `expected_after_sum`, `sum_state`, `state_pending_op`, `expected_before_state`, `expected_after_state`, `state_status`) in a backwards-compatible format.
- Added **two-phase LIFO undo**:
  - Phase 0 waits for shielded in-flight state update tasks and the recorder queue.
  - Phase 1 (read-only) resolves all `pending`/`ambiguous` `sum` (with commit-window polling) and `state` entries (`NULL`-safe) **and** performs conflict checks on regularly applied rows before any mutation runs — never overwriting external edits.
  - Restores post-fix sum expectations cleanly when a failed `undo_sum` resolves as not executed, preventing false conflicts on retry.
  - Phase 2 reverts entries newest-first (`start_ts` descending) so earlier undos do not shift cumulative sums of later entries.
- Missing `state` rows (`updated_rows == 0`) now fail loudly during both `fix` (preserving `sum_applied=True` for safe undo) and `undo` (never marking reverted or deleting backups).
- Handled `asyncio.CancelledError` explicitly to persist progress atomically and wrapped in-flight state updates in `asyncio.shield` so repeated cancellation cannot abort active DB writers.
- Protected backups with unresolved (`pending`/`ambiguous`) entries from `prune_backups` and `delete_after_undo`, and skipped deletion when newer active overlapping backups exist.
- Expanded `tests/test_services_flow.py` to 48 passing tests across both HA `2026.12.4` and HA `2027.1.0b0` (covering tiny `-0.005` no-ops, commit delay polling, multi-entry ambiguous recovery, cancellation during/after state writes, shielded waiters, external conflicts on regular undo, failed `undo_sum` retry, and prune protection).

## 1.6.0-beta.5 (HA 2027.1 Beta compatibility)

- Added split per-sub-step undo flags (`sum_reverted`, `state_reverted`) in `BackupEntry` (backwards-compatible with older snapshots).
- Persisted `sum_applied`, `state_applied`, `sum_reverted`, and `state_reverted` **immediately and atomically after each individual sub-step**, fixing both intra-entry partial-failure bugs where a state write failure left sum progress unrecorded or caused double sum inversion on retry.
- Added per-instance `asyncio.Lock` serializing concurrent `fix`/`undo` DB mutations.
- Enabled restoring original `state=None` (NULL) values during undo and added warnings when `updated_rows == 0` during undo state restore.
- Added `async_read_statistic_point` post-write / post-undo DB sum verification after `async_wait_recorder(hass)`.
- Added targeted regression tests for both reproduced intra-entry bugs plus `old_state=None` and missing-row warnings.

## 1.6.0-beta.4 (HA 2027.1 Beta compatibility)

- Added per-entry progress flags (`sum_applied`, `state_applied`, `reverted`) in `BackupEntry` (backwards-compatible with older snapshots).
- Hardened `fix` and `undo` against partial failures: progress is persisted atomically on error so subsequent `undo`/retry only reverts entries that were actually applied and never double-inverts.
- Blocked accidental double `undo` (`dry_run=False`) on already-reverted backups with `ServiceValidationError`.
- Added `async_wait_recorder(hass)` (`async_block_till_done`) after `fix` and `undo` so recorder queue tasks finish before returning success.
- Cleared `DATA_LAST_SCAN_ANOMALIES` cache after successful `async_apply_dashboard_fix`.
- Added regression tests covering partial `fix` failure, partial `undo` failure + retry, and blocked double `undo`.

## 1.6.0-beta.3 (HA 2027.1 Beta compatibility)

- Added **heat / district heating** (`resource: "heat"`) support in `energy_sources.py` for both v2 `sources` (`meter`) and `devices` (`stat_consumption`). `resource: "electricity", type: "home"` and `fixed_costs` remain ignored.
- Added end-to-end `fix` and `undo` flow tests in `tests/test_services_flow.py` (`dry_run`, backup-before-write & abort-on-backup-failure, `update_state`, `anomaly_types` filter, `sensor_overrides`, LIFO overlap warning, `reverted_at`, double-undo warning, `delete_after_undo`).
- Added realistic detector edge-case tests in `tests/test_detector.py` (washing machine cycle after standby, EV charger pause/resume across gap, switching jitter vs. `epsilon`).

## 1.6.0-beta.2 (HA 2027.1 Beta compatibility)

- Also extracts directional battery statistics (`stat_energy_from_grid`, `stat_energy_from_solar`, `stat_energy_to_home`, `stat_energy_to_grid`; excluding `stat_soc`) in the **v1** schema (`type: "battery"` on HA 2026.12+).

## 1.6.0-beta.1 (HA 2027.1 Beta compatibility)

- Added dual-schema support in `energy_sources.py` for both Home Assistant `v1` (`<= 2026.12`: `energy_sources`, `device_consumption*` including `device_consumption_gas`) and `v2` (`>= 2027.1`: `sources` with `resource`, flat `meter`/`production`, directional `storage`/battery stats excluding `stat_soc`, and `devices`).
- Deliberately ignores `resource: "heat"`, `resource: "electricity", type: "home"`, and `fixed_costs` until live-tested on HA 2027.1 Beta.
- Added unit tests in `tests/test_energy_sources.py` covering both schemas.
- Updated CI workflows to Python `3.14`, added HA version logging and a non-blocking `Unit tests (HA Beta / pre-release)` job, and added `concurrency:` to `release.yml`.

## 1.5.5

- Replaced README screenshots with authentic Home Assistant light-theme UI renders (`options-menu-real-v155.png`, `scan-notification-real-v155.png`, `device-controls-real-v155.png`).

## 1.5.4

- Aligned `README.md` entity IDs (`negative_jump_selected`, `negative_jump_repair`) and controls screenshot with v1.5.3+ for Marketplace display.

## 1.5.3

- Renamed the negative-jump dropdown and its repair button so the dropdown always sorts directly **above** its button in Home Assistant's alphabetical Controls card (and nothing gets truncated).

## 1.5.2

- Updated `README.md` to match all v1.5.x controls, dropdowns, diagnostic sensors, `outlier_min_abs_delta`, `anomaly_types` filter, and bulk-repair caution note.
- Refreshed all three light-mode English README screenshots to match the current v1.5.2 UI.

## 1.5.1

- Refined diagnostic sensor labels so they read clearly and sort naturally in Home Assistant's alphabetical device card, placing **`Stored backups`** / **`Gespeicherte Backups`** at the bottom.

## 1.5.0

- Split the device-page dropdown into two dedicated lists: **`Selected anomaly (positive)`** (outliers, thresholds, zero drops) and **`Selected negative jump`** (strictly `negative_jump`), each paired with its own single-item repair button.

## 1.4.1

- Clarified the bulk repair button label from **Repair anomalies (with backup)** / **Anomalien reparieren (mit Backup)** to **Repair all anomalies (with backup)** / **Alle Anomalien reparieren (mit Backup)**.

## 1.4.0

- Separated **Negative jumps** (`negative_jump`) from **Positive outliers / limits** (`outlier` + `threshold_exceeded`) with two new diagnostic sensors (both using `RestoreEntity`).
- Added a dedicated **`Repair negative jumps only`** / **`Nur negative Sprünge reparieren`** button on the device page so negative meter glitches can be cleaned in one click without touching normal positive peaks (like washing machine cycles).
- Added optional **`anomaly_types`** filter support to `scan` and `fix` services.

## 1.3.2

- Localized anomaly type labels (`Ausreißer` / `Outlier`, `Negativer Sprung` / `Negative jump`, `0-Einbruch` / `Zero drop`, `Limit überschritten` / `Threshold exceeded`) in the device dropdown, the selective repair checklist, and persistent notifications.

## 1.3.1

- Added **`Selected anomaly`** dropdown (`select`) and **`Repair selected anomaly`** button directly under **Controls** on the device page so individual findings can be picked and repaired without leaving the device view.
- Added **`RestoreEntity`** to **`Last scan anomalies`** so the last scan count and breakdown attributes survive Home Assistant restarts instead of resetting to `unknown`.

## 1.3.0

- Added **Review & repair selected anomalies** / **Einzelne Anomalien prüfen & bereinigen** directly in the **Configure** menu (Options Flow) as a native checkbox list of up to 50 largest detected anomalies — repair only the genuine spikes with an automatic atomic backup.
- Automatically triggers a fresh read-only scan if no cached anomalies exist when opening the selection screen.
- Removes newly repaired items from the cached list immediately and shows a confirmation notification with the `backup_id`.

## 1.2.2

- Replaced the wide 5-column Markdown table in the scan preview notification with a compact mobile/sidebar-friendly bullet list so long `statistic_id`s are never cut off.
- Renamed the undo button from **Undo latest backup** / **Letztes Backup rückgängig machen** to **Undo last repair** / **Letzte Reparatur rückgängig machen**.
- Documented where to inspect scan findings (Notifications sidebar + sensor attributes).

## 1.2.1

- Added clear German and English `data_description` helper texts in Config Flow and Options Flow (`lookback_days`, `max_delta_per_hour`, `outlier_factor`, `outlier_min_abs_delta`, `update_state`).

## 1.2.0

- Added **breakdown attributes** on `Last scan anomalies`: `by_type`, `by_sensor`, and `top_anomalies` (up to 15 largest findings, compact under HA's recorder attribute limit).
- Added readable **persistent notifications** in German/English when pressing the device buttons (Markdown table of findings, affected sensors, and tuning tips).
- Added **`Repair anomalies (with backup)`** and **`Undo latest backup`** buttons directly on the device page alongside `Scan Energy Dashboard (preview)`.
- Added **`outlier_min_abs_delta`** (default `1.0` native unit/h) to eliminate false-positive statistical outliers on tiny normal consumption jumps.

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
