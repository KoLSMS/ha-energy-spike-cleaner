"""Admin services for scanning, fixing, and undoing LTS anomalies."""

from __future__ import annotations

import asyncio
from collections import Counter
from datetime import datetime, timedelta
import logging
from pathlib import Path
from typing import Any

import voluptuous as vol

from homeassistant.components import persistent_notification
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, ServiceCall, ServiceResponse, SupportsResponse
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.service import async_register_admin_service
from homeassistant.util import dt as dt_util

from .backup import (
    create_backup,
    delete_backup,
    find_newer_overlapping_backups,
    list_backups,
    load_backup,
    mark_backup_reverted,
    prune_backups,
    update_backup_record,
)
from .const import (
    ANOMALY_NEGATIVE_JUMP,
    ANOMALY_OUTLIER,
    ANOMALY_THRESHOLD,
    ANOMALY_ZERO_DROP,
    ATTR_ANOMALY_TYPES,
    ATTR_BACKUP_ID,
    ATTR_DELETE_AFTER_UNDO,
    ATTR_DETECT_NEGATIVE_JUMPS,
    ATTR_DETECT_ZERO_DROPS,
    ATTR_DRY_RUN,
    ATTR_END_TIME,
    ATTR_EPSILON,
    ATTR_MAX_DELTA_PER_HOUR,
    ATTR_OUTLIER_ENABLED,
    ATTR_OUTLIER_FACTOR,
    ATTR_OUTLIER_MIN_ABS_DELTA,
    ATTR_SCALE_FOR_GAPS,
    ATTR_START_TIME,
    ATTR_STATISTIC_IDS,
    ATTR_STRATEGY,
    ATTR_TABLE,
    ATTR_TARGETS,
    ATTR_UPDATE_STATE,
    CONF_BACKUP_RETENTION_COUNT,
    CONF_BACKUP_RETENTION_DAYS,
    CONF_DEFAULT_STRATEGY,
    CONF_DETECT_NEGATIVE_JUMPS,
    CONF_DETECT_ZERO_DROPS,
    CONF_EPSILON,
    CONF_EXCLUDED_STATISTICS,
    CONF_LOOKBACK_DAYS,
    CONF_MAX_DELTA_PER_HOUR,
    CONF_OUTLIER_ENABLED,
    CONF_OUTLIER_FACTOR,
    CONF_OUTLIER_MIN_ABS_DELTA,
    CONF_OUTLIER_MIN_SAMPLES,
    CONF_SENSOR_OVERRIDES,
    CONF_UPDATE_STATE,
    DATA_BACKUP_COUNT,
    DATA_BACKUP_SUMMARIES,
    DATA_LAST_SCAN,
    DATA_LAST_SCAN_ANOMALIES,
    DEFAULT_BACKUP_RETENTION_COUNT,
    DEFAULT_BACKUP_RETENTION_DAYS,
    DEFAULT_DETECT_NEGATIVE_JUMPS,
    DEFAULT_DETECT_ZERO_DROPS,
    DEFAULT_EPSILON,
    DEFAULT_LOOKBACK_DAYS,
    DEFAULT_MAX_DELTA_PER_HOUR,
    DEFAULT_OUTLIER_ENABLED,
    DEFAULT_OUTLIER_FACTOR,
    DEFAULT_OUTLIER_MIN_ABS_DELTA,
    DEFAULT_OUTLIER_MIN_SAMPLES,
    DEFAULT_STRATEGY,
    DEFAULT_UPDATE_STATE,
    DOMAIN,
    MAX_BACKUP_SUMMARIES_ATTR,
    MAX_SELECTABLE_ANOMALIES,
    MAX_TOP_ANOMALIES_ATTR,
    NOTIFICATION_ID,
    REPAIR_STRATEGIES,
    SERVICE_FIX,
    SERVICE_LIST_BACKUPS,
    SERVICE_SCAN,
    SERVICE_UNDO,
    TABLE_SHORT_TERM,
    TABLE_STATISTICS,
    localize_anomaly_type,
)
from .detector import detect_anomalies
from .energy_sources import async_get_energy_dashboard_statistic_ids
from .models import Anomaly, BackupEntry, BackupRecord, DetectionConfig, PlannedChange
from .planner import build_fix_plan
from .recorder_io import (
    apply_sum_adjustment,
    async_list_sum_statistics,
    async_load_statistics_series,
    async_read_statistic_point,
    async_update_statistic_state,
    async_wait_recorder,
)

_LOGGER = logging.getLogger(__name__)

SIGNAL_STATE_UPDATED = f"{DOMAIN}_state_updated"

_COMMON_SCAN_FIELDS: dict[Any, Any] = {
    vol.Optional(ATTR_STATISTIC_IDS): vol.All(cv.ensure_list, [cv.string]),
    vol.Optional(ATTR_START_TIME): cv.datetime,
    vol.Optional(ATTR_END_TIME): cv.datetime,
    vol.Optional(ATTR_TABLE, default=TABLE_STATISTICS): vol.In(
        [TABLE_STATISTICS, TABLE_SHORT_TERM]
    ),
    vol.Optional(ATTR_DETECT_NEGATIVE_JUMPS): cv.boolean,
    vol.Optional(ATTR_DETECT_ZERO_DROPS): cv.boolean,
    vol.Optional(ATTR_MAX_DELTA_PER_HOUR): vol.Coerce(float),
    vol.Optional(ATTR_OUTLIER_ENABLED): cv.boolean,
    vol.Optional(ATTR_OUTLIER_FACTOR): vol.All(vol.Coerce(float), vol.Range(min=1.5)),
    vol.Optional(ATTR_OUTLIER_MIN_ABS_DELTA): vol.All(
        vol.Coerce(float), vol.Range(min=0.0)
    ),
    vol.Optional(ATTR_SCALE_FOR_GAPS, default=True): cv.boolean,
    vol.Optional(ATTR_EPSILON): vol.All(vol.Coerce(float), vol.Range(min=0.0)),
    vol.Optional(ATTR_STRATEGY): vol.In(REPAIR_STRATEGIES),
    vol.Optional(ATTR_ANOMALY_TYPES): vol.All(
        cv.ensure_list,
        [vol.In([ANOMALY_NEGATIVE_JUMP, ANOMALY_ZERO_DROP, ANOMALY_THRESHOLD, ANOMALY_OUTLIER])],
    ),
}

SERVICE_SCAN_SCHEMA = vol.Schema(_COMMON_SCAN_FIELDS)

SERVICE_FIX_SCHEMA = vol.Schema(
    {
        **_COMMON_SCAN_FIELDS,
        vol.Optional(ATTR_TARGETS): vol.All(
            cv.ensure_list,
            [
                vol.Schema(
                    {
                        vol.Required("statistic_id"): cv.string,
                        vol.Required("start_ts"): vol.Coerce(float),
                    }
                )
            ],
        ),
        vol.Optional(ATTR_UPDATE_STATE): cv.boolean,
        vol.Optional(ATTR_DRY_RUN, default=True): cv.boolean,
    }
)

SERVICE_UNDO_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_BACKUP_ID): cv.string,
        vol.Optional(ATTR_DRY_RUN, default=True): cv.boolean,
        vol.Optional(ATTR_DELETE_AFTER_UNDO, default=False): cv.boolean,
    }
)

SERVICE_LIST_BACKUPS_SCHEMA = vol.Schema({})


def _get_entry_settings(hass: HomeAssistant) -> dict[str, Any]:
    """Read active config entry options (with defaults as fallback)."""
    entries: list[ConfigEntry] = hass.config_entries.async_entries(DOMAIN)
    merged: dict[str, Any] = {}
    if entries:
        entry = entries[0]
        merged.update(entry.data)
        merged.update(entry.options)
    return merged


