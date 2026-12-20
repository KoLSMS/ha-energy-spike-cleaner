"""Helpers to discover statistic IDs configured in the Home Assistant Energy Dashboard."""

from __future__ import annotations

import logging
from typing import Any

from homeassistant.core import HomeAssistant

_LOGGER = logging.getLogger(__name__)


def _extract_from_sources(sources: list[dict[str, Any]], found: set[str]) -> None:
    """Extract cumulative energy/flow statistic IDs from energy_sources entries."""
    for source in sources:
        if not isinstance(source, dict):
            continue
        source_type = source.get("type")
        if source_type == "grid":
            # Support both current and legacy grid schemas
            for key in ("stat_energy_from", "stat_energy_to"):
                if val := source.get(key):
                    found.add(str(val))
            for flow in source.get("flow_from") or []:
                if isinstance(flow, dict) and (val := flow.get("stat_energy_from")):
                    found.add(str(val))
            for flow in source.get("flow_to") or []:
                if isinstance(flow, dict) and (val := flow.get("stat_energy_to")):
                    found.add(str(val))
        else:
            for key in ("stat_energy_from", "stat_energy_to"):
                if val := source.get(key):
                    found.add(str(val))


async def async_get_energy_dashboard_statistic_ids(hass: HomeAssistant) -> list[str]:
    """Return sorted unique statistic_ids configured in the Energy Dashboard."""
    found: set[str] = set()
    try:
        from homeassistant.components.energy.data import async_get_manager

        manager = await async_get_manager(hass)
        data = manager.data or {}
    except Exception as err:  # pragma: no cover - defensive for stripped HA envs
        _LOGGER.debug("Could not read Energy Dashboard preferences: %s", err)
        return []

    _extract_from_sources(data.get("energy_sources") or [], found)

    for device in data.get("device_consumption") or []:
        if isinstance(device, dict) and (val := device.get("stat_consumption")):
            found.add(str(val))

    for device in data.get("device_consumption_water") or []:
        if isinstance(device, dict) and (val := device.get("stat_consumption")):
            found.add(str(val))

    return sorted(found)
