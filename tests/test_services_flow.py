"""End-to-end tests for fix/undo service flows with a stateful recorder fake."""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from homeassistant.exceptions import ServiceValidationError

from custom_components.energy_spike_cleaner import services as svc
from custom_components.energy_spike_cleaner.backup import (
    create_backup,
    list_backups,
    load_backup,
    prune_backups,
)
from custom_components.energy_spike_cleaner.const import (
    ANOMALY_NEGATIVE_JUMP,
    ANOMALY_THRESHOLD,
    ATTR_ANOMALY_TYPES,
    ATTR_DRY_RUN,
    ATTR_STATISTIC_IDS,
    ATTR_UPDATE_STATE,
    CONF_OUTLIER_ENABLED,
    CONF_SENSOR_OVERRIDES,
    DOMAIN,
)
from custom_components.energy_spike_cleaner.models import BackupEntry, StatPoint
from custom_components.energy_spike_cleaner.recorder_io import StatisticSeries


class _FakeConfigEntries:
    def __init__(self, options: dict[str, Any] | None = None) -> None:
        self._entry = SimpleNamespace(data={}, options=options or {})

    def async_entries(self, domain: str) -> list[Any]:
        return [self._entry] if domain == DOMAIN else []


class _FakeHass:
    """Minimal HomeAssistant stand-in for testing service helpers without pytest-asyncio."""

    def __init__(self, options: dict[str, Any] | None = None) -> None:
        self.data: dict[str, Any] = {}
        self.config = SimpleNamespace(language="en")
        self.config_entries = _FakeConfigEntries(options)

    async def async_add_executor_job(self, target, *args):
        return target(*args)


def _sample_series(base_ts: float = 1_760_000_000.0) -> dict[str, StatisticSeries]:
    return {
        "sensor.plug": StatisticSeries(
            statistic_id="sensor.plug",
            unit_of_measurement="kWh",
            has_sum=True,
            points=[
                StatPoint(start_ts=base_ts, state=10.0, sum=10.0),
                StatPoint(start_ts=base_ts + 3600.0, state=1010.0, sum=1010.0),
                StatPoint(start_ts=base_ts + 7200.0, state=1011.0, sum=1011.0),
                StatPoint(start_ts=base_ts + 10800.0, state=1010.5, sum=1010.5),
            ],
        )
    }


