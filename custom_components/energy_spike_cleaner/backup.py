"""Atomic JSON backup storage, retention, and undo helpers."""

from __future__ import annotations

import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
import tempfile
import uuid

from .const import BACKUP_SCHEMA_VERSION
from .models import BackupEntry, BackupRecord


def generate_backup_id(now: datetime | None = None) -> str:
    """Create a sortable, collision-resistant backup identifier."""
    ts = (now or datetime.now(timezone.utc)).strftime("%Y%m%d_%H%M%S")
    suffix = uuid.uuid4().hex[:6]
    return f"{ts}_{suffix}"


def _atomic_write_json(path: Path, payload: dict) -> None:
    """Write JSON atomically using a temporary file in the same directory."""
    path.parent.mkdir(parents=True, exist_ok=True)
    data = json.dumps(payload, indent=2, ensure_ascii=False)
    fd, tmp_name = tempfile.mkstemp(prefix=".tmp_", suffix=".json", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, path)
    except Exception:
        if os.path.exists(tmp_name):
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
        raise


def create_backup(
    backup_dir: Path,
    *,
    strategy: str,
    update_state: bool,
    entries: list[BackupEntry],
    now: datetime | None = None,
) -> BackupRecord:
    """Persist a new atomic backup snapshot and return its record."""
    created_dt = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    record = BackupRecord(
        schema_version=BACKUP_SCHEMA_VERSION,
        backup_id=generate_backup_id(created_dt),
        created_at=created_dt.isoformat(),
        strategy=strategy,
        update_state=update_state,
        entries=entries,
    )
    target = backup_dir / f"{record.backup_id}.json"
    _atomic_write_json(target, record.to_dict())
    return record


def load_backup(backup_dir: Path, backup_id: str) -> BackupRecord:
    """Load a backup record by its ID. Raises FileNotFoundError or ValueError."""
    if "/" in backup_id or "\\" in backup_id or ".." in backup_id:
        raise ValueError(f"Invalid backup_id: {backup_id}")
    path = backup_dir / f"{backup_id}.json"
    if not path.is_file():
        raise FileNotFoundError(f"Backup not found: {backup_id}")
    data = json.loads(path.read_text(encoding="utf-8"))
    return BackupRecord.from_dict(data)


def list_backups(backup_dir: Path) -> list[BackupRecord]:
    """Return all valid backup records sorted newest first."""
    if not backup_dir.is_dir():
        return []
    records: list[BackupRecord] = []
    for path in backup_dir.glob("*.json"):
        if path.name.startswith(".tmp_"):
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            records.append(BackupRecord.from_dict(data))
        except (OSError, ValueError, KeyError, TypeError):
            continue
    records.sort(key=lambda r: (r.created_at, r.backup_id), reverse=True)
    return records


def find_newer_overlapping_backups(
    backup_dir: Path,
    target: BackupRecord,
) -> list[str]:
    """Return backup IDs created after `target` that modified any of the same statistics."""
    target_ids = set(target.statistic_ids)
    overlapping: list[str] = []
    for record in list_backups(backup_dir):
        if record.backup_id == target.backup_id:
            continue
        if (record.created_at, record.backup_id) > (target.created_at, target.backup_id):
            if target_ids.intersection(record.statistic_ids):
                overlapping.append(record.backup_id)
    return overlapping


def prune_backups(
    backup_dir: Path,
    *,
    max_count: int = 20,
    max_age_days: int = 90,
    now: datetime | None = None,
) -> list[str]:
    """Remove expired backups according to retention count and age. Returns removed IDs."""
    records = list_backups(backup_dir)
    if not records:
        return []

    ref_now = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    cutoff = ref_now - timedelta(days=max_age_days) if max_age_days > 0 else None
    removed: list[str] = []

    for idx, record in enumerate(records):
        should_remove = False
        if max_count > 0 and idx >= max_count:
            should_remove = True
        if cutoff is not None:
            try:
                created_dt = datetime.fromisoformat(record.created_at)
                if created_dt.tzinfo is None:
                    created_dt = created_dt.replace(tzinfo=timezone.utc)
                if created_dt < cutoff:
                    should_remove = True
            except ValueError:
                pass
        if should_remove:
            path = backup_dir / f"{record.backup_id}.json"
            try:
                path.unlink()
                removed.append(record.backup_id)
            except OSError:
                pass
    return removed
