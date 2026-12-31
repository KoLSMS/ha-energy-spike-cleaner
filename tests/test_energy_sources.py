"""Unit tests for v1 (<= 2026.12) and v2 (>= 2027.1) Energy Dashboard schemas."""

from __future__ import annotations

from custom_components.energy_spike_cleaner.energy_sources import (
    extract_energy_dashboard_statistic_ids,
)


def test_empty_or_invalid_payload() -> None:
    assert extract_energy_dashboard_statistic_ids(None) == []
    assert extract_energy_dashboard_statistic_ids({}) == []


def test_v1_schema_flow_and_all_device_lists() -> None:
    v1_prefs = {
        "energy_sources": [
            {
                "type": "grid",
                "flow_from": [{"stat_energy_from": "sensor.grid_import"}],
                "flow_to": [{"stat_energy_to": "sensor.grid_export"}],
            },
            {"type": "solar", "stat_energy_from": "sensor.solar_prod"},
            {
                "type": "battery",
                "stat_energy_from": "sensor.batt_discharge",
                "stat_energy_to": "sensor.batt_charge",
                "stat_energy_from_grid": "sensor.batt_in_grid",
                "stat_energy_from_solar": "sensor.batt_in_solar",
                "stat_energy_to_home": "sensor.batt_out_home",
                "stat_energy_to_grid": "sensor.batt_out_grid",
                "stat_soc": "sensor.batt_soc",
            },
            {"type": "gas", "stat_energy_from": "sensor.gas_meter"},
            {"type": "water", "stat_energy_from": "sensor.water_meter"},
        ],
        "device_consumption": [{"stat_consumption": "sensor.plug_washer"}],
        "device_consumption_water": [{"stat_consumption": "sensor.water_garden"}],
        "device_consumption_gas": [{"stat_consumption": "sensor.gas_boiler"}],
    }

    assert extract_energy_dashboard_statistic_ids(v1_prefs) == [
        "sensor.batt_charge",
        "sensor.batt_discharge",
        "sensor.batt_in_grid",
        "sensor.batt_in_solar",
        "sensor.batt_out_grid",
        "sensor.batt_out_home",
        "sensor.gas_boiler",
        "sensor.gas_meter",
        "sensor.grid_export",
        "sensor.grid_import",
        "sensor.plug_washer",
        "sensor.solar_prod",
        "sensor.water_garden",
        "sensor.water_meter",
    ]


def test_v1_schema_flat_grid() -> None:
    v1_flat = {
        "energy_sources": [
            {
                "type": "grid",
                "stat_energy_from": "sensor.grid_in",
                "stat_energy_to": "sensor.grid_out",
            }
        ]
    }
    assert extract_energy_dashboard_statistic_ids(v1_flat) == [
        "sensor.grid_in",
        "sensor.grid_out",
    ]


def test_v2_schema_flat_meter_battery_heat_and_ignores_home() -> None:
    v2_prefs = {
        "sources": [
            {
                "resource": "electricity",
                "type": "meter",
                "stat_energy_from": "sensor.grid_in",
                "stat_energy_to": "sensor.grid_out",
                "stat_cost": "sensor.grid_in_cost",
                "stat_compensation": "sensor.grid_out_comp",
                "rate_config": {"stat_rate": "sensor.grid_power"},
            },
            {
                "resource": "electricity",
                "type": "production",
                "stat_energy_from": "sensor.pv_yield",
            },
            {
                "resource": "electricity",
                "type": "storage",
                "stat_energy_to": "sensor.batt_in",
                "stat_energy_from_grid": "sensor.batt_in_grid",
                "stat_energy_from_solar": "sensor.batt_in_solar",
                "stat_energy_from": "sensor.batt_out",
                "stat_energy_to_home": "sensor.batt_out_home",
                "stat_energy_to_grid": "sensor.batt_out_grid",
                "stat_soc": "sensor.batt_soc",
            },
            {
                "resource": "gas",
                "type": "meter",
                "stat_energy_from": "sensor.gas_total",
            },
            {
                "resource": "water",
                "type": "meter",
                "stat_energy_from": "sensor.water_total",
            },
            {
                "resource": "heat",
                "type": "meter",
                "stat_energy_from": "sensor.heat_meter",
            },
            # Intentionally ignored: aggregate electricity/home entry
            {
                "resource": "electricity",
                "type": "home",
                "stat_energy_from": "sensor.home_total",
            },
        ],
        "devices": [
            {"resource": "electricity", "stat_consumption": "sensor.ev_charger"},
            {"resource": "gas", "stat_consumption": "sensor.heating_gas"},
            {"resource": "water", "stat_consumption": "sensor.garden_water"},
            {"resource": "heat", "stat_consumption": "sensor.heat_pump_thermal"},
        ],
        "fixed_costs": [
            {
                "id": "fee_1",
                "resource": "electricity",
                "name": "Grid base fee",
                "number_amount": 12.5,
                "period": "month",
            }
        ],
    }

    assert extract_energy_dashboard_statistic_ids(v2_prefs) == [
        "sensor.batt_in",
        "sensor.batt_in_grid",
        "sensor.batt_in_solar",
        "sensor.batt_out",
        "sensor.batt_out_grid",
        "sensor.batt_out_home",
        "sensor.ev_charger",
        "sensor.garden_water",
        "sensor.gas_total",
        "sensor.grid_in",
        "sensor.grid_out",
        "sensor.heat_meter",
        "sensor.heat_pump_thermal",
        "sensor.heating_gas",
        "sensor.pv_yield",
        "sensor.water_total",
    ]