def _build_detection_config(
    settings: dict[str, Any],
    call_data: dict[str, Any],
    table: str,
) -> DetectionConfig:
    step_seconds = 300.0 if table == TABLE_SHORT_TERM else 3600.0
    return DetectionConfig(
        detect_negative_jumps=bool(
            call_data.get(
                ATTR_DETECT_NEGATIVE_JUMPS,
                settings.get(CONF_DETECT_NEGATIVE_JUMPS, DEFAULT_DETECT_NEGATIVE_JUMPS),
            )
        ),
        detect_zero_drops=bool(
            call_data.get(
                ATTR_DETECT_ZERO_DROPS,
                settings.get(CONF_DETECT_ZERO_DROPS, DEFAULT_DETECT_ZERO_DROPS),
            )
        ),
        max_delta_per_hour=float(
            call_data.get(
                ATTR_MAX_DELTA_PER_HOUR,
                settings.get(CONF_MAX_DELTA_PER_HOUR, DEFAULT_MAX_DELTA_PER_HOUR),
            )
        ),
        outlier_enabled=bool(
            call_data.get(
                ATTR_OUTLIER_ENABLED,
                settings.get(CONF_OUTLIER_ENABLED, DEFAULT_OUTLIER_ENABLED),
            )
        ),
        outlier_factor=float(
            call_data.get(
                ATTR_OUTLIER_FACTOR,
                settings.get(CONF_OUTLIER_FACTOR, DEFAULT_OUTLIER_FACTOR),
            )
        ),
        outlier_min_samples=int(
            settings.get(CONF_OUTLIER_MIN_SAMPLES, DEFAULT_OUTLIER_MIN_SAMPLES)
        ),
        outlier_min_abs_delta=float(
            call_data.get(
                ATTR_OUTLIER_MIN_ABS_DELTA,
                settings.get(
                    CONF_OUTLIER_MIN_ABS_DELTA, DEFAULT_OUTLIER_MIN_ABS_DELTA
                ),
            )
        ),
        scale_for_gaps=bool(call_data.get(ATTR_SCALE_FOR_GAPS, True)),
        expected_step_seconds=step_seconds,
        epsilon=float(
            call_data.get(ATTR_EPSILON, settings.get(CONF_EPSILON, DEFAULT_EPSILON))
        ),
    )


def _format_local(ts: float) -> str:
    return dt_util.as_local(datetime.fromtimestamp(ts, tz=dt_util.UTC)).isoformat()


def _attach_local_time_anomaly(anomaly: Anomaly) -> Anomaly:
    return Anomaly(
        **{
            **anomaly.__dict__,
            "local_time": _format_local(anomaly.start_ts),
        }
    )


def _attach_local_time_change(change: PlannedChange) -> PlannedChange:
    return PlannedChange(
        **{
            **change.__dict__,
            "local_time": _format_local(change.start_ts),
        }
    )


async def _resolve_statistic_ids(
    hass: HomeAssistant,
    settings: dict[str, Any],
    explicit_ids: list[str] | None,
) -> tuple[list[str], list[str]]:
    """Determine target statistic_ids and return (ids, warnings)."""
    warnings: list[str] = []
    excluded = set(settings.get(CONF_EXCLUDED_STATISTICS) or [])

    if explicit_ids:
        candidates = [sid for sid in explicit_ids if sid]
    else:
        candidates = await async_get_energy_dashboard_statistic_ids(hass)
        if not candidates:
            warnings.append(
                "No Energy Dashboard statistics found. Pass statistic_ids explicitly."
            )

    available_sum_stats = await async_list_sum_statistics(hass)
    resolved: list[str] = []
    for sid in dict.fromkeys(candidates):
        if sid in excluded and not explicit_ids:
            continue
        if sid not in available_sum_stats:
            warnings.append(f"Skipped {sid}: not found or has_sum is false.")
            continue
        resolved.append(sid)
    return resolved, warnings


async def _run_scan(
    hass: HomeAssistant,
    call_data: dict[str, Any],
) -> tuple[list[Anomaly], list[PlannedChange], dict[str, list], list[str], dict[str, Any]]:
    settings = _get_entry_settings(hass)
    table: str = call_data.get(ATTR_TABLE, TABLE_STATISTICS)
    strategy: str = call_data.get(
        ATTR_STRATEGY, settings.get(CONF_DEFAULT_STRATEGY, DEFAULT_STRATEGY)
    )
    config = _build_detection_config(settings, call_data, table)

    start_time: datetime | None = call_data.get(ATTR_START_TIME)
    end_time: datetime | None = call_data.get(ATTR_END_TIME)
    if start_time is None:
        lookback_days = int(settings.get(CONF_LOOKBACK_DAYS, DEFAULT_LOOKBACK_DAYS))
        if lookback_days > 0:
            start_time = dt_util.utcnow() - timedelta(days=lookback_days)

    statistic_ids, warnings = await _resolve_statistic_ids(
        hass, settings, call_data.get(ATTR_STATISTIC_IDS)
    )
    series_map = await async_load_statistics_series(
        hass,
        statistic_ids,
        start_time=start_time,
        end_time=end_time,
        table=table,
    )

    overrides = settings.get(CONF_SENSOR_OVERRIDES) or {}
    has_explicit_threshold = ATTR_MAX_DELTA_PER_HOUR in call_data

    all_anomalies: list[Anomaly] = []
    points_by_id: dict[str, list] = {}
    for stat_id in statistic_ids:
        series = series_map.get(stat_id)
        if series is None or not series.points:
            continue
        points_by_id[stat_id] = series.points
        sensor_cfg = config
        if (
            not has_explicit_threshold
            and isinstance(overrides, dict)
            and stat_id in overrides
        ):
            try:
                override_max = float(overrides[stat_id])
                sensor_cfg = DetectionConfig(
                    **{**config.__dict__, "max_delta_per_hour": override_max}
                )
            except (TypeError, ValueError):
                pass
        detected = detect_anomalies(
            stat_id,
            series.points,
            config=sensor_cfg,
            table=table,
            unit_of_measurement=series.unit_of_measurement,
        )
        all_anomalies.extend(_attach_local_time_anomaly(a) for a in detected)

    allowed_types = call_data.get(ATTR_ANOMALY_TYPES)
    if allowed_types:
        allowed_set = set(allowed_types)
        all_anomalies = [a for a in all_anomalies if a.anomaly_type in allowed_set]

    plan = [
        _attach_local_time_change(c)
        for c in build_fix_plan(
            all_anomalies,
            points_by_id,
            strategy=strategy,
            epsilon=config.epsilon,
        )
    ]

    meta = {
        "table": table,
        "strategy": strategy,
        "scanned_count": len(points_by_id),
        "start_time": dt_util.as_utc(start_time).isoformat() if start_time else None,
        "end_time": dt_util.as_utc(end_time).isoformat() if end_time else None,
    }
    return all_anomalies, plan, points_by_id, warnings, meta


def _update_backup_state(hass: HomeAssistant, backup_dir: Path) -> int:
    records = list_backups(backup_dir)
    domain_data = hass.data.setdefault(DOMAIN, {})
    domain_data[DATA_BACKUP_COUNT] = len(records)
    domain_data[DATA_BACKUP_SUMMARIES] = [
        {
            "backup_id": r.backup_id,
            "created_at": r.created_at,
            "strategy": r.strategy,
            "entry_count": len(r.entries),
            "statistic_ids": r.statistic_ids,
            "total_adjustment": r.total_adjustment,
            "reverted_at": r.reverted_at,
        }
        for r in records[:MAX_BACKUP_SUMMARIES_ATTR]
    ]
    return len(records)


def _build_scan_summary(
    meta: dict[str, Any],
    anomalies: list[Anomaly],
    plan: list[PlannedChange],
) -> dict[str, Any]:
    """Build a compact, recorder-safe summary dict with sensor/type breakdowns."""
    by_type = dict(Counter(a.anomaly_type for a in anomalies))
    by_sensor = dict(Counter(a.statistic_id for a in anomalies).most_common(20))
    adj_by_key = {(c.statistic_id, c.start_ts): c.adjustment for c in plan}
    top = sorted(anomalies, key=lambda a: abs(a.delta_sum), reverse=True)[
        :MAX_TOP_ANOMALIES_ATTR
    ]
    top_anomalies = [
        {
            "statistic_id": a.statistic_id,
            "local_time": a.local_time,
            "type": a.anomaly_type,
            "delta": a.delta_sum,
            "adjustment": adj_by_key.get((a.statistic_id, a.start_ts)),
            "unit": a.unit_of_measurement,
        }
        for a in top
    ]
    return {
        **meta,
        "anomaly_count": len(anomalies),
        "negative_jump_count": by_type.get(ANOMALY_NEGATIVE_JUMP, 0),
        "positive_anomaly_count": by_type.get(ANOMALY_OUTLIER, 0)
        + by_type.get(ANOMALY_THRESHOLD, 0),
        "zero_drop_count": by_type.get(ANOMALY_ZERO_DROP, 0),
        "planned_change_count": len(plan),
        "total_suggested_adjustment": round(sum(c.adjustment for c in plan), 6),
        "by_type": by_type,
        "by_sensor": by_sensor,
        "top_anomalies": top_anomalies,
    }


def _is_de(hass: HomeAssistant) -> bool:
    return (hass.config.language or "").lower().startswith("de")


