"""Unit tests for anomaly detection logic."""

from __future__ import annotations

from custom_components.energy_spike_cleaner.const import (
    ANOMALY_NEGATIVE_JUMP,
    ANOMALY_OUTLIER,
    ANOMALY_THRESHOLD,
    ANOMALY_ZERO_DROP,
)
from custom_components.energy_spike_cleaner.detector import detect_anomalies
from custom_components.energy_spike_cleaner.models import DetectionConfig, StatPoint


def _hourly_series(deltas: list[float], start_ts: float = 1_760_000_000.0) -> list[StatPoint]:
    points: list[StatPoint] = []
    total = 100.0
    points.append(StatPoint(start_ts=start_ts, state=total, sum=total))
    for i, delta in enumerate(deltas, start=1):
        total = round(total + delta, 6)
        points.append(StatPoint(start_ts=start_ts + i * 3600.0, state=total, sum=total))
    return points


def test_clean_series_returns_no_anomalies() -> None:
    points = _hourly_series([0.5, 0.6, 0.4, 0.5, 0.7] * 8)
    anomalies = detect_anomalies("sensor.plug_energy", points, unit_of_measurement="kWh")
    assert anomalies == []


def test_detects_negative_jump() -> None:
    points = _hourly_series([1.0, 1.0, -50.0, 1.0, 1.0])
    anomalies = detect_anomalies(
        "sensor.grid_energy",
        points,
        DetectionConfig(outlier_enabled=False),
        unit_of_measurement="kWh",
    )
    assert len(anomalies) == 1
    assert anomalies[0].anomaly_type == ANOMALY_NEGATIVE_JUMP
    assert anomalies[0].delta_sum == -50.0


def test_detects_zero_drop_and_recovery() -> None:
    start_ts = 1_760_000_000.0
    points = [
        StatPoint(start_ts=start_ts, state=120.0, sum=120.0),
        StatPoint(start_ts=start_ts + 3600.0, state=121.0, sum=121.0),
        StatPoint(start_ts=start_ts + 7200.0, state=0.0, sum=121.0),
        StatPoint(start_ts=start_ts + 10800.0, state=122.0, sum=122.0),
    ]
    anomalies = detect_anomalies(
        "sensor.plug_energy",
        points,
        DetectionConfig(outlier_enabled=False),
        unit_of_measurement="kWh",
    )
    assert len(anomalies) == 1
    assert anomalies[0].anomaly_type == ANOMALY_ZERO_DROP
    assert anomalies[0].start_ts == start_ts + 7200.0


def test_detects_fixed_threshold_unit_agnostic_m3() -> None:
    points = _hourly_series([0.2, 0.3, 12.0, 0.2])
    anomalies = detect_anomalies(
        "sensor.water_meter",
        points,
        DetectionConfig(max_delta_per_hour=5.0, outlier_enabled=False),
        unit_of_measurement="m³",
    )
    assert len(anomalies) == 1
    assert anomalies[0].anomaly_type == ANOMALY_THRESHOLD
    assert anomalies[0].unit_of_measurement == "m³"


def test_scales_threshold_for_unavailable_gap() -> None:
    start_ts = 1_760_000_000.0
    points = [
        StatPoint(start_ts=start_ts, state=10.0, sum=10.0),
        # 6-hour gap with 18 kWh -> 3 kWh/h, below 5 kWh/h threshold
        StatPoint(start_ts=start_ts + 6 * 3600.0, state=28.0, sum=28.0),
    ]
    anomalies = detect_anomalies(
        "sensor.wallbox_energy",
        points,
        DetectionConfig(max_delta_per_hour=5.0, outlier_enabled=False, scale_for_gaps=True),
        unit_of_measurement="kWh",
    )
    assert anomalies == []

    # Without gap scaling the 18 kWh jump exceeds 5 kWh/h
    anomalies_unscaled = detect_anomalies(
        "sensor.wallbox_energy",
        points,
        DetectionConfig(max_delta_per_hour=5.0, outlier_enabled=False, scale_for_gaps=False),
        unit_of_measurement="kWh",
    )
    assert len(anomalies_unscaled) == 1
    assert anomalies_unscaled[0].anomaly_type == ANOMALY_THRESHOLD


def test_detects_statistical_outlier() -> None:
    deltas = [0.5, 0.6, 0.4, 0.5] * 8 + [25.0] + [0.5] * 4
    points = _hourly_series(deltas)
    anomalies = detect_anomalies(
        "sensor.plug_energy",
        points,
        DetectionConfig(outlier_enabled=True, outlier_factor=10.0, outlier_min_samples=20),
        unit_of_measurement="kWh",
    )
    assert len(anomalies) == 1
    assert anomalies[0].anomaly_type == ANOMALY_OUTLIER
    assert anomalies[0].delta_sum == 25.0


def test_outlier_respects_min_abs_delta_floor() -> None:
    deltas = [0.01, 0.02, 0.01, 0.02] * 8 + [0.4] + [0.01] * 4
    points = _hourly_series(deltas)
    anomalies = detect_anomalies(
        "sensor.plug_energy",
        points,
        DetectionConfig(
            outlier_enabled=True,
            outlier_factor=5.0,
            outlier_min_samples=20,
            outlier_min_abs_delta=1.0,
        ),
        unit_of_measurement="kWh",
    )
    assert anomalies == []
