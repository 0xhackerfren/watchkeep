"""Proxmox API write operations: the agent's CRUD surface via MCP tools.

Holds the agent's own API token (full authority, granted by the one-time
operator bootstrap). Every mutation:

  - validates its parameters against strict schemas
  - enforces protection guards (pfSense VM 100 is never destroyed/stopped)
  - journals the operation (hashes of inputs, never contents)
  - requires explicit confirmation for destructive operations
  - fail-closed: errors surface as error payloads; nothing is assumed
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import time
from typing import Any, Callable
from urllib.parse import quote, urlencode, urlsplit
from urllib.request import HTTPSHandler, ProxyHandler, Request, build_opener

from watchkeep.proxmox_readonly import (
    MAX_RESPONSE_BYTES,
    _NoRedirect,
    tls_context,
)
from watchkeep.site_config import protected_vmids

VMID_RE = re.compile(r"^\d{2,9}$")
NAME_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9-.]{0,62}$")
NUM_RE = re.compile(r"^\d{1,5}$")
MEMORY_MB_RE = re.compile(r"^\d{1,7}$")
STORAGE_RE = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")
POOL_RE = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")
BRIDGE_RE = re.compile(r"^vmbr\d{1,3}$")
CLOUDINIT_RE = re.compile(r"^[A-Za-z0-9_.-]{1,64}:cloudinit$")
BOOT_RE = re.compile(r"^order=(scsi0|ide0|scsi1)$")
FLAG_RE = re.compile(r"^[01]$")
TAGS_RE = re.compile(r"^[A-Za-z0-9,;=_-]{0,120}$")
DISK_REF_RE = re.compile(r"^[A-Za-z0-9_.-]+:vm-\d+-disk-\d+(,discard=on)?$")
DISK_SPEC_RE = re.compile(r"^[A-Za-z0-9_.-]+:(vm-\d+-disk-\d+|\d{1,6})(,discard=on)?$")
DISK_SLOT_RE = re.compile(r"^(scsi|virtio)\d+$")
SIZE_GB_RE = re.compile(r"^[1-9]\d{0,5}$")
VOLID_RE = re.compile(r"^[A-Za-z0-9_.-]+:[A-Za-z0-9_.\-/]+$")
SERVICE_RE = re.compile(r"^[a-z0-9@_.-]{1,64}$")
DENY_SERVICES = frozenset({"pve-cluster", "pvedaemon", "pveproxy", "pvestatd",
                           "pmxcfs", "corosync", "pve-firewall"})
BY_ID_DISK_RE = re.compile(
    r"^/dev/disk/by-id/(ata|scsi|nvme)-[A-Za-z0-9._-]{1,128}"
    r"(,iothread=1)?(,discard=on)?$")
IPCONFIG_RE = re.compile(
    r"^ip=\d{1,3}(\.\d{1,3}){3}/\d{1,2}(,gw=\d{1,3}(\.\d{1,3}){3})?$")
PUBKEY_RE = re.compile(r"^ssh-(ed25519|rsa) [A-Za-z0-9+/=]+ [A-Za-z0-9-]{1,64}$")
SNAPSHOT_NAME_RE = re.compile(r"^[a-zA-Z0-9_-]{1,40}$")
SIZE_RE = re.compile(r"^\d+[GM]$")
DESCRIPTION_RE = re.compile(r"^[A-Za-z0-9 ._,:/()=-]{0,200}$")
MAX_CORES = 256
MAX_MEMORY_MB = 1048576
MAX_DISK_GB = 65536
MAX_RESIZE_G = 65536
MAX_RESIZE_M = 1048576
NODE_SERVICE_ALLOWLIST_ENV = "WATCHKEEP_NODE_SERVICE_ALLOWLIST"


def _is_protected(vmid: int) -> bool:
    """Protected-class check from configuration (site_config), never hardcoded."""
    return int(vmid) in protected_vmids()


def _require_not_protected(vmid: int) -> None:
    """Refuse any mutation of a protected-class guest (fail closed)."""
    value = int(vmid)
    if value in protected_vmids():
        raise ValueError(
            f"VM {value} is protected (protected class per site config)")


def _enforce_create_caps(params: dict[str, Any], *, include_disk: bool) -> None:
    """Business caps for guest creation; unparsable values fall through to
    schema validation, which rejects them."""
    if not isinstance(params, dict):
        return
    limits = [("cores", MAX_CORES), ("memory_mb", MAX_MEMORY_MB)]
    if include_disk:
        limits.append(("disk_gb", MAX_DISK_GB))
    for key, maximum in limits:
        if key not in params:
            continue
        try:
            numeric = int(str(params[key]))
        except (TypeError, ValueError):
            continue
        if numeric > maximum:
            raise ValueError(f"{key} exceeds maximum {maximum}")


def _enforce_resize_cap(size: str) -> None:
    """Cap a resize size: at most 65536G or 1048576M. Assumes SIZE_RE matched."""
    numeric = int(size[:-1])
    maximum = MAX_RESIZE_G if size[-1] == "G" else MAX_RESIZE_M
    if numeric > maximum:
        raise ValueError(f"size exceeds maximum {maximum}{size[-1]}")


def validate(params: dict[str, Any], schema: dict[str, re.Pattern[str]]) -> None:
    if not isinstance(params, dict):
        raise ValueError("params must be an object")
    for key, rule in schema.items():
        value = params.get(key)
        if value is None or not rule.match(str(value)):
            raise ValueError(f"invalid or missing parameter: {key}")
    extra = set(params) - set(schema)
    if extra:
        raise ValueError(f"unknown parameters: {sorted(extra)}")


def journal(record: dict[str, Any]) -> None:
    record["ts"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    log_path = os.environ.get("WATCHKEEP_WRITE_JOURNAL", "")
    if not log_path:
        return
    if not os.path.isabs(log_path):
        raise ValueError("WATCHKEEP_WRITE_JOURNAL must be an absolute path")
    if os.path.islink(log_path):
        raise ValueError("WATCHKEEP_WRITE_JOURNAL must not be a symlink")
    parent = os.path.dirname(os.path.abspath(log_path))
    if os.path.islink(parent):
        raise ValueError(
            "WATCHKEEP_WRITE_JOURNAL parent must not be a symlink")
    flags = os.O_APPEND | os.O_CREAT | os.O_WRONLY
    flags |= getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(log_path, flags, 0o600)
    try:
        handle = os.fdopen(fd, "a", encoding="utf-8")
    except Exception:
        os.close(fd)
        raise
    with handle:
        handle.write(json.dumps(record, sort_keys=True) + "\n")


class ProxmoxWriter:
    """The agent's mutation surface over the PVE API."""

    def __init__(
        self,
        endpoint: str,
        token: str,
        node: str = "proxmox",
        ca_file: str | None = None,
        transport: Callable[..., dict[str, Any]] | None = None,
        sleep: Callable[[float], None] | None = None,
        poll_limit: int = 240,
        poll_seconds: float = 2.0,
    ) -> None:
        parsed = urlsplit(endpoint)
        if (parsed.scheme != "https" or not parsed.hostname
                or parsed.username or parsed.password
                or parsed.query or parsed.fragment
                or parsed.path not in ("", "/")):
            raise ValueError("Proxmox endpoint must be a trusted HTTPS origin")
        if not token or "=" not in token:
            raise ValueError("Explicit PVE API token required")
        if not re.match(r"^[a-z0-9-]{1,64}$", node):
            raise ValueError("Invalid Proxmox node name")
        self.endpoint = endpoint.rstrip("/")
        self._token = token
        self._node = node
        self._ca_file = ca_file
        self._transport = transport or self._default_transport
        self._sleep = sleep if sleep is not None else time.sleep
        self._poll_limit = poll_limit
        self._poll_seconds = poll_seconds

    @classmethod
    def from_env(cls) -> "ProxmoxWriter":
        return cls(
            os.environ.get("WATCHKEEP_PROXMOX_ENDPOINT", ""),
            os.environ.get("WATCHKEEP_AGENT_TOKEN", ""),
            os.environ.get("WATCHKEEP_PROXMOX_NODE") or "",
            os.environ.get("WATCHKEEP_PROXMOX_CA_FILE") or None,
        )

    def _require_not_protected(self, vmid: int) -> None:
        _require_not_protected(int(vmid))

    def _default_transport(self, method: str, path: str,
                           query: dict[str, Any] | None,
                           form: dict[str, Any] | None) -> dict[str, Any]:
        url = self.endpoint + path
        if query:
            url += "?" + urlencode(query)
        headers = {"Authorization": "PVEAPIToken=" + self._token,
                   "Accept": "application/json"}
        data = urlencode(form).encode("utf-8") if form is not None else None
        if data is not None:
            headers["Content-Type"] = "application/x-www-form-urlencoded"
        request = Request(url, data=data, headers=headers, method=method)
        opener = build_opener(ProxyHandler({}),
                              HTTPSHandler(context=tls_context(self._ca_file)),
                              _NoRedirect())
        with opener.open(request, timeout=30) as response:
            payload = response.read(MAX_RESPONSE_BYTES + 1)
        if len(payload) > MAX_RESPONSE_BYTES:
            raise ValueError("API response exceeds fixed limit")
        body = json.loads(payload)
        if not isinstance(body, dict):
            raise ValueError("Unexpected API response")
        return body

    def _call(self, method: str, path: str,
              query: dict[str, Any] | None = None,
              form: dict[str, Any] | None = None) -> Any:
        if method.upper() != "GET":
            # Journal every mutation attempt (success or transport failure)
            # with only a hash of the canonical query+form JSON. Never
            # record token, header, or parameter values.
            canonical = json.dumps(
                {"query": query, "form": form}, sort_keys=True,
                separators=(",", ":"), default=str).encode("utf-8")
            digest = hashlib.sha256(canonical).hexdigest()
            try:
                body = self._transport(method, path, query, form)
            except Exception:
                journal({"method": method.upper(), "path": path,
                         "params_sha256": digest})
                raise
            journal({"method": method.upper(), "path": path,
                     "params_sha256": digest})
            if "data" not in body:
                raise ValueError("Missing data in API response")
            return body["data"]
        body = self._transport(method, path, query, form)
        if "data" not in body:
            raise ValueError("Missing data in API response")
        return body["data"]

    def _guest_exists(self, vmid: int) -> bool:
        entries = self._call("GET", "/api2/json/cluster/resources",
                             query={"type": "vm"})
        return any(isinstance(x, dict) and x.get("vmid") == vmid
                   for x in entries)

    def _wait_for_task(self, upid: str) -> None:
        from urllib.parse import quote as _quote
        path = (f"/api2/json/nodes/{self._node}/tasks/"
                f"{_quote(upid, safe='')}/status")
        for _ in range(self._poll_limit):
            status = self._call("GET", path)
            if isinstance(status, dict) and status.get("status") == "stopped":
                exitstatus = str(status.get("exitstatus", ""))
                if exitstatus != "OK" and not exitstatus.startswith("WARNINGS"):
                    raise ValueError(f"task did not finish OK: {exitstatus[:80]}")
                return
            self._sleep(self._poll_seconds)
        raise ValueError("task did not finish within the poll limit")

    def vm_start(self, vmid: int) -> dict[str, Any]:
        value = int(vmid)
        self._require_not_protected(value)
        upid = self._call("POST",
                          f"/api2/json/nodes/{self._node}/qemu/{value}/status/start")
        self._wait_for_task(str(upid))
        return {"vmid": value, "action": "start", "ok": True}

    def vm_stop(self, vmid: int) -> dict[str, Any]:
        value = int(vmid)
        self._require_not_protected(value)
        upid = self._call("POST",
                          f"/api2/json/nodes/{self._node}/qemu/{value}/status/stop")
        self._wait_for_task(str(upid))
        return {"vmid": value, "action": "stop", "ok": True}

    def vm_reboot(self, vmid: int) -> dict[str, Any]:
        value = int(vmid)
        self._require_not_protected(value)
        upid = self._call("POST",
                          f"/api2/json/nodes/{self._node}/qemu/{value}/status/reboot")
        self._wait_for_task(str(upid))
        return {"vmid": value, "action": "reboot", "ok": True}

    def vm_destroy(self, vmid: int, confirm: str) -> dict[str, Any]:
        value = int(vmid)
        if confirm != f"destroy-vm-{value}":
            raise ValueError(
                "destructive confirmation required: pass "
                f"confirm='destroy-vm-{value}' exactly")
        self._require_not_protected(value)
        upid = self._call("DELETE",
                          f"/api2/json/nodes/{self._node}/qemu/{value}")
        self._wait_for_task(str(upid))
        return {"vmid": value, "action": "destroy", "ok": True}

    def vm_create(self, params: dict[str, Any]) -> dict[str, Any]:
        _enforce_create_caps(params, include_disk=True)
        validate(params, {
            "vmid": VMID_RE, "name": NAME_RE, "cores": NUM_RE,
            "memory_mb": MEMORY_MB_RE, "bridge": BRIDGE_RE, "storage": STORAGE_RE,
            "disk_gb": NUM_RE, "vlan": re.compile(r"^\d{1,4}$"),
            "os_type": re.compile(r"^(l26|win11)$"),
            "pool": POOL_RE, "tags": TAGS_RE,
        })
        vmid = int(params["vmid"])
        self._require_not_protected(vmid)
        if self._guest_exists(vmid):
            raise ValueError(f"guest {vmid} already exists; creation would collide")
        net0 = f"virtio,bridge={params['bridge']}"
        if params.get("vlan", "0") != "0":
            net0 += f",tag={params['vlan']}"
        form: dict[str, Any] = {
            "vmid": str(vmid), "name": params["name"],
            "cores": params["cores"], "memory": params["memory_mb"],
            "net0": net0, "agent": "1", "serial0": "socket", "vga": "serial0",
            "scsihw": "virtio-scsi-pci",
            "ostype": params.get("os_type", "l26"),
            "scsi0": f"{params['storage']}:{params['disk_gb']}",
        }
        if params.get("pool"):
            form["pool"] = params["pool"]
        if params.get("tags"):
            form["tags"] = params["tags"]
        upid = self._call("POST", f"/api2/json/nodes/{self._node}/qemu", form=form)
        self._wait_for_task(str(upid))
        return {"vmid": vmid, "action": "create", "ok": True}

    def vm_set(self, vmid: int, entries: dict[str, Any]) -> dict[str, Any]:
        value = int(vmid)
        self._require_not_protected(value)
        if not self._guest_exists(value):
            raise ValueError(f"guest {value} does not exist")
        for key, val in entries.items():
            rule = QEMU_CONFIG_KEYS.get(key)
            if rule is None or not rule.match(str(val)):
                raise ValueError(f"config key not allowed or value invalid: {key}")
        form = dict(entries)
        if "sshkeys" in form:
            # PVE's cloud-init sshkeys parameter must be url-encoded by the
            # client (raw values fail with "invalid urlencoded string").
            from urllib.parse import quote as _quote
            form["sshkeys"] = _quote(str(form["sshkeys"]), safe="")
        self._call("PUT", f"/api2/json/nodes/{self._node}/qemu/{value}/config",
                   form=form)
        return {"vmid": value, "action": "set", "ok": True}

    def vm_resize_disk(self, vmid: int, disk: str, size: str) -> dict[str, Any]:
        value = int(vmid)
        self._require_not_protected(value)
        if not re.match(r"^(scsi|virtio|sata)\d+$", disk):
            raise ValueError("invalid disk reference")
        if not SIZE_RE.match(size):
            raise ValueError("invalid size")
        _enforce_resize_cap(size)
        self._call("PUT", f"/api2/json/nodes/{self._node}/qemu/{value}/resize",
                   form={"disk": disk, "size": size})
        return {"vmid": value, "action": "resize", "disk": disk,
                "size": size, "ok": True}

    def vm_attach_new_disk(self, vmid: int, disk: str, storage: str,
                           size_gb: int) -> dict[str, Any]:
        """Create a new thin disk of size_gb GiB on storage and attach it at a
        free slot. Refuses the protected VM and occupied slots (fail closed,
        never overwrite an existing disk attachment)."""
        value = int(vmid)
        self._require_not_protected(value)
        if not DISK_SLOT_RE.match(disk):
            raise ValueError("invalid disk slot")
        if not STORAGE_RE.match(storage):
            raise ValueError("invalid storage")
        if not SIZE_GB_RE.match(str(size_gb)):
            raise ValueError("invalid size_gb")
        if int(size_gb) > MAX_DISK_GB:
            raise ValueError(f"size_gb exceeds maximum {MAX_DISK_GB}")
        if not self._guest_exists(value):
            raise ValueError(f"guest {value} does not exist")
        config = self._call(
            "GET", f"/api2/json/nodes/{self._node}/qemu/{value}/config")
        if isinstance(config, dict) and disk in config:
            raise ValueError(
                f"disk slot {disk} is already in use on guest {value}")
        upid = self._call(
            "PUT", f"/api2/json/nodes/{self._node}/qemu/{value}/config",
            form={disk: f"{storage}:{size_gb}"})
        if isinstance(upid, str) and upid.startswith("UPID:"):
            self._wait_for_task(upid)
        return {"vmid": value, "action": "attach_new_disk", "disk": disk,
                "storage": storage, "size_gb": int(size_gb), "ok": True}

    def vm_snapshot(self, vmid: int, snapname: str) -> dict[str, Any]:
        # Exception: snapshots of protected guests are allowed because they
        # are protective operations (backup-before-change doctrine), unlike
        # the mutations guarded by _require_not_protected. Still journaled
        # via _call like every other mutation.
        value = int(vmid)
        if not self._guest_exists(value):
            raise ValueError(f"guest {value} does not exist")
        if not SNAPSHOT_NAME_RE.match(snapname):
            raise ValueError("invalid snapshot name")
        self._call("POST",
                   f"/api2/json/nodes/{self._node}/qemu/{value}/snapshot",
                   form={"snapname": snapname})
        return {"vmid": value, "action": "snapshot", "snapname": snapname,
                "ok": True}

    def vm_rollback(self, vmid: int, snapname: str, confirm: str) -> dict[str, Any]:
        value = int(vmid)
        if confirm != f"rollback-{value}":
            raise ValueError(
                "destructive confirmation required: pass "
                f"confirm='rollback-{value}' exactly")
        self._require_not_protected(value)
        upid = self._call(
            "POST",
            f"/api2/json/nodes/{self._node}/qemu/{value}/snapshot/{snapname}/rollback")
        self._wait_for_task(str(upid))
        return {"vmid": value, "action": "rollback", "snapname": snapname,
                "ok": True}

    def vm_migrate(self, vmid: int, target: str,
                   online: bool = False) -> dict[str, Any]:
        """Migrate a VM to another node. VM 100 (pfSense) is refused."""
        value = int(vmid)
        self._require_not_protected(value)
        if not NAME_RE.match(target):
            raise ValueError("invalid target node")
        if not self._guest_exists(value):
            raise ValueError(f"guest {value} does not exist")
        form: dict[str, Any] = {"target": target}
        if online:
            form["online"] = "1"
        upid = self._call(
            "POST", f"/api2/json/nodes/{self._node}/qemu/{value}/migrate",
            form=form)
        if isinstance(upid, str) and upid.startswith("UPID:"):
            self._wait_for_task(upid)
        return {"vmid": value, "action": "migrate", "target": target, "ok": True}

    def ct_create(self, params: dict[str, Any]) -> dict[str, Any]:
        _enforce_create_caps(params, include_disk=False)
        validate(params, {
            "vmid": VMID_RE, "hostname": NAME_RE, "cores": NUM_RE,
            "memory_mb": MEMORY_MB_RE,
            "rootfs": re.compile(r"^[A-Za-z0-9_.-]+:\d+$"),
            "bridge": BRIDGE_RE, "vlan": re.compile(r"^\d{1,4}$"),
            "ostemplate": re.compile(r"^local:vztmpl/[A-Za-z0-9._-]{1,128}$"),
            "pool": POOL_RE, "ssh_public_key": PUBKEY_RE,
        })
        vmid = int(params["vmid"])
        self._require_not_protected(vmid)
        if self._guest_exists(vmid):
            raise ValueError(f"guest {vmid} already exists; creation would collide")
        net0 = f"name=eth0,bridge={params['bridge']},ip=dhcp"
        if params.get("vlan", "0") != "0":
            net0 += f",tag={params['vlan']}"
        form: dict[str, Any] = {
            "vmid": str(vmid), "hostname": params["hostname"],
            "cores": params["cores"], "memory": params["memory_mb"],
            "rootfs": params["rootfs"], "net0": net0,
            "ostemplate": params["ostemplate"],
            "unprivileged": "1", "protection": "1",
            "pool": params["pool"],
            "ssh-public-keys": params["ssh_public_key"],
        }
        upid = self._call("POST", f"/api2/json/nodes/{self._node}/lxc", form=form)
        self._wait_for_task(str(upid))
        return {"vmid": vmid, "action": "create", "ok": True}

    def ct_start(self, vmid: int) -> dict[str, Any]:
        value = int(vmid)
        self._require_not_protected(value)
        upid = self._call("POST",
                          f"/api2/json/nodes/{self._node}/lxc/{value}/status/start")
        self._wait_for_task(str(upid))
        return {"vmid": value, "action": "start", "ok": True}

    def ct_stop(self, vmid: int) -> dict[str, Any]:
        value = int(vmid)
        self._require_not_protected(value)
        upid = self._call("POST",
                          f"/api2/json/nodes/{self._node}/lxc/{value}/status/stop")
        self._wait_for_task(str(upid))
        return {"vmid": value, "action": "stop", "ok": True}

    def ct_destroy(self, vmid: int, confirm: str) -> dict[str, Any]:
        value = int(vmid)
        if confirm != f"destroy-ct-{value}":
            raise ValueError(
                "destructive confirmation required: pass "
                f"confirm='destroy-ct-{value}' exactly")
        self._require_not_protected(value)
        upid = self._call("DELETE",
                          f"/api2/json/nodes/{self._node}/lxc/{value}")
        self._wait_for_task(str(upid))
        return {"vmid": value, "action": "destroy", "ok": True}

    def ct_set(self, vmid: int, entries: dict[str, Any]) -> dict[str, Any]:
        value = int(vmid)
        self._require_not_protected(value)
        if not self._guest_exists(value):
            raise ValueError(f"guest {value} does not exist")
        for key, val in entries.items():
            rule = LXC_CONFIG_KEYS.get(key)
            if rule is None or not rule.match(str(val)):
                raise ValueError(f"config key not allowed or value invalid: {key}")
        self._call("PUT", f"/api2/json/nodes/{self._node}/lxc/{value}/config",
                   form=entries)
        return {"vmid": value, "action": "set", "ok": True}

    def ct_resize_disk(self, vmid: int, size: str) -> dict[str, Any]:
        value = int(vmid)
        self._require_not_protected(value)
        if not SIZE_RE.match(size):
            raise ValueError("invalid size")
        _enforce_resize_cap(size)
        self._call("PUT", f"/api2/json/nodes/{self._node}/lxc/{value}/resize",
                   form={"disk": "rootfs", "size": size})
        return {"vmid": value, "action": "resize", "disk": "rootfs",
                "size": size, "ok": True}

    def pool_add(self, pool: str, vmid: int) -> dict[str, Any]:
        value = int(vmid)
        self._require_not_protected(value)
        if not POOL_RE.match(pool):
            raise ValueError("invalid pool name")
        self._call("PUT", f"/api2/json/pool/{pool}", form={"vms": f"{value}"})
        return {"pool": pool, "vmid": value, "action": "pool_add", "ok": True}

    def pool_create(self, pool: str) -> dict[str, Any]:
        """Create an empty pool (PUT creates pools that do not exist).
        Needed before clone --pool and pool_add on a fresh name."""
        if not POOL_RE.match(pool):
            raise ValueError("invalid pool name")
        self._call("PUT", f"/api2/json/pool/{pool}")
        return {"pool": pool, "action": "pool_create", "ok": True}

    def storage_delete_content(self, storage: str, volid: str,
                               confirm: str) -> dict[str, Any]:
        """Delete one storage content item (iso, backup, image).

        Destructive: requires confirm='delete-content-<storage>' exactly.
        Traversal components in the volid are refused.
        """
        if confirm != f"delete-content-{storage}":
            raise ValueError(
                "destructive confirmation required: pass "
                f"confirm='delete-content-{storage}' exactly")
        if not STORAGE_RE.match(storage):
            raise ValueError("invalid storage")
        if not VOLID_RE.match(volid) or ".." in volid or volid.endswith("/"):
            raise ValueError("invalid volid")
        upid = self._call(
            "DELETE",
            f"/api2/json/nodes/{self._node}/storage/{storage}/content/"
            f"{quote(volid, safe='')}")
        if isinstance(upid, str) and upid.startswith("UPID:"):
            self._wait_for_task(upid)
        return {"storage": storage, "volid": volid,
                "action": "delete_content", "ok": True}

    def vm_backup(self, vmid: int, storage: str,
                  mode: str = "snapshot") -> dict[str, Any]:
        """Create a vzdump backup archive of a VM on the target storage.

        Exception: backups of protected guests are allowed because they
        are protective operations (backup-before-change doctrine), unlike
        the mutations guarded by _require_not_protected. Still journaled
        via _call like every other mutation.
        """
        value = int(vmid)
        if not STORAGE_RE.match(storage):
            raise ValueError("invalid storage")
        if mode not in ("snapshot", "suspend", "stop"):
            raise ValueError("invalid backup mode")
        if not self._guest_exists(value):
            raise ValueError(f"guest {value} does not exist")
        upid = self._call(
            "POST", f"/api2/json/nodes/{self._node}/vzdump",
            form={"vmid": str(value), "storage": storage, "mode": mode})
        if isinstance(upid, str) and upid.startswith("UPID:"):
            self._wait_for_task(upid)
        return {"vmid": value, "action": "backup", "storage": storage,
                "mode": mode, "ok": True}

    def node_service(self, service: str, action: str) -> dict[str, Any]:
        """Start, stop or restart a node service. Core cluster daemons
        (pveproxy, pve-cluster, pve-firewall, ...) are refused."""
        if service in DENY_SERVICES:
            raise ValueError(f"core service {service} is protected")
        if not SERVICE_RE.match(service):
            raise ValueError("invalid service name")
        if action not in ("start", "stop", "restart"):
            raise ValueError("invalid service action")
        raw_allowlist = os.environ.get(NODE_SERVICE_ALLOWLIST_ENV, "") or ""
        allowlist = {part.strip() for part in raw_allowlist.split(",")
                     if part.strip()}
        if service not in allowlist:
            raise ValueError(
                f"node service {service} is not in "
                f"{NODE_SERVICE_ALLOWLIST_ENV}")
        upid = self._call(
            "PUT",
            f"/api2/json/nodes/{self._node}/services/{service}/{action}")
        if isinstance(upid, str) and upid.startswith("UPID:"):
            self._wait_for_task(upid)
        return {"service": service, "action": action, "ok": True}

    def pool_remove(self, pool: str, vmid: int) -> dict[str, Any]:
        value = int(vmid)
        self._require_not_protected(value)
        if not POOL_RE.match(pool):
            raise ValueError("invalid pool name")
        self._call("PUT", f"/api2/json/pool/{pool}", form={"vms": f"-{value}"})
        return {"pool": pool, "vmid": value, "action": "pool_remove", "ok": True}


