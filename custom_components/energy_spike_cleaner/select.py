"""Select entity for picking a single detected anomaly on the device page."""

from __future__ import annotations

from typing import Any

from homeassistant.components.select import SelectEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import (
    DATA_LAST_SCAN_ANOMALIES,
    DATA_SELECTED_ANOMALY,
    DOMAIN,
    NAME,
    localize_anomaly_type,
)
from .services import SIGNAL_STATE_UPDATED

EMPTY_OPTION = "—"


def format_anomaly_option(item: dict[str, Any], *, is_de: bool = False) -> str:
    """Format a cached anomaly entry as a readable dropdown label."""
    unit = f" {item['unit_of_measurement']}" if item.get("unit_of_measurement") else ""
    when = str(item.get("local_time") or "")[:16].replace("T", " ")
    type_label = localize_anomaly_type(str(item["anomaly_type"]), is_de=is_de)
    return (
        f"{when} · {item['statistic_id']} · "
        f"{float(item['delta_sum']):g}{unit} ({type_label})"
    )


def _option_map(hass: HomeAssistant) -> dict[str, dict[str, Any]]:
    cached: list[dict[str, Any]] = list(
        hass.data.get(DOMAIN, {}).get(DATA_LAST_SCAN_ANOMALIES) or []
    )
    is_de = (hass.config.language or "").lower().startswith("de")
    mapping: dict[str, dict[str, Any]] = {}
    for item in cached:
        label = format_anomaly_option(item, is_de=is_de)
        # Ensure uniqueness if two identical labels ever occur
        unique_label = label
        suffix = 2
        while unique_label in mapping:
            unique_label = f"{label} #{suffix}"
            suffix += 1
        mapping[unique_label] = item
    return mapping


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up select entities for Energy Spike & Anomaly Cleaner."""
    async_add_entities([SelectedAnomalySelect(entry)])


class SelectedAnomalySelect(SelectEntity):
    """Allows choosing a single anomaly directly from the device page."""

    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_translation_key = "selected_anomaly"
    _attr_icon = "mdi:format-list-bulleted"

    def __init__(self, entry: ConfigEntry) -> None:
        self._attr_unique_id = f"{entry.entry_id}_selected_anomaly"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            name=NAME,
            manufacturer="KoLSMS",
            entry_type=DeviceEntryType.SERVICE,
        )

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass, SIGNAL_STATE_UPDATED, self._handle_update
            )
        )
        self._sync_default_selection()

    def _sync_default_selection(self) -> None:
        mapping = _option_map(self.hass)
        domain_data = self.hass.data.setdefault(DOMAIN, {})
        current_key: str | None = domain_data.get(DATA_SELECTED_ANOMALY)
        valid_keys = {
            f"{item['statistic_id']}|{item['start_ts']}" for item in mapping.values()
        }
        if current_key and current_key in valid_keys:
            return
        if mapping:
            first_item = next(iter(mapping.values()))
            domain_data[DATA_SELECTED_ANOMALY] = (
                f"{first_item['statistic_id']}|{first_item['start_ts']}"
            )
        else:
            domain_data[DATA_SELECTED_ANOMALY] = None

    @callback
    def _handle_update(self) -> None:
        self._sync_default_selection()
        self.async_write_ha_state()

    @property
    def options(self) -> list[str]:
        mapping = _option_map(self.hass)
        return list(mapping.keys()) if mapping else [EMPTY_OPTION]

    @property
    def current_option(self) -> str | None:
        mapping = _option_map(self.hass)
        if not mapping:
            return EMPTY_OPTION
        current_key = self.hass.data.get(DOMAIN, {}).get(DATA_SELECTED_ANOMALY)
        for label, item in mapping.items():
            if f"{item['statistic_id']}|{item['start_ts']}" == current_key:
                return label
        first_label = next(iter(mapping.keys()))
        first_item = mapping[first_label]
        self.hass.data.setdefault(DOMAIN, {})[DATA_SELECTED_ANOMALY] = (
            f"{first_item['statistic_id']}|{first_item['start_ts']}"
        )
        return first_label

    async def async_select_option(self, option: str) -> None:
        mapping = _option_map(self.hass)
        item = mapping.get(option)
        if item is not None:
            self.hass.data.setdefault(DOMAIN, {})[DATA_SELECTED_ANOMALY] = (
                f"{item['statistic_id']}|{item['start_ts']}"
            )
        else:
            self.hass.data.setdefault(DOMAIN, {})[DATA_SELECTED_ANOMALY] = None
        self.async_write_ha_state()
