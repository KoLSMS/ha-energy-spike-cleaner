"""Action buttons for scanning, repairing, and undoing LTS anomalies."""

from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN, NAME
from .services import (
    async_apply_dashboard_fix,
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
