"""Deterministic non-network fixtures; no real API access."""
from __future__ import annotations
from .broker import ReadOnlyBroker


def demo_broker() -> ReadOnlyBroker:
    return ReadOnlyBroker({
        "proxmox.list_vms": lambda: {"vms": [{"id": 100, "name": "pfsense", "state": "running"}]},
        "proxmox.guest_inventory": lambda: {"guests": [], "total_returned": 0, "truncated": False},
        "proxmox.guest_runtime": lambda: {"guests": [], "total_returned": 0, "truncated": False},
        "proxmox.guest_config": lambda args: {"vmid": args.get("vmid"), "fixture": True,
                                              "name": "fixture-guest", "type": "lxc", "node": "lab-pve"},
        "proxmox.guest_status_detail": lambda args: {"vmid": args.get("vmid"), "fixture": True,
                                                     "status": "stopped"},
        "proxmox.task_recent": lambda: {"tasks": [], "total_returned": 0, "truncated": False},
        "proxmox.task_status": lambda args: {"fixture": True, "status": "stopped", "exitstatus": "OK"},
        "proxmox.node_disks": lambda: {"disks": [], "total_returned": 0, "truncated": False},
        "proxmox.node_network": lambda: {"interfaces": [], "total_returned": 0, "truncated": False},
        "proxmox.node_services": lambda: {"services": [], "total_returned": 0, "truncated": False},
        "proxmox.cluster_status": lambda: {"nodes_and_quorum": [], "total_returned": 0, "truncated": False},
        "proxmox.pool_list": lambda: {"pools": [], "total_returned": 0, "truncated": False},
        "proxmox.sdn_zones": lambda: {"zones": [], "total_returned": 0, "truncated": False},
        "proxmox.ha_resources": lambda: {"ha_resources": [], "total_returned": 0, "truncated": False},
        "proxmox.firewall_options": lambda: {"fixture": True},
        "proxmox.version": lambda: {"version": "0.0.0", "release": "fixture"},
        "proxmox.guest_interfaces": lambda args: {"interfaces": [], "total_returned": 0, "truncated": False},
        "proxmox.storage_content": lambda args: {"fixture": True, "items": [],
                                                 "total_returned": 0, "truncated": False},
        "pfsense.filterlog_summary": lambda: {"source": "fixture only", "events": 0, "live": False},
        "pfsense.interface_summary": lambda: {"interfaces": [], "truncated": False},
        "pfsense.gateway_summary": lambda: {"gateways": [], "truncated": False},
        "pfsense.rules_summary": lambda: {"rules": [], "truncated": False},
        "pfsense.nat_summary": lambda: {"port_forwards": [], "truncated": False},
        "pfsense.dhcp_summary": lambda: {"leases_sampled": 0, "total_reported": 0,
                                         "truncated": False},
        "proxmox.storage_summary": lambda: {"source": "fixture_only", "storage": [], "truncated": False},
        "proxmox.node_health": lambda: {"node": "lab-pve", "state": "unknown", "reason": "fixture"},
        "wazuh.agent_summary": lambda: {"counts_sampled": {"active": 0}, "source": "fixture only"},
        "wazuh.fim_summary": lambda: {"source": "fixture only", "total_affected_items": 0,
                                      "sample_size": 0, "partial": False, "by_agent": [],
                                      "note": "fixture only"},
        "tailscale.devices_summary": lambda: {"source": "fixture only",
                                              "total_devices": 0,
                                              "connected_devices": 0,
                                              "authorized_devices": 0,
                                              "ephemeral_devices": 0,
                                              "expired_key_devices": 0,
                                              "subnet_router_devices": 0,
                                              "exit_node_devices": 0,
                                              "sample_size": 0, "partial": False},
        "tailscale.subnet_routers": lambda: {"source": "fixture only",
                                             "subnet_routers": [],
                                             "subnet_router_count": 0,
                                             "routers_not_fully_enabled": 0,
                                             "truncated": False},
        "nas.capacity": lambda: {"mounted": False, "source": "fixture only"},
        "backup.last_tested_restore": lambda: {"restore_reported_tested": False, "independently_verified": False, "source": "fixture only"},
        "fleet.reconcile_plan": _demo_fleet_plan,
        "watchkeep.history": lambda: {"incidents": [], "findings": [],
                                      "source": "fixture only",
                                      "state_path_configured": False},
    })


def _demo_fleet_plan() -> dict:
    """Reconcile the shipped example manifest against a small demo fleet."""
    from pathlib import Path

    from .fleet_manifest import load_and_reconcile

    example = Path(__file__).resolve().parents[2] / "fleet.example.yaml"
    live = [
        {"vmid": 100, "name": "pfsense", "status": "running", "cpus": 2,
         "maxmem": 4294967296},
        {"vmid": 131, "name": "uptime-kuma", "status": "running", "cpus": 1,
         "maxmem": 1073741824},
    ]
    plan = load_and_reconcile(example, live)
    return {"manifest": str(example), "source": "fixture only", **plan}
