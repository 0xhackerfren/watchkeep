"""Proxmox API read-only observations. Fixed endpoints; no arbitrary model URL/path."""
from __future__ import annotations

import hashlib
import json
import os
import re
import ssl
from typing import Callable, Any
from urllib.error import HTTPError
from urllib.parse import quote, urlsplit
from urllib.request import (
    HTTPRedirectHandler, HTTPSHandler, ProxyHandler, Request, build_opener,
)

MAX_RESPONSE_BYTES = 262_144
VM_PATH = "/api2/json/cluster/resources?type=vm"
NODE_PATH = "/api2/json/nodes"
STORAGE_PATH = "/api2/json/cluster/resources?type=storage"
TASK_PATH = "/api2/json/cluster/tasks"
ALLOWED_PATHS = frozenset({VM_PATH, NODE_PATH, STORAGE_PATH, TASK_PATH})

# Shared UPID grammar: PVE 7+ token users carry "user@realm!tokenid" and
# node-wide tasks carry an empty id; both must parse or the executor refuses
# to track mutations it just started.
UPID_RE = re.compile(
    r"^UPID:[a-z0-9-]{1,64}:[0-9A-F]{1,16}:[0-9A-F]{1,16}:[0-9A-F]{1,16}:[a-z]+:\d{0,9}:[a-z0-9@._!-]{1,128}:$",
    re.IGNORECASE,
)

GUEST_TYPES = ("qemu", "lxc")
STORAGE_CONTENT_TYPES = ("iso", "vztmpl", "backup", "rootdir", "images")


class UnsafeConfiguration(ValueError):
    """Refuse insecure control-plane settings."""


def tls_context(ca_file: str | None) -> ssl.SSLContext:
    """Verified TLS context with operator-pinned trust anchor support.

    Full chain, hostname and protocol verification stay enabled. Partial
    chain mode allows the operator-captured certificate (a non-self-signed
    leaf) to act as the trust anchor, which is how capture_tls_cert.py
    bootstraps trust. Never replace this with verify_mode=CERT_NONE.
    """
    context = ssl.create_default_context(cafile=ca_file)
    context.verify_flags |= ssl.VERIFY_X509_PARTIAL_CHAIN
    return context


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, msg, headers, newurl):
        return None


# Dynamic-path families: the path template is fixed; only validated values
# (integer vmid, regex-checked node/storage/content/upid) are substituted.
_NODE_RE = re.compile(r"^[a-z0-9-]{1,64}$")
_STORAGE_RE = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")
_VMID_RE = re.compile(r"^\d{2,9}$")
_DYNAMIC_FAMILIES = tuple(
    re.compile(pattern) for pattern in (
        r"^/api2/json/nodes/[a-z0-9-]{1,64}/(qemu|lxc)/\d{2,9}/config$",
        r"^/api2/json/nodes/[a-z0-9-]{1,64}/(qemu|lxc)/\d{2,9}/status/current$",
        r"^/api2/json/nodes/[a-z0-9-]{1,64}/(qemu|lxc)/\d{2,9}/snapshot$",
        r"^/api2/json/nodes/[a-z0-9-]{1,64}/(qemu|lxc)/\d{2,9}/interfaces$",
        r"^/api2/json/nodes/[a-z0-9-]{1,64}/disks/list$",
        r"^/api2/json/nodes/[a-z0-9-]{1,64}/network$",
        r"^/api2/json/nodes/[a-z0-9-]{1,64}/services$",
        r"^/api2/json/nodes/[a-z0-9-]{1,64}/tasks/(?:[A-Za-z0-9:@._!-]|%[0-9A-Fa-f]{2}){1,220}/status$",
        r"^/api2/json/nodes/[a-z0-9-]{1,64}/storage/[A-Za-z0-9_.-]{1,64}/content(\?content=(iso|vztmpl|backup|rootdir|images))?$",
        r"^/api2/json/cluster/status$",
        r"^/api2/json/pools$",
        r"^/api2/json/sdn/zones$",
        r"^/api2/json/cluster/ha/resources$",
        r"^/api2/json/cluster/firewall/options$",
        r"^/api2/json/nodes/[a-z0-9-]{1,64}/version$",
    )
)