def _notify_scan_preview(
    hass: HomeAssistant, summary: dict[str, Any], warnings: list[str]
) -> None:
    """Create a human-readable persistent notification summarizing the scan."""
    de = _is_de(hass)
    count = int(summary.get("anomaly_count", 0))
    scanned = int(summary.get("scanned_count", 0))
    if count == 0:
        title = (
            "Energy Spike Cleaner: Keine Anomalien"
            if de
            else "Energy Spike Cleaner: No anomalies"
        )
        msg = (
            f"{scanned} Energie-Dashboard-Statistiken geprüft – keine Anomalien gefunden."
            if de
            else f"Scanned {scanned} Energy Dashboard statistics — no anomalies found."
        )
        persistent_notification.async_create(
            hass, msg, title=title, notification_id=NOTIFICATION_ID
        )
        return

    lines: list[str] = []
    if de:
        title = f"Energy Spike Cleaner: {count} Anomalien (Vorschau)"
        lines.append(
            f"**{scanned}** Statistiken geprüft (`{summary.get('strategy')}`) – "
            f"**{count}** Anomalien gefunden. *Es wurde noch nichts geändert.*"
        )
        lines.append("")
        lines.append("**Nach Typ:** " + ", ".join(f"`{localize_anomaly_type(k, is_de=True)}`: {v}" for k, v in summary.get("by_type", {}).items()))
        lines.append("")
        lines.append("**Nach Sensor:**")
    else:
        title = f"Energy Spike Cleaner: {count} anomalies (preview)"
        lines.append(
            f"Scanned **{scanned}** statistics (`{summary.get('strategy')}`) — "
            f"**{count}** anomalies found. *Nothing was modified yet.*"
        )
        lines.append("")
        lines.append("**By type:** " + ", ".join(f"`{localize_anomaly_type(k, is_de=False)}`: {v}" for k, v in summary.get("by_type", {}).items()))
        lines.append("")
        lines.append("**By sensor:**")

    for sid, cnt in list(summary.get("by_sensor", {}).items())[:10]:
        lines.append(f"- `{sid}`: **{cnt}**")

    top = summary.get("top_anomalies") or []
    if top:
        lines.append("")
        lines.append("**Größte Treffer:**" if de else "**Largest anomalies:**")
        adj_label = "Korrektur" if de else "Adjustment"
        for item in top[:10]:
            unit = f" {item['unit']}" if item.get("unit") else ""
            when = str(item.get("local_time") or "")[:16].replace("T", " ")
            adj = item.get("adjustment")
            adj_str = f" ({adj_label}: **{adj:g}{unit}**)" if adj is not None else ""
            lines.append(
                f"- **{when}** · `{localize_anomaly_type(str(item['type']), is_de=de)}`\n"
                f"  `{item['statistic_id']}`: **{item['delta']:g}{unit}**{adj_str}"
            )

    if warnings:
        lines.append("")
        lines.append("**Hinweise:**" if de else "**Warnings:**")
        for w in warnings[:5]:
            lines.append(f"- {w}")

    lines.append("")
    if de:
        lines.append(
            "Tipp: Falls viele Fehlalarme dabei sind, prüfe in den **Optionen** "
            "das *Mindest-Delta für Ausreißer*, den *Ausreißer-Faktor* oder "
            "schließe einzelne Sensoren aus."
        )
    else:
        lines.append(
            "Tip: If many look like false positives, adjust *Minimum delta for outliers*, "
            "*Outlier factor*, or exclude sensors in **Configure**."
        )

    persistent_notification.async_create(
        hass, "\n".join(lines), title=title, notification_id=NOTIFICATION_ID
    )


SUM_VERIFY_TOLERANCE = 1e-7
DEFAULT_COMMIT_WAIT_SECONDS = 2.0
COMMIT_POLL_INTERVAL_SECONDS = 0.05


def _commit_wait_seconds(hass: HomeAssistant) -> float:
    """Return bounded post-write wait accounting for recorder commit_interval."""
    try:
        from homeassistant.components.recorder import get_instance

        interval = getattr(get_instance(hass), "commit_interval", None)
        if isinstance(interval, (int, float)) and interval > 0:
            return min(max(float(interval) + 1.0, DEFAULT_COMMIT_WAIT_SECONDS), 10.0)
    except Exception:
        pass
    return DEFAULT_COMMIT_WAIT_SECONDS


def _sum_tolerance(adjustment: float) -> float:
    """Return strict absolute tolerance smaller than any accepted adjustment."""
    abs_adj = abs(adjustment)
    if abs_adj == 0.0:
        return SUM_VERIFY_TOLERANCE
    return min(SUM_VERIFY_TOLERANCE, abs_adj / 100.0)


def _states_match(
    a: float | None,
    b: float | None,
    tol: float = SUM_VERIFY_TOLERANCE,
) -> bool:
    """Compare optional statistic state values safely (supports None/NULL)."""
    if a is None or b is None:
        return a is None and b is None
    return abs(a - b) <= tol


async def _poll_sum_resolution(
    hass: HomeAssistant,
    *,
    statistic_id: str,
    start_ts: float,
    table: str,
    expected_before: float,
    expected_after: float,
    tolerance: float,
) -> tuple[str, float | None]:
    """Poll DB after recorder sync until expected_after appears or window expires.

    Returns ("after", actual), ("before", actual), or ("ambiguous", actual_or_none).
    """
    deadline = asyncio.get_running_loop().time() + _commit_wait_seconds(hass)
    while True:
        try:
            current = await async_read_statistic_point(
                hass,
                statistic_id=statistic_id,
                start_ts=start_ts,
                table=table,
            )
        except Exception:
            return "ambiguous", None

        if current is None or current.sum is None:
            return "ambiguous", None
        if abs(current.sum - expected_after) <= tolerance:
            return "after", current.sum
        if abs(current.sum - expected_before) > tolerance:
            return "ambiguous", current.sum

        remaining = deadline - asyncio.get_running_loop().time()
        if remaining <= 0:
            return "before", current.sum
        await asyncio.sleep(min(COMMIT_POLL_INTERVAL_SECONDS, remaining))


async def _read_required_sum(
    hass: HomeAssistant,
    *,
    statistic_id: str,
    start_ts: float,
    table: str,
    context: str,
) -> float:
    """Read current cumulative sum from DB or raise ServiceValidationError."""
    point = await async_read_statistic_point(
        hass,
        statistic_id=statistic_id,
        start_ts=start_ts,
        table=table,
    )
    if point is None or point.sum is None:
        raise ServiceValidationError(
            f"Cannot verify {context} for {statistic_id} at {start_ts}: "
            "statistic row missing or sum is NULL."
        )
    return point.sum


async def _apply_and_verify_sum_change(
    hass: HomeAssistant,
    *,
    statistic_id: str,
    start_ts: float,
    adjustment: float,
    before_sum: float,
    unit_of_measurement: str | None,
    table: str,
) -> str:
    """Apply a sum adjustment and poll until the DB commit is observable.

    Returns one of:
      - "verified": DB sum matches before_sum + adjustment within strict tolerance.
      - "pending": DB sum still equals before_sum after bounded commit wait;
        caller must keep pending_op / ambiguous status instead of discarding it.
      - "ambiguous": post-write read failed, row missing/NULL, or unexpected value.
    """
    tolerance = _sum_tolerance(adjustment)
    expected = before_sum + adjustment

    apply_sum_adjustment(
        hass,
        statistic_id=statistic_id,
        start_ts=start_ts,
        adjustment=adjustment,
        unit_of_measurement=unit_of_measurement,
    )
    await async_wait_recorder(hass)

    deadline = asyncio.get_running_loop().time() + _commit_wait_seconds(hass)
    while True:
        try:
            after = await async_read_statistic_point(
                hass,
                statistic_id=statistic_id,
                start_ts=start_ts,
                table=table,
            )
        except Exception:
            return "ambiguous"

        if after is None or after.sum is None:
            return "ambiguous"

        if abs(after.sum - expected) <= tolerance:
            return "verified"
        if abs(after.sum - before_sum) > tolerance:
            return "ambiguous"

        remaining = deadline - asyncio.get_running_loop().time()
        if remaining <= 0:
            return "pending"
        await asyncio.sleep(min(COMMIT_POLL_INTERVAL_SECONDS, remaining))


def _get_mutation_lock(hass: HomeAssistant) -> asyncio.Lock:
    """Return a per-instance asyncio.Lock serializing fix/undo DB mutations."""
    domain_data = hass.data.setdefault(DOMAIN, {})
    lock = domain_data.get("mutation_lock")
    if not isinstance(lock, asyncio.Lock):
        lock = asyncio.Lock()
        domain_data["mutation_lock"] = lock
    return lock


