"""Pure data models for LTS Spike & Anomaly Cleaner."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any


def utc_iso(ts: float) -> str:
    """Format a UTC Unix timestamp as ISO-8601 string."""
    return datetime.fromtimestamp(ts, tz=timezone.utc).isoformat()


@dataclass(frozen=True)
class StatPoint:
    """Single row from statistics or statistics_short_term."""

    start_ts: float
    state: float | None
    sum: float | None


@dataclass(frozen=True)
class DetectionConfig:
    """Unit-agnostic configuration for anomaly detection."""

    detect_negative_jumps: bool = True
    detect_zero_drops: bool = True
    max_delta_per_hour: float = 0.0  # <= 0 disables fixed threshold
    outlier_enabled: bool = True
    outlier_factor: float = 10.0
    outlier_min_samples: int = 24
    outlier_min_abs_delta: float = 1.0
    scale_for_gaps: bool = True
    expected_step_seconds: float = 3600.0
    epsilon: float = 0.001
    zero_drop_min_prev_state: float = 0.1


@dataclass(frozen=True)
class Anomaly:
    """Detected anomaly in a cumulative statistic series."""

    statistic_id: str
    table: str
    unit_of_measurement: str | None
    start_ts: float
    anomaly_type: str
    prev_state: float | None
    state: float | None
    next_state: float | None
    prev_sum: float | None
    sum: float | None
    delta_sum: float
    delta_state: float | None
    gap_hours: float
    confidence: str
    reason: str
    local_time: str | None = None

    def to_dict(self) -> dict[str, Any]:
        """Serialize anomaly for service responses."""
        data = asdict(self)
        data["utc_time"] = utc_iso(self.start_ts)
        return data


@dataclass(frozen=True)
class PlannedChange:
    """Single planned adjustment for one statistic timestamp."""

    statistic_id: str
    table: str
    unit_of_measurement: str | None
    start_ts: float
    anomaly_type: str
    strategy: str
    old_state: float | None
    new_state: float | None
    old_sum: float | None
    delta_sum: float
    suggested_delta: float
    adjustment: float
    reason: str
    local_time: str | None = None

    def to_dict(self) -> dict[str, Any]:
        """Serialize planned change for service responses."""
        data = asdict(self)
        data["utc_time"] = utc_iso(self.start_ts)
        return data


@dataclass(frozen=True)
class BackupEntry:
    """Snapshot of a single applied change for safe undo."""

    statistic_id: str
    table: str
    unit_of_measurement: str | None
    start_ts: float
    old_state: float | None
    new_state: float | None
    old_sum: float | None
    applied_adjustment: float
    state_updated: bool
    sum_applied: bool = True
    state_applied: bool = True
    reverted: bool = False
    sum_reverted: bool = False
    state_reverted: bool = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> BackupEntry:
        state_updated = bool(data.get("state_updated", False))
        reverted = bool(data.get("reverted", False))
        return cls(
            statistic_id=str(data["statistic_id"]),
            table=str(data["table"]),
            unit_of_measurement=data.get("unit_of_measurement"),
            start_ts=float(data["start_ts"]),
            old_state=float(data["old_state"]) if data.get("old_state") is not None else None,
            new_state=float(data["new_state"]) if data.get("new_state") is not None else None,
            old_sum=float(data["old_sum"]) if data.get("old_sum") is not None else None,
            applied_adjustment=float(data["applied_adjustment"]),
            state_updated=state_updated,
            # Backwards-compatible defaults for snapshots created before v1.6.0-beta.5
            sum_applied=bool(data.get("sum_applied", True)),
            state_applied=bool(data.get("state_applied", state_updated)),
            reverted=reverted,
            sum_reverted=bool(data.get("sum_reverted", reverted)),
            state_reverted=bool(data.get("state_reverted", reverted)),
        )


@dataclass(frozen=True)
class BackupRecord:
    """Complete atomic backup record created before a write operation."""

    schema_version: int
    backup_id: str
    created_at: str
    strategy: str
    update_state: bool
    entries: list[BackupEntry] = field(default_factory=list)
    reverted_at: str | None = None

    @property
    def statistic_ids(self) -> list[str]:
        return sorted({entry.statistic_id for entry in self.entries})

    @property
    def total_adjustment(self) -> float:
        return round(sum(entry.applied_adjustment for entry in self.entries), 6)

    @property
    def is_reverted(self) -> bool:
        return self.reverted_at is not None

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "backup_id": self.backup_id,
            "created_at": self.created_at,
            "strategy": self.strategy,
            "update_state": self.update_state,
            "reverted_at": self.reverted_at,
            "entries": [entry.to_dict() for entry in self.entries],
        }

    def to_summary_dict(self) -> dict[str, Any]:
        return {
            "backup_id": self.backup_id,
            "created_at": self.created_at,
            "strategy": self.strategy,
            "update_state": self.update_state,
            "entry_count": len(self.entries),
            "statistic_ids": self.statistic_ids,
            "total_adjustment": self.total_adjustment,
            "reverted_at": self.reverted_at,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> BackupRecord:
        return cls(
            schema_version=int(data.get("schema_version", 1)),
            backup_id=str(data["backup_id"]),
            created_at=str(data["created_at"]),
            strategy=str(data["strategy"]),
            update_state=bool(data.get("update_state", False)),
            entries=[BackupEntry.from_dict(item) for item in data.get("entries", [])],
            reverted_at=data.get("reverted_at"),
        )
