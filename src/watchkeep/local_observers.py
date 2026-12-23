"""Read-only OS-mounted NAS capacity and operator-reported restore evidence.

Both sources are explicitly labelled. They are NOT an independent verification
of NAS availability or a cryptographic attestation of a successful restore.
"""
from __future__ import annotations

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import shutil
import stat
from typing import Any

MAX_MANIFEST_BYTES = 16384
BACKUP_SCHEMA = "watchkeep.backup-status.v1"


def nas_capacity() -> dict[str, Any]:
    mount = os.environ.get("WATCHKEEP_NAS_MOUNT_PATH", "")
    if not mount or not os.path.isabs(mount):
        raise ValueError("Operator must configure an absolute NAS mount path")
    if not os.path.ismount(mount):
        raise ValueError("NAS share is not mounted; capacity UNKNOWN")
    # shutil.disk_usage is POSIX statvfs (f_blocks*f_frsize, f_bavail*f_frsize)
    # on Unix and GetDiskFreeSpaceExW on Windows; identical accounting either way.
    usage = shutil.disk_usage(mount)
    size = usage.total
    available = usage.free
    if size <= 0 or available < 0 or available > size:
        raise ValueError("Invalid storage accounting")
    return {
        "source": "mounted_filesystem_usage",
        "mounted": True,
        "capacity_bytes": size,
        "available_bytes": available,
        "used_percent": round(100 * (size - available) / size, 1),
        "note": "Share filesystem capacity; not proof of independent NAS disk health",
    }


def _timestamp(value: Any) -> datetime | None:
    if value is None:
        return None
    if not isinstance(value, str) or len(value) > 40:
        raise ValueError("Invalid timestamp")
    stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if stamp.tzinfo is None:
        raise ValueError("Timezone required")
    return stamp.astimezone(timezone.utc)


def backup_last_tested_restore() -> dict[str, Any]:
    """Read the operator-maintained backup/restore report, never trusting it as proof.

    The file must be a protected regular file: on POSIX it must not be
    group/world-writable (create with chmod 600). On Windows, emulated mode
    bits make the same check require the read-only attribute; set the file
    read-only after each operator update. Integrity beyond that (ACLs) is the
    operator's responsibility; contents are never treated as attestation.
    """
    name = os.environ.get("WATCHKEEP_BACKUP_STATUS_PATH", "")
    if not name or not os.path.isabs(name):
        raise ValueError("Operator must configure a local backup report")
    path = Path(name)
    meta = path.lstat()
    if not stat.S_ISREG(meta.st_mode) or meta.st_mode & 0o022:
        raise ValueError("Backup report must be a protected regular file")
    if meta.st_size > MAX_MANIFEST_BYTES:
        raise ValueError("Backup report oversized")
    with path.open("rb") as handle:
        raw = handle.read(MAX_MANIFEST_BYTES + 1)
    if len(raw) > MAX_MANIFEST_BYTES:
        raise ValueError("Backup report oversized")
    body = json.loads(raw)
    if not isinstance(body, dict) or body.get("schema_version") != BACKUP_SCHEMA:
        raise ValueError("Unrecognized backup report schema")
    now = datetime.now(timezone.utc)
    created = _timestamp(body.get("generated_at"))
    backup = _timestamp(body.get("last_successful_backup_at"))
    restored = _timestamp(body.get("last_restore_test_at"))
    if created is None or created > now or (backup and backup > now) or (restored and restored > now):
        raise ValueError("Backup report timestamp invalid")
    repository = body.get("repository")
    if repository not in ("off_host", "local_only", "unknown"):
        raise ValueError("Unrecognized backup destination classification")
    age = int((now - created).total_seconds())
    return {
        "source": "operator_reported_status_file",
        "report_age_seconds": age,
        "stale": age > 86400,
        "repository": repository,
        "backup_reported": backup is not None,
        "last_backup_at": backup.isoformat() if backup else None,
        "restore_reported_tested": restored is not None,
        "last_restore_test_at": restored.isoformat() if restored else None,
        "independently_verified": False,
        "note": "Operator-reported evidence only; do not assert backups or restores passed",
    }
