"""Pure repair-plan calculation for detected LTS anomalies."""

from __future__ import annotations

from .const import (
    ANOMALY_NEGATIVE_JUMP,
    ANOMALY_ZERO_DROP,
    STRATEGY_ACCEPT_RESET,
    STRATEGY_INTERPOLATE,
    STRATEGY_REMOVE_SPIKE,
)
from .models import Anomaly, PlannedChange, StatPoint


def _neighbor_typical_delta(
    points: list[StatPoint],
    anomaly_ts: float,
    anomalous_timestamps: set[float],
    epsilon: float = 0.001,
) -> float:
    """Estimate a typical normal positive delta from neighboring non-anomalous points."""
    ordered = sorted(points, key=lambda p: p.start_ts)
    idx_map = {p.start_ts: idx for idx, p in enumerate(ordered)}
    idx = idx_map.get(anomaly_ts)
    if idx is None:
        return 0.0

    prev_delta: float | None = None
    for i in range(idx - 1, 0, -1):
        curr = ordered[i]
        prev = ordered[i - 1]
        if curr.start_ts in anomalous_timestamps:
            continue
        if curr.sum is None or prev.sum is None:
            continue
        delta = curr.sum - prev.sum
        if delta >= -epsilon:
            prev_delta = max(delta, 0.0)
            break

    next_delta: float | None = None
    for i in range(idx + 1, len(ordered)):
        curr = ordered[i]
        prev = ordered[i - 1]
        if curr.start_ts in anomalous_timestamps:
            continue
        if curr.sum is None or prev.sum is None:
            continue
        delta = curr.sum - prev.sum
        if delta >= -epsilon:
            next_delta = max(delta, 0.0)
            break

    samples = [d for d in (prev_delta, next_delta) if d is not None]
    if not samples:
        return 0.0
    return sum(samples) / len(samples)


def build_fix_plan(
    anomalies: list[Anomaly],
    series_by_id: dict[str, list[StatPoint]],
    strategy: str = STRATEGY_REMOVE_SPIKE,
    *,
    epsilon: float = 0.001,
) -> list[PlannedChange]:
    """Translate detected anomalies into exact sum adjustments and optional state fixes."""
    if not anomalies:
        return []

    anomalous_ts_by_id: dict[str, set[float]] = {}
    for anomaly in anomalies:
        anomalous_ts_by_id.setdefault(anomaly.statistic_id, set()).add(anomaly.start_ts)

    changes: list[PlannedChange] = []

    for anomaly in anomalies:
        points = series_by_id.get(anomaly.statistic_id, [])
        anomalous_ts = anomalous_ts_by_id.get(anomaly.statistic_id, set())

        if strategy == STRATEGY_INTERPOLATE:
            suggested_delta = _neighbor_typical_delta(
                points, anomaly.start_ts, anomalous_ts, epsilon=epsilon
            )
            new_state = (
                round(anomaly.prev_state + suggested_delta, 6)
                if anomaly.prev_state is not None
                else anomaly.state
            )
            reason = f"Interpolated delta from neighbors ({suggested_delta:.4g})"
        elif strategy == STRATEGY_ACCEPT_RESET:
            # For a genuine meter reset, keep the new post-reset reading as the baseline
            # and eliminate any bogus jump in cumulative sum.
            if anomaly.anomaly_type == ANOMALY_NEGATIVE_JUMP:
                suggested_delta = (
                    max(anomaly.state, 0.0) if anomaly.state is not None else 0.0
                )
                new_state = anomaly.state
                reason = "Accepted meter reset; neutralized negative cumulative jump"
            elif anomaly.anomaly_type == ANOMALY_ZERO_DROP:
                suggested_delta = 0.0
                new_state = anomaly.prev_state
                reason = "Neutralized transient zero drop at meter reset boundary"
            else:
                # For positive spikes after a reset (e.g. old total added on top),
                # neutralize the bogus jump to zero delta.
                suggested_delta = 0.0
                new_state = anomaly.prev_state
                reason = "Neutralized unexpected jump during reset handling"
        else:
            # Default: remove_spike (zero-delta)
            suggested_delta = 0.0
            new_state = anomaly.prev_state if anomaly.prev_state is not None else anomaly.state
            reason = "Removed anomaly delta (set interval delta to 0)"

        adjustment = round(suggested_delta - anomaly.delta_sum, 6)
        if abs(adjustment) <= epsilon and new_state == anomaly.state:
            continue

        changes.append(
            PlannedChange(
                statistic_id=anomaly.statistic_id,
                table=anomaly.table,
                unit_of_measurement=anomaly.unit_of_measurement,
                start_ts=anomaly.start_ts,
                anomaly_type=anomaly.anomaly_type,
                strategy=strategy,
                old_state=anomaly.state,
                new_state=round(new_state, 6) if new_state is not None else None,
                old_sum=anomaly.sum,
                delta_sum=round(anomaly.delta_sum, 6),
                suggested_delta=round(suggested_delta, 6),
                adjustment=adjustment,
                reason=reason,
                local_time=anomaly.local_time,
            )
        )

    # Sort deterministically by statistic_id and ascending UTC timestamp
    changes.sort(key=lambda c: (c.statistic_id, c.start_ts))
    return changes


def simulate_sum_propagation(
    points: list[StatPoint],
    adjustments: list[PlannedChange],
) -> list[StatPoint]:
    """Simulate cumulative sum propagation for verification and unit tests."""
    ordered = sorted(points, key=lambda p: p.start_ts)
    adj_by_ts: dict[float, float] = {}
    state_by_ts: dict[float, float | None] = {}
    for change in adjustments:
        adj_by_ts[change.start_ts] = adj_by_ts.get(change.start_ts, 0.0) + change.adjustment
        if change.new_state is not None:
            state_by_ts[change.start_ts] = change.new_state

    running_adj = 0.0
    result: list[StatPoint] = []
    for point in ordered:
        if point.start_ts in adj_by_ts:
            running_adj += adj_by_ts[point.start_ts]
        new_sum = round(point.sum + running_adj, 6) if point.sum is not None else None
        new_state = state_by_ts.get(point.start_ts, point.state)
        result.append(StatPoint(start_ts=point.start_ts, state=new_state, sum=new_sum))
    return result
