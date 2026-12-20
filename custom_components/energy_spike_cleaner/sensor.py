"""Lightweight diagnostic sensors for Energy Spike & Anomaly Cleaner."""

from __future__ import annotations

from typing import Any

from homeassistant.components.sensor import SensorEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.restore_state import RestoreEntity

from .const import (
    DATA_BACKUP_COUNT,
    DATA_BACKUP_SUMMARIES,
    DATA_LAST_SCAN,
    DOMAIN,
    NAME,
)
from .services import SIGNAL_STATE_UPDATED


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up diagnostic sensors for the integration."""
    async_add_entities(
        [
            LastScanAnomaliesSensor(entry),
            NegativeJumpsSensor(entry),
            PositiveAnomaliesSensor(entry),
            BackupCountSensor(entry),
        ]
    )


class _BaseCleanerSensor(SensorEntity):
    """Common base for Energy Spike & Anomaly Cleaner diagnostic sensors."""

    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, entry: ConfigEntry) -> None:
        self._entry = entry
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

    @callback
    def _handle_update(self) -> None:
        self.async_write_ha_state()


class LastScanAnomaliesSensor(_BaseCleanerSensor, RestoreEntity):
    """Reports the number of anomalies found during the last scan (restored on restart)."""

    _attr_translation_key = "last_scan_anomalies"
    _attr_icon = "mdi:chart-bell-curve-cumulative"

    def __init__(self, entry: ConfigEntry) -> None:
        super().__init__(entry)
        self._attr_unique_id = f"{entry.entry_id}_last_scan_anomalies"
        self._restored_value: int | None = None
        self._restored_attrs: dict[str, Any] = {}

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        if self.hass.data.get(DOMAIN, {}).get(DATA_LAST_SCAN) is not None:
            return
        last_state = await self.async_get_last_state()
        if last_state is None or last_state.state in ("unknown", "unavailable", ""):
            return
        try:
            self._restored_value = int(float(last_state.state))
        except (TypeError, ValueError):
            self._restored_value = None
        if last_state.attributes:
            self._restored_attrs = dict(last_state.attributes)

    @property
    def native_value(self) -> int | None:
        data = self.hass.data.get(DOMAIN, {}).get(DATA_LAST_SCAN)
        if isinstance(data, dict):
            return int(data.get("anomaly_count", 0))
        return self._restored_value

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        data = self.hass.data.get(DOMAIN, {}).get(DATA_LAST_SCAN)
        if isinstance(data, dict):
            return dict(data)
        return dict(self._restored_attrs)


class _RestoredScanCountSensor(_BaseCleanerSensor, RestoreEntity):
    """Base diagnostic sensor reading a count key from DATA_LAST_SCAN with restore."""

    _count_key: str

    def __init__(self, entry: ConfigEntry, suffix: str) -> None:
        super().__init__(entry)
        self._attr_unique_id = f"{entry.entry_id}_{suffix}"
        self._restored_value: int | None = None

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        if self.hass.data.get(DOMAIN, {}).get(DATA_LAST_SCAN) is not None:
            return
        last_state = await self.async_get_last_state()
        if last_state is None or last_state.state in ("unknown", "unavailable", ""):
            return
        try:
            self._restored_value = int(float(last_state.state))
        except (TypeError, ValueError):
            self._restored_value = None

    @property
    def native_value(self) -> int | None:
        data = self.hass.data.get(DOMAIN, {}).get(DATA_LAST_SCAN)
        if isinstance(data, dict):
            return int(data.get(self._count_key, 0))
        return self._restored_value


class NegativeJumpsSensor(_RestoredScanCountSensor):
    """Reports the number of negative_jump anomalies from the last scan."""

    _attr_translation_key = "negative_jumps"
    _attr_icon = "mdi:trending-down"
    _count_key = "negative_jump_count"

    def __init__(self, entry: ConfigEntry) -> None:
        super().__init__(entry, "negative_jumps")


class PositiveAnomaliesSensor(_RestoredScanCountSensor):
    """Reports the number of positive outlier/threshold anomalies from the last scan."""

    _attr_translation_key = "positive_anomalies"
    _attr_icon = "mdi:trending-up"
    _count_key = "positive_anomaly_count"

    def __init__(self, entry: ConfigEntry) -> None:
        super().__init__(entry, "positive_anomalies")


class BackupCountSensor(_BaseCleanerSensor):
    """Reports the number of stored atomic JSON backups."""

    _attr_translation_key = "backup_count"
    _attr_icon = "mdi:backup-restore"

    def __init__(self, entry: ConfigEntry) -> None:
        super().__init__(entry)
        self._attr_unique_id = f"{entry.entry_id}_backup_count"

    @property
    def native_value(self) -> int:
        return int(self.hass.data.get(DOMAIN, {}).get(DATA_BACKUP_COUNT, 0))

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        summaries = self.hass.data.get(DOMAIN, {}).get(DATA_BACKUP_SUMMARIES, [])
        return {"backups": list(summaries) if isinstance(summaries, list) else []}
