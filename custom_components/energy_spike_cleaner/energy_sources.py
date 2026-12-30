"""Helpers to discover statistic IDs configured in the Home Assistant Energy Dashboard.

Supports both Energy Dashboard storage schemas:
- v1 (Home Assistant <= 2026.12): `energy_sources`, `device_consumption*`
- v2 (Home Assistant >= 2027.1): `sources` (with `resource`), `devices`

Note: `homeassistant.components.energy.websocket_api._with_legacy_keys` only translates
WebSocket responses (`energy/get_prefs`). Direct Python access to
`async_get_manager(hass).data` receives the raw `v2` schema on HA 2027.1+.
"""

from __future__ import annotations

import logging
from typing import Any

from homeassistant.core import HomeAssistant

_LOGGER = logging.getLogger(__name__)

# Battery directional fields (used in v1 `type: "battery"` on HA 2026.12+ and v2 `storage` on HA 2027.1+)
_BATTERY_CHARGE_KEYS: tuple[str, ...] = (
    "stat_energy_to",
    "stat_energy_from_grid",
    "stat_energy_from_solar",
)
_BATTERY_DISCHARGE_KEYS: tuple[str, ...] = (
    "stat_energy_from",
    "stat_energy_to_home",
    "stat_energy_to_grid",
)
_BATTERY_STAT_KEYS: tuple[str, ...] = (
    *_BATTERY_CHARGE_KEYS,
    *_BATTERY_DISCHARGE_KEYS,
)

# Resources intentionally ignored until verified live on HA 2027.1 Beta
_IGNORED_RESOURCES: frozenset[str] = frozenset({"heat"})
_ALLOWED_DEVICE_RESOURCES: frozenset[str] = frozenset({"electricity", "gas", "water"})


def _add_if_present(found: set[str], value: Any) -> None:
    if value:
        found.add(str(value))


def _extract_v1_sources(sources: list[dict[str, Any]], found: set[str]) -> None:
    """Extract cumulative statistic IDs from v1 `energy_sources` entries."""
    for source in sources:
        if not isinstance(source, dict):
            continue
        source_type = source.get("type")
        if source_type == "grid":
            # Support both flat and legacy flow_from/flow_to grid schemas
            _add_if_present(found, source.get("stat_energy_from"))
            _add_if_present(found, source.get("stat_energy_to"))
            for flow in source.get("flow_from") or []:
                if isinstance(flow, dict):
                    _add_if_present(found, flow.get("stat_energy_from"))
            for flow in source.get("flow_to") or []:
                if isinstance(flow, dict):
                    _add_if_present(found, flow.get("stat_energy_to"))
        elif source_type == "battery":
            # Directional battery statistics in HA 2026.12+ (deliberately excludes `stat_soc`)
            for key in _BATTERY_STAT_KEYS:
                _add_if_present(found, source.get(key))
        else:
            _add_if_present(found, source.get("stat_energy_from"))
            _add_if_present(found, source.get("stat_energy_to"))


def _extract_v2_sources(sources: list[dict[str, Any]], found: set[str]) -> None:
    """Extract cumulative statistic IDs from v2 `sources` entries (HA 2027.1+)."""
    for source in sources:
        if not isinstance(source, dict):
            continue
        resource = source.get("resource")
        source_type = source.get("type")

        # Deliberately skip heat and electricity/home until live-tested on HA 2027.1 Beta
        if resource in _IGNORED_RESOURCES:
            continue
        if resource == "electricity" and source_type == "home":
            continue

        if resource == "electricity" and source_type == "storage":
            # Directional battery statistics (deliberately excludes `stat_soc`)
            for key in _BATTERY_STAT_KEYS:
                _add_if_present(found, source.get(key))
            continue

        # meter (electricity, gas, water) and production (electricity)
        if resource in _ALLOWED_DEVICE_RESOURCES:
            _add_if_present(found, source.get("stat_energy_from"))
            _add_if_present(found, source.get("stat_energy_to"))


def _extract_v1_devices(data: dict[str, Any], found: set[str]) -> None:
    """Extract device consumption statistic IDs from v1 preference keys."""
    for key in (
        "device_consumption",
        "device_consumption_water",
        "device_consumption_gas",
    ):
        for device in data.get(key) or []:
            if isinstance(device, dict):
                _add_if_present(found, device.get("stat_consumption"))


def _extract_v2_devices(devices: list[dict[str, Any]], found: set[str]) -> None:
    """Extract device consumption statistic IDs from v2 `devices` entries."""
    for device in devices:
        if not isinstance(device, dict):
            continue
        resource = device.get("resource")
        if resource in _IGNORED_RESOURCES:
            continue
        if resource in _ALLOWED_DEVICE_RESOURCES:
            _add_if_present(found, device.get("stat_consumption"))


def extract_energy_dashboard_statistic_ids(data: dict[str, Any] | None) -> list[str]:
    """Extract sorted unique cumulative statistic IDs from v1 or v2 Energy prefs."""
    if not isinstance(data, dict):
        return []

    found: set[str] = set()

    # v2 schema (HA 2027.1+): top-level `sources` / `devices`
    if "sources" in data or "devices" in data:
        _extract_v2_sources(data.get("sources") or [], found)
        _extract_v2_devices(data.get("devices") or [], found)

    # v1 schema (HA <= 2026.12): top-level `energy_sources` / `device_consumption*`
    if "energy_sources" in data or any(
        key in data
        for key in (
            "device_consumption",
            "device_consumption_water",
            "device_consumption_gas",
        )
    ):
        _extract_v1_sources(data.get("energy_sources") or [], found)
        _extract_v1_devices(data, found)

    # `fixed_costs` intentionally ignored (no `stat_cost` field in v2 schema).
    return sorted(found)


async def async_get_energy_dashboard_statistic_ids(hass: HomeAssistant) -> list[str]:
    """Return sorted unique statistic_ids configured in the Energy Dashboard."""
    try:
        from homeassistant.components.energy.data import async_get_manager

        manager = await async_get_manager(hass)
        data = manager.data or {}
    except Exception as err:  # pragma: no cover - defensive for stripped HA envs
        _LOGGER.debug("Could not read Energy Dashboard preferences: %s", err)
        return []

    return extract_energy_dashboard_statistic_ids(data)