def _get_inflight_state_tasks(hass: HomeAssistant) -> set[asyncio.Task[Any]]:
    """Return set of in-flight state update tasks that must settle before recovery."""
    domain_data = hass.data.setdefault(DOMAIN, {})
    tasks = domain_data.get("inflight_state_tasks")
    if not isinstance(tasks, set):
        tasks = set()
        domain_data["inflight_state_tasks"] = tasks
    return tasks


async def _await_inflight_state_tasks(hass: HomeAssistant) -> None:
    """Wait until any previously cancelled in-flight state executor jobs finish.

    Shielding prevents a repeated cancellation on the waiter from propagating
    cancellation into the underlying DB writer tasks.
    """
    tasks = _get_inflight_state_tasks(hass)
    if not tasks:
        return
    await asyncio.shield(asyncio.gather(*list(tasks), return_exceptions=True))


async def _run_state_update_tracked(
    hass: HomeAssistant,
    *,
    statistic_id: str,
    start_ts: float,
    new_state: float | None,
    table: str,
) -> int:
    """Execute async_update_statistic_state via a tracked task resilient to cancellation."""
    tasks = _get_inflight_state_tasks(hass)
    task: asyncio.Task[int] = asyncio.create_task(
        async_update_statistic_state(
            hass,
            statistic_id=statistic_id,
            start_ts=start_ts,
            new_state=new_state,
            table=table,
        )
    )
    tasks.add(task)
    task.add_done_callback(tasks.discard)
    return await asyncio.shield(task)


async def _execute_fix_internal(
    hass: HomeAssistant,
    backup_dir: Path,
    call_data: dict[str, Any],
) -> dict[str, Any]:
    dry_run: bool = bool(call_data.get(ATTR_DRY_RUN, True))
    if dry_run:
        return await _execute_fix_locked(hass, backup_dir, call_data)
    async with _get_mutation_lock(hass):
        await _await_inflight_state_tasks(hass)
        return await _execute_fix_locked(hass, backup_dir, call_data)


async def _execute_fix_locked(
    hass: HomeAssistant,
    backup_dir: Path,
    call_data: dict[str, Any],
) -> dict[str, Any]:
    settings = _get_entry_settings(hass)
    dry_run: bool = bool(call_data.get(ATTR_DRY_RUN, True))
    update_state: bool = bool(
        call_data.get(
            ATTR_UPDATE_STATE,
            settings.get(CONF_UPDATE_STATE, DEFAULT_UPDATE_STATE),
        )
    )
    targets = call_data.get(ATTR_TARGETS)

    _anomalies, plan, _points, warnings, meta = await _run_scan(hass, call_data)

    if targets:
        allowed = {(t["statistic_id"], float(t["start_ts"])) for t in targets}
        plan = [c for c in plan if (c.statistic_id, c.start_ts) in allowed]

    if not plan:
        return {
            "applied": False,
            "dry_run": dry_run,
            "backup_id": None,
            "summary": {**meta, "change_count": 0, "total_adjustment": 0.0},
            "changes": [],
            "warnings": warnings,
        }

    total_adjustment = round(sum(c.adjustment for c in plan), 6)
    if dry_run:
        return {
            "applied": False,
            "dry_run": True,
            "backup_id": None,
            "summary": {
                **meta,
                "change_count": len(plan),
                "total_adjustment": total_adjustment,
                "update_state": update_state,
            },
            "changes": [c.to_dict() for c in plan],
            "warnings": warnings,
        }

    backup_entries = [
        BackupEntry(
            statistic_id=c.statistic_id,
            table=c.table,
            unit_of_measurement=c.unit_of_measurement,
            start_ts=c.start_ts,
            old_state=c.old_state,
            new_state=c.new_state if update_state else c.old_state,
            old_sum=c.old_sum,
            applied_adjustment=c.adjustment,
            state_updated=bool(update_state and c.new_state is not None),
            sum_applied=False,
            state_applied=False,
            reverted=False,
            sum_reverted=False,
            state_reverted=False,
        )
        for c in plan
    ]
    try:
        backup_record = await hass.async_add_executor_job(
            lambda: create_backup(
                backup_dir,
                strategy=meta["strategy"],
                update_state=update_state,
                entries=backup_entries,
            )
        )
    except Exception as err:
        raise ServiceValidationError(
            f"Backup failed; database was not modified: {err}"
        ) from err

    applied_entries = list(backup_entries)

    async def _persist_fix_progress() -> None:
        progress_record = BackupRecord(
            schema_version=backup_record.schema_version,
            backup_id=backup_record.backup_id,
            created_at=backup_record.created_at,
            strategy=backup_record.strategy,
            update_state=backup_record.update_state,
            entries=applied_entries,
            reverted_at=None,
        )
        await hass.async_add_executor_job(
            update_backup_record, backup_dir, progress_record
        )

    try:
        for idx, change in enumerate(plan):
            entry = applied_entries[idx]
            if abs(change.adjustment) > 0:
                before_sum = await _read_required_sum(
                    hass,
                    statistic_id=change.statistic_id,
                    start_ts=change.start_ts,
                    table=change.table,
                    context="sum adjustment",
                )
                expected_after = before_sum + change.adjustment
                # Persist pending intent & expected before/after sums BEFORE touching DB
                entry = BackupEntry(
                    **{
                        **entry.__dict__,
                        "pending_op": "fix_sum",
                        "expected_before_sum": before_sum,
                        "expected_after_sum": expected_after,
                        "sum_state": "pending",
                    }
                )
                applied_entries[idx] = entry
                await _persist_fix_progress()

                outcome = await _apply_and_verify_sum_change(
                    hass,
                    statistic_id=change.statistic_id,
                    start_ts=change.start_ts,
                    adjustment=change.adjustment,
                    before_sum=before_sum,
                    unit_of_measurement=change.unit_of_measurement,
                    table=change.table,
                )
                if outcome == "verified":
                    entry = BackupEntry(
                        **{
                            **entry.__dict__,
                            "sum_applied": True,
                            "pending_op": None,
                            "sum_state": "applied",
                        }
                    )
                    applied_entries[idx] = entry
                    await _persist_fix_progress()
                elif outcome == "pending":
                    # Keep pending_op='fix_sum' & sum_state='ambiguous' in case a delayed
                    # recorder commit finishes after the poll deadline.
                    entry = BackupEntry(
                        **{
                            **entry.__dict__,
                            "sum_applied": False,
                            "sum_state": "ambiguous",
                        }
                    )
                    applied_entries[idx] = entry
                    await _persist_fix_progress()
                    raise ServiceValidationError(
                        f"Sum adjustment did not persist within commit wait for "
                        f"{change.statistic_id} at {change.start_ts}: "
                        f"before={before_sum:.8g}, delta={change.adjustment:.8g}, "
                        f"expected={expected_after:.8g}. Marked ambiguous "
                        "(pending_op='fix_sum') for safe undo resolution."
                    )
                else:
                    entry = BackupEntry(
                        **{
                            **entry.__dict__,
                            "sum_state": "ambiguous",
                        }
                    )
                    applied_entries[idx] = entry
                    await _persist_fix_progress()
                    raise ServiceValidationError(
                        f"Post-write verification ambiguous for {change.statistic_id} "
                        f"at {change.start_ts}: backup marked ambiguous (pending_op='fix_sum') "
                        "for safe inspection before retry or undo."
                    )

            if update_state and change.new_state is not None:
                # Persist state write intent & expected before/after values BEFORE touching DB
                entry = BackupEntry(
                    **{
                        **entry.__dict__,
                        "state_pending_op": "fix_state",
                        "expected_before_state": change.old_state,
                        "expected_after_state": change.new_state,
                        "state_status": "pending",
                    }
                )
                applied_entries[idx] = entry
                await _persist_fix_progress()

                updated_rows = await _run_state_update_tracked(
                    hass,
                    statistic_id=change.statistic_id,
                    start_ts=change.start_ts,
                    new_state=change.new_state,
                    table=change.table,
                )
                if updated_rows == 0:
                    entry = BackupEntry(
                        **{
                            **entry.__dict__,
                            "state_applied": False,
                            "state_pending_op": None,
                            "state_status": "idle",
                        }
                    )
                    applied_entries[idx] = entry
                    await _persist_fix_progress()
                    raise ServiceValidationError(
                        f"State row not found for {change.statistic_id} at "
                        f"{change.local_time}; repair did not complete (sum_applied "
                        "preserved for safe undo)."
                    )
                entry = BackupEntry(
                    **{
                        **entry.__dict__,
                        "state_applied": True,
                        "state_pending_op": None,
                        "state_status": "applied",
                    }
                )
                applied_entries[idx] = entry
                await _persist_fix_progress()
    except asyncio.CancelledError:
        progress_record = BackupRecord(
            schema_version=backup_record.schema_version,
            backup_id=backup_record.backup_id,
            created_at=backup_record.created_at,
            strategy=backup_record.strategy,
            update_state=backup_record.update_state,
            entries=applied_entries,
            reverted_at=None,
        )
        update_backup_record(backup_dir, progress_record)
        _update_backup_state(hass, backup_dir)
        raise
    except Exception as err:
        # Progress for every completed sub-step is already persisted atomically
        await _persist_fix_progress()
        await hass.async_add_executor_job(_update_backup_state, hass, backup_dir)
        async_dispatcher_send(hass, SIGNAL_STATE_UPDATED)
        raise ServiceValidationError(
            f"Repair failed partway through (backup_id='{backup_record.backup_id}' "
            f"records exact applied sub-steps for safe undo): {err}"
        ) from err

    max_count = int(
        settings.get(CONF_BACKUP_RETENTION_COUNT, DEFAULT_BACKUP_RETENTION_COUNT)
    )
    max_days = int(
        settings.get(CONF_BACKUP_RETENTION_DAYS, DEFAULT_BACKUP_RETENTION_DAYS)
    )
    await hass.async_add_executor_job(
        lambda: prune_backups(backup_dir, max_count=max_count, max_age_days=max_days)
    )
    await hass.async_add_executor_job(_update_backup_state, hass, backup_dir)
    async_dispatcher_send(hass, SIGNAL_STATE_UPDATED)

    return {
        "applied": True,
        "dry_run": False,
        "backup_id": backup_record.backup_id,
        "summary": {
            **meta,
            "change_count": len(plan),
            "total_adjustment": total_adjustment,
            "update_state": update_state,
        },
        "changes": [c.to_dict() for c in plan],
        "warnings": warnings,
    }


