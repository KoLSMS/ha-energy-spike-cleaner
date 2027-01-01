"""End-to-end tests for fix/undo service flows using lightweight recorder fakes."""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from homeassistant.exceptions import ServiceValidationError

from custom_components.energy_spike_cleaner import services as svc
from custom_components.energy_spike_cleaner.backup import list_backups, load_backup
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
from custom_components.energy_spike_cleaner.models import StatPoint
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
    sum_calls: list[dict[str, Any]] = []
    state_calls: list[dict[str, Any]] = []

    async def _fake_list_sum(_hass):
        return {sid: s.unit_of_measurement for sid, s in series_map.items()}

    async def _fake_load(_hass, statistic_ids, **_kwargs):
        return {sid: series_map[sid] for sid in statistic_ids if sid in series_map}

    def _fake_adjust(_hass, **kwargs):
        sum_calls.append(kwargs)

    async def _fake_update_state(_hass, **kwargs):
        state_calls.append(kwargs)
        return 1

    async def _fake_wait(_hass):
        return None

    async def _fake_read_point(_hass, **_kwargs):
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
    sum_calls, state_calls = _patch_recorder(monkeypatch, _sample_series())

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
    assert state_calls == []  # update_state=False

    backup = load_backup(tmp_path, result["backup_id"])
    assert len(backup.entries) == 1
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


