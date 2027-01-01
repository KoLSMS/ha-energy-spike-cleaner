<p align="center">
  <img src="custom_components/energy_spike_cleaner/brand/icon.png" alt="Energy Spike &amp; Anomaly Cleaner" width="128" />
</p>

<h1 align="center">Energy Spike &amp; Anomaly Cleaner for Home Assistant</h1>

<p align="center">
  <a href="https://www.home-assistant.io/"><img src="https://img.shields.io/badge/Home%20Assistant-Marketplace-41BDF5.svg" alt="Marketplace" /></a>
  <a href="https://github.com/KoLSMS/ha-energy-spike-cleaner/actions/workflows/validate.yml"><img src="https://github.com/KoLSMS/ha-energy-spike-cleaner/actions/workflows/validate.yml/badge.svg" alt="Validate" /></a>
  <a href="https://github.com/KoLSMS/ha-energy-spike-cleaner/releases"><img src="https://img.shields.io/github/downloads/KoLSMS/ha-energy-spike-cleaner/total.svg" alt="Downloads" /></a>
  <a href="https://ko-fi.com/kolsms"><img src="https://img.shields.io/badge/Buy%20me%20a%20coffee-Ko--fi-FF5E5B.svg?logo=ko-fi&logoColor=white" alt="Buy me a coffee" /></a>
</p>

<p align="center">
  Detect, preview, repair, and undo spikes, zero-drops, and negative jumps in Home Assistant <strong>Long-Term Statistics</strong> (<code>statistics</code> &amp; <code>statistics_short_term</code>) — unit-agnostic for electricity, gas, water, heat, and any other cumulative <code>has_sum</code> sensor.
</p>

<p align="center">
  <sub>Compatible with <strong>Home Assistant 2025.1+</strong> — including both <strong>2026.12</strong> (<code>v1</code>) and <strong>2027.1+</strong> (<code>v2</code>) Energy Dashboard schemas.</sub>
</p>

