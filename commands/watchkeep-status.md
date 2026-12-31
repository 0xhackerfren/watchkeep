---
name: watchkeep-status
description: Run the Watchkeep status skill and report the verdict with unknown sources named. Use for a routine fleet health check.
---

# Watchkeep status

Arguments: $ARGUMENTS (optional absolute journal path; ask if none was supplied and the MCP tool needs one).

1. Prefer the MCP tool `watchkeep_status_run`. It runs the fixed read-only `status` skill and returns the journaled report.
2. Otherwise run the CLI: `python -m watchkeep.cli agent run status --journal <absolute path>` (add `--live` only when the operator has configured live credentials).
3. Report the verdict, findings, and `unknown_sources` count exactly as returned. Name every unknown source. Never describe an unknown source as healthy.