def _patch_recorder(
    monkeypatch: pytest.MonkeyPatch,
    series_map: dict[str, StatisticSeries],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Patch recorder I/O with an in-memory DB that propagates sum like SQLite."""
    sum_calls: list[dict[str, Any]] = []
    state_calls: list[dict[str, Any]] = []

    async def _fake_list_sum(_hass):
        return {sid: s.unit_of_measurement for sid, s in series_map.items()}

    async def _fake_load(_hass, statistic_ids, **_kwargs):
        return {sid: series_map[sid] for sid in statistic_ids if sid in series_map}

    def _fake_adjust(_hass, **kwargs):
        sum_calls.append(kwargs)
        sid = kwargs["statistic_id"]
        start_ts = float(kwargs["start_ts"])
        adj = float(kwargs["adjustment"])
        series = series_map.get(sid)
        if series is None:
            return
        new_points: list[StatPoint] = []
        for p in series.points:
            if p.start_ts >= start_ts and p.sum is not None:
                new_points.append(
                    StatPoint(
                        start_ts=p.start_ts,
                        state=p.state,
                        sum=round(p.sum + adj, 6),
                    )
                )
            else:
                new_points.append(p)
        series_map[sid] = StatisticSeries(
            statistic_id=series.statistic_id,
            unit_of_measurement=series.unit_of_measurement,
            has_sum=series.has_sum,
            points=new_points,
        )

    async def _fake_update_state(_hass, **kwargs):
        state_calls.append(kwargs)
        sid = kwargs["statistic_id"]
        ts = float(kwargs["start_ts"])
        new_state = kwargs["new_state"]
        series = series_map.get(sid)
        if series is None:
            return 0
        updated = 0
        new_points: list[StatPoint] = []
        for p in series.points:
            if p.start_ts == ts:
                updated = 1
                new_points.append(StatPoint(start_ts=p.start_ts, state=new_state, sum=p.sum))
            else:
                new_points.append(p)
        series_map[sid] = StatisticSeries(
            statistic_id=series.statistic_id,
            unit_of_measurement=series.unit_of_measurement,
            has_sum=series.has_sum,
            points=new_points,
        )
        return updated

    async def _fake_wait(_hass):
        return None

    async def _fake_read_point(_hass, *, statistic_id, start_ts, **_kwargs):
        series = series_map.get(statistic_id)
        if series is None:
            return None
        for p in series.points:
            if p.start_ts == start_ts:
                return p
        return None

    monkeypatch.setattr(svc, "async_list_sum_statistics", _fake_list_sum)
    monkeypatch.setattr(svc, "async_load_statistics_series", _fake_load)
    monkeypatch.setattr(svc, "apply_sum_adjustment", _fake_adjust)
    monkeypatch.setattr(svc, "async_update_statistic_state", _fake_update_state)
    monkeypatch.setattr(svc, "async_wait_recorder", _fake_wait)
    monkeypatch.setattr(svc, "async_read_statistic_point", _fake_read_point)
    monkeypatch.setattr(svc, "async_dispatcher_send", lambda *_args, **_kwargs: None)
    return sum_calls, state_calls


def test_fix_dry_run_makes_no_writes_or_backup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    hass = _FakeHass(
        {CONF_OUTLIER_ENABLED: False, CONF_SENSOR_OVERRIDES: {"sensor.plug": 50.0}}
    )
    sum_calls, state_calls = _patch_recorder(monkeypatch, _sample_series())

    result = asyncio.run(
        svc._execute_fix_internal(
            hass,
            tmp_path,
            {
                ATTR_STATISTIC_IDS: ["sensor.plug"],
                ATTR_DRY_RUN: True,
                ATTR_UPDATE_STATE: True,
            },
        )
    )

    assert result["applied"] is False
    assert result["dry_run"] is True
    assert result["backup_id"] is None
    assert result["summary"]["change_count"] == 2
    assert sum_calls == []
    assert state_calls == []
    assert list_backups(tmp_path) == []


def test_fix_apply_creates_backup_first_and_respects_update_state(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    hass = _FakeHass(
        {CONF_OUTLIER_ENABLED: False, CONF_SENSOR_OVERRIDES: {"sensor.plug": 50.0}}
    )
    store = _sample_series()
    sum_calls, state_calls = _patch_recorder(monkeypatch, store)

    result = asyncio.run(
        svc._execute_fix_internal(
            hass,
            tmp_path,
            {
                ATTR_STATISTIC_IDS: ["sensor.plug"],
                ATTR_DRY_RUN: False,
                ATTR_UPDATE_STATE: False,
                ATTR_ANOMALY_TYPES: [ANOMALY_NEGATIVE_JUMP],
            },
        )
    )

    assert result["applied"] is True
    assert result["backup_id"] is not None
    assert len(sum_calls) == 1
    assert sum_calls[0]["adjustment"] == 0.5
    assert state_calls == []
    assert [p.sum for p in store["sensor.plug"].points] == [10.0, 1010.0, 1011.0, 1011.0]

    backup = load_backup(tmp_path, result["backup_id"])
    assert len(backup.entries) == 1
    assert backup.entries[0].sum_applied is True
    assert backup.entries[0].state_updated is False


def test_fix_aborts_without_db_mutation_when_backup_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    hass = _FakeHass(
        {CONF_OUTLIER_ENABLED: False, CONF_SENSOR_OVERRIDES: {"sensor.plug": 50.0}}
    )
    sum_calls, state_calls = _patch_recorder(monkeypatch, _sample_series())

    def _boom(*_args, **_kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(svc, "create_backup", _boom)

    with pytest.raises(ServiceValidationError, match="Backup failed"):
        asyncio.run(
            svc._execute_fix_internal(
                hass,
                tmp_path,
                {
                    ATTR_STATISTIC_IDS: ["sensor.plug"],
                    ATTR_DRY_RUN: False,
                    ATTR_UPDATE_STATE: True,
                },
            )
        )

    assert sum_calls == []
    assert state_calls == []


def test_multiple_cumulative_spikes_fix_and_full_undo_restore_exact_sums(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verifies before.sum + delta == after.sum across multiple cumulative edits."""
    hass = _FakeHass(
        {CONF_OUTLIER_ENABLED: False, CONF_SENSOR_OVERRIDES: {"sensor.plug": 50.0}}
    )
    store = _sample_series()
    original_sums = [p.sum for p in store["sensor.plug"].points]
    original_states = [p.state for p in store["sensor.plug"].points]
    _patch_recorder(monkeypatch, store)

    fix_res = asyncio.run(
        svc._execute_fix_internal(
            hass,
            tmp_path,
            {
                ATTR_STATISTIC_IDS: ["sensor.plug"],
                ATTR_DRY_RUN: False,
                ATTR_UPDATE_STATE: True,
            },
        )
    )
    assert fix_res["applied"] is True
    assert [p.sum for p in store["sensor.plug"].points] == [10.0, 10.0, 11.0, 11.0]

    undone = asyncio.run(
        svc._execute_undo_internal(
            hass, tmp_path, backup_id=fix_res["backup_id"], dry_run=False
        )
    )
    assert undone["restored"] is True
    assert [p.sum for p in store["sensor.plug"].points] == original_sums
    assert [p.state for p in store["sensor.plug"].points] == original_states


def test_undo_lifo_warning_reverted_at_double_undo_and_delete(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    hass = _FakeHass(
        {CONF_OUTLIER_ENABLED: False, CONF_SENSOR_OVERRIDES: {"sensor.plug": 50.0}}
    )
    store = _sample_series()
    _sum_calls, state_calls = _patch_recorder(monkeypatch, store)

    first = asyncio.run(
        svc._execute_fix_internal(
            hass,
            tmp_path,
            {
                ATTR_STATISTIC_IDS: ["sensor.plug"],
                ATTR_DRY_RUN: False,
                ATTR_UPDATE_STATE: True,
                ATTR_ANOMALY_TYPES: [ANOMALY_THRESHOLD],
            },
        )
    )
    second = asyncio.run(
        svc._execute_fix_internal(
            hass,
            tmp_path,
            {
                ATTR_STATISTIC_IDS: ["sensor.plug"],
                ATTR_DRY_RUN: False,
                ATTR_UPDATE_STATE: True,
                ATTR_ANOMALY_TYPES: [ANOMALY_NEGATIVE_JUMP],
            },
        )
    )
    assert first["applied"] is True
    assert second["applied"] is True
    assert len(state_calls) == 2

    preview = asyncio.run(
        svc._execute_undo_internal(
            hass, tmp_path, backup_id=first["backup_id"], dry_run=True
        )
    )
    assert preview["restored"] is False
    assert any("LIFO" in w for w in preview["warnings"])

    undone_second = asyncio.run(
        svc._execute_undo_internal(
            hass, tmp_path, backup_id=second["backup_id"], dry_run=False
        )
    )
    assert undone_second["restored"] is True
    assert undone_second["reverted_at"] is not None
    assert undone_second["deleted"] is False

    double_preview = asyncio.run(
        svc._execute_undo_internal(
            hass, tmp_path, backup_id=second["backup_id"], dry_run=True
        )
    )
    assert double_preview["already_reverted"] is True
    assert any("already reverted" in w for w in double_preview["warnings"])

    with pytest.raises(ServiceValidationError, match="already reverted"):
        asyncio.run(
            svc._execute_undo_internal(
                hass, tmp_path, backup_id=second["backup_id"], dry_run=False
            )
        )

    undone_first = asyncio.run(
        svc._execute_undo_internal(
            hass,
            tmp_path,
            backup_id=first["backup_id"],
            dry_run=False,
            delete_after_undo=True,
        )
    )
    assert undone_first["restored"] is True
    assert undone_first["deleted"] is True
    assert not any("LIFO" in w for w in undone_first["warnings"])
    assert [r.backup_id for r in list_backups(tmp_path)] == [second["backup_id"]]
    assert [p.sum for p in store["sensor.plug"].points] == [10.0, 1010.0, 1011.0, 1010.5]


def test_noop_sum_adjustment_fails_without_marking_sum_applied(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """If apply_sum_adjustment silently does nothing, fix MUST fail and keep sum_applied=False."""
    hass = _FakeHass(
        {CONF_OUTLIER_ENABLED: False, CONF_SENSOR_OVERRIDES: {"sensor.plug": 50.0}}
    )
    store = _sample_series()
    _patch_recorder(monkeypatch, store)

    # Silent no-op writer: queues nothing into the store
    monkeypatch.setattr(svc, "apply_sum_adjustment", lambda *_a, **_kw: None)

    with pytest.raises(ServiceValidationError, match="did not persist"):
        asyncio.run(
            svc._execute_fix_internal(
                hass,
                tmp_path,
                {
                    ATTR_STATISTIC_IDS: ["sensor.plug"],
                    ATTR_DRY_RUN: False,
                    ATTR_UPDATE_STATE: True,
                    ATTR_ANOMALY_TYPES: [ANOMALY_THRESHOLD],
                },
            )
        )

    backup = list_backups(tmp_path)[0]
    assert backup.entries[0].sum_applied is False
    assert backup.entries[0].state_applied is False
    assert [p.sum for p in store["sensor.plug"].points] == [10.0, 1010.0, 1011.0, 1010.5]

    # Undo on this backup must NOT alter sums at all
    sum_calls, state_calls = _patch_recorder(monkeypatch, store)
    undone = asyncio.run(
        svc._execute_undo_internal(
            hass, tmp_path, backup_id=backup.backup_id, dry_run=False
        )
    )
    assert undone["restored"] is True
    assert sum_calls == []
    assert state_calls == []
    assert [p.sum for p in store["sensor.plug"].points] == [10.0, 1010.0, 1011.0, 1010.5]


def test_intra_entry_fix_state_failure_persists_sum_applied_and_undo_restores_sum(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """sum succeeds, state fails on the SAME entry -> undo restores sum cleanly."""
    hass = _FakeHass(
        {CONF_OUTLIER_ENABLED: False, CONF_SENSOR_OVERRIDES: {"sensor.plug": 50.0}}
    )
    store = _sample_series()
    _patch_recorder(monkeypatch, store)

    async def _fail_state(_hass, **_kwargs):
        raise RuntimeError("simulated state write failure")

    monkeypatch.setattr(svc, "async_update_statistic_state", _fail_state)

    with pytest.raises(ServiceValidationError, match="Repair failed partway through"):
        asyncio.run(
            svc._execute_fix_internal(
                hass,
                tmp_path,
                {
                    ATTR_STATISTIC_IDS: ["sensor.plug"],
                    ATTR_DRY_RUN: False,
                    ATTR_UPDATE_STATE: True,
                    ATTR_ANOMALY_TYPES: [ANOMALY_THRESHOLD],
                },
            )
        )

    backup = list_backups(tmp_path)[0]
    assert backup.entries[0].sum_applied is True
    assert backup.entries[0].state_applied is False
    assert [p.sum for p in store["sensor.plug"].points] == [10.0, 10.0, 11.0, 10.5]

    sum_calls, state_calls = _patch_recorder(monkeypatch, store)
    undone = asyncio.run(
        svc._execute_undo_internal(
            hass, tmp_path, backup_id=backup.backup_id, dry_run=False
        )
    )
    assert undone["restored"] is True
    assert len(sum_calls) == 1
    assert state_calls == []
    assert [p.sum for p in store["sensor.plug"].points] == [10.0, 1010.0, 1011.0, 1010.5]


def test_intra_entry_undo_state_failure_persists_sum_reverted_and_retry_is_idempotent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """undo sum succeeds, undo state fails on the SAME entry -> retry never double-inverts."""
    hass = _FakeHass(
        {CONF_OUTLIER_ENABLED: False, CONF_SENSOR_OVERRIDES: {"sensor.plug": 50.0}}
    )
    store = _sample_series()
    _patch_recorder(monkeypatch, store)

    fix_res = asyncio.run(
        svc._execute_fix_internal(
            hass,
            tmp_path,
            {
                ATTR_STATISTIC_IDS: ["sensor.plug"],
                ATTR_DRY_RUN: False,
                ATTR_UPDATE_STATE: True,
                ATTR_ANOMALY_TYPES: [ANOMALY_THRESHOLD],
            },
        )
    )
    backup_id = fix_res["backup_id"]

    _patch_recorder(monkeypatch, store)

    async def _fail_state(_hass, **_kwargs):
        raise RuntimeError("simulated undo state failure")

    monkeypatch.setattr(svc, "async_update_statistic_state", _fail_state)

    with pytest.raises(ServiceValidationError, match="Undo failed partway through"):
        asyncio.run(
            svc._execute_undo_internal(hass, tmp_path, backup_id=backup_id, dry_run=False)
        )

    after_fail = load_backup(tmp_path, backup_id)
    assert after_fail.is_reverted is False
    assert after_fail.entries[0].sum_reverted is True
    assert after_fail.entries[0].state_reverted is False
    assert after_fail.entries[0].reverted is False
    assert [p.sum for p in store["sensor.plug"].points] == [10.0, 1010.0, 1011.0, 1010.5]

    sum_calls, state_calls = _patch_recorder(monkeypatch, store)
    retry = asyncio.run(
        svc._execute_undo_internal(hass, tmp_path, backup_id=backup_id, dry_run=False)
    )
    assert retry["restored"] is True
    assert sum_calls == []
    assert len(state_calls) == 1
    assert [p.sum for p in store["sensor.plug"].points] == [10.0, 1010.0, 1011.0, 1010.5]
    assert store["sensor.plug"].points[1].state == 1010.0


def test_missing_row_and_null_sum_fail_without_deleting_backup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    hass = _FakeHass()
    store = _sample_series()
    _patch_recorder(monkeypatch, store)

    # Simulate missing state row during undo with delete_after_undo=True
    async def _missing_row(_hass, **_kwargs):
        return 0

    monkeypatch.setattr(svc, "async_update_statistic_state", _missing_row)

    backup = create_backup(
        tmp_path,
        strategy="remove_spike",
        update_state=True,
        entries=[
            BackupEntry(
                statistic_id="sensor.plug",
                table="statistics",
                unit_of_measurement="kWh",
                start_ts=1_760_003_600.0,
                old_state=None,
                new_state=1010.0,
                old_sum=110.0,
                applied_adjustment=-1000.0,
                state_updated=True,
                sum_applied=True,
                state_applied=True,
            )
        ],
    )

    with pytest.raises(ServiceValidationError, match="State row not found during undo"):
        asyncio.run(
            svc._execute_undo_internal(
                hass,
                tmp_path,
                backup_id=backup.backup_id,
                dry_run=False,
                delete_after_undo=True,
            )
        )

    # Backup MUST still exist and NOT be marked reverted
    after = load_backup(tmp_path, backup.backup_id)
    assert after.is_reverted is False
    assert after.entries[0].sum_reverted is True
    assert after.entries[0].state_reverted is False


def test_tiny_0005_noop_sum_adjustment_fails_strict_tolerance(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """10 / 10.005 / 10.005 / 10.005 with -0.005 no-op MUST fail and never become 10.010."""
    base_ts = 1_760_000_000.0
    store = {
        "sensor.plug": StatisticSeries(
            statistic_id="sensor.plug",
            unit_of_measurement="kWh",
            has_sum=True,
            points=[
                StatPoint(start_ts=base_ts, state=10.0, sum=10.0),
                StatPoint(start_ts=base_ts + 3600.0, state=10.005, sum=10.005),
                StatPoint(start_ts=base_ts + 7200.0, state=10.005, sum=10.005),
                StatPoint(start_ts=base_ts + 10800.0, state=10.005, sum=10.005),
            ],
        )
    }
    hass = _FakeHass(
        {
            CONF_OUTLIER_ENABLED: False,
            CONF_SENSOR_OVERRIDES: {"sensor.plug": 0.001},
        }
    )
    _patch_recorder(monkeypatch, store)
    monkeypatch.setattr(svc, "apply_sum_adjustment", lambda *_a, **_kw: None)

    with pytest.raises(ServiceValidationError, match="did not persist"):
        asyncio.run(
            svc._execute_fix_internal(
                hass,
                tmp_path,
                {
                    ATTR_STATISTIC_IDS: ["sensor.plug"],
                    ATTR_DRY_RUN: False,
                    ATTR_UPDATE_STATE: True,
                    ATTR_ANOMALY_TYPES: [ANOMALY_THRESHOLD],
                    "epsilon": 0.0001,
                },
            )
        )

    backup = list_backups(tmp_path)[0]
    assert backup.entries[0].sum_applied is False
    assert backup.entries[0].sum_state == "ambiguous"
    assert backup.entries[0].pending_op == "fix_sum"
    assert [p.sum for p in store["sensor.plug"].points] == [10.0, 10.005, 10.005, 10.005]

    sum_calls, _state_calls = _patch_recorder(monkeypatch, store)
    undone = asyncio.run(
        svc._execute_undo_internal(hass, tmp_path, backup_id=backup.backup_id, dry_run=False)
    )
    assert undone["restored"] is True
    assert sum_calls == []
    assert [p.sum for p in store["sensor.plug"].points] == [10.0, 10.005, 10.005, 10.005]


def test_crash_after_fix_write_marks_ambiguous_and_undo_resolves(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Post-write read failure after fix leaves pending_op='fix_sum'; undo resolves cleanly."""
    hass = _FakeHass(
        {CONF_OUTLIER_ENABLED: False, CONF_SENSOR_OVERRIDES: {"sensor.plug": 50.0}}
    )
    store = _sample_series()
    _patch_recorder(monkeypatch, store)

    real_read = svc.async_read_statistic_point
    calls = {"n": 0}

    async def _fail_second_read(*args, **kwargs):
        calls["n"] += 1
        if calls["n"] == 2:
            raise RuntimeError("DB temporarily unreadable after write")
        return await real_read(*args, **kwargs)

    monkeypatch.setattr(svc, "async_read_statistic_point", _fail_second_read)

    with pytest.raises(ServiceValidationError, match="ambiguous"):
        asyncio.run(
            svc._execute_fix_internal(
                hass,
                tmp_path,
                {
                    ATTR_STATISTIC_IDS: ["sensor.plug"],
                    ATTR_DRY_RUN: False,
                    ATTR_UPDATE_STATE: True,
                    ATTR_ANOMALY_TYPES: [ANOMALY_THRESHOLD],
                },
            )
        )

    backup = list_backups(tmp_path)[0]
    assert backup.entries[0].pending_op == "fix_sum"
    assert backup.entries[0].sum_state == "ambiguous"
    assert backup.entries[0].expected_before_sum == 1010.0
    assert backup.entries[0].expected_after_sum == 10.0
    assert [p.sum for p in store["sensor.plug"].points] == [10.0, 10.0, 11.0, 10.5]

    # DB is readable again -> undo resolves pending fix_sum and reverts cleanly once
    sum_calls, _state_calls = _patch_recorder(monkeypatch, store)
    undone = asyncio.run(
        svc._execute_undo_internal(hass, tmp_path, backup_id=backup.backup_id, dry_run=False)
    )
    assert undone["restored"] is True
    assert len(sum_calls) == 1
    assert [p.sum for p in store["sensor.plug"].points] == [10.0, 1010.0, 1011.0, 1010.5]


def test_crash_after_undo_write_resolves_without_double_inversion(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Post-write read failure after undo leaves pending_op='undo_sum'; retry never double-inverts."""
    hass = _FakeHass(
        {CONF_OUTLIER_ENABLED: False, CONF_SENSOR_OVERRIDES: {"sensor.plug": 50.0}}
    )
    store = _sample_series()
    _patch_recorder(monkeypatch, store)

    fix_res = asyncio.run(
        svc._execute_fix_internal(
            hass,
            tmp_path,
            {
                ATTR_STATISTIC_IDS: ["sensor.plug"],
                ATTR_DRY_RUN: False,
                ATTR_UPDATE_STATE: True,
                ATTR_ANOMALY_TYPES: [ANOMALY_THRESHOLD],
            },
        )
    )
    backup_id = fix_res["backup_id"]

    _patch_recorder(monkeypatch, store)
    real_read = svc.async_read_statistic_point
    calls = {"n": 0}

    async def _fail_second_read(*args, **kwargs):
        calls["n"] += 1
        # 1: Phase 1 conflict check, 2: Phase 2 before_sum, 3: Phase 2 post-write read -> fail!
        if calls["n"] == 3:
            raise RuntimeError("DB temporarily unreadable after undo write")
        return await real_read(*args, **kwargs)

    monkeypatch.setattr(svc, "async_read_statistic_point", _fail_second_read)

    with pytest.raises(ServiceValidationError, match="ambiguous"):
        asyncio.run(
            svc._execute_undo_internal(hass, tmp_path, backup_id=backup_id, dry_run=False)
        )

    after_fail = load_backup(tmp_path, backup_id)
    assert after_fail.entries[0].pending_op == "undo_sum"
    assert after_fail.entries[0].sum_state == "ambiguous"
    assert [p.sum for p in store["sensor.plug"].points] == [10.0, 1010.0, 1011.0, 1010.5]

    # Retry with DB readable -> must NOT call apply_sum_adjustment again!
    sum_calls, _state_calls = _patch_recorder(monkeypatch, store)
    retry = asyncio.run(
        svc._execute_undo_internal(hass, tmp_path, backup_id=backup_id, dry_run=False)
    )
    assert retry["restored"] is True
    assert sum_calls == []
    assert [p.sum for p in store["sensor.plug"].points] == [10.0, 1010.0, 1011.0, 1010.5]


def test_missing_state_row_during_fix_fails_and_preserves_sum_applied(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    hass = _FakeHass(
        {CONF_OUTLIER_ENABLED: False, CONF_SENSOR_OVERRIDES: {"sensor.plug": 50.0}}
    )
    store = _sample_series()
    _patch_recorder(monkeypatch, store)

    async def _missing_state(_hass, **_kwargs):
        return 0

    monkeypatch.setattr(svc, "async_update_statistic_state", _missing_state)

    with pytest.raises(ServiceValidationError, match="State row not found"):
        asyncio.run(
            svc._execute_fix_internal(
                hass,
                tmp_path,
                {
                    ATTR_STATISTIC_IDS: ["sensor.plug"],
                    ATTR_DRY_RUN: False,
                    ATTR_UPDATE_STATE: True,
                    ATTR_ANOMALY_TYPES: [ANOMALY_THRESHOLD],
                },
            )
        )

    backup = list_backups(tmp_path)[0]
    assert backup.entries[0].sum_applied is True
    assert backup.entries[0].state_applied is False
    assert [p.sum for p in store["sensor.plug"].points] == [10.0, 10.0, 11.0, 10.5]

    sum_calls, state_calls = _patch_recorder(monkeypatch, store)
    undone = asyncio.run(
        svc._execute_undo_internal(hass, tmp_path, backup_id=backup.backup_id, dry_run=False)
    )
    assert undone["restored"] is True
    assert len(sum_calls) == 1
    assert state_calls == []
    assert [p.sum for p in store["sensor.plug"].points] == [10.0, 1010.0, 1011.0, 1010.5]


def test_ambiguous_backup_refuses_blind_undo_and_survives_prune(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    hass = _FakeHass()
    base_ts = 1_760_000_000.0
    store = {
        "sensor.plug": StatisticSeries(
            statistic_id="sensor.plug",
            unit_of_measurement="kWh",
            has_sum=True,
            points=[StatPoint(start_ts=base_ts + 3600.0, state=555.0, sum=555.0)],
        )
    }
    sum_calls, _state_calls = _patch_recorder(monkeypatch, store)

    ambiguous = create_backup(
        tmp_path,
        strategy="remove_spike",
        update_state=False,
        entries=[
            BackupEntry(
                statistic_id="sensor.plug",
                table="statistics",
                unit_of_measurement="kWh",
                start_ts=base_ts + 3600.0,
                old_state=1010.0,
                new_state=10.0,
                old_sum=1010.0,
                applied_adjustment=-1000.0,
                state_updated=False,
                sum_applied=False,
                state_applied=False,
                pending_op="fix_sum",
                expected_before_sum=1010.0,
                expected_after_sum=10.0,
                sum_state="ambiguous",
            )
        ],
    )

    with pytest.raises(ServiceValidationError, match="Ambiguous pending fix_sum"):
        asyncio.run(
            svc._execute_undo_internal(
                hass,
                tmp_path,
                backup_id=ambiguous.backup_id,
                dry_run=False,
                delete_after_undo=True,
            )
        )

    assert sum_calls == []
    assert load_backup(tmp_path, ambiguous.backup_id).has_unresolved_entries is True
    # Older unresolved backup must NOT be pruned when a newer backup exceeds max_count=1
    from datetime import datetime, timedelta, timezone

    create_backup(
        tmp_path,
        strategy="remove_spike",
        update_state=False,
        entries=[],
        now=datetime.now(timezone.utc) + timedelta(minutes=5),
    )
    removed = prune_backups(tmp_path, max_count=1, max_age_days=1)
    assert ambiguous.backup_id not in removed
    assert load_backup(tmp_path, ambiguous.backup_id).has_unresolved_entries is True


def test_commit_delay_polls_until_persisted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Simulates commit_interval=1 where first post-write reads still return old sum."""
    hass = _FakeHass(
        {CONF_OUTLIER_ENABLED: False, CONF_SENSOR_OVERRIDES: {"sensor.plug": 50.0}}
    )
    store = _sample_series()
    _patch_recorder(monkeypatch, store)
    real_read = svc.async_read_statistic_point
    reads = {"post_write": 0}

    async def _delayed_read(_hass, *, statistic_id, start_ts, **kwargs):
        point = await real_read(_hass, statistic_id=statistic_id, start_ts=start_ts, **kwargs)
        # First call is the pre-write read (1010.0); next two mimic uncommitted snapshot
        if reads["post_write"] == 0 and point is not None and point.sum == 10.0:
            reads["post_write"] = 1
            return StatPoint(start_ts=start_ts, state=point.state, sum=1010.0)
        if reads["post_write"] == 1:
            reads["post_write"] = 2
            return StatPoint(start_ts=start_ts, state=point.state, sum=1010.0)
        return point

    monkeypatch.setattr(svc, "async_read_statistic_point", _delayed_read)
    monkeypatch.setattr(svc, "COMMIT_POLL_INTERVAL_SECONDS", 0.01)

    res = asyncio.run(
        svc._execute_fix_internal(
            hass,
            tmp_path,
            {
                ATTR_STATISTIC_IDS: ["sensor.plug"],
                ATTR_DRY_RUN: False,
                ATTR_UPDATE_STATE: True,
                ATTR_ANOMALY_TYPES: [ANOMALY_THRESHOLD],
            },
        )
    )
    assert res["applied"] is True
    assert reads["post_write"] == 2
    backup = load_backup(tmp_path, res["backup_id"])
    assert backup.entries[0].sum_applied is True
    assert backup.entries[0].sum_state == "applied"
    assert [p.sum for p in store["sensor.plug"].points] == [10.0, 10.0, 11.0, 10.5]


def test_multi_fix_with_ambiguous_second_entry_resolves_all_before_undo_lifo(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """10/1010/1011/1010.5/1011 kWh: fix1 succeeds, fix2 writes then read fails -> undo restores all."""
    base_ts = 1_760_000_000.0
    store = {
        "sensor.plug": StatisticSeries(
            statistic_id="sensor.plug",
            unit_of_measurement="kWh",
            has_sum=True,
            points=[
                StatPoint(start_ts=base_ts, state=10.0, sum=10.0),
                StatPoint(start_ts=base_ts + 3600.0, state=1010.0, sum=1010.0),
                StatPoint(start_ts=base_ts + 7200.0, state=1011.0, sum=1011.0),
                StatPoint(start_ts=base_ts + 10800.0, state=1010.5, sum=1010.5),
                StatPoint(start_ts=base_ts + 14400.0, state=1011.0, sum=1011.0),
            ],
        )
    }
    hass = _FakeHass(
        {CONF_OUTLIER_ENABLED: False, CONF_SENSOR_OVERRIDES: {"sensor.plug": 50.0}}
    )
    _patch_recorder(monkeypatch, store)
    real_read = svc.async_read_statistic_point
    read_count = {"n": 0}

    async def _fail_second_post_write_read(*args, **kwargs):
        read_count["n"] += 1
        # 1: fix1 before, 2: fix1 after, 3: fix2 before, 4: fix2 after -> fail!
        if read_count["n"] == 4:
            raise RuntimeError("simulated post-write read failure on entry 2")
        return await real_read(*args, **kwargs)

    monkeypatch.setattr(svc, "async_read_statistic_point", _fail_second_post_write_read)

    with pytest.raises(ServiceValidationError, match="ambiguous"):
        asyncio.run(
            svc._execute_fix_internal(
                hass,
                tmp_path,
                {
                    ATTR_STATISTIC_IDS: ["sensor.plug"],
                    ATTR_DRY_RUN: False,
                    ATTR_UPDATE_STATE: True,
                },
            )
        )

    backup = list_backups(tmp_path)[0]
    assert backup.entries[0].sum_applied is True
    assert backup.entries[1].sum_applied is False
    assert backup.entries[1].pending_op == "fix_sum"
    assert backup.entries[1].sum_state == "ambiguous"
    # Both writes actually persisted in DB:
    assert [p.sum for p in store["sensor.plug"].points] == [10.0, 10.0, 11.0, 11.0, 11.5]

    # Restore readable DB; undo must resolve BOTH entries BEFORE reverting entry 0!
    _patch_recorder(monkeypatch, store)
    undone = asyncio.run(
        svc._execute_undo_internal(hass, tmp_path, backup_id=backup.backup_id, dry_run=False)
    )
    assert undone["restored"] is True
    assert [p.sum for p in store["sensor.plug"].points] == [10.0, 1010.0, 1011.0, 1010.5, 1011.0]
    assert [p.state for p in store["sensor.plug"].points] == [10.0, 1010.0, 1011.0, 1010.5, 1011.0]


def test_cancellation_persists_pending_status_and_reraises(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """CancelledError between dispatch and verification keeps pending_op for safe undo."""
    hass = _FakeHass(
        {CONF_OUTLIER_ENABLED: False, CONF_SENSOR_OVERRIDES: {"sensor.plug": 50.0}}
    )
    store = _sample_series()
    _patch_recorder(monkeypatch, store)

    async def _cancel_wait(_hass):
        raise asyncio.CancelledError()

    monkeypatch.setattr(svc, "async_wait_recorder", _cancel_wait)

    with pytest.raises(asyncio.CancelledError):
        asyncio.run(
            svc._execute_fix_internal(
                hass,
                tmp_path,
                {
                    ATTR_STATISTIC_IDS: ["sensor.plug"],
                    ATTR_DRY_RUN: False,
                    ATTR_UPDATE_STATE: True,
                    ATTR_ANOMALY_TYPES: [ANOMALY_THRESHOLD],
                },
            )
        )

    backup = list_backups(tmp_path)[0]
    assert backup.entries[0].pending_op == "fix_sum"
    assert backup.entries[0].sum_state == "pending"
    assert [p.sum for p in store["sensor.plug"].points] == [10.0, 10.0, 11.0, 10.5]

    # Undo recovers cleanly using the persisted pending_op='fix_sum'
    _patch_recorder(monkeypatch, store)
    undone = asyncio.run(
        svc._execute_undo_internal(hass, tmp_path, backup_id=backup.backup_id, dry_run=False)
    )
    assert undone["restored"] is True
    assert [p.sum for p in store["sensor.plug"].points] == [10.0, 1010.0, 1011.0, 1010.5]


def test_cancellation_after_fix_state_commit_restores_both_sum_and_state(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """110/110 -> 10/10: CancelledError right after state commit before state_applied=True."""
    base_ts = 1_760_000_000.0
    store = {
        "sensor.plug": StatisticSeries(
            statistic_id="sensor.plug",
            unit_of_measurement="kWh",
            has_sum=True,
            points=[
                StatPoint(start_ts=base_ts, state=10.0, sum=10.0),
                StatPoint(start_ts=base_ts + 3600.0, state=110.0, sum=110.0),
                StatPoint(start_ts=base_ts + 7200.0, state=111.0, sum=111.0),
                StatPoint(start_ts=base_ts + 10800.0, state=112.0, sum=112.0),
            ],
        )
    }
    hass = _FakeHass(
        {CONF_OUTLIER_ENABLED: False, CONF_SENSOR_OVERRIDES: {"sensor.plug": 50.0}}
    )
    _patch_recorder(monkeypatch, store)
    real_update_state = svc.async_update_statistic_state

    async def _commit_then_cancel(_hass, **kwargs):
        updated = await real_update_state(_hass, **kwargs)
        assert updated == 1
        raise asyncio.CancelledError()

    monkeypatch.setattr(svc, "async_update_statistic_state", _commit_then_cancel)

    with pytest.raises(asyncio.CancelledError):
        asyncio.run(
            svc._execute_fix_internal(
                hass,
                tmp_path,
                {
                    ATTR_STATISTIC_IDS: ["sensor.plug"],
                    ATTR_DRY_RUN: False,
                    ATTR_UPDATE_STATE: True,
                    ATTR_ANOMALY_TYPES: [ANOMALY_THRESHOLD],
                },
            )
        )

    backup = list_backups(tmp_path)[0]
    assert backup.entries[0].sum_applied is True
    assert backup.entries[0].state_applied is False
    assert backup.entries[0].state_pending_op == "fix_state"
    assert backup.entries[0].state_status == "pending"
    assert backup.entries[0].expected_before_state == 110.0
    assert backup.entries[0].expected_after_state == 10.0
    # DB actually has BOTH updated:
    assert store["sensor.plug"].points[1].sum == 10.0
    assert store["sensor.plug"].points[1].state == 10.0

    # Undo must restore BOTH sum AND state back to 110.0!
    _patch_recorder(monkeypatch, store)
    undone = asyncio.run(
        svc._execute_undo_internal(hass, tmp_path, backup_id=backup.backup_id, dry_run=False)
    )
    assert undone["restored"] is True
    assert [p.sum for p in store["sensor.plug"].points] == [10.0, 110.0, 111.0, 112.0]
    assert [p.state for p in store["sensor.plug"].points] == [10.0, 110.0, 111.0, 112.0]


def test_cancellation_after_undo_state_commit_does_not_overwrite(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """CancelledError right after undo state commit -> retry resolves without extra write."""
    hass = _FakeHass(
        {CONF_OUTLIER_ENABLED: False, CONF_SENSOR_OVERRIDES: {"sensor.plug": 50.0}}
    )
    store = _sample_series()
    _patch_recorder(monkeypatch, store)

    fix_res = asyncio.run(
        svc._execute_fix_internal(
            hass,
            tmp_path,
            {
                ATTR_STATISTIC_IDS: ["sensor.plug"],
                ATTR_DRY_RUN: False,
                ATTR_UPDATE_STATE: True,
                ATTR_ANOMALY_TYPES: [ANOMALY_THRESHOLD],
            },
        )
    )
    backup_id = fix_res["backup_id"]

    _patch_recorder(monkeypatch, store)
    real_update_state = svc.async_update_statistic_state

    async def _commit_then_cancel(_hass, **kwargs):
        updated = await real_update_state(_hass, **kwargs)
        assert updated == 1
        raise asyncio.CancelledError()

    monkeypatch.setattr(svc, "async_update_statistic_state", _commit_then_cancel)

    with pytest.raises(asyncio.CancelledError):
        asyncio.run(
            svc._execute_undo_internal(hass, tmp_path, backup_id=backup_id, dry_run=False)
        )

    mid = load_backup(tmp_path, backup_id)
    assert mid.entries[0].state_pending_op == "undo_state"
    assert mid.entries[0].state_status == "pending"

    sum_calls, state_calls = _patch_recorder(monkeypatch, store)
    retry = asyncio.run(
        svc._execute_undo_internal(hass, tmp_path, backup_id=backup_id, dry_run=False)
    )
    assert retry["restored"] is True
    assert sum_calls == []
    assert state_calls == []
    assert store["sensor.plug"].points[1].state == 1010.0


def test_pending_fix_sum_recovery_polls_delayed_commit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Phase 1 recovery polls so a delayed commit from a cancelled fix is still detected."""
    base_ts = 1_760_000_000.0
    store = _sample_series(base_ts)
    # Actual DB already moved to 10.0 after commit landed
    store["sensor.plug"].points[1] = StatPoint(
        start_ts=base_ts + 3600.0, state=1010.0, sum=10.0
    )
    hass = _FakeHass()
    _patch_recorder(monkeypatch, store)
    real_read = svc.async_read_statistic_point
    reads = {"n": 0}

    async def _delayed_recovery_read(_hass, *, statistic_id, start_ts, **kwargs):
        reads["n"] += 1
        if reads["n"] == 1:
            return StatPoint(start_ts=start_ts, state=1010.0, sum=1010.0)
        return await real_read(_hass, statistic_id=statistic_id, start_ts=start_ts, **kwargs)

    monkeypatch.setattr(svc, "async_read_statistic_point", _delayed_recovery_read)
    monkeypatch.setattr(svc, "COMMIT_POLL_INTERVAL_SECONDS", 0.01)

    backup = create_backup(
        tmp_path,
        strategy="remove_spike",
        update_state=False,
        entries=[
            BackupEntry(
                statistic_id="sensor.plug",
                table="statistics",
                unit_of_measurement="kWh",
                start_ts=base_ts + 3600.0,
                old_state=1010.0,
                new_state=10.0,
                old_sum=1010.0,
                applied_adjustment=-1000.0,
                state_updated=False,
                sum_applied=False,
                state_applied=False,
                pending_op="fix_sum",
                expected_before_sum=1010.0,
                expected_after_sum=10.0,
                sum_state="pending",
            )
        ],
    )

    undone = asyncio.run(
        svc._execute_undo_internal(hass, tmp_path, backup_id=backup.backup_id, dry_run=False)
    )
    assert undone["restored"] is True
    assert reads["n"] >= 2
    assert store["sensor.plug"].points[1].sum == 1010.0


def test_pending_fix_state_parallel_change_refuses_blind_overwrite(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    base_ts = 1_760_000_000.0
    store = {
        "sensor.plug": StatisticSeries(
            statistic_id="sensor.plug",
            unit_of_measurement="kWh",
            has_sum=True,
            points=[StatPoint(start_ts=base_ts + 3600.0, state=77.0, sum=110.0)],
        )
    }
    hass = _FakeHass()
    _patch_recorder(monkeypatch, store)

    backup = create_backup(
        tmp_path,
        strategy="remove_spike",
        update_state=True,
        entries=[
            BackupEntry(
                statistic_id="sensor.plug",
                table="statistics",
                unit_of_measurement="kWh",
                start_ts=base_ts + 3600.0,
                old_state=110.0,
                new_state=10.0,
                old_sum=110.0,
                applied_adjustment=-100.0,
                state_updated=True,
                sum_applied=True,
                state_applied=False,
                sum_state="applied",
                state_pending_op="fix_state",
                expected_before_state=110.0,
                expected_after_state=10.0,
                state_status="pending",
            )
        ],
    )

    with pytest.raises(ServiceValidationError, match="Ambiguous pending fix_state"):
        asyncio.run(
            svc._execute_undo_internal(
                hass,
                tmp_path,
                backup_id=backup.backup_id,
                dry_run=False,
                delete_after_undo=True,
            )
        )

    assert store["sensor.plug"].points[0].state == 77.0
    assert load_backup(tmp_path, backup.backup_id).entries[0].state_status == "ambiguous"


def test_regular_undo_refuses_to_overwrite_external_state_change(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Regular undo must NOT overwrite state externally changed from 10 to 77."""
    base_ts = 1_760_000_000.0
    store = {
        "sensor.plug": StatisticSeries(
            statistic_id="sensor.plug",
            unit_of_measurement="kWh",
            has_sum=True,
            points=[
                StatPoint(start_ts=base_ts, state=10.0, sum=10.0),
                StatPoint(start_ts=base_ts + 3600.0, state=110.0, sum=110.0),
                StatPoint(start_ts=base_ts + 7200.0, state=111.0, sum=111.0),
            ],
        )
    }
    hass = _FakeHass(
        {CONF_OUTLIER_ENABLED: False, CONF_SENSOR_OVERRIDES: {"sensor.plug": 50.0}}
    )
    _patch_recorder(monkeypatch, store)

    fix_res = asyncio.run(
        svc._execute_fix_internal(
            hass,
            tmp_path,
            {
                ATTR_STATISTIC_IDS: ["sensor.plug"],
                ATTR_DRY_RUN: False,
                ATTR_UPDATE_STATE: True,
                ATTR_ANOMALY_TYPES: [ANOMALY_THRESHOLD],
            },
        )
    )
    assert fix_res["applied"] is True
    assert store["sensor.plug"].points[1].sum == 10.0
    assert store["sensor.plug"].points[1].state == 10.0

    # External edit modifies state to 77.0 after completed fix
    store["sensor.plug"].points[1] = StatPoint(
        start_ts=base_ts + 3600.0, state=77.0, sum=10.0
    )

    with pytest.raises(ServiceValidationError, match="State conflict detected"):
        asyncio.run(
            svc._execute_undo_internal(
                hass, tmp_path, backup_id=fix_res["backup_id"], dry_run=False
            )
        )

    assert store["sensor.plug"].points[1].state == 77.0
    assert store["sensor.plug"].points[1].sum == 10.0
    assert load_backup(tmp_path, fix_res["backup_id"]).is_reverted is False


def test_regular_undo_refuses_to_revert_external_sum_change(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Regular undo must abort cleanly if sum was externally changed."""
    base_ts = 1_760_000_000.0
    store = {
        "sensor.plug": StatisticSeries(
            statistic_id="sensor.plug",
            unit_of_measurement="kWh",
            has_sum=True,
            points=[
                StatPoint(start_ts=base_ts, state=10.0, sum=10.0),
                StatPoint(start_ts=base_ts + 3600.0, state=110.0, sum=110.0),
                StatPoint(start_ts=base_ts + 7200.0, state=111.0, sum=111.0),
            ],
        )
    }
    hass = _FakeHass(
        {CONF_OUTLIER_ENABLED: False, CONF_SENSOR_OVERRIDES: {"sensor.plug": 50.0}}
    )
    _patch_recorder(monkeypatch, store)

    fix_res = asyncio.run(
        svc._execute_fix_internal(
            hass,
            tmp_path,
            {
                ATTR_STATISTIC_IDS: ["sensor.plug"],
                ATTR_DRY_RUN: False,
                ATTR_UPDATE_STATE: True,
                ATTR_ANOMALY_TYPES: [ANOMALY_THRESHOLD],
            },
        )
    )
    store["sensor.plug"].points[1] = StatPoint(
        start_ts=base_ts + 3600.0, state=10.0, sum=42.0
    )

    with pytest.raises(ServiceValidationError, match="Sum conflict detected"):
        asyncio.run(
            svc._execute_undo_internal(
                hass, tmp_path, backup_id=fix_res["backup_id"], dry_run=False
            )
        )

    assert store["sensor.plug"].points[1].sum == 42.0
    assert store["sensor.plug"].points[1].state == 10.0
    assert load_backup(tmp_path, fix_res["backup_id"]).is_reverted is False


def test_pending_fix_sum_timeout_stays_ambiguous_instead_of_idle(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """First recovery timeout on a still-'pending' sum must keep pending_op & mark ambiguous."""
    base_ts = 1_760_000_000.0
    store = _sample_series(base_ts)
    hass = _FakeHass()
    _patch_recorder(monkeypatch, store)
    monkeypatch.setattr(svc, "DEFAULT_COMMIT_WAIT_SECONDS", 0.05)
    monkeypatch.setattr(svc, "COMMIT_POLL_INTERVAL_SECONDS", 0.01)

    backup = create_backup(
        tmp_path,
        strategy="remove_spike",
        update_state=False,
        entries=[
            BackupEntry(
                statistic_id="sensor.plug",
                table="statistics",
                unit_of_measurement="kWh",
                start_ts=base_ts + 3600.0,
                old_state=1010.0,
                new_state=10.0,
                old_sum=1010.0,
                applied_adjustment=-1000.0,
                state_updated=False,
                sum_applied=False,
                state_applied=False,
                pending_op="fix_sum",
                expected_before_sum=1010.0,
                expected_after_sum=10.0,
                sum_state="pending",
            )
        ],
    )

    with pytest.raises(ServiceValidationError, match="kept ambiguous"):
        asyncio.run(
            svc._execute_undo_internal(hass, tmp_path, backup_id=backup.backup_id, dry_run=False)
        )

    after = load_backup(tmp_path, backup.backup_id)
    assert after.entries[0].pending_op == "fix_sum"
    assert after.entries[0].sum_state == "ambiguous"


def test_inflight_state_executor_awaited_before_undo_recovery(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Undo waits for a cancelled in-flight state update task before reading DB."""
    base_ts = 1_760_000_000.0
    store = {
        "sensor.plug": StatisticSeries(
            statistic_id="sensor.plug",
            unit_of_measurement="kWh",
            has_sum=True,
            points=[
                StatPoint(start_ts=base_ts, state=10.0, sum=10.0),
                StatPoint(start_ts=base_ts + 3600.0, state=110.0, sum=110.0),
                StatPoint(start_ts=base_ts + 7200.0, state=111.0, sum=111.0),
            ],
        )
    }
    hass = _FakeHass(
        {CONF_OUTLIER_ENABLED: False, CONF_SENSOR_OVERRIDES: {"sensor.plug": 50.0}}
    )
    _patch_recorder(monkeypatch, store)
    real_update = svc.async_update_statistic_state

    async def _run_scenario() -> None:
        started = asyncio.Event()
        release = asyncio.Event()

        async def _slow_state_update(_hass, **kwargs):
            started.set()
            await release.wait()
            return await real_update(_hass, **kwargs)

        monkeypatch.setattr(svc, "async_update_statistic_state", _slow_state_update)

        fix_task = asyncio.create_task(
            svc._execute_fix_internal(
                hass,
                tmp_path,
                {
                    ATTR_STATISTIC_IDS: ["sensor.plug"],
                    ATTR_DRY_RUN: False,
                    ATTR_UPDATE_STATE: True,
                    ATTR_ANOMALY_TYPES: [ANOMALY_THRESHOLD],
                },
            )
        )
        await started.wait()
        fix_task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await fix_task

        backup = list_backups(tmp_path)[0]
        assert backup.entries[0].state_pending_op == "fix_state"
        assert backup.entries[0].state_status == "pending"
        # DB still has old state=110.0 because the executor task is still running!
        assert store["sensor.plug"].points[1].state == 110.0

        # Start undo while slow worker is still running, then release the worker
        undo_task = asyncio.create_task(
            svc._execute_undo_internal(
                hass, tmp_path, backup_id=backup.backup_id, dry_run=False
            )
        )
        await asyncio.sleep(0.02)
        release.set()
        undone = await undo_task
        assert undone["restored"] is True

    asyncio.run(_run_scenario())
    assert [p.sum for p in store["sensor.plug"].points] == [10.0, 110.0, 111.0]
    assert [p.state for p in store["sensor.plug"].points] == [10.0, 110.0, 111.0]


def test_undo_noop_then_retry_undo_restores_exact_sums_and_blocks_third(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """10/110/110/110 -> fix -> 1st undo no-op -> 2nd undo restores all -> 3rd blocked."""
    base_ts = 1_760_000_000.0
    store = {
        "sensor.plug": StatisticSeries(
            statistic_id="sensor.plug",
            unit_of_measurement="kWh",
            has_sum=True,
            points=[
                StatPoint(start_ts=base_ts, state=10.0, sum=10.0),
                StatPoint(start_ts=base_ts + 3600.0, state=110.0, sum=110.0),
                StatPoint(start_ts=base_ts + 7200.0, state=110.0, sum=110.0),
                StatPoint(start_ts=base_ts + 10800.0, state=110.0, sum=110.0),
            ],
        )
    }
    hass = _FakeHass(
        {CONF_OUTLIER_ENABLED: False, CONF_SENSOR_OVERRIDES: {"sensor.plug": 50.0}}
    )
    _patch_recorder(monkeypatch, store)
    monkeypatch.setattr(svc, "DEFAULT_COMMIT_WAIT_SECONDS", 0.05)
    monkeypatch.setattr(svc, "COMMIT_POLL_INTERVAL_SECONDS", 0.01)

    fix_res = asyncio.run(
        svc._execute_fix_internal(
            hass,
            tmp_path,
            {
                ATTR_STATISTIC_IDS: ["sensor.plug"],
                ATTR_DRY_RUN: False,
                ATTR_UPDATE_STATE: True,
                ATTR_ANOMALY_TYPES: [ANOMALY_THRESHOLD],
            },
        )
    )
    backup_id = fix_res["backup_id"]
    assert [p.sum for p in store["sensor.plug"].points] == [10.0, 10.0, 10.0, 10.0]

    # 1st undo: simulate silent no-op sum adjustment
    monkeypatch.setattr(svc, "apply_sum_adjustment", lambda *_a, **_kw: None)
    with pytest.raises(ServiceValidationError, match="did not persist"):
        asyncio.run(
            svc._execute_undo_internal(hass, tmp_path, backup_id=backup_id, dry_run=False)
        )

    after_fail = load_backup(tmp_path, backup_id)
    assert after_fail.entries[0].pending_op == "undo_sum"
    assert after_fail.entries[0].sum_state == "ambiguous"
    assert [p.sum for p in store["sensor.plug"].points] == [10.0, 10.0, 10.0, 10.0]

    # 2nd undo: normal writer restored -> must NOT report false sum conflict!
    _patch_recorder(monkeypatch, store)
    undone = asyncio.run(
        svc._execute_undo_internal(hass, tmp_path, backup_id=backup_id, dry_run=False)
    )
    assert undone["restored"] is True
    assert [p.sum for p in store["sensor.plug"].points] == [10.0, 110.0, 110.0, 110.0]
    assert [p.state for p in store["sensor.plug"].points] == [10.0, 110.0, 110.0, 110.0]

    # 3rd undo: must be rejected as already reverted
    with pytest.raises(ServiceValidationError, match="already reverted"):
        asyncio.run(
            svc._execute_undo_internal(hass, tmp_path, backup_id=backup_id, dry_run=False)
        )


def test_await_inflight_state_tasks_shields_from_repeated_cancellation() -> None:
    """Cancelling a waiter in _await_inflight_state_tasks must not cancel the DB task."""
    hass = _FakeHass()

    async def _run() -> None:
        started = asyncio.Event()
        release = asyncio.Event()
        finished = {"ok": False, "cancelled": False}

        async def _writer() -> None:
            started.set()
            try:
                await release.wait()
                finished["ok"] = True
            except asyncio.CancelledError:
                finished["cancelled"] = True
                raise

        writer_task = asyncio.create_task(_writer())
        tasks = svc._get_inflight_state_tasks(hass)
        tasks.add(writer_task)
        writer_task.add_done_callback(tasks.discard)
        await started.wait()

        waiter = asyncio.create_task(svc._await_inflight_state_tasks(hass))
        await asyncio.sleep(0.01)
        waiter.cancel()
        with pytest.raises(asyncio.CancelledError):
            await waiter

        assert not writer_task.cancelled()
        release.set()
        await writer_task
        assert finished["ok"] is True
        assert finished["cancelled"] is False

    asyncio.run(_run())
