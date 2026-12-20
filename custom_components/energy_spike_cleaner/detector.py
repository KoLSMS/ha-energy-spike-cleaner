"""Pure, unit-agnostic anomaly detection for Long-Term Statistics."""

from __future__ import annotations

import math
from statistics import median

from .const import (
    ANOMALY_NEGATIVE_JUMP,
    ANOMALY_OUTLIER,
    ANOMALY_THRESHOLD,
    ANOMALY_ZERO_DROP,
    TABLE_STATISTICS,
)
from .models import Anomaly, DetectionConfig, StatPoint


def _percentile(sorted_values: list[float], p: float) -> float:
    """Linear-interpolated percentile for a pre-sorted non-empty list."""
    if len(sorted_values) == 1:
        return sorted_values[0]
    pos = (len(sorted_values) - 1) * p
    low = math.floor(pos)
    high = math.ceil(pos)
    if low == high:
        return sorted_values[low]
    weight = pos - low
    return sorted_values[low] * (1.0 - weight) + sorted_values[high] * weight


def compute_robust_upper_bound(
    positive_hourly_deltas: list[float],
    factor: float,
    min_samples: int,
) -> float | None:
    """Compute a robust upper bound using median and IQR on active positive deltas.

    Idle hours (delta <= 0) are excluded beforehand so always-on/intermittent sensors
    do not collapse the median to 0.
    """
    if len(positive_hourly_deltas) < min_samples:
        return None
    sorted_vals = sorted(positive_hourly_deltas)
    med = _percentile(sorted_vals, 0.5)
    q1 = _percentile(sorted_vals, 0.25)
    q3 = _percentile(sorted_vals, 0.75)
    iqr = max(q3 - q1, 0.0)
    # Combine factor * median and median + factor * IQR to stay resilient when IQR == 0
    return max(med * factor, med + iqr * factor)


def _find_next_state(points: list[StatPoint], idx: int) -> float | None:
    """Return the next non-None state after index idx, if any."""
    for j in range(idx + 1, len(points)):
        if points[j].state is not None:
            return points[j].state
    return None