def validate_dynamic_path(path: str) -> str:
    """Return the path when it matches a fixed family; refuse everything else."""
    for pattern in _DYNAMIC_FAMILIES:
        if pattern.match(path):
            return path
    raise UnsafeConfiguration("Attempt to access non-allowlisted API path")


class ProxmoxReader:
    def __init__(
        self,
        endpoint: str,
        token: str,
        ca_file: str | None = None,
        transport: Callable[[str], dict[str, Any]] | None = None,
    ):
        parsed = urlsplit(endpoint)
        if (parsed.scheme != "https" or not parsed.hostname or
                parsed.username is not None or parsed.password is not None or
                parsed.query or parsed.fragment or parsed.path not in ("", "/")):
            raise UnsafeConfiguration("Proxmox endpoint must be a trusted HTTPS origin")
        if not token or "=" not in token:
            raise UnsafeConfiguration("Explicit PVE API token required")
        self.endpoint = endpoint.rstrip("/")
        self._token = token
        self._ca_file = ca_file
        self._transport = transport or self._fetch_default

    @classmethod
    def from_env(cls) -> "ProxmoxReader":
        return cls(
            os.environ.get("WATCHKEEP_PROXMOX_ENDPOINT", ""),
            os.environ.get("WATCHKEEP_PROXMOX_TOKEN", ""),
            os.environ.get("WATCHKEEP_PROXMOX_CA_FILE") or None,
        )

    def _fetch_default(self, path: str) -> dict[str, Any]:
        if path not in ALLOWED_PATHS:
            validate_dynamic_path(path)
        context = tls_context(self._ca_file)
        request = Request(
            self.endpoint + path,
            headers={
                "Authorization": "PVEAPIToken=" + self._token,
                "Accept": "application/json",
            },
            method="GET",
        )
        opener = build_opener(ProxyHandler({}), HTTPSHandler(context=context), _NoRedirect())
        with opener.open(request, timeout=5) as response:
            payload = response.read(MAX_RESPONSE_BYTES + 1)
        if len(payload) > MAX_RESPONSE_BYTES:
            raise ValueError("API response exceeds fixed limit")
        body = json.loads(payload)
        if not isinstance(body, dict):
            raise ValueError("Unexpected API response")
        return body

    def _read(self, path: str) -> list[dict[str, Any]]:
        if path not in ALLOWED_PATHS:
            validate_dynamic_path(path)
        response = self._transport(path)
        data = response.get("data")
        if not isinstance(data, list):
            raise ValueError("Missing data list")
        return [x for x in data if isinstance(x, dict)]

    def _read_one(self, path: str) -> dict[str, Any]:
        if path not in ALLOWED_PATHS:
            validate_dynamic_path(path)
        response = self._transport(path)
        data = response.get("data")
        if not isinstance(data, dict):
            raise ValueError("Missing data object")
        return data

    def list_vms(self) -> dict[str, Any]:
        entries = self._read(VM_PATH)
        rows = []
        for item in entries[:100]:
            rows.append({
                "vmid": item.get("vmid"),
                "name": str(item.get("name", ""))[:96],
                "node": str(item.get("node", ""))[:64],
                "status": str(item.get("status", "unknown"))[:32],
                "type": str(item.get("type", "unknown"))[:16],
            })
        return {"vms": rows, "total_returned": len(rows), "truncated": len(entries) > 100}

    def node_health(self) -> dict[str, Any]:
        entries = self._read(NODE_PATH)
        rows = []
        for item in entries[:32]:
            rows.append({
                "node": str(item.get("node", ""))[:64],
                "status": str(item.get("status", "unknown"))[:32],
                "cpu": item.get("cpu"),
                "memory_used": item.get("mem"),
                "memory_total": item.get("maxmem"),
            })
        return {"nodes": rows, "truncated": len(entries) > 32}

    def storage_summary(self) -> dict[str, Any]:
        """Return bounded cluster storage metadata; not NAS share integrity."""
        entries = self._read(STORAGE_PATH)
        rows = []
        for item in entries[:50]:
            rows.append({
                "storage": str(item.get("storage", ""))[:64],
                "node": str(item.get("node", ""))[:64],
                "status": str(item.get("status", "unknown"))[:32],
                "used_bytes": item.get("disk"),
                "total_bytes": item.get("maxdisk"),
                "shared": bool(item.get("shared", False)),
            })
        return {"storage": rows, "truncated": len(entries) > 50}

    def guest_inventory(self) -> dict[str, Any]:
        """Bounded fleet inventory: placement, shape, state and tags per guest.

        Covers VMs and LXC guests from one fixed cluster read. Projected fields
        only; never returns raw API bodies.
        """
        entries = self._read(VM_PATH)
        rows = []
        for item in entries[:100]:
            rows.append({
                "vmid": item.get("vmid"),
                "name": str(item.get("name", ""))[:96],
                "node": str(item.get("node", ""))[:64],
                "type": str(item.get("type", "unknown"))[:16],
                "status": str(item.get("status", "unknown"))[:32],
                "cpus": item.get("cpus"),
                "max_memory_bytes": item.get("maxmem"),
                "max_disk_bytes": item.get("maxdisk"),
                "uptime_seconds": item.get("uptime"),
                "template": bool(item.get("template", False)),
                "tags": str(item.get("tags", ""))[:96],
            })
        return {"guests": rows, "total_returned": len(rows), "truncated": len(entries) > 100}

    def guest_runtime(self) -> dict[str, Any]:
        """Bounded live per-guest runtime gauges: pressure, not configuration.

        Same fixed cluster read as guest_inventory, but projects the live
        utilization fields (cpu fraction, memory and disk used/total, swap for
        CTs). Missing fields stay absent: the caller reports UNKNOWN, never a
        fabricated healthy value.
        """
        entries = self._read(VM_PATH)
        rows = []
        for item in entries[:100]:
            rows.append({
                "vmid": item.get("vmid"),
                "name": str(item.get("name", ""))[:96],
                "type": str(item.get("type", "unknown"))[:16],
                "status": str(item.get("status", "unknown"))[:32],
                "cpu_fraction": item.get("cpu"),
                "memory_used_bytes": item.get("mem"),
                "memory_total_bytes": item.get("maxmem"),
                "swap_used_bytes": item.get("swap"),
                "swap_total_bytes": item.get("maxswap"),
                "disk_used_bytes": item.get("disk"),
                "disk_total_bytes": item.get("maxdisk"),
                "uptime_seconds": item.get("uptime"),
            })
        return {"guests": rows, "total_returned": len(rows), "truncated": len(entries) > 100}

    def task_recent(self) -> dict[str, Any]:
        """Bounded recent cluster task history: what changed, when, by whom.

        Projected fields only. Never returns UPIDs or raw task payloads.
        """
        entries = self._read(TASK_PATH)
        rows = []
        for item in entries[:50]:
            rows.append({
                "node": str(item.get("node", ""))[:64],
                "type": str(item.get("type", "unknown"))[:32],
                "status": str(item.get("status", "unknown"))[:32],
                "user": str(item.get("user", ""))[:64],
                "starttime": item.get("starttime"),
                "endtime": item.get("endtime"),
            })
        return {"tasks": rows, "total_returned": len(rows), "truncated": len(entries) > 50}

    # --- parameterized reads (validated values into fixed path families) ---

    @staticmethod
    def _check_vmid(vmid: Any) -> int:
        value = int(vmid)
        if not _VMID_RE.match(str(value)) or not 100 <= value <= 999_999_999:
            raise ValueError("vmid out of range")
        return value

    def _guest_location(self, vmid: int) -> tuple[str, str]:
        """(node, path-base) for a guest from the cluster inventory."""
        for entry in self._read(VM_PATH):
            if entry.get("vmid") == vmid:
                node = str(entry.get("node", ""))
                kind = str(entry.get("type", ""))
                if _NODE_RE.match(node) and kind in GUEST_TYPES:
                    return node, kind
                break
        raise LookupError("guest not found in cluster inventory")

    def guest_config(self, vmid: int) -> dict[str, Any]:
        """Bounded configuration view of one guest; untrusted text is truncated."""
        value = self._check_vmid(vmid)
        node, base = self._guest_location(value)
        config = self._read_one(f"/api2/json/nodes/{node}/{base}/{value}/config")
        rows: dict[str, Any] = {"vmid": value, "node": node, "type": base}
        name = config.get("hostname") or config.get("name")
        if name is not None:
            rows["name"] = str(name)[:96]
        for key in ("cores", "sockets", "memory", "swap", "onboot", "protection",
                    "unprivileged", "ostemplate", "tags", "startup"):
            if key in config:
                rows[key] = config[key] if not isinstance(config[key], str) else str(config[key])[:96]
        for key, text in config.items():
            if key == "rootfs" or re.match(r"^(scsi|virtio|sata|ide|efidisk|tpmstate)\d+$", key):
                rows.setdefault("disks", {})[key] = str(text)[:96]
            elif re.match(r"^net\d+$", key):
                rows.setdefault("net", {})[key] = str(text)[:120]
        if "description" in config:
            rows["description"] = str(config["description"])[:200]
            rows["description_untrusted"] = True
        return rows

    def guest_status_detail(self, vmid: int) -> dict[str, Any]:
        """Bounded live status of one guest (memory, disk, pressure, PID)."""
        value = self._check_vmid(vmid)
        node, base = self._guest_location(value)
        status = self._read_one(f"/api2/json/nodes/{node}/{base}/{value}/status/current")
        keep = ("status", "cpus", "mem", "maxmem", "swap", "maxswap", "disk", "maxdisk",
                "uptime", "cpu", "netin", "netout", "pid", "qmpstatus", "freeze")
        rows: dict[str, Any] = {"vmid": value, "node": node, "type": base}
        for key in keep:
            if key in status:
                rows[key] = status[key]
        return rows

    def task_status(self, upid: str) -> dict[str, Any]:
        """Bounded status of one task, addressed by its strict-format UPID."""
        text = str(upid).strip()
        if not UPID_RE.match(text) or len(text) > 180:
            raise ValueError("malformed task id")
        node = text.split(":")[1]
        status = self._read_one(f"/api2/json/nodes/{node}/tasks/{quote(text, safe='')}/status")
        rows: dict[str, Any] = {"upid_sha256": hashlib.sha256(text.encode()).hexdigest()[:16]}
        for key in ("status", "exitstatus", "type", "id", "user", "node", "starttime", "endtime"):
            if key in status:
                rows[key] = status[key] if not isinstance(status[key], str) else str(status[key])[:64]
        return rows

    def _first_online_node(self) -> str:
        """Resolve the primary node name for node-scoped reads.

        An operator-configured WATCHKEEP_PROXMOX_NODE wins; otherwise the
        first online node in the cluster inventory. Fails closed (LookupError)
        when no node is online, so callers report UNKNOWN, never a guess.
        """
        configured = os.environ.get("WATCHKEEP_PROXMOX_NODE", "")
        if _NODE_RE.match(configured or ""):
            return configured
        for entry in self._read(NODE_PATH):
            node = str(entry.get("node", ""))
            if _NODE_RE.match(node) and str(entry.get("status", "")) == "online":
                return node
        raise LookupError("no online node in cluster inventory")

    def node_disks(self) -> dict[str, Any]:
        """Physical disk inventory of the primary node (WK-H02 evidence)."""
        node = self._first_online_node()
        entries = self._read(f"/api2/json/nodes/{node}/disks/list")
        rows = []
        for item in entries[:32]:
            rows.append({
                "devpath": str(item.get("devpath", ""))[:32],
                "model": str(item.get("model", ""))[:64],
                "serial": str(item.get("serial", ""))[:64],
                "size_bytes": item.get("size"),
                "type": str(item.get("type", ""))[:16],
                "health": str(item.get("health", ""))[:16],
                "wearout": item.get("wearout"),
                "used": str(item.get("used", ""))[:32],
            })
        return {"node": node, "disks": rows,
                "total_returned": len(rows), "truncated": len(entries) > 32}

    def node_network(self) -> dict[str, Any]:
        """Host NIC and bridge inventory of the primary node."""
        node = self._first_online_node()
        entries = self._read(f"/api2/json/nodes/{node}/network")
        rows = []
        for item in entries[:40]:
            rows.append({
                "iface": str(item.get("iface", ""))[:32],
                "type": str(item.get("type", ""))[:24],
                "active": bool(item.get("active", 0)),
                "autostart": bool(item.get("autostart", 0)),
                "cidr": str(item.get("cidr", ""))[:43],
                "gateway": str(item.get("gateway", ""))[:43],
                "vlan_id": item.get("vlan-id") if "vlan-id" in item else None,
                "bond_mode": str(item.get("bond_mode", ""))[:24] if item.get("bond_mode") else None,
            })
        return {"node": node, "interfaces": rows,
                "total_returned": len(rows), "truncated": len(entries) > 40}

    def node_services(self) -> dict[str, Any]:
        """Host service state of the primary node (which daemons run)."""
        node = self._first_online_node()
        entries = self._read(f"/api2/json/nodes/{node}/services")
        rows = []
        for item in entries[:60]:
            rows.append({
                "unit": str(item.get("unit", ""))[:64],
                "name": str(item.get("name", ""))[:96],
                "state": str(item.get("state", ""))[:24],
                "desc": str(item.get("desc", ""))[:96],
            })
        return {"node": node, "services": rows,
                "total_returned": len(rows), "truncated": len(entries) > 60}

    def cluster_status(self) -> dict[str, Any]:
        """Cluster-wide health: nodes, quorum, ids."""
        entries = self._read("/api2/json/cluster/status")
        rows = []
        for item in entries[:24]:
            rows.append({
                "type": str(item.get("type", ""))[:16],
                "name": str(item.get("name", ""))[:64],
                "online": bool(item.get("online", 0)),
                "quorate": bool(item.get("quorate", 0)),
                "id": item.get("id"),
                "ip": str(item.get("ip", ""))[:43] if item.get("ip") else None,
            })
        return {"nodes_and_quorum": rows,
                "total_returned": len(rows), "truncated": len(entries) > 24}

    def pool_list(self) -> dict[str, Any]:
        """Resource pools and their member guests."""
        entries = self._read("/api2/json/pools")
        rows = []
        for item in entries[:32]:
            pool_id = str(item.get("poolid", ""))[:64]
            members = item.get("members") or []
            member_ids = [m.get("vmid") for m in members[:40] if isinstance(m, dict)]
            rows.append({"poolid": pool_id, "comment":
                         str(item.get("comment", ""))[:120],
                         "member_vmids": member_ids,
                         "member_count": len(members)})
        return {"pools": rows, "total_returned": len(rows),
                "truncated": len(entries) > 32}

    def sdn_zones(self) -> dict[str, Any]:
        """SDN zones if configured (empty list when none)."""
        entries = self._read("/api2/json/sdn/zones")
        rows = []
        for item in entries[:32]:
            rows.append({
                "zone": str(item.get("zone", ""))[:32],
                "type": str(item.get("type", ""))[:24],
                "status": str(item.get("status", ""))[:24],
                "digest": str(item.get("digest", ""))[:16],
            })
        return {"zones": rows, "total_returned": len(rows),
                "truncated": len(entries) > 32}

    def ha_resources(self) -> dict[str, Any]:
        """HA-managed resources (empty list when HA is not configured)."""
        entries = self._read("/api2/json/cluster/ha/resources")
        rows = []
        for item in entries[:64]:
            rows.append({
                "sid": str(item.get("sid", ""))[:64],
                "state": str(item.get("state", ""))[:24],
                "type": str(item.get("type", ""))[:24],
                "group": str(item.get("group", ""))[:64] if item.get("group") else None,
            })
        return {"ha_resources": rows, "total_returned": len(rows),
                "truncated": len(entries) > 64}

    def firewall_options(self) -> dict[str, Any]:
        """Node-level firewall options (enabled, input/output policy)."""
        node = self._first_online_node()
        data = self._read_one(f"/api2/json/nodes/{node}/firewall/options")
        keep = ("enable", "input_policy", "output_policy", "log_level_in",
                "log_level_out", "ebtables", "smac")
        rows = {key: data.get(key) for key in keep if key in data}
        rows["node"] = node
        return rows

    def version(self) -> dict[str, Any]:
        """PVE build identity (version, release, repoid)."""
        node = self._first_online_node()
        data = self._read_one(f"/api2/json/nodes/{node}/version")
        keep = ("version", "release", "repoid")
        return {key: str(data.get(key, ""))[:64] for key in keep if key in data}

    def guest_interfaces(self, vmid: int) -> dict[str, Any]:
        """Network interfaces and addresses of one guest (agent-based read)."""
        value = self._check_vmid(vmid)
        node, base = self._guest_location(value)
        entries = self._read(f"/api2/json/nodes/{node}/{base}/{value}/interfaces")
        rows = []
        for item in entries[:16]:
            name = str(item.get("name", ""))[:32]
            addresses = item.get("ip-addresses") or []
            v4 = [str(a.get("ip-address", ""))[:43] for a in addresses
                  if isinstance(a, dict) and a.get("ip-address-type") == "inet"]
            v6 = [str(a.get("ip-address", ""))[:45] for a in addresses
                  if isinstance(a, dict) and a.get("ip-address-type") == "inet6"]
            rows.append({"name": name, "hwaddr": str(item.get("hardware-address", ""))[:32],
                         "inet": v4, "inet6": v6})
        return {"vmid": value, "node": node, "type": base,
                "interfaces": rows, "total_returned": len(rows),
                "truncated": len(entries) > 16}

    def storage_content(self, storage: str, content: str) -> dict[str, Any]:
        """Bounded listing of one datastore's content class (iso/vztmpl/backup)."""
        name = str(storage).strip()
        kind = str(content).strip()
        if not _STORAGE_RE.match(name):
            raise ValueError("invalid storage name")
        if kind not in STORAGE_CONTENT_TYPES:
            raise ValueError("invalid content type")
        node = ""
        for entry in self._read(NODE_PATH):
            if entry.get("status") == "online":
                node = str(entry.get("node", ""))
                break
        if not node or not _NODE_RE.match(node):
            raise LookupError("no online node found")
        entries = self._read(f"/api2/json/nodes/{node}/storage/{name}/content?content={kind}")
        rows = []
        for item in entries[:100]:
            rows.append({
                "volid": str(item.get("volid", ""))[:128],
                "size_bytes": item.get("size"),
                "format": str(item.get("format", ""))[:16],
            })
        return {"node": node, "storage": name, "content": kind,
                "items": rows, "total_returned": len(rows), "truncated": len(entries) > 100}
