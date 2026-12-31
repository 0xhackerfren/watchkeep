"""Deterministic WATCHKEEP agent harness. No language model runs in this module.

This is the control surface an agent drives (Cursor through MCP or the CLI, or a
future runtime). It enforces:

- read-only tools only, from the single registry in tools.py;
- a per-run tool-call budget; a halted run never reports healthy;
- an explicit state machine that marks missing sources as DEGRADED;
- an append-only, private JSONL journal of events, without payloads or secrets;
- proposals that are recorded with their tier and plan hash but NEVER executed
  here. Execution is change_control.execute, behind human approval.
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
from typing import Any

from .broker import PolicyDenied, ReadOnlyBroker
from .change_control import Change, Tier, tier_for
from .tools import by_name
from .triage import triage

REPORT_SCHEMA = "watchkeep.agent-run.v1"
DEFAULT_MAX_TOOL_CALLS = 12
MAX_TOOL_CALLS_CEILING = 50
MAX_DIFF_CHARS = 65536


def normalize_diff(diff: str) -> str:
    """Canonical diff text for hashing: CRLF normalized to LF, bounded, non-empty.

    Every entry point that records a proposal (CLI, MCP tool) canonicalizes
    through this function so identical text always produces one plan hash.
    """
    if not isinstance(diff, str):
        raise ValueError("diff must be a string")
    normalized = diff.replace("\r\n", "\n")
    if not normalized.strip():
        raise ValueError("diff is empty")
    if len(normalized) > MAX_DIFF_CHARS:
        raise ValueError("diff exceeds the 64 KiB limit")
    return normalized

# Named, deterministic workflows. Each is a fixed sequence of registry tools.
SKILLS: dict[str, tuple[str, ...]] = {
    "status": (
        "proxmox_node_health", "proxmox_list_vms", "proxmox_storage_summary",
        "wazuh_agent_summary", "nas_capacity_summary", "backup_restore_evidence",
        "pfsense_filterlog_summary", "pfsense_interface_summary", "pfsense_gateway_summary",
    ),
    "backup_assurance": ("backup_restore_evidence", "nas_capacity_summary"),
    "fleet_reconcile": ("watchkeep_fleet_plan",),
    "remote_access": (
        "tailscale_device_summary", "tailscale_subnet_router_summary",
        "proxmox_guest_inventory",
    ),
}


class RunState(str, Enum):
    SCHEDULED = "scheduled"
    COLLECTING = "collecting"
    NORMALIZED = "normalized"
    INVESTIGATING = "investigating"
    REPORTED = "reported"
    DEGRADED = "degraded"  # report produced, but one or more sources are UNKNOWN
    HALTED = "halted"      # budget exhausted; no verdict


class BudgetExceeded(RuntimeError):
    pass


@dataclass(frozen=True)
class Proposal:
    """A recommended change. Recording it has no side effects."""

    finding_code: str
    target: str
    action: str
    diff: str

    def change(self) -> Change:
        # Deterministic id so the approval hash does not depend on the run.
        return Change(f"{self.finding_code}:{self.target}:{self.action}",
                      self.target, self.action, self.diff)

    def tier(self) -> Tier:
        return tier_for(self.target)


def _append_private(path: Path, record: dict[str, Any]) -> None:
    if not path.is_absolute() or path.is_symlink():
        raise ValueError("Journal path must be an absolute, non-symlink file path")
    flags = os.O_APPEND | os.O_CREAT | os.O_WRONLY
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    fd = os.open(path, flags, 0o600)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            raise ValueError("Journal must be a regular file")
        if os.name != "nt" and info.st_mode & 0o077:
            raise ValueError("Journal must be private")
        os.write(fd, (json.dumps(record, sort_keys=True) + "\n").encode("utf-8"))
    finally:
        os.close(fd)


def record_proposal(proposal: Proposal, journal: Path) -> dict[str, Any]:
    """Record a proposed change in the private journal, outside any run.

    Never executes anything. Returns the journaled record: tier and plan hash
    included, diff text never.
    """
    record = {
        "finding_code": proposal.finding_code,
        "target": proposal.target,
        "action": proposal.action,
        "tier": proposal.tier().value,
        "plan_hash": proposal.change().plan_hash(),
    }
    _append_private(journal, {
        "at": datetime.now(timezone.utc).isoformat(),
        "event": "proposal_recorded",
        **record,
    })
    return record


class AgentRun:
    def __init__(self, broker: ReadOnlyBroker, skill: str, journal: Path, *,
                 mode: str = "fixture", max_tool_calls: int = DEFAULT_MAX_TOOL_CALLS):
        if skill not in SKILLS:
            raise ValueError(f"Unknown skill: {skill}")
        if mode not in ("fixture", "live"):
            raise ValueError("mode must be fixture or live")
        if not 1 <= max_tool_calls <= MAX_TOOL_CALLS_CEILING:
            raise ValueError(f"max_tool_calls must be between 1 and {MAX_TOOL_CALLS_CEILING}")
        self._broker = broker
        self._journal = journal
        self.skill = skill
        self.mode = mode
        self.max_tool_calls = max_tool_calls
        self.tool_calls = 0
        self.state = RunState.SCHEDULED
        self._evidence: list[dict[str, Any]] = []
        self._proposals: list[dict[str, Any]] = []
        started = datetime.now(timezone.utc).isoformat()
        self.run_id = hashlib.sha256(f"{skill}|{started}|{os.getpid()}".encode()).hexdigest()[:16]
        self._event("run_started", skill=skill, mode=mode, max_tool_calls=max_tool_calls)

    def _event(self, event: str, **fields: Any) -> None:
        _append_private(self._journal, {
            "at": datetime.now(timezone.utc).isoformat(),
            "run_id": self.run_id,
            "event": event,
            **fields,
        })

    def call(self, tool_name: str) -> dict[str, Any]:
        """Run one registry tool. Unknown or non-read-only names are denied."""
        spec = by_name().get(tool_name)
        if spec is None or not spec.read_only:
            self._event("tool_denied", tool=str(tool_name)[:64])
            raise PolicyDenied(f"Tool not in read-only registry: {str(tool_name)[:64]}")
        if self.tool_calls >= self.max_tool_calls:
            self.state = RunState.HALTED
            self._event("halted_budget", tool=tool_name, tool_calls=self.tool_calls)
            raise BudgetExceeded("Tool-call budget exhausted; run halted without a verdict")
        self.tool_calls += 1
        self.state = RunState.COLLECTING
        obs = self._broker.observe(spec.observation)
        self._event("tool_called", tool=tool_name, status=obs.status, tool_calls=self.tool_calls)
        entry = {
            "source": obs.source,
            "collected_at": obs.collected_at,
            "status": obs.status,
            "data": obs.data,
            "evidence_class": "simulation" if self.mode == "fixture" else "observation",
        }
        self._evidence.append(entry)
        return entry

    def propose(self, proposal: Proposal) -> dict[str, Any]:
        """Record a proposed change. Never executes anything."""
        record = {
            "finding_code": proposal.finding_code,
            "target": proposal.target,
            "action": proposal.action,
            "tier": proposal.tier().value,
            "plan_hash": proposal.change().plan_hash(),
        }
        self._proposals.append(record)
        self._event("proposal_recorded", **record)
        return record

    def run(self) -> dict[str, Any]:
        """Execute the skill's fixed sequence, then triage the collected evidence."""
        try:
            for name in SKILLS[self.skill]:
                self.call(name)
        except BudgetExceeded:
            return self._report(complete=False)
        self.state = RunState.NORMALIZED
        unknown = sum(1 for entry in self._evidence if entry["status"] != "ok")
        self.state = RunState.INVESTIGATING
        snapshot = {
            "schema_version": "watchkeep.snapshot.v1",
            "mode": self.mode,
            "simulation": self.mode == "fixture",
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "read_only": True,
            "assessment": "not_assessed" if self.mode == "fixture" else (
                "incomplete" if unknown else "telemetry_received_not_security_verified"),
            "unknown_sources": unknown,
            "evidence": self._evidence,
        }
        result = triage(snapshot)
        self.state = RunState.DEGRADED if unknown else RunState.REPORTED
        self._event("run_reported", state=self.state.value, verdict=result["verdict"],
                    unknown_sources=unknown)
        return self._report(complete=True, triage_result=result)

    def _report(self, *, complete: bool, triage_result: dict[str, Any] | None = None) -> dict[str, Any]:
        if complete and triage_result is not None:
            verdict, findings = triage_result["verdict"], triage_result["findings"]
        else:
            verdict, findings = "incomplete_halted", []
        return {
            "schema_version": REPORT_SCHEMA,
            "run_id": self.run_id,
            "skill": self.skill,
            "state": self.state.value,
            "complete": complete,
            "simulation": self.mode == "fixture",
            "tool_calls": self.tool_calls,
            "max_tool_calls": self.max_tool_calls,
            "verdict": verdict,
            "findings": findings,
            "unknown_sources": sum(1 for entry in self._evidence if entry["status"] != "ok"),
            "proposals": list(self._proposals),
            "note": "Deterministic harness report. UNKNOWN is never reported as healthy. No change was executed.",
        }
