"""Action buttons for scanning, repairing, and undoing LTS anomalies."""

from __future__ import annotations

from homeassistant.components import persistent_notification
from homeassistant.components.button import ButtonEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import (
    DATA_SELECTED_ANOMALY,
    DATA_SELECTED_NEGATIVE_JUMP,
    DOMAIN,
    NAME,
    NOTIFICATION_ID,
)
from .services import (
    async_apply_dashboard_fix,
    async_apply_selected_targets,
    async_repair_negative_jumps,
    async_run_dashboard_scan_preview,
    async_undo_latest_backup,
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up button entities for Energy Spike & Anomaly Cleaner."""
    async_add_entities(
        [
            ScanEnergyDashboardButton(entry),
            RepairSelectedAnomalyButton(entry),
            RepairSelectedNegativeJumpButton(entry),
            RepairNegativeJumpsButton(entry),
            ApplyFixButton(entry),
            UndoLatestBackupButton(entry),
        ]
    )


class _BaseCleanerButton(ButtonEntity):
    """Common base for Energy Spike & Anomaly Cleaner buttons."""

    _attr_has_entity_name = True

    def __init__(self, entry: ConfigEntry) -> None:
        self._entry = entry
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            name=NAME,
            manufacturer="KoLSMS",
            entry_type=DeviceEntryType.SERVICE,
        )


class ScanEnergyDashboardButton(_BaseCleanerButton):
    """Triggers a read-only preview scan of all Energy Dashboard statistics."""

    _attr_translation_key = "scan_preview"
    _attr_icon = "mdi:magnify-scan"

    def __init__(self, entry: ConfigEntry) -> None:
        super().__init__(entry)
        self._attr_unique_id = f"{entry.entry_id}_scan_preview"

    async def async_press(self) -> None:
        """Execute a read-only scan preview and create a summary notification."""
        await async_run_dashboard_scan_preview(self.hass)


class RepairSelectedAnomalyButton(_BaseCleanerButton):
    """Repairs only the anomaly currently picked in the Selected anomaly dropdown."""

    _attr_translation_key = "repair_selected"
    _attr_icon = "mdi:wrench-check"

    def __init__(self, entry: ConfigEntry) -> None:
        super().__init__(entry)
        self._attr_unique_id = f"{entry.entry_id}_repair_selected"

    async def async_press(self) -> None:
        """Apply a targeted repair to the selected anomaly with an atomic backup."""
        selected_key: str | None = self.hass.data.get(DOMAIN, {}).get(
            DATA_SELECTED_ANOMALY
        )
        de = (self.hass.config.language or "").lower().startswith("de")
        if not selected_key or "|" not in selected_key:
            persistent_notification.async_create(
                self.hass,
                (
                    "Bitte zuerst scannen und im Auswahlfeld eine Anomalie wählen."
                    if de
                    else "Please run a scan first and pick an anomaly from the dropdown."
                ),
                title=(
                    "Energy Spike Cleaner: Keine Anomalie gewählt"
                    if de
                    else "Energy Spike Cleaner: No anomaly selected"
                ),
                notification_id=NOTIFICATION_ID,
            )
            return
        stat_id, ts_str = selected_key.rsplit("|", 1)
        await async_apply_selected_targets(
            self.hass,
            [{"statistic_id": stat_id, "start_ts": float(ts_str)}],
        )


class RepairSelectedNegativeJumpButton(_BaseCleanerButton):
    """Repairs only the negative jump currently picked in the negative dropdown."""

    _attr_translation_key = "repair_selected_negative_jump"
    _attr_icon = "mdi:wrench-outline"

    def __init__(self, entry: ConfigEntry) -> None:
        super().__init__(entry)
        self._attr_unique_id = f"{entry.entry_id}_repair_selected_negative_jump"

    async def async_press(self) -> None:
        """Apply a targeted repair to the selected negative jump with an atomic backup."""
        selected_key: str | None = self.hass.data.get(DOMAIN, {}).get(
            DATA_SELECTED_NEGATIVE_JUMP
        )
        de = (self.hass.config.language or "").lower().startswith("de")
        if not selected_key or "|" not in selected_key:
            persistent_notification.async_create(
                self.hass,
                (
                    "Bitte zuerst scannen und im Auswahlfeld einen negativen Sprung wählen."
                    if de
                    else "Please run a scan first and pick a negative jump from the dropdown."
                ),
                title=(
                    "Energy Spike Cleaner: Kein negativer Sprung gewählt"
                    if de
                    else "Energy Spike Cleaner: No negative jump selected"
                ),
                notification_id=NOTIFICATION_ID,
            )
            return
        stat_id, ts_str = selected_key.rsplit("|", 1)
        await async_apply_selected_targets(
            self.hass,
            [{"statistic_id": stat_id, "start_ts": float(ts_str)}],
        )


class RepairNegativeJumpsButton(_BaseCleanerButton):
    """Repairs strictly negative_jump anomalies without touching positive outliers."""

    _attr_translation_key = "repair_negative_jumps"
    _attr_icon = "mdi:trending-down"

    def __init__(self, entry: ConfigEntry) -> None:
        super().__init__(entry)
        self._attr_unique_id = f"{entry.entry_id}_repair_negative_jumps"

    async def async_press(self) -> None:
        """Create an atomic backup and repair only negative jumps."""
        await async_repair_negative_jumps(self.hass)


class ApplyFixButton(_BaseCleanerButton):
    """Applies configured repairs with an automatic atomic JSON backup first."""

    _attr_translation_key = "apply_fix"
    _attr_icon = "mdi:database-check"

    def __init__(self, entry: ConfigEntry) -> None:
        super().__init__(entry)
        self._attr_unique_id = f"{entry.entry_id}_apply_fix"

    async def async_press(self) -> None:
        """Create an atomic backup and apply fixes to Energy Dashboard statistics."""
        await async_apply_dashboard_fix(self.hass)


class UndoLatestBackupButton(_BaseCleanerButton):
    """Reverts the newest non-reverted backup snapshot."""

    _attr_translation_key = "undo_latest"
    _attr_icon = "mdi:undo-variant"

    def __init__(self, entry: ConfigEntry) -> None:
        super().__init__(entry)
        self._attr_unique_id = f"{entry.entry_id}_undo_latest"

    async def async_press(self) -> None:
        """Undo the latest active backup and show a summary notification."""
        await async_undo_latest_backup(self.hass)