async def _execute_undo_internal(
    hass: HomeAssistant,
    backup_dir: Path,
    *,
    backup_id: str,
    dry_run: bool = True,
    delete_after_undo: bool = False,
) -> dict[str, Any]:
    if dry_run:
        return await _execute_undo_locked(
            hass,
            backup_dir,
            backup_id=backup_id,
            dry_run=True,
            delete_after_undo=delete_after_undo,
        )
    async with _get_mutation_lock(hass):
        return await _execute_undo_locked(
            hass,
            backup_dir,
            backup_id=backup_id,
            dry_run=False,
            delete_after_undo=delete_after_undo,
        )


async def _execute_undo_locked(
    hass: HomeAssistant,
    backup_dir: Path,
    *,
    backup_id: str,
    dry_run: bool = True,
    delete_after_undo: bool = False,
) -> dict[str, Any]:
    try:
        record = await hass.async_add_executor_job(load_backup, backup_dir, backup_id)
    except FileNotFoundError as err:
        raise ServiceValidationError(f"Backup '{backup_id}' not found.") from err
    except ValueError as err:
        raise ServiceValidationError(f"Invalid backup ID '{backup_id}'.") from err

    warnings: list[str] = []
    if record.is_reverted:
        warnings.append(
            f"Backup '{backup_id}' was already reverted at {record.reverted_at}."
        )
    newer = await hass.async_add_executor_job(
        find_newer_overlapping_backups, backup_dir, record
    )
    if newer:
        warnings.append(
            "Newer active backups modified the same statistics "
            f"({', '.join(newer)}). Consider undoing newest backups first (LIFO)."
        )

    reverted = [
        {
            "statistic_id": e.statistic_id,
            "table": e.table,
            "start_ts": e.start_ts,
            "local_time": _format_local(e.start_ts),
            "revert_adjustment": (
                round(-e.applied_adjustment, 6)
                if e.sum_applied and not e.reverted and not e.sum_reverted
                else 0.0
            ),
            "restore_state": (
                e.old_state
                if e.state_applied and e.state_updated and not e.reverted and not e.state_reverted
                else None
            ),
        }
        for e in record.entries
    ]

    if dry_run:
        return {
            "restored": False,
            "dry_run": True,
            "backup_id": backup_id,
            "already_reverted": record.is_reverted,
            "delete_after_undo": delete_after_undo,
            "reverted_points": reverted,
            "warnings": warnings,
        }

    # Block accidental double undo that would invert database sums a second time
    if record.is_reverted:
        raise ServiceValidationError(
            f"Backup '{backup_id}' was already reverted at {record.reverted_at}."
        )

    progress_entries = list(record.entries)

    async def _persist_undo_progress() -> None:
        partial_record = BackupRecord(
            schema_version=record.schema_version,
            backup_id=record.backup_id,
            created_at=record.created_at,
            strategy=record.strategy,
            update_state=record.update_state,
            entries=progress_entries,
            reverted_at=record.reverted_at,
        )
        await hass.async_add_executor_job(
            update_backup_record, backup_dir, partial_record
        )

    try:
        # Phase 0: wait for any previously cancelled state executor jobs and recorder queue
        await _await_inflight_state_tasks(hass)
        await async_wait_recorder(hass)

        # Phase 1 (READ-ONLY): resolve ALL pending/ambiguous entries AND check ALL
        # regularly applied entries for external conflicts BEFORE performing any undo
        # mutation so foreign edits are never overwritten and earlier undos never shift
        # cumulative sums of later entries.
        for idx, entry in enumerate(progress_entries):
            if entry.reverted:
                continue

            if entry.pending_op == "fix_sum" or (
                entry.sum_state in ("pending", "ambiguous")
                and not entry.sum_applied
                and not entry.sum_reverted
            ):
                tol = _sum_tolerance(entry.applied_adjustment)
                if (
                    entry.expected_before_sum is None
                    or entry.expected_after_sum is None
                ):
                    entry = BackupEntry(**{**entry.__dict__, "sum_state": "ambiguous"})
                    progress_entries[idx] = entry
                    await _persist_undo_progress()
                    raise ServiceValidationError(
                        f"Cannot resolve pending fix_sum for {entry.statistic_id} "
                        f"at {entry.start_ts}: expected sums missing."
                    )
                outcome, actual_sum = await _poll_sum_resolution(
                    hass,
                    statistic_id=entry.statistic_id,
                    start_ts=entry.start_ts,
                    table=entry.table,
                    expected_before=entry.expected_before_sum,
                    expected_after=entry.expected_after_sum,
                    tolerance=tol,
                )
                if outcome == "after":
                    entry = BackupEntry(
                        **{
                            **entry.__dict__,
                            "sum_applied": True,
                            "pending_op": None,
                            "sum_state": "applied",
                        }
                    )
                    progress_entries[idx] = entry
                    await _persist_undo_progress()
                elif outcome == "before":
                    # If this entry was still 'pending' (first check after cancel/interrupt),
                    # keep pending_op intact and mark 'ambiguous' rather than prematurely
                    # discarding it before a potentially late commit lands.
                    if entry.sum_state == "pending":
                        entry = BackupEntry(**{**entry.__dict__, "sum_state": "ambiguous"})
                        progress_entries[idx] = entry
                        await _persist_undo_progress()
                        raise ServiceValidationError(
                            f"Pending fix_sum for {entry.statistic_id} at {entry.start_ts} "
                            "still shows pre-write sum after commit wait; kept ambiguous "
                            "to guard against a late commit."
                        )
                    entry = BackupEntry(
                        **{
                            **entry.__dict__,
                            "sum_applied": False,
                            "pending_op": None,
                            "sum_state": "idle",
                        }
                    )
                    progress_entries[idx] = entry
                    await _persist_undo_progress()
                else:
                    entry = BackupEntry(**{**entry.__dict__, "sum_state": "ambiguous"})
                    progress_entries[idx] = entry
                    await _persist_undo_progress()
                    raise ServiceValidationError(
                        f"Ambiguous pending fix_sum for {entry.statistic_id} "
                        f"at {entry.start_ts}: actual={actual_sum}, "
                        f"expected_before={entry.expected_before_sum:.8g}, "
                        f"expected_after={entry.expected_after_sum:.8g}. Refusing blind undo."
                    )
            elif entry.pending_op == "undo_sum" or (
                entry.sum_state in ("pending", "ambiguous")
                and entry.sum_applied
                and not entry.sum_reverted
            ):
                tol = _sum_tolerance(entry.applied_adjustment)
                if (
                    entry.expected_before_sum is None
                    or entry.expected_after_sum is None
                ):
                    entry = BackupEntry(**{**entry.__dict__, "sum_state": "ambiguous"})
                    progress_entries[idx] = entry
                    await _persist_undo_progress()
                    raise ServiceValidationError(
                        f"Cannot resolve pending undo_sum for {entry.statistic_id} "
                        f"at {entry.start_ts}: expected sums missing."
                    )
                outcome, actual_sum = await _poll_sum_resolution(
                    hass,
                    statistic_id=entry.statistic_id,
                    start_ts=entry.start_ts,
                    table=entry.table,
                    expected_before=entry.expected_before_sum,
                    expected_after=entry.expected_after_sum,
                    tolerance=tol,
                )
                if outcome == "after":
                    entry = BackupEntry(
                        **{
                            **entry.__dict__,
                            "sum_reverted": True,
                            "pending_op": None,
                            "sum_state": "reverted",
                        }
                    )
                    progress_entries[idx] = entry
                    await _persist_undo_progress()
                elif outcome == "before":
                    if entry.sum_state == "pending":
                        entry = BackupEntry(**{**entry.__dict__, "sum_state": "ambiguous"})
                        progress_entries[idx] = entry
                        await _persist_undo_progress()
                        raise ServiceValidationError(
                            f"Pending undo_sum for {entry.statistic_id} at {entry.start_ts} "
                            "still shows pre-write sum after commit wait; kept ambiguous "
                            "to guard against a late commit."
                        )
                    # Undo did not persist: restore fix expectations so Phase 1 conflict
                    # checks compare against the still-active post-fix sum.
                    entry = BackupEntry(
                        **{
                            **entry.__dict__,
                            "pending_op": None,
                            "sum_state": "applied",
                            "expected_before_sum": entry.expected_after_sum,
                            "expected_after_sum": entry.expected_before_sum,
                        }
                    )
                    progress_entries[idx] = entry
                    await _persist_undo_progress()
                else:
                    entry = BackupEntry(**{**entry.__dict__, "sum_state": "ambiguous"})
                    progress_entries[idx] = entry
                    await _persist_undo_progress()
                    raise ServiceValidationError(
                        f"Ambiguous pending undo_sum for {entry.statistic_id} "
                        f"at {entry.start_ts}: actual={actual_sum}, "
                        f"expected_before={entry.expected_before_sum:.8g}, "
                        f"expected_after={entry.expected_after_sum:.8g}. Refusing blind undo."
                    )

            # Also resolve any pending/ambiguous state write intent before mutating DB
            if entry.state_pending_op == "fix_state" or (
                entry.state_status in ("pending", "ambiguous")
                and not entry.state_applied
                and not entry.state_reverted
            ):
                current = await async_read_statistic_point(
                    hass,
                    statistic_id=entry.statistic_id,
                    start_ts=entry.start_ts,
                    table=entry.table,
                )
                if current is None:
                    entry = BackupEntry(**{**entry.__dict__, "state_status": "ambiguous"})
                    progress_entries[idx] = entry
                    await _persist_undo_progress()
                    raise ServiceValidationError(
                        f"Cannot resolve pending fix_state for {entry.statistic_id} "
                        f"at {entry.start_ts}: statistic row missing."
                    )
                if _states_match(current.state, entry.expected_after_state):
                    entry = BackupEntry(
                        **{
                            **entry.__dict__,
                            "state_applied": True,
                            "state_pending_op": None,
                            "state_status": "applied",
                        }
                    )
                    progress_entries[idx] = entry
                    await _persist_undo_progress()
                elif _states_match(current.state, entry.expected_before_state):
                    entry = BackupEntry(
                        **{
                            **entry.__dict__,
                            "state_applied": False,
                            "state_pending_op": None,
                            "state_status": "idle",
                        }
                    )
                    progress_entries[idx] = entry
                    await _persist_undo_progress()
                else:
                    entry = BackupEntry(**{**entry.__dict__, "state_status": "ambiguous"})
                    progress_entries[idx] = entry
                    await _persist_undo_progress()
                    raise ServiceValidationError(
                        f"Ambiguous pending fix_state for {entry.statistic_id} "
                        f"at {entry.start_ts}: actual={current.state}, "
                        f"expected_before={entry.expected_before_state}, "
                        f"expected_after={entry.expected_after_state}. Refusing blind overwrite."
                    )
            elif entry.state_pending_op == "undo_state" or (
                entry.state_status in ("pending", "ambiguous")
                and entry.state_applied
                and not entry.state_reverted
            ):
                current = await async_read_statistic_point(
                    hass,
                    statistic_id=entry.statistic_id,
                    start_ts=entry.start_ts,
                    table=entry.table,
                )
                if current is None:
                    entry = BackupEntry(**{**entry.__dict__, "state_status": "ambiguous"})
                    progress_entries[idx] = entry
                    await _persist_undo_progress()
                    raise ServiceValidationError(
                        f"Cannot resolve pending undo_state for {entry.statistic_id} "
                        f"at {entry.start_ts}: statistic row missing."
                    )
                if _states_match(current.state, entry.expected_after_state):
                    entry = BackupEntry(
                        **{
                            **entry.__dict__,
                            "state_reverted": True,
                            "state_pending_op": None,
                            "state_status": "reverted",
                        }
                    )
                    progress_entries[idx] = entry
                    await _persist_undo_progress()
                elif _states_match(current.state, entry.expected_before_state):
                    entry = BackupEntry(
                        **{
                            **entry.__dict__,
                            "state_pending_op": None,
                            "state_status": "applied",
                        }
                    )
                    progress_entries[idx] = entry
                    await _persist_undo_progress()
                else:
                    entry = BackupEntry(**{**entry.__dict__, "state_status": "ambiguous"})
                    progress_entries[idx] = entry
                    await _persist_undo_progress()
                    raise ServiceValidationError(
                        f"Ambiguous pending undo_state for {entry.statistic_id} "
                        f"at {entry.start_ts}: actual={current.state}, "
                        f"expected_before={entry.expected_before_state}, "
                        f"expected_after={entry.expected_after_state}. Refusing blind overwrite."
                    )

            # Conflict check for regularly applied entries (never overwrite external edits)
            needs_sum_revert = (
                entry.sum_applied
                and not entry.sum_reverted
                and abs(entry.applied_adjustment) > 0
            )
            needs_state_revert = (
                entry.state_applied and entry.state_updated and not entry.state_reverted
            )
            if needs_sum_revert or needs_state_revert:
                current = await async_read_statistic_point(
                    hass,
                    statistic_id=entry.statistic_id,
                    start_ts=entry.start_ts,
                    table=entry.table,
                )
                if current is None:
                    raise ServiceValidationError(
                        f"Conflict detected before undo for {entry.statistic_id} "
                        f"at {entry.start_ts}: statistic row missing. Refusing blind undo."
                    )
                if needs_state_revert and not _states_match(current.state, entry.new_state):
                    raise ServiceValidationError(
                        f"State conflict detected before undo for {entry.statistic_id} "
                        f"at {entry.start_ts}: current state is {current.state}, "
                        f"expected {entry.new_state}. Refusing to overwrite external change."
                    )
                if needs_sum_revert and entry.expected_after_sum is not None:
                    tol = _sum_tolerance(entry.applied_adjustment)
                    if (
                        current.sum is None
                        or abs(current.sum - entry.expected_after_sum) > tol
                    ):
                        raise ServiceValidationError(
                            f"Sum conflict detected before undo for {entry.statistic_id} "
                            f"at {entry.start_ts}: current sum is {current.sum}, "
                            f"expected {entry.expected_after_sum:.8g}. Refusing to revert "
                            "over external change."
                        )

        # Phase 2 (LIFO MUTATION): revert newest timestamps first so earlier cumulative
        # undos never shift the sums of later entries in the same backup.
        undo_order = sorted(
            (i for i, e in enumerate(progress_entries) if not e.reverted),
            key=lambda i: (progress_entries[i].statistic_id, progress_entries[i].start_ts),
            reverse=True,
        )
        for idx in undo_order:
            entry = progress_entries[idx]

            # Step A: revert cumulative sum (ONLY mark sum_reverted after DB verification)
            if (
                entry.sum_applied
                and not entry.sum_reverted
                and abs(entry.applied_adjustment) > 0
            ):
                undo_delta = -entry.applied_adjustment
                before_sum = await _read_required_sum(
                    hass,
                    statistic_id=entry.statistic_id,
                    start_ts=entry.start_ts,
                    table=entry.table,
                    context="undo sum adjustment",
                )
                expected_after = before_sum + undo_delta
                entry = BackupEntry(
                    **{
                        **entry.__dict__,
                        "pending_op": "undo_sum",
                        "expected_before_sum": before_sum,
                        "expected_after_sum": expected_after,
                        "sum_state": "pending",
                    }
                )
                progress_entries[idx] = entry
                await _persist_undo_progress()

                outcome = await _apply_and_verify_sum_change(
                    hass,
                    statistic_id=entry.statistic_id,
                    start_ts=entry.start_ts,
                    adjustment=undo_delta,
                    before_sum=before_sum,
                    unit_of_measurement=entry.unit_of_measurement,
                    table=entry.table,
                )
                if outcome == "verified":
                    entry = BackupEntry(
                        **{
                            **entry.__dict__,
                            "sum_reverted": True,
                            "pending_op": None,
                            "sum_state": "reverted",
                        }
                    )
                    progress_entries[idx] = entry
                    await _persist_undo_progress()
                elif outcome == "pending":
                    entry = BackupEntry(
                        **{
                            **entry.__dict__,
                            "sum_state": "ambiguous",
                        }
                    )
                    progress_entries[idx] = entry
                    await _persist_undo_progress()
                    raise ServiceValidationError(
                        f"Undo sum adjustment did not persist within commit wait for "
                        f"{entry.statistic_id} at {entry.start_ts}: "
                        f"before={before_sum:.8g}, delta={undo_delta:.8g}, "
                        f"expected={expected_after:.8g}. Marked ambiguous "
                        "(pending_op='undo_sum') for safe retry."
                    )
                else:
                    entry = BackupEntry(
                        **{
                            **entry.__dict__,
                            "sum_state": "ambiguous",
                        }
                    )
                    progress_entries[idx] = entry
                    await _persist_undo_progress()
                    raise ServiceValidationError(
                        f"Post-write undo verification ambiguous for {entry.statistic_id} "
                        f"at {entry.start_ts}: backup marked ambiguous (pending_op='undo_sum')."
                    )

            # Step B: restore stored state (including original NULL/None!)
            if entry.state_applied and entry.state_updated and not entry.state_reverted:
                entry = BackupEntry(
                    **{
                        **entry.__dict__,
                        "state_pending_op": "undo_state",
                        "expected_before_state": entry.new_state,
                        "expected_after_state": entry.old_state,
                        "state_status": "pending",
                    }
                )
                progress_entries[idx] = entry
                await _persist_undo_progress()

                updated_rows = await _run_state_update_tracked(
                    hass,
                    statistic_id=entry.statistic_id,
                    start_ts=entry.start_ts,
                    new_state=entry.old_state,
                    table=entry.table,
                )
                if updated_rows == 0:
                    entry = BackupEntry(**{**entry.__dict__, "state_status": "ambiguous"})
                    progress_entries[idx] = entry
                    await _persist_undo_progress()
                    raise ServiceValidationError(
                        f"State row not found during undo for {entry.statistic_id} "
                        f"at {_format_local(entry.start_ts)}; backup not marked reverted."
                    )
                entry = BackupEntry(
                    **{
                        **entry.__dict__,
                        "state_reverted": True,
                        "state_pending_op": None,
                        "state_status": "reverted",
                    }
                )
                progress_entries[idx] = entry
                await _persist_undo_progress()

            entry = BackupEntry(**{**entry.__dict__, "reverted": True})
            progress_entries[idx] = entry
            await _persist_undo_progress()
    except asyncio.CancelledError:
        partial_record = BackupRecord(
            schema_version=record.schema_version,
            backup_id=record.backup_id,
            created_at=record.created_at,
            strategy=record.strategy,
            update_state=record.update_state,
            entries=progress_entries,
            reverted_at=record.reverted_at,
        )
        update_backup_record(backup_dir, partial_record)
        _update_backup_state(hass, backup_dir)
        raise
    except Exception as err:
        await _persist_undo_progress()
        await hass.async_add_executor_job(_update_backup_state, hass, backup_dir)
        async_dispatcher_send(hass, SIGNAL_STATE_UPDATED)
        raise ServiceValidationError(
            f"Undo failed partway through for backup '{backup_id}' "
            f"(sub-step progress saved; retry is idempotent): {err}"
        ) from err

    deleted = False
    reverted_at: str | None = None
    if delete_after_undo and newer:
        warnings.append(
            "Backup was NOT deleted because newer overlapping active backups exist."
        )
        updated_record = await hass.async_add_executor_job(
            mark_backup_reverted, backup_dir, backup_id
        )
        reverted_at = updated_record.reverted_at
    elif delete_after_undo:
        deleted = await hass.async_add_executor_job(delete_backup, backup_dir, backup_id)
    else:
        updated_record = await hass.async_add_executor_job(
            mark_backup_reverted, backup_dir, backup_id
        )
        reverted_at = updated_record.reverted_at

    await hass.async_add_executor_job(_update_backup_state, hass, backup_dir)
    async_dispatcher_send(hass, SIGNAL_STATE_UPDATED)
    return {
        "restored": True,
        "dry_run": False,
        "backup_id": backup_id,
        "reverted_at": reverted_at,
        "deleted": deleted,
        "reverted_points": reverted,
        "warnings": warnings,
    }


