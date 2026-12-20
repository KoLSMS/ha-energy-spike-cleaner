"""Action button to trigger a read-only Energy Dashboard scan preview."""

from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN, NAME
from .services import async_run_dashboard_scan_preview


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up button entities for Energy Spike & Anomaly Cleaner."""
    async_add_entities([ScanEnergyDashboardButton(entry)])


class ScanEnergyDashboardButton(ButtonEntity):
    """Triggers a read-only preview scan of all Energy Dashboard statistics."""

    _attr_has_entity_name = True
    _attr_translation_key = "scan_preview"
    _attr_icon = "mdi:magnify-scan"

    def __init__(self, entry: ConfigEntry) -> None:
        self._attr_unique_id = f"{entry.entry_id}_scan_preview"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            name=NAME,
            manufacturer="KoLSMS",
            entry_type=DeviceEntryType.SERVICE,
        )

    async def async_press(self) -> None:
        """Execute a read-only scan preview and refresh diagnostic sensors."""
        await async_run_dashboard_scan_preview(self.hass)
