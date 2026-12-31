#!/usr/bin/env python3
"""Fail-closed shell gate: block direct infrastructure mutation bypasses.

Wired as a Cursor plugin beforeShellExecution hook (hooks/hooks.json,
failClosed true). The matcher limits execution to mutation-shaped
commands; this script makes the final decision on the command text:

- BLOCK: direct qm/pct/pvesh mutations, terraform apply, Proxmox API
  write calls (curl with POST/PUT/DELETE against api2), and direct
  imports of the write surfaces (proxmox_write, provision executor).
- ALLOW: everything else, including the sanctioned executor entry
  point (scripts/run_provision.py) after plan approval, the host
  shim lane, read-only CLI/MCP observation, tests, and git.

Operator break-glass: WATCHKEEP_ALLOW_DIRECT_MUTATION=1 in the
environment allows the command and prints a warning to stderr.
That variable is an explicit operator decision, never a default.

Input: hook JSON on stdin (command text under common key spellings,
with a raw-text fallback). Exit 2 blocks, exit 0 allows.
"""

from __future__ import annotations

import json
import os
import re
import sys

BLOCK_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\bqm\s+(set|create|clone|destroy|start|stop|reboot|migrate|snapshot|rollback|resize|disk|guest|importdisk|template|move)\b", re.I),
    re.compile(r"\bpct\s+(set|create|clone|destroy|start|stop|reboot|snapshot|rollback|resize|exec|push|migrate)\b", re.I),
    re.compile(r"\bpvesh\s+(set|put|create|delete)\b", re.I),
    re.compile(r"\bterraform\s+apply\b", re.I),
    re.compile(r"proxmox_write|ProxmoxWriter|ProxmoxProvisionExecutor"),
    re.compile(r"api2/json[^\n]*(?:-X\s*(POST|PUT|DELETE)|--request\s+(POST|PUT|DELETE)|--data|-d\s+)", re.I),
)


def extract_command(raw: str) -> str:
    if not raw.strip():
        return ""
    try:
        data = json.loads(raw)
    except (json.JSONDecodeError, ValueError):
        return raw
    if isinstance(data, str):
        return data
    if isinstance(data, dict):
        for key in ("command", "cmd"):
            value = data.get(key)
            if isinstance(value, str):
                return value
        inner = data.get("input")
        if isinstance(inner, dict):
            for key in ("command", "cmd"):
                value = inner.get(key)
                if isinstance(value, str):
                    return value
    return raw


def decision(command: str, environ: dict[str, str] | None = None) -> tuple[bool, str]:
    """Return (allowed, reason)."""
    env = os.environ if environ is None else environ
    if not command.strip():
        return True, "empty command"
    if (env.get("WATCHKEEP_ALLOW_DIRECT_MUTATION") or "").strip() == "1":
        return True, "operator break-glass WATCHKEEP_ALLOW_DIRECT_MUTATION=1"
    for pattern in BLOCK_PATTERNS:
        if pattern.search(command):
            return False, f"direct mutation pattern blocked: {pattern.pattern[:60]}"
    return True, "no direct mutation pattern"


def main() -> int:
    raw = sys.stdin.read()
    command = extract_command(raw)
    allowed, reason = decision(command)
    if not allowed:
        print(f"watchkeep lane gate: BLOCKED ({reason}).", file=sys.stderr)
        print("Use the MCP read surface for observation or run the approved "
              "executor entry point after plan approval; direct qm/pct/pvesh, "
              "terraform apply, and write-surface imports are refused here.",
              file=sys.stderr)
        return 2
    if "break-glass" in reason:
        print(f"watchkeep lane gate: {reason}; proceeding.", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
