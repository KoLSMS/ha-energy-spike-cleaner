"""Constants for the Energy Spike & Anomaly Cleaner integration."""

from __future__ import annotations

from typing import Final

DOMAIN: Final = "energy_spike_cleaner"
NAME: Final = "Energy Spike & Anomaly Cleaner"

STORAGE_SUBDIR: Final = "energy_spike_cleaner/backups"
BACKUP_SCHEMA_VERSION: Final = 1

# Table names in Home Assistant recorder database
TABLE_STATISTICS: Final = "statistics"
TABLE_SHORT_TERM: Final = "statistics_short_term"

# Detection strategies / anomaly types
ANOMALY_NEGATIVE_JUMP: Final = "negative_jump"
ANOMALY_ZERO_DROP: Final = "zero_drop"
ANOMALY_THRESHOLD: Final = "threshold_exceeded"
ANOMALY_OUTLIER: Final = "outlier"

ANOMALY_LABELS_DE: Final[dict[str, str]] = {
    ANOMALY_NEGATIVE_JUMP: "Negativer Sprung",
    ANOMALY_ZERO_DROP: "0-Einbruch",
    ANOMALY_THRESHOLD: "Limit überschritten",
    ANOMALY_OUTLIER: "Ausreißer",
}

ANOMALY_LABELS_EN: Final[dict[str, str]] = {
    ANOMALY_NEGATIVE_JUMP: "Negative jump",
    ANOMALY_ZERO_DROP: "Zero drop",
    ANOMALY_THRESHOLD: "Threshold exceeded",
    ANOMALY_OUTLIER: "Outlier",
}


def localize_anomaly_type(anomaly_type: str, *, is_de: bool) -> str:
    """Return a user-friendly localized label for an anomaly_type code."""
    labels = ANOMALY_LABELS_DE if is_de else ANOMALY_LABELS_EN
    return labels.get(anomaly_type, anomaly_type)

# Repair strategies
STRATEGY_REMOVE_SPIKE: Final = "remove_spike"
STRATEGY_INTERPOLATE: Final = "interpolate"
STRATEGY_ACCEPT_RESET: Final = "accept_reset"

REPAIR_STRATEGIES: Final[tuple[str, ...]] = (
    STRATEGY_REMOVE_SPIKE,
    STRATEGY_INTERPOLATE,
    STRATEGY_ACCEPT_RESET,
)

# Config / options keys
CONF_LOOKBACK_DAYS: Final = "lookback_days"
CONF_DETECT_NEGATIVE_JUMPS: Final = "detect_negative_jumps"
CONF_DETECT_ZERO_DROPS: Final = "detect_zero_drops"
CONF_MAX_DELTA_PER_HOUR: Final = "max_delta_per_hour"
CONF_OUTLIER_ENABLED: Final = "outlier_enabled"
CONF_OUTLIER_FACTOR: Final = "outlier_factor"
CONF_OUTLIER_MIN_SAMPLES: Final = "outlier_min_samples"
CONF_OUTLIER_MIN_ABS_DELTA: Final = "outlier_min_abs_delta"
CONF_DEFAULT_STRATEGY: Final = "default_strategy"
CONF_UPDATE_STATE: Final = "update_state"
CONF_BACKUP_RETENTION_COUNT: Final = "backup_retention_count"
CONF_BACKUP_RETENTION_DAYS: Final = "backup_retention_days"
CONF_EXCLUDED_STATISTICS: Final = "excluded_statistics"
CONF_SENSOR_OVERRIDES: Final = "sensor_overrides"
CONF_OVERRIDE_STATISTIC_ID: Final = "statistic_id"
CONF_OVERRIDE_MAX_DELTA: Final = "max_delta_per_hour"
CONF_OVERRIDE_TARGET: Final = "override_target"
CONF_BACK: Final = "back"
CONF_EPSILON: Final = "epsilon"

# Defaults
DEFAULT_LOOKBACK_DAYS: Final = 90
DEFAULT_DETECT_NEGATIVE_JUMPS: Final = True
DEFAULT_DETECT_ZERO_DROPS: Final = True
DEFAULT_MAX_DELTA_PER_HOUR: Final = 0.0  # 0 = disabled by default (unit-agnostic!)
DEFAULT_OUTLIER_ENABLED: Final = True
DEFAULT_OUTLIER_FACTOR: Final = 10.0
DEFAULT_OUTLIER_MIN_SAMPLES: Final = 24
DEFAULT_OUTLIER_MIN_ABS_DELTA: Final = 1.0
DEFAULT_STRATEGY: Final = STRATEGY_REMOVE_SPIKE
DEFAULT_UPDATE_STATE: Final = False
DEFAULT_BACKUP_RETENTION_COUNT: Final = 20
DEFAULT_BACKUP_RETENTION_DAYS: Final = 90
DEFAULT_EPSILON: Final = 0.001

# Service names
SERVICE_SCAN: Final = "scan"
SERVICE_FIX: Final = "fix"
SERVICE_UNDO: Final = "undo"
SERVICE_LIST_BACKUPS: Final = "list_backups"

# Service fields
ATTR_STATISTIC_IDS: Final = "statistic_ids"
ATTR_START_TIME: Final = "start_time"
ATTR_END_TIME: Final = "end_time"
ATTR_TABLE: Final = "table"
ATTR_STRATEGY: Final = "strategy"
ATTR_DRY_RUN: Final = "dry_run"
ATTR_UPDATE_STATE: Final = "update_state"
ATTR_TARGETS: Final = "targets"
ATTR_BACKUP_ID: Final = "backup_id"
ATTR_MAX_DELTA_PER_HOUR: Final = "max_delta_per_hour"
ATTR_OUTLIER_ENABLED: Final = "outlier_enabled"
ATTR_OUTLIER_FACTOR: Final = "outlier_factor"
ATTR_OUTLIER_MIN_ABS_DELTA: Final = "outlier_min_abs_delta"
ATTR_DETECT_NEGATIVE_JUMPS: Final = "detect_negative_jumps"
ATTR_DETECT_ZERO_DROPS: Final = "detect_zero_drops"
ATTR_SCALE_FOR_GAPS: Final = "scale_for_gaps"
ATTR_MIN_GAP_HOURS: Final = "min_gap_hours"
ATTR_EPSILON: Final = "epsilon"
ATTR_DELETE_AFTER_UNDO: Final = "delete_after_undo"
ATTR_ANOMALY_TYPES: Final = "anomaly_types"

# Signals / runtime data keys
DATA_LAST_SCAN: Final = "last_scan"
DATA_LAST_SCAN_ANOMALIES: Final = "last_scan_anomalies"
DATA_SELECTED_ANOMALY: Final = "selected_anomaly"
DATA_SELECTED_NEGATIVE_JUMP: Final = "selected_negative_jump"
DATA_BACKUP_COUNT: Final = "backup_count"
DATA_BACKUP_SUMMARIES: Final = "backup_summaries"
MAX_BACKUP_SUMMARIES_ATTR: Final = 20
MAX_TOP_ANOMALIES_ATTR: Final = 15
MAX_SELECTABLE_ANOMALIES: Final = 50
NOTIFICATION_ID: Final = f"{DOMAIN}_result"