> [!NOTE]
> **Inspiration & Special Thanks:**  
> Just like [Energy Base Fee](https://github.com/KoLSMS/ha-energy-base-fee) and [Energy Cost Backfill & Fix](https://github.com/KoLSMS/ha-energy-cost-backfill), this integration was inspired by [simon42](https://www.youtube.com/@simon42). Watching his Home Assistant videos over the years sparked the motivation to build clean, UI-based solutions for the Energy Dashboard — first for historic kWh/m³ costs, then for fixed base fees, and now for cleaning broken Long-Term Statistics as well. Thank you for all the incredible Home Assistant content!

## Why?

When a smart plug or meter briefly drops to `0` or reports a phantom peak (for example `+9,999 kWh`) after a power outage, firmware update, or reconnect, it permanently corrupts the cumulative `sum` column in Home Assistant's Long-Term Statistics — and with it, your Energy Dashboard.

Home Assistant's built-in *Developer Tools → Statistics* UI only lets you edit **one hourly point at a time**. **Energy Spike & Anomaly Cleaner** closes this gap:

- **Batch scanning** across explicit `statistic_ids` or automatically across every sensor configured in your **Energy Dashboard** — supports both the `v1` (`<= 2026.12`) and `v2` (`>= 2027.1`) schemas, including electricity, gas, water, heat, and directional battery statistics (while skipping `stat_soc`, `electricity`/`home`, and `fixed_costs`).
- **Unit-agnostic:** Works on any cumulative `has_sum` statistic (`kWh`, `Wh`, `m³`, `L`, …) in its native unit from `statistics_meta`.
- **Dry-run by default:** Both `fix` and `undo` default to `dry_run: true`, returning exact timestamps, old values, deltas, and proposed adjustments before anything is written.
- **Atomic JSON backups & crash-safe undo:** Every write creates an atomic snapshot under `/config/.storage/energy_spike_cleaner/backups/` first (automatically included in Home Assistant backups). If the backup fails, the database is untouched. Each `sum` and `state` write persists a pending intent with expected before/after values beforehand, verifies the committed result with strict `1e-7` precision (polling across recorder `commit_interval`), handles `asyncio.CancelledError` with shielded in-flight state tasks, and never prunes or deletes unresolved (`pending`/`ambiguous`) backups.
- **Safe two-phase LIFO undo & conflict protection:** Before any undo mutation runs, Phase 1 synchronizes the recorder and checks all pending/ambiguous entries **and** all regularly applied `sum` and `state` rows against the database (including `NULL` states and cumulative offsets). If an external edit changed a row, undo aborts safely instead of overwriting it. Phase 2 reverts newest timestamps first (LIFO).
- **Safe recorder API:** Uses Home Assistant's `async_adjust_statistics` for consistent `sum` propagation across `statistics` and `statistics_short_term`, plus an optional `update_state` flag to smooth the stored `state` column as well.

## Features

- **Configurable detection rules:**
  - Negative cumulative jumps (`negative_jump`)
  - Transient zero drops with recovery (`zero_drop`)
  - Fixed hourly threshold in the sensor's native unit (`threshold_exceeded`, `0` = disabled)
  - Robust statistical outlier detection using median & IQR on active positive deltas (`outlier`) with a configurable absolute minimum floor (`outlier_min_abs_delta`, default `1.0` native unit/h) to prevent false alarms on tiny standby jumps
  - Automatic gap scaling so normal consumption after an `unavailable` outage is not flagged as a spike
- **Three repair strategies:**
  - `remove_spike` — removes the phantom delta (sets interval delta to `0`)
  - `interpolate` — replaces the bad delta with the average of neighboring valid deltas
  - `accept_reset` — handles a genuine meter reset cleanly without leaving a huge jump in `sum`
- **DST & timezone safe:** All database comparisons run on UTC epoch `start_ts` while responses include localized ISO timestamps.
- **English & German UI:** Automatically uses German when Home Assistant is set to German, and English for all other languages.
- **Battery & heat ready:** Automatically discovers directional battery statistics (while skipping `stat_soc`) and `heat` / district heating meters alongside electricity, gas, and water.

## Screenshots

<table>
  <tr>
    <td align="center"><strong>1. Configure menu</strong></td>
    <td align="center"><strong>2. Sidebar preview list</strong></td>
    <td align="center"><strong>3. Device &amp; controls</strong></td>
  </tr>
  <tr>
    <td><img src="docs/screenshots/options-menu-real-v155.png" alt="Configure menu" width="260" /></td>
    <td><img src="docs/screenshots/scan-notification-real-v155.png" alt="Sidebar scan preview notification" width="260" /></td>
    <td><img src="docs/screenshots/device-controls-real-v155.png" alt="Device controls and diagnostics" width="260" /></td>
  </tr>
</table>

## Installation

### Home Assistant Marketplace (Custom Repository)

[![Open your Home Assistant instance and open a repository in the Marketplace.](https://my.home-assistant.io/badges/marketplace_repository.svg)](https://my.home-assistant.io/redirect/marketplace_repository/?owner=KoLSMS&repository=ha-energy-spike-cleaner&category=integration)

1. Click the button above (or open *Settings → Marketplace → Custom repositories* and add `https://github.com/KoLSMS/ha-energy-spike-cleaner` as **Integration**).
2. Download **Energy Spike & Anomaly Cleaner**.
3. Restart Home Assistant.

### Manual

Copy `custom_components/energy_spike_cleaner` to `/config/custom_components/` and restart Home Assistant.

## Configuration

[![Open your Home Assistant instance and start setting up a new integration.](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=energy_spike_cleaner)

*Settings → Devices & services → Add integration → Energy Spike & Anomaly Cleaner*

Configure default rules through a **two-step setup wizard** with **Back** navigation (preserving your entries). Later, open **Configure** for a clean menu with *Review & repair selected anomalies* (pick individual spikes via checkboxes!), *Detection rules*, *Repair strategy & state update*, *Backups & retention*, *Per-sensor threshold overrides* (e.g. EV charger vs. smart plug), *Excluded sensors*, and *Save & close* — every sub-screen includes **Back without saving**.

## Services (Admin only)

| Service | Response | Purpose |
|---|---|---|
| `energy_spike_cleaner.scan` | Only | Scan selected sensors (or all Energy Dashboard sensors) and return `anomalies` + `preview_plan`. Supports optional `anomaly_types` filter. |
| `energy_spike_cleaner.fix` | Optional | Preview (`dry_run: true`, default) or apply adjustments with an automatic atomic backup. Supports selective `targets` and `anomaly_types`. |
| `energy_spike_cleaner.undo` | Optional | Preview (`dry_run: true`, default) or revert a previous repair by `backup_id`. Runs a two-phase read-only conflict & recovery check before any mutation, reverts newest timestamps first (LIFO), blocks double undo, and protects unresolved or overlapping backups from deletion. |
| `energy_spike_cleaner.list_backups` | Only | List stored atomic JSON backups sorted newest first. |

### Example: Dry-run scan across the Energy Dashboard

```yaml
action: energy_spike_cleaner.scan
data:
  strategy: remove_spike
```

### Example: Apply fix for a specific sensor

```yaml
action: energy_spike_cleaner.fix
data:
  statistic_ids:
    - sensor.plug_energy
  strategy: remove_spike
  update_state: true
  dry_run: false
```

### Example: Undo a repair

```yaml
action: energy_spike_cleaner.undo
data:
  backup_id: "20261220_080000_a1b2c3"
  dry_run: false
```

> [!CAUTION]
> Repairing statistics modifies Home Assistant's recorder database. Always inspect the scan preview (notification, attributes, or `dry_run: true` response) before calling `fix` with `dry_run: false` or pressing **Repair all anomalies (with backup)**, and create a Home Assistant backup before large batch cleanups.

## Controls & diagnostic entities

| Entity | Purpose |
|---|---|
| `button.energy_spike_cleaner_scan_energy_dashboard_preview` | Runs a read-only preview scan across all configured Energy Dashboard statistics and creates a compact notification. |
| `select.energy_spike_cleaner_selected_anomaly_positive` | Dropdown to pick a single positive / non-negative anomaly (`outlier`, `threshold_exceeded`, `zero_drop`). |
| `button.energy_spike_cleaner_repair_selected_anomaly` | Repairs only the anomaly currently selected in the positive dropdown (with automatic atomic backup). |
| `select.energy_spike_cleaner_negative_jump_selected` | Dropdown to pick a single negative jump (`negative_jump`). |
| `button.energy_spike_cleaner_negative_jump_repair` | Repairs only the negative jump currently selected in the negative dropdown (with automatic atomic backup). |
| `button.energy_spike_cleaner_repair_negative_jumps_only` | Repairs strictly all negative jumps (`negative_jump`) without touching positive outliers or thresholds. |
| `button.energy_spike_cleaner_repair_all_anomalies_with_backup` | Creates an atomic JSON backup and applies configured repairs to all detected Energy Dashboard anomalies. |
| `button.energy_spike_cleaner_undo_last_repair` | Reverts the last applied repair (using the newest active backup) and shows a result notification. |
| `sensor.energy_spike_cleaner_anomalies_negative_last_scan` | Separate count of detected negative jumps from the last scan (restored across restarts). |
| `sensor.energy_spike_cleaner_anomalies_positive_limits` | Separate count of detected positive outliers / threshold breaches (restored across restarts). |
| `sensor.energy_spike_cleaner_anomalies_total_last_scan` | Total anomalies found in the last scan (`by_type`, `by_sensor`, and `top_anomalies` in attributes; restored across restarts). |
| `sensor.energy_spike_cleaner_stored_backups` | Number of stored atomic JSON backups (latest 20 summaries incl. `backup_id` & `reverted_at` in attributes). |

> [!TIP]
> After pressing **Scan Energy Dashboard (preview)**, check **Notifications** in Home Assistant's sidebar for a compact breakdown by type, sensor, and the largest findings — or inspect the attributes of **Anomalies total (last scan)**.

## Support

If this integration helps keep your Energy Dashboard clean and you'd like to buy me a coffee:

[![ko-fi](https://ko-fi.com/img/githubbutton_sm.svg)](https://ko-fi.com/kolsms)

## License

[MIT](LICENSE)