def test_undo_lifo_warning_reverted_at_double_undo_and_delete(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    hass = _FakeHass(
        {CONF_OUTLIER_ENABLED: False, CONF_SENSOR_OVERRIDES: {"sensor.plug": 50.0}}
    )
    sum_calls, state_calls = _patch_recorder(monkeypatch, _sample_series())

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

    # Dry-run undo of first backup must warn about newer active backup (LIFO)
    preview = asyncio.run(
        svc._execute_undo_internal(
            hass, tmp_path, backup_id=first["backup_id"], dry_run=True
        )
    )
    assert preview["restored"] is False
    assert any("LIFO" in w for w in preview["warnings"])

    # Real undo of second backup marks reverted_at and restores state
    sum_calls.clear()
    state_calls.clear()
    undone_second = asyncio.run(
        svc._execute_undo_internal(
            hass, tmp_path, backup_id=second["backup_id"], dry_run=False
        )
    )
    assert undone_second["restored"] is True
    assert undone_second["reverted_at"] is not None
    assert undone_second["deleted"] is False
    assert sum_calls[0]["adjustment"] == -0.5
    assert state_calls[0]["new_state"] == 1010.5

    # Double undo (dry_run=True) warns that it was already reverted
    double_preview = asyncio.run(
        svc._execute_undo_internal(
            hass, tmp_path, backup_id=second["backup_id"], dry_run=True
        )
    )
    assert double_preview["already_reverted"] is True
    assert any("already reverted" in w for w in double_preview["warnings"])

    # Double undo (dry_run=False) is BLOCKED to prevent double-inverting DB sums
    with pytest.raises(ServiceValidationError, match="already reverted"):
        asyncio.run(
            svc._execute_undo_internal(
                hass, tmp_path, backup_id=second["backup_id"], dry_run=False
            )
        )

    # Undoing first backup now has no active LIFO overlap; delete_after_undo removes file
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


def test_partial_fix_failure_only_reverts_applied_entries(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    hass = _FakeHass(
        {CONF_OUTLIER_ENABLED: False, CONF_SENSOR_OVERRIDES: {"sensor.plug": 50.0}}
    )
    sum_calls, _state_calls = _patch_recorder(monkeypatch, _sample_series())

    call_count = 0

    def _flaky_adjust(_hass, **kwargs):
        nonlocal call_count
        call_count += 1
        if call_count == 2:
            raise RuntimeError("recorder write failed on second entry")
        sum_calls.append(kwargs)

    monkeypatch.setattr(svc, "apply_sum_adjustment", _flaky_adjust)

    with pytest.raises(ServiceValidationError, match="Repair failed partway through"):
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

    # Only first entry applied; backup records exact partial progress
    backups = list_backups(tmp_path)
    assert len(backups) == 1
    b = backups[0]
    assert b.entries[0].sum_applied is True
    assert b.entries[1].sum_applied is False
    assert b.entries[1].state_applied is False

    # Restore cleanly: undo must ONLY invert the first applied entry
    sum_calls, _state_calls = _patch_recorder(monkeypatch, _sample_series())
    undone = asyncio.run(
        svc._execute_undo_internal(hass, tmp_path, backup_id=b.backup_id, dry_run=False)
    )
    assert undone["restored"] is True
    assert len(sum_calls) == 1
    assert sum_calls[0]["start_ts"] == b.entries[0].start_ts
    assert sum_calls[0]["adjustment"] == -b.entries[0].applied_adjustment


def test_partial_undo_failure_saves_progress_and_retry_skips_reverted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    hass = _FakeHass(
        {CONF_OUTLIER_ENABLED: False, CONF_SENSOR_OVERRIDES: {"sensor.plug": 50.0}}
    )
    sum_calls, _state_calls = _patch_recorder(monkeypatch, _sample_series())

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
    backup_id = fix_res["backup_id"]
    sum_calls.clear()

    undo_attempt = 0

    def _flaky_undo_adjust(_hass, **kwargs):
        nonlocal undo_attempt
        undo_attempt += 1
        if undo_attempt == 2:
            raise RuntimeError("transient undo failure")
        sum_calls.append(kwargs)

    monkeypatch.setattr(svc, "apply_sum_adjustment", _flaky_undo_adjust)

    with pytest.raises(ServiceValidationError, match="Undo failed partway through"):
        asyncio.run(
            svc._execute_undo_internal(hass, tmp_path, backup_id=backup_id, dry_run=False)
        )

    after_fail = load_backup(tmp_path, backup_id)
    assert after_fail.is_reverted is False
    assert after_fail.entries[0].reverted is True
    assert after_fail.entries[1].reverted is False

    # Retry succeeds and ONLY reverts the second entry (never double-inverts entry 0)
    sum_calls, _state_calls = _patch_recorder(monkeypatch, _sample_series())
    retry_res = asyncio.run(
        svc._execute_undo_internal(hass, tmp_path, backup_id=backup_id, dry_run=False)
    )
    assert retry_res["restored"] is True
    assert len(sum_calls) == 1
    assert sum_calls[0]["start_ts"] == after_fail.entries[1].start_ts


def test_intra_entry_fix_state_failure_persists_sum_applied_and_undo_restores_sum(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Reproduces Bug 1: sum succeeds, state fails on the SAME entry."""
    hass = _FakeHass(
        {CONF_OUTLIER_ENABLED: False, CONF_SENSOR_OVERRIDES: {"sensor.plug": 50.0}}
    )
    sum_calls, state_calls = _patch_recorder(monkeypatch, _sample_series())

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

    assert len(sum_calls) == 1
    backup = list_backups(tmp_path)[0]
    assert backup.entries[0].sum_applied is True
    assert backup.entries[0].state_applied is False

    # Undo must revert the sum (+1000) and NOT touch state
    sum_calls, state_calls = _patch_recorder(monkeypatch, _sample_series())
    undone = asyncio.run(
        svc._execute_undo_internal(
            hass, tmp_path, backup_id=backup.backup_id, dry_run=False
        )
    )
    assert undone["restored"] is True
    assert len(sum_calls) == 1
    assert sum_calls[0]["adjustment"] == 1000.0
    assert state_calls == []


def test_intra_entry_undo_state_failure_persists_sum_reverted_and_retry_is_idempotent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Reproduces Bug 2: undo sum succeeds, undo state fails on the SAME entry."""
    hass = _FakeHass(
        {CONF_OUTLIER_ENABLED: False, CONF_SENSOR_OVERRIDES: {"sensor.plug": 50.0}}
    )
    _patch_recorder(monkeypatch, _sample_series())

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

    # Inject state restore failure on undo after sum restore succeeds
    sum_calls, _state_calls = _patch_recorder(monkeypatch, _sample_series())

    async def _fail_state(_hass, **_kwargs):
        raise RuntimeError("simulated undo state failure")

    monkeypatch.setattr(svc, "async_update_statistic_state", _fail_state)

    with pytest.raises(ServiceValidationError, match="Undo failed partway through"):
        asyncio.run(
            svc._execute_undo_internal(hass, tmp_path, backup_id=backup_id, dry_run=False)
        )

    assert len(sum_calls) == 1
    after_fail = load_backup(tmp_path, backup_id)
    assert after_fail.is_reverted is False
    assert after_fail.entries[0].sum_reverted is True
    assert after_fail.entries[0].state_reverted is False
    assert after_fail.entries[0].reverted is False

    # Retry undo: MUST NOT call apply_sum_adjustment a second time; only restores state
    sum_calls, state_calls = _patch_recorder(monkeypatch, _sample_series())
    retry = asyncio.run(
        svc._execute_undo_internal(hass, tmp_path, backup_id=backup_id, dry_run=False)
    )
    assert retry["restored"] is True
    assert sum_calls == []
    assert len(state_calls) == 1
    assert state_calls[0]["new_state"] == 1010.0


def test_undo_restores_none_state_and_warns_when_state_row_missing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from custom_components.energy_spike_cleaner.backup import create_backup
    from custom_components.energy_spike_cleaner.models import BackupEntry

    hass = _FakeHass()
    sum_calls, state_calls = _patch_recorder(monkeypatch, _sample_series())

    async def _missing_row(_hass, **kwargs):
        state_calls.append(kwargs)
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
                new_state=10.0,
                old_sum=110.0,
                applied_adjustment=-100.0,
                state_updated=True,
                sum_applied=True,
                state_applied=True,
            )
        ],
    )

    res = asyncio.run(
        svc._execute_undo_internal(hass, tmp_path, backup_id=backup.backup_id, dry_run=False)
    )
    assert res["restored"] is True
    assert len(sum_calls) == 1
    assert len(state_calls) == 1
    assert state_calls[0]["new_state"] is None
    assert any("State row not found during undo" in w for w in res["warnings"])