def _cache_selectable_anomalies(
    hass: HomeAssistant, anomalies: list[Anomaly]
) -> list[dict[str, Any]]:
    """Store sorted scan findings in memory (not recorder attributes) for UI selection."""
    top = sorted(anomalies, key=lambda a: abs(a.delta_sum), reverse=True)[
        :MAX_SELECTABLE_ANOMALIES
    ]
    cached = [
        {
            "statistic_id": a.statistic_id,
            "start_ts": a.start_ts,
            "local_time": a.local_time,
            "anomaly_type": a.anomaly_type,
            "delta_sum": a.delta_sum,
            "unit_of_measurement": a.unit_of_measurement,
        }
        for a in top
    ]
    hass.data.setdefault(DOMAIN, {})[DATA_LAST_SCAN_ANOMALIES] = cached
    return cached


async def async_run_dashboard_scan_preview(hass: HomeAssistant) -> dict[str, Any]:
    """Run a read-only scan across configured Energy Dashboard statistics and notify."""
    anomalies, plan, _points, warnings, meta = await _run_scan(hass, {})
    summary = _build_scan_summary(meta, anomalies, plan)
    domain_data = hass.data.setdefault(DOMAIN, {})
    domain_data[DATA_LAST_SCAN] = {
        "timestamp": dt_util.utcnow().isoformat(),
        **summary,
    }
    _cache_selectable_anomalies(hass, anomalies)
    async_dispatcher_send(hass, SIGNAL_STATE_UPDATED)
    _notify_scan_preview(hass, summary, warnings)
    return {
        "summary": summary,
        "anomalies": [a.to_dict() for a in anomalies],
        "preview_plan": [c.to_dict() for c in plan],
        "warnings": warnings,
    }


