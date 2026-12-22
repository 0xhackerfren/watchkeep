"""Proxmox backup-only executor.

Holds a write-capable token (separate from the read-only observer token), so the
MCP server must never import this module. Implements only the backup and
verify_backup steps of the change_control Backend protocol. apply, verify and
restore are not implemented, so execute() cannot push a change through this
backend. Backups must go to network-type storage (NFS, CIFS or SMB), never a local
datastore. The current target is a Samba container on the same Proxmox host, an
operator-accepted limit recorded in ADR 0002. It does not protect against host failure.
"""
from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPSHandler, ProxyHandler, Request, build_opener

from watchkeep.change_control import Change, ChangeError, _journal
from watchkeep.proxmox_readonly import (
    MAX_RESPONSE_BYTES, UnsafeConfiguration, _NoRedirect, tls_context,
)

# Fixed allowlist. Adding a VM is a deliberate, reviewed code change.
BACKUP_VMIDS = frozenset({100, 110})
# Local datastores cannot serve as off-host recovery copies.
LOCAL_STORAGE_NAMES = frozenset({"local", "local-lvm"})
NETWORK_STORAGE_TYPES = frozenset({"nfs", "cifs", "smb"})
NODE_RE = re.compile(r"^[a-z0-9-]{1,64}$")
STORAGE_RE = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")
UPID_RE = re.compile(
    r"^UPID:[a-z0-9-]{1,64}:[0-9A-F]{1,16}:[0-9A-F]{1,16}:[0-9A-F]{1,16}:vzdump:\d{1,4}:[a-z0-9@._-]{1,128}:$",
    re.IGNORECASE,
)
MAX_CONTENT_ITEMS = 500


class BackupFailed(ChangeError):
    """A backup did not finish or could not be verified. No change is applied."""