# PVE host-boot startup directive: order=<n>[,up=<s>][,down=<s>].
STARTUP_RE = re.compile(
    r"^((order=\d{1,3})(,up=\d{1,3})?(,down=\d{1,3})?"
    r"|(up=\d{1,3})(,down=\d{1,3})?|(down=\d{1,3}))$")

QEMU_CONFIG_KEYS = {
    "cores": NUM_RE, "memory": NUM_RE, "onboot": FLAG_RE, "startup": STARTUP_RE,
    "tags": TAGS_RE, "boot": BOOT_RE,
    "description": DESCRIPTION_RE, "ide2": CLOUDINIT_RE,
    "scsi0": DISK_REF_RE, "scsi1": BY_ID_DISK_RE,
    "scsi2": DISK_SPEC_RE, "scsi3": DISK_SPEC_RE,
    "ipconfig0": IPCONFIG_RE, "ipconfig1": IPCONFIG_RE,
    "ciuser": re.compile(r"^[a-z_][a-z0-9_-]{0,31}$"),
    "sshkeys": PUBKEY_RE, "name": NAME_RE,
    "net0": re.compile(r"^virtio,bridge=vmbr\d(,tag=\d{1,4})?$"),
}
# Additional NIC slots share net0's strict bridge/tag grammar (ADR 0005).
for _slot in range(1, 8):
    QEMU_CONFIG_KEYS[f"net{_slot}"] = QEMU_CONFIG_KEYS["net0"]
del _slot

LXC_CONFIG_KEYS = {
    "cores": NUM_RE, "memory": NUM_RE, "onboot": FLAG_RE, "startup": STARTUP_RE,
    "tags": TAGS_RE, "hostname": NAME_RE,
    "net0": re.compile(r"^name=eth[0-3],bridge=vmbr\d(,ip=dhcp)?$"),
    "description": DESCRIPTION_RE,
}