async def async_apply_selected_targets(
    hass: HomeAssistant,
    targets: list[dict[str, Any]],
    *,
    strategy: str | None = None,
    update_state: bool | None = None,
) -> dict[str, Any]:
    """Apply repairs strictly to user-selected anomalies with an atomic JSON backup."""
    backup_dir: Path | None = hass.data.get(DOMAIN, {}).get("backup_dir")
    if backup_dir is None:
        raise ServiceValidationError("Backup directory not initialized.")

    call_data: dict[str, Any] = {
        ATTR_DRY_RUN: False,
        ATTR_TARGETS: targets,
    }
    if strategy is not None:
        call_data[ATTR_STRATEGY] = strategy
    if update_state is not None:
        call_data[ATTR_UPDATE_STATE] = update_state

    result = await _execute_fix_internal(hass, backup_dir, call_data)

    # Remove repaired entries from the cached UI list immediately
    if result["applied"]:
        repaired_keys = {(t["statistic_id"], float(t["start_ts"])) for t in targets}
        cached = hass.data.get(DOMAIN, {}).get(DATA_LAST_SCAN_ANOMALIES) or []
        remaining = [
            item
            for item in cached
            if (item["statistic_id"], float(item["start_ts"])) not in repaired_keys
        ]
        hass.data.setdefault(DOMAIN, {})[DATA_LAST_SCAN_ANOMALIES] = remaining
        async_dispatcher_send(hass, SIGNAL_STATE_UPDATED)

    de = _is_de(hass)
    if result["applied"]:
        summary = result["summary"]
        title = (
            "Energy Spike Cleaner: Auswahl repariert"
            if de
            else "Energy Spike Cleaner: Selected anomalies repaired"
        )
        msg = (
            f"**{summary['change_count']}** ausgewählte Änderungen angewendet "
            f"(Gesamtkorrektur: `{summary['total_adjustment']}`).\n"
            f"Backup-ID: `{result['backup_id']}`"
            if de
            else f"Applied **{summary['change_count']}** selected changes "
            f"(total adjustment: `{summary['total_adjustment']}`).\n"
            f"Backup ID: `{result['backup_id']}`"
        )
    else:
        title = (
            "Energy Spike Cleaner: Keine Änderung"
            if de
            else "Energy Spike Cleaner: No changes applied"
        )
        msg = (
            "Keine der ausgewählten Anomalien konnte angewendet werden."
            if de
            else "None of the selected anomalies could be applied."
        )
    persistent_notification.async_create(
        hass, msg, title=title, notification_id=NOTIFICATION_ID
    )
    return result


