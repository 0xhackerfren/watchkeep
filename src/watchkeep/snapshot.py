"""Bounded, source-attributed observations, never unsupported health claims."""
from __future__ import annotations

from dataclasses import asdict
from datetime import datetime, timezone
from typing import Any

from .broker import ReadOnlyBroker, PolicyDenied

SNAPSHOT_TOOLS = (
    "proxmox.node_health",
    "proxmox.list_vms",
    "proxmox.guest_inventory",
    "proxmox.task_recent",
    "proxmox.storage_summary",
    "wazuh.agent_summary",
    "nas.capacity",
    "backup.last_tested_restore",
    "pfsense.filterlog_summary",
    "pfsense.interface_summary",
    "pfsense.gateway_summary",
    "tailscale.devices_summary",
)


def capture(broker: ReadOnlyBroker, mode: str) -> dict[str, Any]:
    """Collect evidence; fail closed as UNKNOWN and label simulation unambiguously."""
    if mode not in ("fixture", "live"):
        raise ValueError("Invalid observation mode")
    evidence: list[dict[str, Any]] = []
    for tool in SNAPSHOT_TOOLS:
        try:
            result = asdict(broker.observe(tool))
        except PolicyDenied:
            result = {
                "source": tool,
                "collected_at": datetime.now(timezone.utc).isoformat(),
                "status": "unknown",
                "data": {"error_class": "NotConfigured"},
            }
        result["evidence_class"] = "simulation" if mode == "fixture" else "observation"
        evidence.append(result)
    unknown_count = sum(result["status"] != "ok" for result in evidence)
    # Telemetry success alone cannot prove that pfSense filtering or network
    # segmentation is correct. No 'healthy' result can be inferred here.
    return {
        "schema_version": "watchkeep.snapshot.v1",
        "mode": mode,
        "simulation": mode == "fixture",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "read_only": True,
        "assessment": "not_assessed" if mode == "fixture" else (
            "incomplete" if unknown_count else "telemetry_received_not_security_verified"
        ),
        "unknown_sources": unknown_count,
        "evidence": evidence,
    }