class ProxmoxBackupExecutor:
    def __init__(
        self,
        endpoint: str,
        token: str,
        node: str,
        storage: str,
        ca_file: str | None = None,
        transport: Callable[..., dict[str, Any]] | None = None,
        sleep: Callable[[float], None] = time.sleep,
        poll_limit: int = 120,
        poll_seconds: float = 5.0,
    ) -> None:
        parsed = urlsplit(endpoint)
        if (parsed.scheme != "https" or not parsed.hostname or
                parsed.username is not None or parsed.password is not None or
                parsed.query or parsed.fragment or parsed.path not in ("", "/")):
            raise UnsafeConfiguration("Proxmox endpoint must be a trusted HTTPS origin")
        if not token or "=" not in token:
            raise UnsafeConfiguration("Explicit PVE API token required")
        if not NODE_RE.match(node):
            raise UnsafeConfiguration("Invalid Proxmox node name")
        if not STORAGE_RE.match(storage) or storage in LOCAL_STORAGE_NAMES:
            raise UnsafeConfiguration("Backup storage must be a named network storage, not a local datastore")
        self.endpoint = endpoint.rstrip("/")
        self._token = token
        self._node = node
        self._storage = storage
        self._ca_file = ca_file
        self._transport = transport or self._default_transport
        self._sleep = sleep
        self._poll_limit = poll_limit
        self._poll_seconds = poll_seconds
        self._storage_checked = False

    @classmethod
    def from_env(cls) -> "ProxmoxBackupExecutor":
        return cls(
            os.environ.get("WATCHKEEP_PROXMOX_ENDPOINT", ""),
            os.environ.get("WATCHKEEP_EXEC_PROXMOX_TOKEN", ""),
            os.environ.get("WATCHKEEP_PROXMOX_NODE", "proxmox"),
            os.environ.get("WATCHKEEP_PROXMOX_BACKUP_STORAGE", ""),
            os.environ.get("WATCHKEEP_PROXMOX_CA_FILE") or None,
        )

    # --- transport -------------------------------------------------------

    def _default_transport(self, method: str, path: str,
                           query: dict[str, Any] | None, form: dict[str, Any] | None) -> dict[str, Any]:
        url = self.endpoint + path
        if query:
            url += "?" + urlencode(query)
        headers = {"Authorization": "PVEAPIToken=" + self._token, "Accept": "application/json"}
        data = None
        if form is not None:
            data = urlencode(form).encode("utf-8")
            headers["Content-Type"] = "application/x-www-form-urlencoded"
        request = Request(url, data=data, headers=headers, method=method)
        opener = build_opener(ProxyHandler({}), HTTPSHandler(context=tls_context(self._ca_file)),
                              _NoRedirect())
        with opener.open(request, timeout=10) as response:
            payload = response.read(MAX_RESPONSE_BYTES + 1)
        if len(payload) > MAX_RESPONSE_BYTES:
            raise ValueError("API response exceeds fixed limit")
        body = json.loads(payload)
        if not isinstance(body, dict):
            raise ValueError("Unexpected API response")
        return body

    def _call(self, method: str, path: str, query: dict[str, Any] | None = None,
              form: dict[str, Any] | None = None) -> Any:
        # Only fixed routes built from validated components reach the transport.
        if method not in ("GET", "POST"):
            raise UnsafeConfiguration("Forbidden HTTP method")
        if not path.startswith("/api2/json/"):
            raise UnsafeConfiguration("Forbidden API path")
        body = self._transport(method, path, query, form)
        if "data" not in body:
            raise ValueError("Missing data in API response")
        return body["data"]

    # --- backup-only operations -------------------------------------------

    def _assert_network_storage(self) -> None:
        if self._storage_checked:
            return
        data = self._call("GET", f"/api2/json/storage/{self._storage}")
        if not isinstance(data, dict) or data.get("type") not in NETWORK_STORAGE_TYPES:
            raise UnsafeConfiguration("Backup storage must be network storage (off-host)")
        self._storage_checked = True

    def _content_backups(self, vmid: int) -> list[dict[str, Any]]:
        items = self._call("GET", f"/api2/json/nodes/{self._node}/storage/{self._storage}/content",
                           query={"content": "backup", "vmid": vmid})
        if not isinstance(items, list) or len(items) > MAX_CONTENT_ITEMS:
            raise ValueError("Unexpected backup listing")
        prefix = f"{self._storage}:backup/vzdump-qemu-{vmid}-"
        return [i for i in items if isinstance(i, dict) and str(i.get("volid", "")).startswith(prefix)]

    def _wait_for_task(self, upid: str) -> None:
        path = f"/api2/json/nodes/{self._node}/tasks/{upid}/status"
        for _ in range(self._poll_limit):
            status = self._call("GET", path)
            if isinstance(status, dict) and status.get("status") == "stopped":
                if status.get("exitstatus") != "OK":
                    raise BackupFailed("Backup task did not finish OK")
                return
            self._sleep(self._poll_seconds)
        raise BackupFailed("Backup task did not finish within the poll limit")

    def backup(self, target: str) -> str:
        """Create a snapshot-mode vzdump backup for proxmox:vm:<vmid>. Returns the new volid."""
        parts = target.split(":")
        if len(parts) != 3 or parts[0] != "proxmox" or parts[1] != "vm" or not parts[2].isdigit():
            raise UnsafeConfiguration("Backup target must look like proxmox:vm:<vmid>")
        vmid = int(parts[2])
        if vmid not in BACKUP_VMIDS:
            raise UnsafeConfiguration("VM is not on the backup allowlist")
        self._assert_network_storage()
        before = {str(i["volid"]) for i in self._content_backups(vmid)}
        upid = self._call("POST", f"/api2/json/nodes/{self._node}/vzdump",
                          form={"vmid": vmid, "storage": self._storage, "mode": "snapshot", "compress": "zstd"})
        if not isinstance(upid, str) or not UPID_RE.match(upid):
            raise BackupFailed("Unexpected backup task id")
        self._wait_for_task(upid)
        new = {str(i["volid"]) for i in self._content_backups(vmid)} - before
        if len(new) != 1:
            raise BackupFailed("Expected exactly one new backup volume")
        return next(iter(new))

    def verify_backup(self, backup_id: str) -> bool:
        """True only if the volume is listed on the backup storage with a positive size. Fails closed."""
        try:
            match = re.match(rf"^{re.escape(self._storage)}:backup/vzdump-qemu-(\d+)-", backup_id)
            if not match:
                return False
            vmid = int(match.group(1))
            for item in self._content_backups(vmid):
                if item.get("volid") == backup_id:
                    size = item.get("size")
                    return isinstance(size, int) and size > 0
            return False
        except Exception:
            return False

    def apply(self, change: Change) -> None:
        raise NotImplementedError("Backup-only executor: apply is not implemented")

    def verify(self, change: Change) -> bool:
        raise NotImplementedError("Backup-only executor: verify is not implemented")

    def restore(self, backup_id: str) -> None:
        raise NotImplementedError("Backup-only executor: restore is not implemented")


def run_baseline(backend: ProxmoxBackupExecutor, vmids: list[int], journal: Path, day: str) -> dict[str, str]:
    """Back up each VM, verify it, and journal every step. Stops at the first failure."""
    results: dict[str, str] = {}
    for vmid in vmids:
        target = f"proxmox:vm:{vmid}"
        change = Change(change_id=f"baseline-backup-{vmid}-{day}", target=target,
                        action="backup", diff="baseline backup only")
        _journal(journal, "backup_started", change)
        try:
            backup_id = backend.backup(target)
        except Exception as exc:
            _journal(journal, "aborted_backup_failed", change, error_class=type(exc).__name__)
            raise BackupFailed(f"Baseline backup failed for VM {vmid}; see journal") from exc
        if not backend.verify_backup(backup_id):
            _journal(journal, "aborted_backup_unverified", change, backup_id=backup_id)
            raise BackupFailed(f"Backup for VM {vmid} could not be verified; stopping")
        _journal(journal, "backup_verified", change, backup_id=backup_id)
        results[str(vmid)] = backup_id
    return results
