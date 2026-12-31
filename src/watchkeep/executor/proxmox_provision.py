"""Proxmox provisioning executor: deterministic recipes for guests and templates.

Holds the write-capable identity (the scoped provisioning token), so the MCP
server must never import this module. Implements the change_control Backend
protocol for creation-only service-tier changes:

- LXC create: POST /nodes/{node}/lxc with exactly the recipe parameters.
- VM create: clone a cloud-init template with the recipe's shape.
- Template build: download a pinned cloud image (checksum-verified), upload it
  as import content, create the template VM from it.
- Lifecycle and destroy for both qemu and lxc guests.

Every parameter comes from a strict key: value diff format; unknown keys are
refused. All values are validated against fixed regexes before any API call.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import time
from pathlib import Path
from typing import Any, Callable
from urllib.parse import quote, urlencode
from urllib.request import HTTPSHandler, ProxyHandler, Request, build_opener

from watchkeep.change_control import Change, ChangeError
from watchkeep.proxmox_readonly import MAX_RESPONSE_BYTES, UnsafeConfiguration, _NoRedirect, tls_context

UPID_RE = re.compile(
    r"^UPID:[a-z0-9-]{1,64}:[0-9A-F]{1,16}:[0-9A-F]{1,16}:[0-9A-F]{1,16}:[a-z]+:\d{0,9}:[a-z0-9@._!-]{1,128}:$",
    re.IGNORECASE,
)
VMID_RE = re.compile(r"^\d{2,9}$")
NAME_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9-.]{0,62}$")
NODE_RE = re.compile(r"^[a-z0-9-]{1,64}$")
STORAGE_RE = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")
TEMPLATE_RE = re.compile(r"^[A-Za-z0-9_.-]+:vztmpl/[A-Za-z0-9_.-]{1,128}$")
BRIDGE_RE = re.compile(r"^vmbr\d{1,3}$")
NUM_RE = re.compile(r"^\d{1,5}$")

# The recipe schema: exact keys, fixed types. Anything else is refused.
RECIPE_KEYS = {
    "vmid": VMID_RE,
    "hostname": NAME_RE,
    "cores": NUM_RE,
    "memory_mb": NUM_RE,
    "disk_gb": NUM_RE,
    "bridge": BRIDGE_RE,
    "vlan_id": NUM_RE,
    "ostemplate": TEMPLATE_RE,
    "storage": STORAGE_RE,
}
# Optional keys; present only when they carry a value.
RECIPE_OPTIONAL_KEYS = {
    # Resource pool the created guest joins at birth. Pool-scoped ACLs are the
    # stable grant mechanism: they persist across guest rebuilds, so guest
    # permissions never need a human step.
    "pool": re.compile(r"^[A-Za-z0-9_.-]{1,64}$"),
    # One OpenSSH public key line (ed25519 or RSA) baked into the guest's
    # authorized_keys at creation. The PRIVATE half never leaves secrets/.
    "ssh_public_key": re.compile(r"^(ssh-(ed25519|rsa)|ecdsa-sha2-nistp\d{3}) [A-Za-z0-9+/=]+ [^\s]{1,64}$"),
    # Separate data disk for NAS-style guests; never the boot disk.
    "data_disk_gb": NUM_RE,
}
# Creation is unprivileged, stopped and protected. Always. Not configurable.
CREATE_FIXED = "unprivileged=1,protection=1,start=0"

# VM recipes clone from a cloud-init template; these keys are VM-specific.
VM_RECIPE_KEYS = {
    "vmid": VMID_RE,
    "name": NAME_RE,
    "cores": NUM_RE,
    "memory_mb": NUM_RE,
    "template_id": VMID_RE,
    "bridge": BRIDGE_RE,
    "vlan_id": NUM_RE,
    "os_disk_gb": NUM_RE,
    "storage": STORAGE_RE,
}
VM_RECIPE_OPTIONAL_KEYS = dict(RECIPE_OPTIONAL_KEYS)

# Template-build recipes: download a pinned, checksum-verified cloud image,
# upload it as import content, create the template VM from it. The image URL
# is host-locked to cloud.debian.org: the recipe must never fetch from a
# model-chosen origin.
IMAGE_URL_RE = re.compile(
    r"^https://cloud\.debian\.org/images/cloud/[a-z0-9-]+/[a-z0-9-]+/"
    r"debian-12-generic-amd64\.qcow2$")
BIGNUM_RE = re.compile(r"^\d{1,12}$")
SHA512_RE = re.compile(r"^[0-9a-f]{128}$")

TEMPLATE_RECIPE_KEYS = {
    "vmid": VMID_RE,
    "name": NAME_RE,
    "cores": NUM_RE,
    "memory_mb": NUM_RE,
    "bridge": BRIDGE_RE,
    "storage": STORAGE_RE,
    "image_url": IMAGE_URL_RE,
    "image_sha512": SHA512_RE,
    "image_bytes": BIGNUM_RE,
}
TEMPLATE_RECIPE_OPTIONAL_KEYS = {
    # Pool membership at birth: the pool-scoped ACL is what covers a brand-new
    # VMID's VM.Allocate check.
    "pool": re.compile(r"^[A-Za-z0-9_.-]{1,64}$"),
    # The dir storage that accepts import-content uploads (file-backed).
    # The template's DISK lands on the `storage` target, which may be lvmthin:
    # block storages accept no file uploads, so the two are distinct.
    "import_storage": re.compile(r"^[A-Za-z0-9_.-]{1,64}$"),
}


def parse_template_recipe(diff: str) -> dict[str, str]:
    """Parse the strict template-build recipe; pool is the only optional key."""
    recipe: dict[str, str] = {}
    for lineno, raw in enumerate(diff.splitlines(), start=1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if ":" not in line:
            raise ProvisionRefused(f"recipe line {lineno} is not key: value")
        key, _, value = line.partition(":")
        key = key.strip()
        value = value.strip()
        if key in TEMPLATE_RECIPE_KEYS:
            if not TEMPLATE_RECIPE_KEYS[key].match(value):
                raise ProvisionRefused(f"recipe line {lineno} value for {key} is invalid")
        elif key in TEMPLATE_RECIPE_OPTIONAL_KEYS:
            if not TEMPLATE_RECIPE_OPTIONAL_KEYS[key].match(value):
                raise ProvisionRefused(f"recipe line {lineno} value for {key} is invalid")
        else:
            raise ProvisionRefused(f"recipe line {lineno} uses unknown key {key}")
        if key in recipe:
            raise ProvisionRefused(f"recipe line {lineno} repeats key {key}")
        recipe[key] = value
    missing = set(TEMPLATE_RECIPE_KEYS) - set(recipe)
    if missing:
        raise ProvisionRefused(f"recipe is missing keys: {sorted(missing)}")
    return recipe


# Configure recipes: a modifying change over a strict key allowlist. Each key
# carries its value grammar; anything else is refused. The two lxc.* entries
# are the TUN-device passthrough for the Tailscale CT, with fixed values.
PUBKEY_RE = re.compile(r"^ssh-(ed25519|rsa) [A-Za-z0-9+/=]+ [A-Za-z0-9-]{1,64}$")
CONFIGURE_KEYS = {
    # Shape drift from the fleet manifest: cores stays native, memory_mb is
    # mapped to PVE's "memory" config key on apply, verify and restore.
    "cores": NUM_RE,
    "memory_mb": NUM_RE,
    "ipconfig0": re.compile(r"^ip=\d{1,3}(\.\d{1,3}){3}/\d{1,2}(,gw=\d{1,3}(\.\d{1,3}){3})?$"),
    "ipconfig1": re.compile(r"^ip=\d{1,3}(\.\d{1,3}){3}/\d{1,2}(,gw=\d{1,3}(\.\d{1,3}){3})?$"),
    "onboot": re.compile(r"^[01]$"),
    # Host-boot startup directive: order=<n>[,up=<s>][,down=<s>].
    "startup": re.compile(
        r"^((order=\d{1,3})(,up=\d{1,3})?(,down=\d{1,3})?"
        r"|(up=\d{1,3})(,down=\d{1,3})?|(down=\d{1,3}))$"),
    "tags": re.compile(r"^[A-Za-z0-9,;=_-]{0,120}$"),
    "ciuser": re.compile(r"^[a-z_][a-z0-9_-]{0,31}$"),
    # PVE stores sshkeys url-encoded; the executor encodes on apply.
    "sshkeys": PUBKEY_RE,
    # Device passthrough: the Tailscale CT's /dev/net/tun.
    "dev0": re.compile(r"^/dev/net/tun$"),
    # QEMU disk slots: <storage>:<size_gb> creates a new thin volume and
    # attaches it; <storage>:vm-<id>-disk-<n> attaches an existing volume.
    # Rollback deletes the config key (detach); the volume is preserved.
    "scsi2": re.compile(r"^[A-Za-z0-9_.-]+:(vm-\d+-disk-\d+|\d{1,6})(,discard=on)?$"),
    "scsi3": re.compile(r"^[A-Za-z0-9_.-]+:(vm-\d+-disk-\d+|\d{1,6})(,discard=on)?$"),
}
DISK_SPEC_KEYS = ("scsi2", "scsi3")
# QEMU NIC slots net0..net7, strict bridge/tag grammar. PVE reports
# virtio=<mac>,bridge=<name>(,tag=<n>); verification matches those parts.
NET_SPEC_RE = re.compile(r"^virtio,bridge=vmbr\d{1,3}(,tag=\d{1,4})?$")
NET_KEYS = tuple(f"net{i}" for i in range(8))
for _net_key in NET_KEYS:
    CONFIGURE_KEYS[_net_key] = NET_SPEC_RE
del _net_key


def parse_configure_recipe(diff: str) -> dict[str, str]:
    """Parse the strict configure recipe (modifying change)."""
    recipe: dict[str, str] = {}
    for lineno, raw in enumerate(diff.splitlines(), start=1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if ":" not in line:
            raise ProvisionRefused(f"recipe line {lineno} is not key: value")
        key, _, value = line.partition(":")
        key = key.strip()
        value = value.strip()
        if key in CONFIGURE_KEYS:
            if not CONFIGURE_KEYS[key].match(value):
                raise ProvisionRefused(f"recipe line {lineno} value for {key} is invalid")
        else:
            raise ProvisionRefused(f"recipe line {lineno} uses unknown key {key}")
        if key in recipe:
            raise ProvisionRefused(f"recipe line {lineno} repeats key {key}")
        recipe[key] = value
    if not recipe:
        raise ProvisionRefused("configure recipe is empty")
    return recipe


def parse_vm_recipe(diff: str) -> dict[str, str]:
    """Parse the strict VM recipe: same discipline as parse_recipe."""
    recipe: dict[str, str] = {}
    for lineno, raw in enumerate(diff.splitlines(), start=1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if ":" not in line:
            raise ProvisionRefused(f"recipe line {lineno} is not key: value")
        key, _, value = line.partition(":")
        key = key.strip()
        value = value.strip()
        if key in VM_RECIPE_KEYS:
            if not VM_RECIPE_KEYS[key].match(value):
                raise ProvisionRefused(f"recipe line {lineno} value for {key} is invalid")
        elif key in VM_RECIPE_OPTIONAL_KEYS:
            if not VM_RECIPE_OPTIONAL_KEYS[key].match(value):
                raise ProvisionRefused(f"recipe line {lineno} value for {key} is invalid")
        else:
            raise ProvisionRefused(f"recipe line {lineno} uses unknown key {key}")
        if key in recipe:
            raise ProvisionRefused(f"recipe line {lineno} repeats key {key}")
        recipe[key] = value
    missing = set(VM_RECIPE_KEYS) - set(recipe)
    if missing:
        raise ProvisionRefused(f"recipe is missing keys: {sorted(missing)}")
    return recipe


class ProvisionRefused(ChangeError):
    """The recipe was refused before or during creation."""


def parse_recipe(diff: str) -> dict[str, str]:
    """Parse the strict key: value recipe text. Unknown or malformed keys fail."""
    recipe: dict[str, str] = {}
    for lineno, raw in enumerate(diff.splitlines(), start=1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if ":" not in line:
            raise ProvisionRefused(f"recipe line {lineno} is not key: value")
        key, _, value = line.partition(":")
        key = key.strip()
        value = value.strip()
        if key in RECIPE_KEYS:
            if not RECIPE_KEYS[key].match(value):
                raise ProvisionRefused(f"recipe line {lineno} value for {key} is invalid")
        elif key in RECIPE_OPTIONAL_KEYS:
            if not RECIPE_OPTIONAL_KEYS[key].match(value):
                raise ProvisionRefused(f"recipe line {lineno} value for {key} is invalid")
        else:
            raise ProvisionRefused(f"recipe line {lineno} uses unknown key {key}")
        if key in recipe:
            raise ProvisionRefused(f"recipe line {lineno} repeats key {key}")
        recipe[key] = value
    missing = set(RECIPE_KEYS) - set(recipe)
    if missing:
        raise ProvisionRefused(f"recipe is missing keys: {sorted(missing)}")
    return recipe


class ProxmoxProvisionExecutor:
    """change_control Backend for creation-only LXC provisioning."""

    def __init__(
        self,
        endpoint: str,
        token: str,
        node: str,
        ca_file: str | None = None,
        transport: Callable[..., dict[str, Any]] | None = None,
        sleep: Callable[[float], None] = time.sleep,
        poll_limit: int = 120,
        poll_seconds: float = 2.0,
        downloader: Callable[[str, str, int, Path], Path] | None = None,
        uploader: Callable[[str, str, Path], str] | None = None,
    ) -> None:
        parsed = _split_origin(endpoint)
        if (parsed.scheme != "https" or not parsed.hostname or
                parsed.username is not None or parsed.password is not None or
                parsed.query or parsed.fragment or parsed.path not in ("", "/")):
            raise UnsafeConfiguration("Proxmox endpoint must be a trusted HTTPS origin")
        if not token or "=" not in token:
            raise UnsafeConfiguration("Explicit PVE API token required")
        if not NODE_RE.match(node):
            raise UnsafeConfiguration("Invalid Proxmox node name")
        self.endpoint = endpoint.rstrip("/")
        self._token = token
        self._node = node
        self._ca_file = ca_file
        self._transport = transport or self._default_transport
        self._sleep = sleep
        self._last_base = "lxc"
        self._downloader = downloader
        self._uploader = uploader
        self._poll_limit = poll_limit
        self._poll_seconds = poll_seconds

    @classmethod
    def from_env(cls) -> "ProxmoxProvisionExecutor":
        import os
        return cls(
            os.environ.get("WATCHKEEP_PROXMOX_ENDPOINT", ""),
            os.environ.get("PROXMOX_VE_API_TOKEN", ""),
            os.environ.get("WATCHKEEP_PROXMOX_NODE", "proxmox"),
            os.environ.get("WATCHKEEP_PROXMOX_CA_FILE") or None,
        )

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
        with opener.open(request, timeout=15) as response:
            payload = response.read(MAX_RESPONSE_BYTES + 1)
        if len(payload) > MAX_RESPONSE_BYTES:
            raise ValueError("API response exceeds fixed limit")
        body = json.loads(payload)
        if not isinstance(body, dict):
            raise ValueError("Unexpected API response")
        return body

    def _call(self, method: str, path: str, query: dict[str, Any] | None = None,
              form: dict[str, Any] | None = None) -> Any:
        if method not in ("GET", "POST", "PUT", "DELETE"):
            raise UnsafeConfiguration("Forbidden HTTP method")
        if not path.startswith("/api2/json/"):
            raise UnsafeConfiguration("Forbidden API path")
        body = self._transport(method, path, query, form)
        if "data" not in body:
            raise ValueError("Missing data in API response")
        return body["data"]

    # --- Backend protocol --------------------------------------------------

    def backup(self, change: Change) -> str:
        """Pre-state by action: creation requires absence; configure saves the
        full live config to a private file; lifecycle records existence."""
        vmid = _vmid_of(change.target)
        if change.action == "configure":
            if not self._guest_exists(vmid):
                raise ProvisionRefused(f"guest {vmid} does not exist; cannot configure")
            base = _base_of(change.target)
            config = self._call("GET", f"/api2/json/nodes/{self._node}/{base}/{vmid}/config")
            if not isinstance(config, dict):
                raise ProvisionRefused(f"guest {vmid} config unreadable; cannot configure")
            digest = hashlib.sha256(json.dumps(config, sort_keys=True).encode()).hexdigest()[:12]
            backup_dir = self._config_backup_dir()
            backup_dir.mkdir(parents=True, exist_ok=True)
            path = backup_dir / f"config-{vmid}-{digest}.json"
            path.write_text(json.dumps(config, sort_keys=True), encoding="utf-8")
            os.chmod(path, 0o600)
            return f"config-prestate:{vmid}:{digest}"
        if self._guest_exists(vmid):
            return f"prestate-exists:{vmid}"
        return f"prestate-absent:{vmid}"

    def _config_backup_dir(self) -> Path:
        override = os.environ.get("WATCHKEEP_CONFIG_BACKUP_DIR", "")
        base = Path(override) if override else Path.home() / ".watchkeep" / "config-backups"
        return base

    def verify_backup(self, backup_id: str) -> bool:
        if backup_id.startswith("config-prestate:"):
            parts = backup_id.split(":")
            vmid, digest = parts[1], parts[2]
            path = self._config_backup_dir() / f"config-{vmid}-{digest}.json"
            if not path.is_file():
                return False
            try:
                json.loads(path.read_text(encoding="utf-8"))
                return True
            except ValueError:
                return False
        return backup_id.startswith(("prestate-absent:", "prestate-exists:"))

    def _apply_lifecycle(self, change: Change) -> None:
        vmid = _vmid_of(change.target)
        base = _base_of(change.target)
        if not self._guest_exists(vmid):
            raise ProvisionRefused(f"guest {vmid} does not exist; cannot {change.action}")
        action = "start" if change.action == "start" else "stop"
        try:
            upid = self._call("POST", f"/api2/json/nodes/{self._node}/{base}/{vmid}/status/{action}")
        except Exception as exc:
            from urllib.error import HTTPError
            # Idempotent lifecycle: a 500 saying the guest is already in the
            # requested state ("already running" for start, "not running" for
            # stop) is success, not failure. PVE 7 puts the message in the
            # HTTP reason phrase; read both that and any response body.
            if isinstance(exc, HTTPError) and exc.code == 500:
                parts = [str(getattr(exc, "reason", "") or getattr(exc, "msg", "") or "")]
                try:
                    parts.append(str(exc.read() or ""))
                except Exception:
                    pass
                text = " ".join(parts)
                if "already" in text or (action == "stop" and "not running" in text):
                    return
            raise
        if not isinstance(upid, str) or not UPID_RE.match(upid):
            raise ProvisionRefused("unexpected task id from lifecycle change")
        self._wait_for_task(upid)

    def _apply_destroy(self, change: Change) -> None:
        vmid = _vmid_of(change.target)
        base = _base_of(change.target)
        if not self._guest_exists(vmid):
            raise ProvisionRefused(f"guest {vmid} does not exist; cannot destroy")
        try:
            current = self._call("GET", f"/api2/json/nodes/{self._node}/{base}/{vmid}/status/current")
            if isinstance(current, dict) and current.get("status") == "running":
                stop_upid = self._call("POST", f"/api2/json/nodes/{self._node}/{base}/{vmid}/status/stop")
                if isinstance(stop_upid, str):
                    self._wait_for_task(stop_upid)
        except ProvisionRefused:
            raise
        except Exception:
            pass  # status quirks must not block the destroy; the DELETE enforces the rest
        self._unset_protection(vmid, base)
        upid = self._call("DELETE", f"/api2/json/nodes/{self._node}/{base}/{vmid}")
        if not isinstance(upid, str) or not UPID_RE.match(upid):
            raise ProvisionRefused("unexpected task id from destroy")
        self._wait_for_task(upid)

    def _unset_protection(self, vmid: int, base: str = "lxc") -> None:
        """A protected guest refuses destruction by design; lift the flag first."""
        self._call("PUT", f"/api2/json/nodes/{self._node}/{base}/{vmid}/config",
                   form={"protection": "0"})

    def _apply_vm_create(self, change: Change) -> None:
        """Clone a cloud-init template into a stopped, protected VM."""
        recipe = parse_vm_recipe(change.diff)
        vmid = int(recipe["vmid"])
        if _vmid_of(change.target) != vmid:
            raise ProvisionRefused("recipe vmid does not match the change target")
        if self._guest_exists(vmid):
            raise ProvisionRefused(f"guest {vmid} already exists; creation would collide")
        template_id = int(recipe["template_id"])
        template = self._template_exists(template_id)
        if not template:
            raise ProvisionRefused(f"template {template_id} not found; cannot clone")
        form: dict[str, Any] = {
            "newid": str(vmid),
            "name": recipe["name"],
            "full": "1",
            "storage": recipe["storage"],
        }
        if "pool" in recipe:
            form["pool"] = recipe["pool"]
        upid = self._call("POST",
                          f"/api2/json/nodes/{self._node}/qemu/{template_id}/clone", form=form)
        if not isinstance(upid, str) or not UPID_RE.match(upid):
            raise ProvisionRefused("unexpected task id from clone")
        self._wait_for_task(upid)

        config: dict[str, Any] = {
            "cores": recipe["cores"],
            "memory": recipe["memory_mb"],
            "net0": f"virtio,bridge={recipe['bridge']}" + (
                f",tag={recipe['vlan_id']}" if recipe["vlan_id"] != "0" else ""),
            "protection": "1",
            # Fleet convention: the agent's key lands on root via cloud-init.
            "ciuser": "root",
        }
        if "ssh_public_key" in recipe:
            config["sshkeys"] = quote(recipe["ssh_public_key"], safe="")
        if "data_disk_gb" in recipe:
            config["scsi1"] = f"{recipe['storage']}:{recipe['data_disk_gb']}"
        self._call("PUT", f"/api2/json/nodes/{self._node}/qemu/{vmid}/config", form=config)
        self._call("POST", f"/api2/json/nodes/{self._node}/qemu/{vmid}/resize",
                   query={"disk": "scsi0", "size": f"{recipe['os_disk_gb']}G"})

    def _template_exists(self, template_id: int) -> bool:
        entries = self._call("GET", "/api2/json/cluster/resources", query={"type": "vm"})
        if not isinstance(entries, list):
            raise ValueError("Unexpected guest listing")
        return any(isinstance(x, dict) and x.get("vmid") == template_id
                   and x.get("template") for x in entries)

    # --- template build: download, upload, create, flag --------------------

    DOWNLOAD_CHUNK = 1 << 20
    DOWNLOAD_TIMEOUT = 120

    def _download_image(self, url: str, expected_sha512: str, expected_bytes: int,
                        dest_dir: Path) -> Path:
        """Fetch the pinned image with streaming size and sha512 verification.

        A previously downloaded, checksum-matching file is reused so repeated
        flights stay byte-identical without re-downloading.
        """
        import hashlib
        import urllib.request as _ur

        dest_dir.mkdir(parents=True, exist_ok=True)
        dest = dest_dir / url.rsplit("/", 1)[-1]
        if dest.exists():
            digest = hashlib.sha512()
            with dest.open("rb") as fh:
                for chunk in iter(lambda: fh.read(self.DOWNLOAD_CHUNK), b""):
                    digest.update(chunk)
            if digest.hexdigest() == expected_sha512:
                return dest
            dest.unlink()
        digest = hashlib.sha512()
        written = 0
        request = _ur.Request(url, headers={"User-Agent": "watchkeep-executor/1.0"})
        with _ur.urlopen(request, timeout=self.DOWNLOAD_TIMEOUT) as response, \
                dest.open("wb") as fh:
            while True:
                chunk = response.read(self.DOWNLOAD_CHUNK)
                if not chunk:
                    break
                written += len(chunk)
                if written > expected_bytes:
                    dest.unlink(missing_ok=True)
                    raise ProvisionRefused("downloaded image exceeds the pinned size")
                digest.update(chunk)
                fh.write(chunk)
        if written != expected_bytes:
            dest.unlink(missing_ok=True)
            raise ProvisionRefused(f"downloaded image is {written} bytes; pinned {expected_bytes}")
        if digest.hexdigest() != expected_sha512:
            dest.unlink(missing_ok=True)
            raise ProvisionRefused("downloaded image does not match the pinned sha512")
        return dest

    def _upload_import(self, storage: str, filename: str, filepath: Path) -> str:
        """Multipart upload of the image as import content; returns the volid.

        PVE's upload endpoint takes the file AS the field named "filename";
        the target name comes from that part's filename attribute.
        """
        boundary = "watchkeep-executor-form-7f3d"
        body = bytearray()
        body += f"--{boundary}\r\n".encode()
        body += b'Content-Disposition: form-data; name="content"\r\n\r\nimport\r\n'
        body += f"--{boundary}\r\n".encode()
        body += (f'Content-Disposition: form-data; name="filename"; filename="{filename}"\r\n'
                 "Content-Type: application/octet-stream\r\n\r\n").encode()
        body += filepath.read_bytes()
        body += f"\r\n--{boundary}--\r\n".encode()
        headers = {"Authorization": "PVEAPIToken=" + self._token,
                   "Content-Type": f"multipart/form-data; boundary={boundary}"}
        request = Request(f"{self.endpoint}/api2/json/nodes/{self._node}/storage/{storage}/upload",
                          data=bytes(body), headers=headers, method="POST")
        opener = build_opener(ProxyHandler({}), HTTPSHandler(context=tls_context(self._ca_file)),
                              _NoRedirect())
        with opener.open(request, timeout=600) as response:
            payload = json.loads(response.read(MAX_RESPONSE_BYTES + 1))
        data = payload.get("data")
        if isinstance(data, dict) and data.get("upid"):
            self._wait_for_task(str(data["upid"]))
        volid = f"{storage}:import/{filename}"
        entries = self._call("GET", f"/api2/json/nodes/{self._node}/storage/{storage}/content",
                             query={"content": "import"})
        if not isinstance(entries, list) or not any(
                isinstance(x, dict) and x.get("volid") == volid for x in entries):
            raise ProvisionRefused("uploaded image volume not found after upload")
        return volid

    def _apply_template_build(self, change: Change) -> None:
        recipe = parse_template_recipe(change.diff)
        vmid = int(recipe["vmid"])
        if _vmid_of(change.target) != vmid:
            raise ProvisionRefused("recipe vmid does not match the change target")
        if self._guest_exists(vmid):
            raise ProvisionRefused(f"guest {vmid} already exists; creation would collide")
        import tempfile

        dest_dir = Path(os.environ.get("WATCHKEEP_IMAGE_CACHE_DIR",
                                       Path(tempfile.gettempdir()) / "watchkeep-images"))
        if self._downloader is not None:
            image_path = self._downloader(recipe["image_url"], recipe["image_sha512"],
                                          int(recipe["image_bytes"]), dest_dir)
        else:
            image_path = self._download_image(recipe["image_url"], recipe["image_sha512"],
                                              int(recipe["image_bytes"]), dest_dir)
        filename = image_path.name
        import_storage = recipe.get("import_storage", "local")
        if self._uploader is not None:
            volid = self._uploader(import_storage, filename, image_path)
        else:
            volid = self._upload_import(import_storage, filename, image_path)
        form: dict[str, Any] = {
            "vmid": str(vmid),
            "name": recipe["name"],
            "cores": recipe["cores"],
            "memory": recipe["memory_mb"],
            "storage": recipe["storage"],
            "import-from": volid,
            "agent": "1",
            "serial0": "socket",
            "vga": "serial",
            "net0": f"virtio,bridge={recipe['bridge']}",
            "scsihw": "virtio-scsi-pci",
        }
        if "pool" in recipe:
            form["pool"] = recipe["pool"]
        upid = self._call("POST", f"/api2/json/nodes/{self._node}/qemu", form=form)
        if not isinstance(upid, str) or not UPID_RE.match(upid):
            raise ProvisionRefused("unexpected task id from template create")
        self._wait_for_task(upid)
        self._call("PUT", f"/api2/json/nodes/{self._node}/qemu/{vmid}/config",
                   form={"ide2": f"{recipe['storage']}:cloudinit",
                         "boot": "order=scsi0",
                         "template": "1"})

    def apply(self, change: Change) -> None:
        self._last_base = _base_of(change.target)
        if change.action in ("start", "stop"):
            self._apply_lifecycle(change)
            return
        if change.action == "destroy":
            self._apply_destroy(change)
            return
        if change.action == "configure":
            self._apply_configure(change)
            return
        if change.action != "create":
            raise ProvisionRefused("executor supports create, start, stop, destroy and configure only")
        if _base_of(change.target) == "qemu":
            diff_keys = {line.partition(":")[0].strip()
                         for line in change.diff.splitlines()
                         if line.strip() and not line.strip().startswith("#")}
            if "image_url" in diff_keys:
                self._apply_template_build(change)
            else:
                self._apply_vm_create(change)
            return
        recipe = parse_recipe(change.diff)
        vmid = recipe["vmid"]
        if _vmid_of(change.target) != int(vmid):
            raise ProvisionRefused("recipe vmid does not match the change target")
        if self._guest_exists(int(vmid)):
            raise ProvisionRefused(f"guest {vmid} already exists; creation would collide")
        form = {
            "vmid": vmid,
            "hostname": recipe["hostname"],
            "cores": recipe["cores"],
            "memory": recipe["memory_mb"],
            "rootfs": f"{recipe['storage']}:{recipe['disk_gb']}",
            "net0": f"name=eth0,bridge={recipe['bridge']},firewall=1,ip=dhcp" + (
                f",tag={recipe['vlan_id']}" if recipe["vlan_id"] != "0" else ""),
            "ostemplate": recipe["ostemplate"],
            "unprivileged": "1",
            "protection": "1",
        }
        # NOTE: the "start" parameter is deliberately ABSENT: this PVE build
        # treats any value (including "0") as true, so its presence would
        # auto-start the guest. Absence is the only reliable false.
        if "ssh_public_key" in recipe:
            form["ssh-public-keys"] = recipe["ssh_public_key"]
        if "pool" in recipe:
            form["pool"] = recipe["pool"]
        upid = self._call("POST", f"/api2/json/nodes/{self._node}/lxc", form=form)
        if not isinstance(upid, str) or not UPID_RE.match(upid):
            raise ProvisionRefused("unexpected task id from creation")
        self._wait_for_task(upid)

    def _apply_configure(self, change: Change) -> None:
        """Modifying change: strict keys, saved prestate, self-verifying rollback."""
        vmid = _vmid_of(change.target)
        base = _base_of(change.target)
        if not self._guest_exists(vmid):
            raise ProvisionRefused(f"guest {vmid} does not exist; cannot configure")
        recipe = parse_configure_recipe(change.diff)
        if base != "qemu" and any(
                k in DISK_SPEC_KEYS or k in NET_KEYS for k in recipe):
            raise ProvisionRefused("disk and NIC specs apply to qemu guests only")
        form = dict(recipe)
        # The recipe grammar uses memory_mb (fleet convention); PVE stores the
        # value under the "memory" config key.
        if "memory_mb" in form:
            form["memory"] = form.pop("memory_mb")
        if "sshkeys" in form:
            # PVE's cloud-init sshkeys parameter is url-encoded by the client.
            form["sshkeys"] = quote(form["sshkeys"], safe="")
        # Raw LXC keys (lxc.*) nest under the "lxc" parameter for CT targets.
        raw_lxc = {key: form.pop(key) for key in list(form) if key.startswith("lxc.")}
        if raw_lxc and base == "lxc":
            form["lxc"] = json.dumps(
                [{"key": key, "value": value} for key, value in raw_lxc.items()])
        self._call("PUT", f"/api2/json/nodes/{self._node}/{base}/{vmid}/config",
                   form=form)

    def verify(self, change: Change) -> bool:
        if change.action == "configure":
            vmid = _vmid_of(change.target)
            base = _base_of(change.target)
            try:
                config = self._call("GET", f"/api2/json/nodes/{self._node}/{base}/{vmid}/config")
            except Exception:
                return False
            if not isinstance(config, dict):
                return False
            recipe = parse_configure_recipe(change.diff)
            # Raw LXC keys come back nested in the config's "lxc" field.
            raw_lxc = config.get("lxc")
            lxc_map = {}
            if isinstance(raw_lxc, list):
                for pair in raw_lxc:
                    if isinstance(pair, dict) and "key" in pair:
                        lxc_map[pair["key"]] = pair.get("value")
            elif isinstance(raw_lxc, dict):
                lxc_map = raw_lxc
            for key, value in recipe.items():
                if key.startswith("lxc."):
                    stored = lxc_map.get(key)
                    if stored != value and str(stored) != value:
                        return False
                    continue
                expected = quote(value, safe="") if key == "sshkeys" else value
                native = "memory" if key == "memory_mb" else key
                stored = config.get(native)
                if key == "tags":
                    got = set(re.split("[,;]", str(stored or "")))
                    want = set(re.split("[,;]", value))
                    if got != want:
                        return False
                    continue
                if key in DISK_SPEC_KEYS:
                    # PVE reports the created volume (storage:vm-<id>-disk-<n>,
                    # size=<gb>G), never the create spec from the recipe.
                    stored_s = str(stored or "")
                    if stored_s == value:
                        continue
                    spec = re.match(
                        r"^([A-Za-z0-9_.-]+):(vm-\d+-disk-\d+|\d{1,6})(,discard=on)?$",
                        value)
                    if not spec:
                        return False
                    storage_name, volume = spec.group(1), spec.group(2)
                    if volume.isdigit():
                        if not (stored_s.startswith(f"{storage_name}:")
                                and f"size={volume}G" in stored_s):
                            return False
                    elif not stored_s.startswith(f"{storage_name}:{volume}"):
                        return False
                    continue
                if key in NET_KEYS:
                    stored_s = str(stored or "")
                    if stored_s == value:
                        continue
                    spec = re.match(
                        r"^virtio,bridge=([A-Za-z0-9_.-]+)(,tag=(\d{1,4}))?$",
                        value)
                    if not spec:
                        return False
                    if f"bridge={spec.group(1)}" not in stored_s:
                        return False
                    if spec.group(3) and f"tag={spec.group(3)}" not in stored_s:
                        return False
                    continue
                if stored != expected and str(stored) != expected:
                    return False
            return True
        if change.action in ("start", "stop"):
            vmid = _vmid_of(change.target)
            base = _base_of(change.target)
            status = self._call("GET", f"/api2/json/nodes/{self._node}/{base}/{vmid}/status/current")
            want = "running" if change.action == "start" else "stopped"
            return isinstance(status, dict) and status.get("status") == want
        if change.action == "destroy":
            return not self._guest_exists(_vmid_of(change.target))
        vmid = _vmid_of(change.target)
        if not self._guest_exists(vmid):
            return False
        if _base_of(change.target) == "qemu":
            diff_keys = {line.partition(":")[0].strip()
                         for line in change.diff.splitlines()
                         if line.strip() and not line.strip().startswith("#")}
            if "image_url" in diff_keys:
                return self._verify_template_build(change, vmid)
            return self._verify_vm_create(change, vmid)
        try:
            config = self._call("GET", f"/api2/json/nodes/{self._node}/lxc/{vmid}/config")
        except Exception:
            return False
        if not isinstance(config, dict):
            return False
        recipe = parse_recipe(change.diff)
        checks = (
            config.get("hostname") == recipe["hostname"],
            config.get("cores") == int(recipe["cores"]),
            config.get("memory") == int(recipe["memory_mb"]),
            config.get("unprivileged") == 1,
            config.get("protection") == 1,
            str(config.get("rootfs", "")).startswith(f"{recipe['storage']}:"),
        )
        return all(checks)

    def _verify_vm_create(self, change: Change, vmid: int) -> bool:
        try:
            config = self._call("GET", f"/api2/json/nodes/{self._node}/qemu/{vmid}/config")
            status = self._call("GET", f"/api2/json/nodes/{self._node}/qemu/{vmid}/status/current")
        except Exception:
            return False
        if not isinstance(config, dict) or not isinstance(status, dict):
            return False
        recipe = parse_vm_recipe(change.diff)
        net0 = str(config.get("net0", ""))
        checks = (
            config.get("name") == recipe["name"],
            config.get("cores") == int(recipe["cores"]),
            config.get("memory") == int(recipe["memory_mb"]),
            config.get("protection") == 1,
            f"bridge={recipe['bridge']}" in net0,
            recipe["vlan_id"] == "0" or f"tag={recipe['vlan_id']}" in net0,
            status.get("status") == "stopped",
        )
        if "data_disk_gb" in recipe:
            checks = checks + (str(config.get("scsi1", "")).startswith(f"{recipe['storage']}:"),
                               f"size={recipe['data_disk_gb']}G" in str(config.get("scsi1", "")))
        return all(checks)

    def _verify_template_build(self, change: Change, vmid: int) -> bool:
        if not self._template_exists(vmid):
            return False
        try:
            config = self._call("GET", f"/api2/json/nodes/{self._node}/qemu/{vmid}/config")
            status = self._call("GET", f"/api2/json/nodes/{self._node}/qemu/{vmid}/status/current")
        except Exception:
            return False
        if not isinstance(config, dict) or not isinstance(status, dict):
            return False
        recipe = parse_template_recipe(change.diff)
        checks = (
            config.get("template") == 1,
            config.get("agent") == 1,
            config.get("cores") == int(recipe["cores"]),
            config.get("memory") == int(recipe["memory_mb"]),
            str(config.get("ide2", "")).endswith("cloudinit"),
            f"bridge={recipe['bridge']}" in str(config.get("net0", "")),
            status.get("status") == "stopped",
        )
        return all(checks)

    def restore(self, backup_id: str) -> None:
        """Creation rollback destroys the created guest; configure restores the
        saved config and verifies the restore; lifecycle needs nothing."""
        if backup_id.startswith("config-prestate:"):
            parts = backup_id.split(":")
            vmid, digest = int(parts[1]), parts[2]
            path = self._config_backup_dir() / f"config-{vmid}-{digest}.json"
            saved = json.loads(path.read_text(encoding="utf-8"))
            base = self._last_base
            current = self._call("GET", f"/api2/json/nodes/{self._node}/{base}/{vmid}/config")
            stale_keys = [key for key in CONFIGURE_KEYS
                          if key in current and key not in saved]
            if stale_keys:
                self._call("PUT", f"/api2/json/nodes/{self._node}/{base}/{vmid}/config",
                           form={"delete": ",".join(stale_keys)})
            restorable: dict[str, Any] = {}
            for key, value in saved.items():
                if key in CONFIGURE_KEYS:
                    restorable[key] = value
                elif key == "memory":
                    # PVE's native key: configure recipes say memory_mb but
                    # the prestate stores "memory"; restore it directly.
                    restorable["memory"] = value
            if base == "lxc" and isinstance(saved.get("lxc"), list):
                restorable["lxc"] = json.dumps(saved["lxc"])
            if restorable:
                self._call("PUT", f"/api2/json/nodes/{self._node}/{base}/{vmid}/config",
                           form=restorable)
            after = self._call("GET", f"/api2/json/nodes/{self._node}/{base}/{vmid}/config")
            for key, value in saved.items():
                if (key in CONFIGURE_KEYS or key == "memory") \
                        and after.get(key) != value and str(after.get(key)) != value:
                    raise ChangeError(f"post-restore verification failed on {key}")
            return
        if backup_id.startswith("prestate-absent:"):
            vmid = backup_id.split(":", 1)[1]
            if not self._guest_exists(int(vmid)):
                return  # nothing to roll back
            # A creation task may still hold the guest's lock; retry the destroy
            # with backoff so the rollback survives a just-started task.
            last_error: Exception | None = None
            for attempt in range(6):
                try:
                    self._unset_protection(int(vmid), self._last_base)
                    upid = self._call("DELETE", f"/api2/json/nodes/{self._node}/lxc/{vmid}")
                    if isinstance(upid, str):
                        self._wait_for_task(upid)
                    return
                except Exception as exc:
                    last_error = exc
                    self._sleep(5.0 * (attempt + 1))
            raise ChangeError("rollback destroy did not finish OK; manual recovery required") from last_error
        # prestate-exists (lifecycle): a failed start or stop leaves the guest
        # in its prior state; there is nothing to restore.

    # --- helpers -------------------------------------------------------------

    def _guest_exists(self, vmid: int | str) -> bool:
        entries = self._call("GET", "/api2/json/cluster/resources", query={"type": "vm"})
        if not isinstance(entries, list):
            raise ValueError("Unexpected guest listing")
        wanted = int(vmid)
        return any(isinstance(x, dict) and x.get("vmid") == wanted for x in entries)

    def _wait_for_task(self, upid: str) -> None:
        from urllib.parse import quote
        path = f"/api2/json/nodes/{self._node}/tasks/{quote(upid, safe='')}/status"
        for _ in range(self._poll_limit):
            status = self._call("GET", path)
            if isinstance(status, dict) and status.get("status") == "stopped":
                exitstatus = str(status.get("exitstatus", ""))
                # PVE marks successful tasks that produced warnings as
                # "WARNINGS: n"; only real failures end differently.
                if exitstatus != "OK" and not exitstatus.startswith("WARNINGS"):
                    raise ProvisionRefused("task did not finish OK")
                return
            self._sleep(self._poll_seconds)
        raise ProvisionRefused("task did not finish within the poll limit")


def _vmid_of(target: str) -> int:
    parts = target.split(":")
    if len(parts) != 3 or parts[0] != "proxmox" or parts[1] not in ("vm", "ct"):
        raise ProvisionRefused("target must look like proxmox:vm:<vmid> or proxmox:ct:<vmid>")
    if not VMID_RE.match(parts[2]):
        raise ProvisionRefused("invalid vmid in target")
    return int(parts[2])


def _base_of(target: str) -> str:
    """API path segment for the guest type: qemu for vm, lxc for ct."""
    parts = target.split(":")
    return "qemu" if parts[1] == "vm" else "lxc"


def _split_origin(endpoint: str):
    from urllib.parse import urlsplit
    return urlsplit(endpoint)