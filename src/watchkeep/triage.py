"""Deterministic infrastructure triage. No LLM reasoning or side effects.

Findings are based only on sanitized source records; missing observations
produce UNKNOWN, never invented root cause or claims of compliance.
"""
from __future__ import annotations

from typing import Any, Mapping


def _finding(code: str, severity: str, source: str, index: int, message: str) -> dict[str, Any]:
    return {"code": code, "severity": severity, "source": source,
            "evidence_index": index, "message": message}


def triage(snapshot: Mapping[str, Any]) -> dict[str, Any]:
    if snapshot.get("schema_version") != "watchkeep.snapshot.v1":
        raise ValueError("Unsupported snapshot")
    entries = snapshot.get("evidence")
    if not isinstance(entries, list) or len(entries) > 24:
        # Must stay at or above len(snapshot.SNAPSHOT_TOOLS); bounded, not fixed to it.
        raise ValueError("Invalid evidence")
    findings: list[dict[str, Any]] = []
    for i, entry in enumerate(entries):
        if not isinstance(entry, dict):
            raise ValueError("Invalid observation")
        source = entry.get("source")
        status = entry.get("status")
        data = entry.get("data")
        if not isinstance(source, str) or not isinstance(data, dict):
            raise ValueError("Malformed evidence")
        if status != "ok":
            findings.append(_finding("source_unknown", "warning", source, i,
                                     "Source is unavailable, stale, or unverified; investigate manually"))
            continue
        if source == "proxmox.list_vms":
            vms = data.get("vms", [])
            if isinstance(vms, list):
                primary = next((v for v in vms if isinstance(v, dict) and
                    (v.get("vmid") == 100 or v.get("id") == 100)), None)
                if primary is None:
                    findings.append(_finding("firewall_vm_not_observed", "warning", source, i,
                                             "Expected firewall VM 100 not present in sampled inventory"))
                elif primary.get("status", primary.get("state")) != "running":
                    findings.append(_finding("firewall_vm_not_running", "critical", source, i,
                                             "Firewall VM 100 is not reported running"))
        elif source == "proxmox.storage_summary":
            stores = data.get("storage", [])
            if isinstance(stores, list):
                for st in stores[:50]:
                    if not isinstance(st, dict):
                        continue
                    used, total = st.get("used_bytes"), st.get("total_bytes")
                    if (isinstance(used, (int, float)) and not isinstance(used, bool) and
                        isinstance(total, (int, float)) and not isinstance(total, bool) and
                        total > 0 and used >= 0 and used / total >= 0.9):
                        findings.append(_finding("proxmox_storage_high", "warning", source, i,
                                                 "One or more Proxmox storage pools report 90%+ utilization"))
                        break
        elif source == "pfsense.gateway_summary":
            gateways = data.get("gateways", [])
            if isinstance(gateways, list):
                if not gateways:
                    findings.append(_finding("gateway_monitoring_empty", "info", source, i,
                                             "No gateway monitor observations returned; check monitoring configuration and permissions"))
                elif any(isinstance(g, dict) and str(g.get("status", "")).lower() in
                         {"down", "offline", "force_down"} for g in gateways):
                    findings.append(_finding("gateway_reported_down", "warning", source, i,
                                             "A monitored gateway reports down; verify routing and monitor configuration manually"))
        elif source == "pfsense.interface_summary":
            interfaces = data.get("interfaces", [])
            if isinstance(interfaces, list) and any(isinstance(v, dict) and v.get("enabled") is True
                    and str(v.get("status", "")).lower() == "down" for v in interfaces):
                findings.append(_finding("enabled_interface_down", "warning", source, i,
                                         "An enabled interface reports down; confirm whether the link is expected to be connected"))
        elif source == "wazuh.agent_summary":
            counts = data.get("counts_sampled", {})
            if isinstance(counts, dict) and counts.get("disconnected", 0) > 0:
                findings.append(_finding("wazuh_disconnected_agents", "warning", source, i,
                                         "One or more sampled Wazuh agents are disconnected"))
            if data.get("partial") is True:
                findings.append(_finding("wazuh_sample_incomplete", "info", source, i,
                                         "Wazuh status snapshot covers only a subset of agents"))
        elif source == "nas.capacity":
            if isinstance(data.get("used_percent"), (int, float)) and data["used_percent"] >= 90:
                findings.append(_finding("nas_capacity_high", "warning", source, i,
                                         "Mounted NAS filesystem reports 90%+ used"))
        elif source == "backup.last_tested_restore":
            if data.get("restore_reported_tested") is not True:
                findings.append(_finding("restore_test_not_reported", "warning", source, i,
                                         "No restore test is reported; recoverability is not established"))
            if data.get("repository") != "off_host":
                findings.append(_finding("offhost_backup_not_reported", "warning", source, i,
                                         "Off-host backup destination has not been reported"))
    return {
        "schema_version": "watchkeep.triage.v1",
        "mode": snapshot.get("mode"),
        "simulation": snapshot.get("simulation"),
        "generated_at": snapshot.get("generated_at"),
        "read_only": True,
        "verdict": "not_assessed" if snapshot.get("simulation") else
            ("review_needed" if findings else "no_obvious_findings_in_collected_telemetry"),
        "findings": findings,
        "note": "Limited telemetry triage; not independent network, security or compliance verification",
    }
