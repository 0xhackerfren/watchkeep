"""Single source of truth for WATCHKEEP's read-only observation tools.

The MCP server and the agent harness both build from this registry. To expose
a new service: add its adapter and broker handler, add an allowlisted name to
broker.ALLOWED_TOOLS, and add a ToolSpec here. No other file needs editing.
Write operations are deliberately absent: they go through change_control.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ToolSpec:
    name: str         # MCP tool name and agent-facing identifier
    observation: str  # broker tool id, must be in broker.ALLOWED_TOOLS
    description: str  # shown to MCP clients; states the read-only contract
    read_only: bool = True


OBSERVATION_TOOLS: tuple[ToolSpec, ...] = (
    ToolSpec("proxmox_list_vms", "proxmox.list_vms",
             "Read a bounded allowlist of VM metadata; never start or stop VMs."),
    ToolSpec("proxmox_node_health", "proxmox.node_health",
             "Read basic node state using one fixed HTTPS GET API endpoint."),
    ToolSpec("proxmox_storage_summary", "proxmox.storage_summary",
             "Read bounded Proxmox cluster storage usage; no mutation."),
    ToolSpec("wazuh_agent_summary", "wazuh.agent_summary",
             "Read sampled Wazuh agent connectivity via fixed HTTPS GET."),
    ToolSpec("nas_capacity_summary", "nas.capacity",
             "Read OS-mounted NAS filesystem capacity, no file contents."),
    ToolSpec("backup_restore_evidence", "backup.last_tested_restore",
             "Read sanitized operator-reported backup/restore dates only."),
    ToolSpec("pfsense_filterlog_summary", "pfsense.filterlog_summary",
             "Return counts from a local, passive forwarded syslog file; no raw logs."),
    ToolSpec("pfsense_interface_summary", "pfsense.interface_summary",
             "Read interface status and counters; exclude addresses and raw responses."),
    ToolSpec("pfsense_gateway_summary", "pfsense.gateway_summary",
             "Read gateway monitor status, latency and loss through a fixed GET."),
    ToolSpec("pfsense_firewall_rules_summary", "pfsense.rules_summary",
             "Read-only: bounded pfSense firewall rule metadata (description, action, protocol, interface, disabled) via fixed GET; rule addresses and bodies are dropped."),
    ToolSpec("pfsense_nat_summary", "pfsense.nat_summary",
             "Read-only: bounded pfSense NAT port-forward metadata (description, protocol, disabled) via fixed GET; addresses and ports are dropped."),
    ToolSpec("pfsense_dhcp_summary", "pfsense.dhcp_summary",
             "Read-only: DHCP lease counts only via fixed GET; IPs, MACs and hostnames are never returned."),
    ToolSpec("wazuh_fim_summary", "wazuh.fim_summary",
             "Read-only: counts-only sample of manager-agent file-integrity (syscheck/FIM) findings via fixed GET; file paths and finding detail are dropped."),
    ToolSpec("proxmox_guest_inventory", "proxmox.guest_inventory",
             "Read bounded fleet inventory: every guest's placement, shape, state and tags; no mutation."),
    ToolSpec("proxmox_guest_runtime", "proxmox.guest_runtime",
             "Read live per-guest gauges (cpu, memory, swap, disk, uptime) for pressure diagnosis; no mutation."),
    ToolSpec("proxmox_task_recent", "proxmox.task_recent",
             "Read bounded recent cluster task history to evidence what changed; no mutation."),
    ToolSpec("proxmox_node_disks", "proxmox.node_disks",
             "Read physical disk inventory (model, serial, size, health, wearout); no mutation."),
    ToolSpec("proxmox_node_network", "proxmox.node_network",
             "Read host NICs and bridges (type, active, cidr, gateway); no mutation."),
    ToolSpec("proxmox_node_services", "proxmox.node_services",
             "Read which host daemons are running and their state; no mutation."),
    ToolSpec("proxmox_cluster_status", "proxmox.cluster_status",
             "Read cluster-wide node health and quorum state; no mutation."),
    ToolSpec("proxmox_pool_list", "proxmox.pool_list",
             "Read resource pools and their member guests; no mutation."),
    ToolSpec("proxmox_sdn_zones", "proxmox.sdn_zones",
             "Read SDN zone state if any are configured; no mutation."),
    ToolSpec("proxmox_ha_resources", "proxmox.ha_resources",
             "Read HA-managed resources if HA is configured; no mutation."),
    ToolSpec("proxmox_firewall_options", "proxmox.firewall_options",
             "Read node-level firewall enablement and policies; no mutation."),
    ToolSpec("proxmox_version", "proxmox.version",
             "Read the PVE build identity (version, release, repoid); no mutation."),
    ToolSpec("watchkeep_fleet_plan", "fleet.reconcile_plan",
             "Diff the fleet manifest against live guest inventory; returns the reconcile plan and executor change previews. Plans only, never mutates."),
    ToolSpec("tailscale_device_summary", "tailscale.devices_summary",
             "Read-only: Tailscale tailnet device counts (connected, authorized, ephemeral, expired keys, subnet routers) via fixed GET; names, addresses, keys and route CIDRs are dropped."),
    ToolSpec("tailscale_subnet_router_summary", "tailscale.subnet_routers",
             "Read-only: Tailscale subnet-router route counts and fully-enabled flags via fixed GET; route CIDRs, names and addresses are dropped."),
    ToolSpec("watchkeep_history", "watchkeep.history",
             "Read recent incidents and findings recorded by the watcher state store (WATCHKEEP_STATE_PATH); UNKNOWN when no store is configured. No mutation."),
)

# Parameterized observations: handlers take a validated argument mapping.
PARAMETERIZED_TOOLS: tuple[ToolSpec, ...] = (
    ToolSpec("proxmox_guest_config", "proxmox.guest_config",
             "Read one guest's bounded configuration (vmid argument); no mutation."),
    ToolSpec("proxmox_guest_status_detail", "proxmox.guest_status_detail",
             "Read one guest's live status detail (vmid argument); no mutation."),
    ToolSpec("proxmox_task_status", "proxmox.task_status",
             "Read one task's status by its UPID; no mutation."),
    ToolSpec("proxmox_storage_content", "proxmox.storage_content",
             "List one datastore's ISOs, templates or backups; no mutation."),
    ToolSpec("proxmox_guest_interfaces", "proxmox.guest_interfaces",
             "Read one guest's network interfaces and addresses (vmid argument); no mutation."),
)


def by_name() -> dict[str, ToolSpec]:
    return {spec.name: spec for spec in (*OBSERVATION_TOOLS, *PARAMETERIZED_TOOLS)}