async def async_repair_negative_jumps(hass: HomeAssistant) -> dict[str, Any]:
    """Repair strictly negative_jump anomalies across Energy Dashboard statistics."""
    backup_dir: Path | None = hass.data.get(DOMAIN, {}).get("backup_dir")
    if backup_dir is None:
        raise ServiceValidationError("Backup directory not initialized.")
    result = await _execute_fix_internal(
        hass,
        backup_dir,
        {ATTR_DRY_RUN: False, ATTR_ANOMALY_TYPES: [ANOMALY_NEGATIVE_JUMP]},
    )
    de = _is_de(hass)
    if result["applied"]:
        summary = result["summary"]
        # Remove repaired negative jumps from cached list
        cached = hass.data.get(DOMAIN, {}).get(DATA_LAST_SCAN_ANOMALIES) or []
        hass.data.setdefault(DOMAIN, {})[DATA_LAST_SCAN_ANOMALIES] = [
            item for item in cached if item.get("anomaly_type") != ANOMALY_NEGATIVE_JUMP
        ]
        async_dispatcher_send(hass, SIGNAL_STATE_UPDATED)
        title = (
            "Energy Spike Cleaner: Negative Sprünge bereinigt"
            if de
            else "Energy Spike Cleaner: Negative jumps repaired"
        )
        msg = (
            f"**{summary['change_count']}** negative Sprünge bereinigt "
            f"(Gesamtkorrektur: `{summary['total_adjustment']}`).\n"
            f"Backup-ID: `{result['backup_id']}`"
            if de
            else f"Repaired **{summary['change_count']}** negative jumps "
            f"(total adjustment: `{summary['total_adjustment']}`).\n"
            f"Backup ID: `{result['backup_id']}`"
        )
    else:
        title = (
            "Energy Spike Cleaner: Keine negativen Sprünge"
            if de
            else "Energy Spike Cleaner: No negative jumps"
        )
        msg = (
            "Es wurden keine negativen Sprünge zum Bereinigen gefunden."
            if de
            else "No negative jumps found to repair."
        )
    persistent_notification.async_create(
        hass, msg, title=title, notification_id=NOTIFICATION_ID
    )
    return result


async def async_apply_dashboard_fix(hass: HomeAssistant) -> dict[str, Any]:
    """Apply configured fixes across Energy Dashboard statistics with automatic backup."""
    backup_dir: Path | None = hass.data.get(DOMAIN, {}).get("backup_dir")
    if backup_dir is None:
        raise ServiceValidationError("Backup directory not initialized.")
    result = await _execute_fix_internal(hass, backup_dir, {"dry_run": False})
    de = _is_de(hass)
    if result["applied"]:
        hass.data.setdefault(DOMAIN, {})[DATA_LAST_SCAN_ANOMALIES] = []
        async_dispatcher_send(hass, SIGNAL_STATE_UPDATED)
        summary = result["summary"]
        title = (
            "Energy Spike Cleaner: Reparatur angewendet"
            if de
            else "Energy Spike Cleaner: Repair applied"
        )
        msg = (
            f"**{summary['change_count']}** Änderungen angewendet "
            f"(Gesamtkorrektur: `{summary['total_suggested_adjustment'] if 'total_suggested_adjustment' in summary else summary['total_adjustment']}`).\n"
            f"Backup-ID: `{result['backup_id']}`"
            if de
            else f"Applied **{summary['change_count']}** changes "
            f"(total adjustment: `{summary['total_adjustment']}`).\n"
            f"Backup ID: `{result['backup_id']}`"
        )
    else:
        title = (
            "Energy Spike Cleaner: Nichts zu reparieren"
            if de
            else "Energy Spike Cleaner: Nothing to repair"
        )
        msg = (
            "Keine Anomalien zum Reparieren gefunden."
            if de
            else "No anomalies found to repair."
        )
    persistent_notification.async_create(
        hass, msg, title=title, notification_id=NOTIFICATION_ID
    )
    return result


async def async_undo_latest_backup(hass: HomeAssistant) -> dict[str, Any] | None:
    """Revert the newest non-reverted backup and notify the user."""
    backup_dir: Path | None = hass.data.get(DOMAIN, {}).get("backup_dir")
    if backup_dir is None:
        raise ServiceValidationError("Backup directory not initialized.")
    records = await hass.async_add_executor_job(list_backups, backup_dir)
    active = next((r for r in records if not r.is_reverted), None)
    de = _is_de(hass)
    if active is None:
        title = (
            "Energy Spike Cleaner: Kein aktives Backup"
            if de
            else "Energy Spike Cleaner: No active backup"
        )
        msg = (
            "Es gibt kein nicht-zurückgerolltes Backup für Undo."
            if de
            else "No un-reverted backup available to undo."
        )
        persistent_notification.async_create(
            hass, msg, title=title, notification_id=NOTIFICATION_ID
        )
        return None
    result = await _execute_undo_internal(
        hass, backup_dir, backup_id=active.backup_id, dry_run=False
    )
    title = (
        "Energy Spike Cleaner: Undo abgeschlossen"
        if de
        else "Energy Spike Cleaner: Undo completed"
    )
    msg = (
        f"Backup `{active.backup_id}` wurde rückgängig gemacht "
        f"({len(result['reverted_points'])} Punkte)."
        if de
        else f"Reverted backup `{active.backup_id}` "
        f"({len(result['reverted_points'])} points)."
    )
    persistent_notification.async_create(
        hass, msg, title=title, notification_id=NOTIFICATION_ID
    )
    return result


async def async_register_services(hass: HomeAssistant, backup_dir: Path) -> None:
    """Register admin-only services for energy_spike_cleaner."""
    hass.data.setdefault(DOMAIN, {})["backup_dir"] = backup_dir
    await hass.async_add_executor_job(_update_backup_state, hass, backup_dir)

    async def handle_scan(call: ServiceCall) -> ServiceResponse:
        anomalies, plan, _points, warnings, meta = await _run_scan(hass, dict(call.data))
        summary = _build_scan_summary(meta, anomalies, plan)
        hass.data[DOMAIN][DATA_LAST_SCAN] = {
            "timestamp": dt_util.utcnow().isoformat(),
            **summary,
        }
        _cache_selectable_anomalies(hass, anomalies)
        async_dispatcher_send(hass, SIGNAL_STATE_UPDATED)
        return {
            "summary": summary,
            "anomalies": [a.to_dict() for a in anomalies],
            "preview_plan": [c.to_dict() for c in plan],
            "warnings": warnings,
        }

    async def handle_fix(call: ServiceCall) -> ServiceResponse:
        return await _execute_fix_internal(hass, backup_dir, dict(call.data))

    async def handle_undo(call: ServiceCall) -> ServiceResponse:
        return await _execute_undo_internal(
            hass,
            backup_dir,
            backup_id=call.data[ATTR_BACKUP_ID],
            dry_run=bool(call.data.get(ATTR_DRY_RUN, True)),
            delete_after_undo=bool(call.data.get(ATTR_DELETE_AFTER_UNDO, False)),
        )

    async def handle_list_backups(call: ServiceCall) -> ServiceResponse:
        records = await hass.async_add_executor_job(list_backups, backup_dir)
        return {
            "count": len(records),
            "backups": [r.to_summary_dict() for r in records],
        }

    async_register_admin_service(
        hass,
        DOMAIN,
        SERVICE_SCAN,
        handle_scan,
        schema=SERVICE_SCAN_SCHEMA,
        supports_response=SupportsResponse.ONLY,
    )
    async_register_admin_service(
        hass,
        DOMAIN,
        SERVICE_FIX,
        handle_fix,
        schema=SERVICE_FIX_SCHEMA,
        supports_response=SupportsResponse.OPTIONAL,
    )
    async_register_admin_service(
        hass,
        DOMAIN,
        SERVICE_UNDO,
        handle_undo,
        schema=SERVICE_UNDO_SCHEMA,
        supports_response=SupportsResponse.OPTIONAL,
    )
    async_register_admin_service(
        hass,
        DOMAIN,
        SERVICE_LIST_BACKUPS,
        handle_list_backups,
        schema=SERVICE_LIST_BACKUPS_SCHEMA,
        supports_response=SupportsResponse.ONLY,
    )