def detect_anomalies(
    statistic_id: str,
    points: list[StatPoint],
    config: DetectionConfig | None = None,
    *,
    table: str = TABLE_STATISTICS,
    unit_of_measurement: str | None = None,
) -> list[Anomaly]:
    """Detect spikes, negative jumps, zero drops, and statistical outliers in a series.

    Points are sorted by UTC start_ts internally. Works unit-agnostically on any
    cumulative (`has_sum`) statistic.
    """
    cfg = config or DetectionConfig()
    if len(points) < 2:
        return []

    ordered = sorted(points, key=lambda p: p.start_ts)
    step_seconds = cfg.expected_step_seconds if cfg.expected_step_seconds > 0 else 3600.0
    eps = abs(cfg.epsilon)

    # First pass: collect normalized positive deltas for robust outlier detection
    positive_hourly_deltas: list[float] = []
    intervals: list[tuple[int, StatPoint, StatPoint, float, float | None, float]] = []

    for i in range(1, len(ordered)):
        prev = ordered[i - 1]
        curr = ordered[i]
        if prev.sum is None or curr.sum is None:
            continue
        dt_seconds = curr.start_ts - prev.start_ts
        if dt_seconds <= 0:
            continue
        gap_hours = max(dt_seconds / 3600.0, step_seconds / 3600.0)
        delta_sum = curr.sum - prev.sum
        delta_state: float | None = None
        if prev.state is not None and curr.state is not None:
            delta_state = curr.state - prev.state
        intervals.append((i, prev, curr, delta_sum, delta_state, gap_hours))

        if delta_sum > eps:
            norm_delta = delta_sum / gap_hours if cfg.scale_for_gaps else delta_sum
            positive_hourly_deltas.append(norm_delta)

    outlier_bound: float | None = None
    series_median: float | None = None
    if cfg.outlier_enabled and len(positive_hourly_deltas) >= cfg.outlier_min_samples:
        series_median = median(positive_hourly_deltas)
        outlier_bound = compute_robust_upper_bound(
            positive_hourly_deltas,
            factor=cfg.outlier_factor,
            min_samples=cfg.outlier_min_samples,
        )

    anomalies: list[Anomaly] = []
    unit_label = f" {unit_of_measurement}" if unit_of_measurement else ""

    for idx, prev, curr, delta_sum, delta_state, gap_hours in intervals:
        next_state = _find_next_state(ordered, idx)
        scale = gap_hours if cfg.scale_for_gaps else 1.0

        # 1. Zero-drop pattern (reboot/firmware glitch where state briefly drops to 0)
        if (
            cfg.detect_zero_drops
            and prev.state is not None
            and curr.state is not None
            and prev.state > cfg.zero_drop_min_prev_state
            and abs(curr.state) <= eps
            and next_state is not None
            and next_state >= prev.state * 0.5
        ):
            anomalies.append(
                Anomaly(
                    statistic_id=statistic_id,
                    table=table,
                    unit_of_measurement=unit_of_measurement,
                    start_ts=curr.start_ts,
                    anomaly_type=ANOMALY_ZERO_DROP,
                    prev_state=prev.state,
                    state=curr.state,
                    next_state=next_state,
                    prev_sum=prev.sum,
                    sum=curr.sum,
                    delta_sum=round(delta_sum, 6),
                    delta_state=round(delta_state, 6) if delta_state is not None else None,
                    gap_hours=round(gap_hours, 4),
                    confidence="high",
                    reason=(
                        f"State dropped from {prev.state:.4g} to {curr.state:.4g}{unit_label} "
                        f"and recovered to {next_state:.4g}{unit_label}"
                    ),
                )
            )
            continue

        # 2. Negative jump in cumulative sum
        if cfg.detect_negative_jumps and delta_sum < -eps:
            anomalies.append(
                Anomaly(
                    statistic_id=statistic_id,
                    table=table,
                    unit_of_measurement=unit_of_measurement,
                    start_ts=curr.start_ts,
                    anomaly_type=ANOMALY_NEGATIVE_JUMP,
                    prev_state=prev.state,
                    state=curr.state,
                    next_state=next_state,
                    prev_sum=prev.sum,
                    sum=curr.sum,
                    delta_sum=round(delta_sum, 6),
                    delta_state=round(delta_state, 6) if delta_state is not None else None,
                    gap_hours=round(gap_hours, 4),
                    confidence="high",
                    reason=f"Negative cumulative delta of {delta_sum:.4g}{unit_label}",
                )
            )
            continue

        # 3. Fixed threshold exceeded (optional, scaled by gap duration if enabled)
        if cfg.max_delta_per_hour > 0:
            effective_threshold = cfg.max_delta_per_hour * scale
            if delta_sum > effective_threshold + eps:
                anomalies.append(
                    Anomaly(
                        statistic_id=statistic_id,
                        table=table,
                        unit_of_measurement=unit_of_measurement,
                        start_ts=curr.start_ts,
                        anomaly_type=ANOMALY_THRESHOLD,
                        prev_state=prev.state,
                        state=curr.state,
                        next_state=next_state,
                        prev_sum=prev.sum,
                        sum=curr.sum,
                        delta_sum=round(delta_sum, 6),
                        delta_state=round(delta_state, 6) if delta_state is not None else None,
                        gap_hours=round(gap_hours, 4),
                        confidence="high",
                        reason=(
                            f"Delta {delta_sum:.4g}{unit_label} exceeded threshold "
                            f"{effective_threshold:.4g}{unit_label} (gap {gap_hours:.2g}h)"
                        ),
                    )
                )
                continue

        # 4. Statistical outlier (median/IQR) with absolute minimum floor
        if outlier_bound is not None and delta_sum > eps:
            norm_delta = delta_sum / scale
            effective_bound = max(outlier_bound, cfg.outlier_min_abs_delta)
            if norm_delta > effective_bound + eps:
                anomalies.append(
                    Anomaly(
                        statistic_id=statistic_id,
                        table=table,
                        unit_of_measurement=unit_of_measurement,
                        start_ts=curr.start_ts,
                        anomaly_type=ANOMALY_OUTLIER,
                        prev_state=prev.state,
                        state=curr.state,
                        next_state=next_state,
                        prev_sum=prev.sum,
                        sum=curr.sum,
                        delta_sum=round(delta_sum, 6),
                        delta_state=round(delta_state, 6) if delta_state is not None else None,
                        gap_hours=round(gap_hours, 4),
                        confidence="medium",
                        reason=(
                            f"Normalized delta {norm_delta:.4g}{unit_label}/h exceeded "
                            f"robust bound {effective_bound:.4g}{unit_label}/h "
                            f"(median {series_median:.4g}{unit_label}/h)"
                        ),
                    )
                )

    return anomalies
