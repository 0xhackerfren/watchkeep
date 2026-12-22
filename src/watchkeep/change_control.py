"""Backup-before-write change control. Deliberately NOT registered as an MCP tool.

System rule: every write to managed infrastructure goes through execute(),
which enforces this order:

    1. policy check (protected targets need a human-approved plan hash)
    2. backup, then verify the backup is usable
    3. apply the change
    4. verify the resulting state
    5. on any failure after apply: restore the verified backup

Every step is appended to a private JSONL journal that stores hashes and
event names, never the diff text or credentials.
"""
from __future__ import annotations

import hashlib
import json
import os
import stat
from dataclasses import dataclass
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Protocol

from .site_config import protected_vmids


class Tier(str, Enum):
    SERVICE = "service"      # disposable service-tier resource; auto-apply allowed after backup + verify
    PROTECTED = "protected"  # firewall, hypervisor node, bridges, VM 100; human approval per exact plan


class ChangeError(RuntimeError):
    """Raised when a change is refused, aborted or rolled back."""


class RollbackFailed(ChangeError):
    """Raised when apply failed and the automatic restore also failed. Needs a human now."""


@dataclass(frozen=True)
class Change:
    change_id: str
    target: str      # e.g. "proxmox:vm:110", "pfsense:rule", "proxmox:bridge:vmbr1"
    action: str      # e.g. "configure", "create", "update"
    diff: str        # exact human-readable change; hashed, never journaled in clear

    def plan_hash(self) -> str:
        material = "\x1f".join((self.change_id, self.target, self.action, self.diff))
        return hashlib.sha256(material.encode("utf-8")).hexdigest()


def tier_for(target: str) -> Tier:
    """Protected infrastructure is decided by target, never by the model's wording."""
    kind, _, rest = target.partition(":")
    if kind == "pfsense":
        return Tier.PROTECTED
    if kind == "proxmox":
        if rest in ("node", "bridge") or rest.startswith(("node:", "bridge:")):
            return Tier.PROTECTED
        if rest.startswith("vm:"):
            try:
                vmid = int(rest[3:])
            except ValueError:
                return Tier.PROTECTED
            if vmid in protected_vmids():
                return Tier.PROTECTED
        return Tier.SERVICE
    # Unknown target classes fail closed to protected.
    return Tier.PROTECTED


class Backend(Protocol):
    """Adapter for one managed system. Implementations hold their own write credentials."""

    def backup(self, target: str) -> str: ...
    def verify_backup(self, backup_id: str) -> bool: ...
    def apply(self, change: Change) -> None: ...
    def verify(self, change: Change) -> bool: ...
    def restore(self, backup_id: str) -> None: ...


def _journal(path: Path, event: str, change: Change, **extra: str) -> None:
    if not path.is_absolute() or path.is_symlink():
        raise ChangeError("Journal path must be an absolute, non-symlink file path")
    record = {
        "at": datetime.now(timezone.utc).isoformat(),
        "event": event,
        "change_id": change.change_id,
        "target": change.target,
        "plan_hash": change.plan_hash(),
        **extra,
    }
    flags = os.O_APPEND | os.O_CREAT | os.O_WRONLY
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    fd = os.open(path, flags, 0o600)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            raise ChangeError("Journal must be a regular file")
        if os.name != "nt" and info.st_mode & 0o077:
            raise ChangeError("Journal must be private")
        os.write(fd, (json.dumps(record, sort_keys=True) + "\n").encode("utf-8"))
    finally:
        os.close(fd)


def execute(change: Change, backend: Backend, journal: Path,
            approved_plan_hash: str | None = None) -> dict[str, str]:
    """Apply one change with backup-first and automatic rollback."""
    if tier_for(change.target) is Tier.PROTECTED and approved_plan_hash != change.plan_hash():
        _journal(journal, "denied_requires_human_approval", change)
        raise ChangeError("Protected target: a human must approve this exact plan hash")

    backup_id = backend.backup(change)
    if not backend.verify_backup(backup_id):
        _journal(journal, "aborted_backup_unverified", change, backup_id=backup_id)
        raise ChangeError("Backup could not be verified; no change was applied")
    _journal(journal, "backup_verified", change, backup_id=backup_id)

    try:
        backend.apply(change)
        if not backend.verify(change):
            raise ChangeError("Post-change verification failed")
    except Exception as exc:
        try:
            backend.restore(backup_id)
        except Exception as restore_exc:
            _journal(journal, "rollback_failed", change, backup_id=backup_id,
                     error_class=type(restore_exc).__name__)
            raise RollbackFailed(
                "Change failed and automatic rollback also failed; manual recovery required"
            ) from restore_exc
        _journal(journal, "rolled_back", change, backup_id=backup_id,
                 error_class=type(exc).__name__)
        raise ChangeError("Change failed and was rolled back to the verified backup") from exc

    _journal(journal, "applied_verified", change, backup_id=backup_id)
    return {"change_id": change.change_id, "backup_id": backup_id, "status": "applied_verified"}
