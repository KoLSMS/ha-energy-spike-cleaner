"""Unit tests for repair planning and cumulative sum propagation."""

from __future__ import annotations

from custom_components.energy_spike_cleaner.const import (
    STRATEGY_ACCEPT_RESET,
    STRATEGY_INTERPOLATE,
    STRATEGY_REMOVE_SPIKE,
)
from custom_components.energy_spike_cleaner.detector import detect_anomalies
from custom_components.energy_spike_cleaner.models import DetectionConfig, StatPoint
from custom_components.energy_spike_cleaner.planner import (
    build_fix_plan,
    simulate_sum_propagation,
)


def _series_with_spike() -> list[StatPoint]:
    base = 1_760_000_000.0
    deltas = [1.0, 1.0, 1000.0, 1.0, 1.0]
    points = [StatPoint(start_ts=base, state=10.0, sum=10.0)]
    total = 10.0
    for idx, delta in enumerate(deltas, start=1):
        total += delta
        points.append(StatPoint(start_ts=base + idx * 3600.0, state=total, sum=total))
    return points


def test_remove_spike_sets_delta_to_zero_and_propagates_sum() -> None:
    points = _series_with_spike()
    anomalies = detect_anomalies(
        "sensor.plug",
        points,
        DetectionConfig(max_delta_per_hour=50.0, outlier_enabled=False),
        unit_of_measurement="kWh",
    )
    plan = build_fix_plan(anomalies, {"sensor.plug": points}, strategy=STRATEGY_REMOVE_SPIKE)
    assert len(plan) == 1
    assert plan[0].adjustment == -1000.0
    assert plan[0].new_state == 12.0

    repaired = simulate_sum_propagation(points, plan)
    assert [p.sum for p in repaired] == [10.0, 11.0, 12.0, 12.0, 13.0, 14.0]


def test_interpolate_uses_neighbor_deltas() -> None:
    points = _series_with_spike()
    anomalies = detect_anomalies(
        "sensor.plug",
        points,
        DetectionConfig(max_delta_per_hour=50.0, outlier_enabled=False),
        unit_of_measurement="kWh",
    )
    plan = build_fix_plan(anomalies, {"sensor.plug": points}, strategy=STRATEGY_INTERPOLATE)
    assert len(plan) == 1
    assert plan[0].suggested_delta == 1.0
    assert plan[0].adjustment == -999.0
    assert plan[0].new_state == 13.0

    repaired = simulate_sum_propagation(points, plan)
    assert [p.sum for p in repaired] == [10.0, 11.0, 12.0, 13.0, 14.0, 15.0]


def test_accept_reset_neutralizes_negative_jump() -> None:
    base = 1_760_000_000.0
    points = [
        StatPoint(start_ts=base, state=50.0, sum=50.0),
        StatPoint(start_ts=base + 3600.0, state=51.0, sum=51.0),
        # Meter reset to 0.5 kWh
        StatPoint(start_ts=base + 7200.0, state=0.5, sum=0.5),
        StatPoint(start_ts=base + 10800.0, state=1.5, sum=1.5),
    ]
    anomalies = detect_anomalies(
        "sensor.meter",
        points,
        DetectionConfig(outlier_enabled=False),
        unit_of_measurement="kWh",
    )
    plan = build_fix_plan(anomalies, {"sensor.meter": points}, strategy=STRATEGY_ACCEPT_RESET)
    assert len(plan) == 1
    assert plan[0].suggested_delta == 0.5
    assert plan[0].adjustment == 51.0

    repaired = simulate_sum_propagation(points, plan)
    assert [p.sum for p in repaired] == [50.0, 51.0, 51.5, 52.5]
