# Backup evidence status file (human-reported, not independently attested)

WATCHKEEP can read a tiny JSON summary written by a **separate trusted operator process**, but it never reads the NAS shares, backup archive contents, credentials, repository keys or raw log data.

## Local file format

Create an owner-only file outside Git on the Mac at a verified absolute path such as `$HOME/.local/share/watchkeep/backup-status.json`:

```json
{
  "schema_version": "watchkeep.backup-status.v1",
  "generated_at": "2026-11-24T15:00:00+00:00",
  "last_successful_backup_at": null,
  "last_restore_test_at": null,
  "repository": "unknown"
}
```

These dates are **illustrations**. Set actual timestamps only after you have evidence of a real backup or a manual restore test. `repository` must be one of `off_host`, `local_only`, `unknown`. Keep timestamps in UTC with timezone.

On Mac/Linux:
```bash
chmod 600 "$HOME/.local/share/watchkeep/backup-status.json"
```

Point `WATCHKEEP_BACKUP_STATUS_PATH` at the protected JSON file. The collector rejects group-/world-writable files, symlinks, invalid schemas and oversized documents. Reports older than 24 hours become UNKNOWN. Even when a date is present, the output is *operator-reported*, `independently_verified=false`, and never establishes recoverability by itself.

To validate backup safety for a future SOC 2-readiness program, record **off-host recovery tests and evidence separately**. Future work can add direct signed backup software integrations and immutable evidence.
