"""Unit tests for atomic backup storage and retention."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from custom_components.energy_spike_cleaner.backup import (
    create_backup,
    delete_backup,
    find_newer_overlapping_backups,
    list_backups,
    load_backup,
    mark_backup_reverted,
    prune_backups,
)
from custom_components.energy_spike_cleaner.models import BackupEntry


def _sample_entry(stat_id: str = "sensor.plug") -> BackupEntry:
    return BackupEntry(
        statistic_id=stat_id,
        table="statistics",
        unit_of_measurement="kWh",
        start_ts=1_760_000_000.0,
        old_state=1012.0,
        new_state=12.0,
        old_sum=1012.0,
        applied_adjustment=-1000.0,
        state_updated=True,
    )


def test_create_load_list_and_overlap(tmp_path: Path) -> None:
    t0 = datetime(2026, 12, 1, 10, 0, tzinfo=timezone.utc)
    t1 = t0 + timedelta(hours=1)
    first = create_backup(
        tmp_path,
        strategy="remove_spike",
        update_state=True,
        entries=[_sample_entry("sensor.plug")],
        now=t0,
    )
    second = create_backup(
        tmp_path,
        strategy="interpolate",
        update_state=False,
        entries=[_sample_entry("sensor.plug")],
        now=t1,
    )

    loaded = load_backup(tmp_path, first.backup_id)
    assert loaded.backup_id == first.backup_id
    assert loaded.total_adjustment == -1000.0
    assert loaded.entries[0].state_updated is True

    all_records = list_backups(tmp_path)
    assert [r.backup_id for r in all_records] == [second.backup_id, first.backup_id]
    assert find_newer_overlapping_backups(tmp_path, first) == [second.backup_id]
    assert find_newer_overlapping_backups(tmp_path, second) == []


def test_load_backup_rejects_path_traversal(tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        load_backup(tmp_path, "../escape")


def test_prune_backups_by_count_and_age(tmp_path: Path) -> None:
    base = datetime(2026, 12, 20, 12, 0, tzinfo=timezone.utc)
    r_old = create_backup(
        tmp_path,
        strategy="remove_spike",
        update_state=False,
        entries=[_sample_entry()],
        now=base - timedelta(days=120),
    )
    r_mid = create_backup(
        tmp_path,
        strategy="remove_spike",
        update_state=False,
        entries=[_sample_entry()],
        now=base - timedelta(days=5),
    )
    r_new = create_backup(
        tmp_path,
        strategy="remove_spike",
        update_state=False,
        entries=[_sample_entry()],
        now=base - timedelta(days=1),
    )

    removed = prune_backups(tmp_path, max_count=2, max_age_days=90, now=base)
    assert r_old.backup_id in removed
    remaining = [r.backup_id for r in list_backups(tmp_path)]
    assert remaining == [r_new.backup_id, r_mid.backup_id]


def test_mark_reverted_excludes_from_lifo_overlap_and_delete(tmp_path: Path) -> None:
    t0 = datetime(2026, 12, 1, 10, 0, tzinfo=timezone.utc)
    t1 = t0 + timedelta(hours=1)
    first = create_backup(
        tmp_path,
        strategy="remove_spike",
        update_state=False,
        entries=[_sample_entry("sensor.plug")],
        now=t0,
    )
    second = create_backup(
        tmp_path,
        strategy="interpolate",
        update_state=False,
        entries=[_sample_entry("sensor.plug")],
        now=t1,
    )

    reverted = mark_backup_reverted(tmp_path, second.backup_id, now=t1 + timedelta(minutes=5))
    assert reverted.is_reverted is True
    assert reverted.reverted_at is not None
    assert find_newer_overlapping_backups(tmp_path, first) == []

    assert delete_backup(tmp_path, second.backup_id) is True
    assert delete_backup(tmp_path, second.backup_id) is False
