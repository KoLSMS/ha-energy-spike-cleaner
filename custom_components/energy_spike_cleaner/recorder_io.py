"""Safe recorder database access for Long-Term Statistics."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import logging

from homeassistant.components.recorder import get_instance
from homeassistant.components.recorder.db_schema import (
    Statistics,
    StatisticsMeta,
    StatisticsShortTerm,
)
from homeassistant.components.recorder.util import session_scope
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

from .const import TABLE_SHORT_TERM, TABLE_STATISTICS
from .models import StatPoint

_LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True)
class StatisticSeries:
    """Loaded statistic metadata and ordered points."""

    statistic_id: str
    unit_of_measurement: str | None
    has_sum: bool
    points: list[StatPoint]


def _model_for_table(table: str):
    return StatisticsShortTerm if table == TABLE_SHORT_TERM else Statistics


async def async_list_sum_statistics(hass: HomeAssistant) -> dict[str, str | None]:
    """Return mapping {statistic_id: unit_of_measurement} for all has_sum statistics."""
    instance = get_instance(hass)

    def _query() -> dict[str, str | None]:
        with session_scope(hass=hass, read_only=True) as session:
            rows = (
                session.query(
                    StatisticsMeta.statistic_id,
                    StatisticsMeta.unit_of_measurement,
                )
                .filter(StatisticsMeta.has_sum.is_(True))
                .all()
            )
            return {str(row[0]): row[1] for row in rows}

    return await instance.async_add_executor_job(_query)


async def async_load_statistics_series(
    hass: HomeAssistant,
    statistic_ids: list[str],
    *,
    start_time: datetime | None = None,
    end_time: datetime | None = None,
    table: str = TABLE_STATISTICS,
) -> dict[str, StatisticSeries]:
    """Load ordered StatPoint series for the requested statistic_ids."""
    if not statistic_ids:
        return {}

    instance = get_instance(hass)
    stat_model = _model_for_table(table)
    start_ts = dt_util.as_utc(start_time).timestamp() if start_time is not None else None
    end_ts = dt_util.as_utc(end_time).timestamp() if end_time is not None else None

    def _query() -> dict[str, StatisticSeries]:
        result: dict[str, StatisticSeries] = {}
        with session_scope(hass=hass, read_only=True) as session:
            meta_rows = (
                session.query(
                    StatisticsMeta.id,
                    StatisticsMeta.statistic_id,
                    StatisticsMeta.unit_of_measurement,
                    StatisticsMeta.has_sum,
                )
                .filter(StatisticsMeta.statistic_id.in_(statistic_ids))
                .all()
            )
            if not meta_rows:
                return result

            meta_by_id = {
                int(row[0]): (str(row[1]), row[2], bool(row[3])) for row in meta_rows
            }
            query = session.query(
                stat_model.metadata_id,
                stat_model.start_ts,
                stat_model.state,
                stat_model.sum,
            ).filter(stat_model.metadata_id.in_(list(meta_by_id.keys())))

            if start_ts is not None:
                query = query.filter(stat_model.start_ts >= start_ts)
            if end_ts is not None:
                query = query.filter(stat_model.start_ts <= end_ts)

            query = query.order_by(stat_model.metadata_id.asc(), stat_model.start_ts.asc())

            points_by_stat: dict[str, list[StatPoint]] = {
                info[0]: [] for info in meta_by_id.values()
            }
            for metadata_id, row_ts, state, total_sum in query.all():
                stat_id = meta_by_id[int(metadata_id)][0]
                points_by_stat[stat_id].append(
                    StatPoint(
                        start_ts=float(row_ts),
                        state=float(state) if state is not None else None,
                        sum=float(total_sum) if total_sum is not None else None,
                    )
                )

            for stat_id, unit, has_sum in meta_by_id.values():
                result[stat_id] = StatisticSeries(
                    statistic_id=stat_id,
                    unit_of_measurement=unit,
                    has_sum=has_sum,
                    points=points_by_stat.get(stat_id, []),
                )
        return result

    return await instance.async_add_executor_job(_query)


def apply_sum_adjustment(
    hass: HomeAssistant,
    *,
    statistic_id: str,
    start_ts: float,
    adjustment: float,
    unit_of_measurement: str | None,
) -> None:
    """Propagate a cumulative sum adjustment via Home Assistant's recorder API.

    Note: `async_adjust_statistics` queues an `AdjustStatisticsTask` into the recorder
    and updates both `statistics` and `statistics_short_term` DB-agnostically.
    Call `await async_wait_recorder(hass)` afterwards to ensure the task completed.
    """
    start_dt = datetime.fromtimestamp(start_ts, tz=timezone.utc)
    get_instance(hass).async_adjust_statistics(
        statistic_id=statistic_id,
        start_time=start_dt,
        sum_adjustment=adjustment,
        adjustment_unit=unit_of_measurement,
    )


async def async_wait_recorder(hass: HomeAssistant) -> None:
    """Wait until queued recorder tasks (including sum adjustments) have finished."""
    instance = get_instance(hass)
    wait_fn = getattr(instance, "async_block_till_done", None)
    if callable(wait_fn):
        await wait_fn()


async def async_update_statistic_state(
    hass: HomeAssistant,
    *,
    statistic_id: str,
    start_ts: float,
    new_state: float | None,
    table: str = TABLE_STATISTICS,
) -> int:
    """Update the `state` column of a single statistic row by statistic_id and start_ts.

    Supports restoring `None` (NULL). Returns the number of updated rows (0 or 1).
    """
    instance = get_instance(hass)
    stat_model = _model_for_table(table)

    def _update() -> int:
        with session_scope(hass=hass) as session:
            meta = (
                session.query(StatisticsMeta.id)
                .filter(StatisticsMeta.statistic_id == statistic_id)
                .one_or_none()
            )
            if meta is None:
                _LOGGER.warning("Statistic metadata not found for %s", statistic_id)
                return 0
            metadata_id = int(meta[0])
            updated = (
                session.query(stat_model)
                .filter(
                    stat_model.metadata_id == metadata_id,
                    stat_model.start_ts == start_ts,
                )
                .update({stat_model.state: new_state}, synchronize_session=False)
            )
            return int(updated or 0)

    return await instance.async_add_executor_job(_update)


async def async_read_statistic_point(
    hass: HomeAssistant,
    *,
    statistic_id: str,
    start_ts: float,
    table: str = TABLE_STATISTICS,
) -> StatPoint | None:
    """Read a single statistic row directly from the recorder DB for post-write checks."""
    instance = get_instance(hass)
    stat_model = _model_for_table(table)

    def _query() -> StatPoint | None:
        with session_scope(hass=hass, read_only=True) as session:
            meta = (
                session.query(StatisticsMeta.id)
                .filter(StatisticsMeta.statistic_id == statistic_id)
                .one_or_none()
            )
            if meta is None:
                return None
            row = (
                session.query(stat_model.start_ts, stat_model.state, stat_model.sum)
                .filter(
                    stat_model.metadata_id == int(meta[0]),
                    stat_model.start_ts == start_ts,
                )
                .one_or_none()
            )
            if row is None:
                return None
            return StatPoint(
                start_ts=float(row[0]),
                state=float(row[1]) if row[1] is not None else None,
                sum=float(row[2]) if row[2] is not None else None,
            )

    return await instance.async_add_executor_job(_query)
