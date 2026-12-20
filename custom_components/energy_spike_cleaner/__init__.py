"""Energy Spike & Anomaly Cleaner integration for Home Assistant."""

from __future__ import annotations

from pathlib import Path

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.typing import ConfigType

from .const import DOMAIN, SERVICE_FIX, SERVICE_LIST_BACKUPS, SERVICE_SCAN, SERVICE_UNDO, STORAGE_SUBDIR
from .services import async_register_services

PLATFORMS: list[Platform] = [Platform.BUTTON, Platform.SELECT, Platform.SENSOR]

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)


def _backup_dir(hass: HomeAssistant) -> Path:
    """Return the default backup directory inside Home Assistant's .storage folder."""
    return Path(hass.config.path(".storage", STORAGE_SUBDIR))


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Set up the domain data container."""
    hass.data.setdefault(DOMAIN, {})
    return True


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up Energy Spike & Anomaly Cleaner from a config entry."""
    backup_dir = _backup_dir(hass)
    await async_register_services(hass, backup_dir)
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(_async_update_listener))
    return True


async def _async_update_listener(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Handle options updates cleanly."""
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload a config entry and remove services when no entries remain."""
    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unload_ok and len(hass.config_entries.async_entries(DOMAIN)) <= 1:
        for service in (SERVICE_SCAN, SERVICE_FIX, SERVICE_UNDO, SERVICE_LIST_BACKUPS):
            if hass.services.has_service(DOMAIN, service):
                hass.services.async_remove(DOMAIN, service)
    return unload_ok
