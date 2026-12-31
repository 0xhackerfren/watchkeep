"""A minimal allowlist used in fixture and read-only adapter demonstrations.

THIS IS NOT AN INDEPENDENT PRODUCTION POLICY BROKER. Enforce read-only API
permissions, network egress controls and scoped service identities separately.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable, Mapping

ALLOWED_TOOLS = frozenset({
    "proxmox.list_vms",
    "proxmox.node_health",
    "proxmox.storage_summary",
    "proxmox.guest_inventory",
    "proxmox.guest_runtime",
    "proxmox.node_disks",
    "proxmox.node_network",
    "proxmox.node_services",
    "proxmox.cluster_status",
    "proxmox.pool_list",
    "proxmox.sdn_zones",
    "proxmox.ha_resources",
    "proxmox.firewall_options",
    "proxmox.version",
    "proxmox.guest_interfaces",
    "proxmox.guest_config",
    "proxmox.guest_status_detail",
    "proxmox.task_recent",
    "proxmox.task_status",
    "proxmox.storage_content",
    "pfsense.filterlog_summary",
    "pfsense.interface_summary",
    "pfsense.gateway_summary",
    "pfsense.rules_summary",
    "pfsense.nat_summary",
    "pfsense.dhcp_summary",
    "wazuh.agent_summary",
    "wazuh.fim_summary",
    "tailscale.devices_summary",
    "tailscale.subnet_routers",
    "nas.capacity",
    "backup.last_tested_restore",
    "fleet.reconcile_plan",
    "watchkeep.history",
})

SECRET_KEYS = frozenset({
    "password", "passwd", "token", "secret", "api_key", "private_key",
    "authorization", "credential",
})


class PolicyDenied(PermissionError):
    pass


@dataclass(frozen=True)
class Observation:
    source: str
    collected_at: str
    status: str
    data: Any


def sanitize(value: Any) -> Any:
    """Best-effort redaction; real adapters must output explicitly allowed fields."""
    if isinstance(value, Mapping):
        return {
            str(k): ("[REDACTED]" if str(k).lower() in SECRET_KEYS else sanitize(v))
            for k, v in value.items()
        }
    if isinstance(value, (list, tuple)):
        return [sanitize(item) for item in value]
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return str(value)


class ReadOnlyBroker:
    """Exact-name tool allowlist, no caller-supplied command/URL/arguments."""

    def __init__(self, handlers: Mapping[str, Callable[[], Mapping[str, Any]]]):
        self._handlers = dict(handlers)

    def observe(self, tool_name: str) -> Observation:
        if tool_name not in ALLOWED_TOOLS or tool_name not in self._handlers:
            raise PolicyDenied(f"Tool not authorized: {tool_name}")
        timestamp = datetime.now(timezone.utc).isoformat()
        try:
            data = sanitize(self._handlers[tool_name]())
            status = "unknown" if isinstance(data, Mapping) and data.get("stale") is True else "ok"
            return Observation(tool_name, timestamp, status, data)
        except Exception as exc:
            # SDK/HTTP exceptions may embed tokens, URLs, or private identifiers.
            # Report only the class and fail UNKNOWN; never assert healthy.
            return Observation(tool_name, timestamp, "unknown", {
                "error_class": type(exc).__name__,
            })

    def observe_with_args(self, tool_name: str, args: Mapping[str, Any]) -> Observation:
        """Parameterized variant: the handler receives the validated arg dict.

        The tool id stays allowlisted and the result passes the same
        sanitization; handlers validate their own argument types and ranges.
        """
        if tool_name not in ALLOWED_TOOLS or tool_name not in self._handlers:
            raise PolicyDenied(f"Tool not authorized: {tool_name}")
        timestamp = datetime.now(timezone.utc).isoformat()
        try:
            data = sanitize(self._handlers[tool_name](dict(args)))
            status = "unknown" if isinstance(data, Mapping) and data.get("stale") is True else "ok"
            return Observation(tool_name, timestamp, status, data)
        except Exception as exc:
            return Observation(tool_name, timestamp, "unknown", {
                "error_class": type(exc).__name__,
            })
