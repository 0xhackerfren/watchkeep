"""Run the Phase 1 baseline backups (VM 100 and VM 110) through the backup-only executor.

Dry run by default: prints the plan and makes no write call.
Add --execute to create and verify the backups.

Environment (load from secrets/executor.env in the shell, never print values):
  WATCHKEEP_PROXMOX_ENDPOINT, WATCHKEEP_PROXMOX_CA_FILE, WATCHKEEP_PROXMOX_NODE
  WATCHKEEP_EXEC_PROXMOX_TOKEN       write-capable backup token (not the observer token)
  WATCHKEEP_PROXMOX_BACKUP_STORAGE   named NFS/CIFS storage that is off-host

Usage:
  python scripts/run_baseline_backup.py --journal C:\\absolute\\path\\executor.jsonl
  python scripts/run_baseline_backup.py --journal C:\\absolute\\path\\executor.jsonl --execute
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

from watchkeep.executor.proxmox_backup import BACKUP_VMIDS, ProxmoxBackupExecutor, run_baseline
from watchkeep.change_control import ChangeError
from watchkeep.proxmox_readonly import UnsafeConfiguration

BASELINE_VMIDS = [100, 110]


def main() -> int:
    parser = argparse.ArgumentParser(description="Baseline Proxmox backups for VM 100 and VM 110")
    parser.add_argument("--journal", required=True, help="Absolute path to a private JSONL journal")
    parser.add_argument("--execute", action="store_true", help="Actually create backups (default is dry run)")
    args = parser.parse_args()

    journal = Path(args.journal)
    if not journal.is_absolute():
        print("ERROR: --journal must be an absolute path", file=sys.stderr)
        return 2

    try:
        executor = ProxmoxBackupExecutor.from_env()
    except UnsafeConfiguration as exc:
        print(f"ERROR: configuration refused: {exc}", file=sys.stderr)
        return 2

    if not all(v in BACKUP_VMIDS for v in BASELINE_VMIDS):
        print("ERROR: baseline VM list is outside the executor allowlist", file=sys.stderr)
        return 2

    plan = {"vmids": BASELINE_VMIDS, "mode": "snapshot", "compress": "zstd", "execute": args.execute}
    print(json.dumps({"plan": plan}, indent=2))
    if not args.execute:
        print("Dry run: no backup was created. Re-run with --execute to back up.")
        return 0

    day = datetime.now(timezone.utc).strftime("%Y%m%d")
    try:
        results = run_baseline(executor, BASELINE_VMIDS, journal, day)
    except ChangeError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    print(json.dumps({"status": "all_backups_verified", "backups": results}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
