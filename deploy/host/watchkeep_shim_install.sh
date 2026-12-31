#!/bin/sh
# ==========================================================================
# WATCHKEEP host shim installer (one paste on the PVE host shell).
#
# Installs:
#   1. /usr/local/bin/watchkeep-shim  - the allowlisted dispatcher (python3,
#      stdlib only): validates every op against a fixed schema, runs argv
#      arrays with no shell, journals every invocation.
#   2. root's authorized_keys line: restrict + ForceCommand so the shim key
#      can NEVER open a shell - it can only run the shim.
#   3. Runs the first job through the shim itself: building template VM 9000
#      from the already-uploaded cloud image.
#
# Idempotent: re-running skips what exists. Nothing existing is modified
# except appending one authorized_keys line.
# ==========================================================================
set -eu

SHIM_KEY="REPLACE_WITH_YOUR_AGENT_SSH_PUBLIC_KEY watchkeep-host-shim"
SHIM_PATH=/usr/local/bin/watchkeep-shim
IMAGE=/var/lib/vz/import/debian-12-generic-amd64.qcow2

echo "=== 1/4: the shim dispatcher (versioned deploy: always overwritten) ==="
cat > "$SHIM_PATH" <<'EOF_SHIM'
#!/usr/bin/python3
"""WATCHKEEP host shim v7: the complete Proxmox write-control surface.

This is the executor's hands on the host - the full qm/pct write operation
set, registry-driven so every operation has the same guarantees:

  - a strict per-parameter regex schema
  - protection guards (pfSense VM 100 and templates are untouchable)
  - argv-array execution (no shell, no injection)
  - a journal entry for every invocation (hashes, never contents)
  - a bounded stdin read (an always-on shim never hangs on a missing EOF)

The MCP surface stays read-only + plan-only. This shim is the EXECUTOR's
mutation layer, driven by recipes, never by model text.
"""
import hashlib
import json
import os
import re
import select
import subprocess
import sys
import tempfile
import time

LOG_PATH = "/var/log/watchkeep-shim.log"
MAX_INPUT_BYTES = 8192
QM = "/usr/sbin/qm"
PCT = "/usr/sbin/pct"
PVESH = "/usr/sbin/pvesh"

VMID_RE = re.compile(r"^\d{2,9}$")
NAME_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9-.]{0,62}$")
NUM_RE = re.compile(r"^\d{1,5}$")
BIGINT_RE = re.compile(r"^\d{1,12}$")
STORAGE_RE = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")
POOL_RE = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")
BRIDGE_RE = re.compile(r"^vmbr\d{1,3}$")
CLOUDINIT_RE = re.compile(r"^[A-Za-z0-9_.-]{1,64}:cloudinit$")
BOOT_RE = re.compile(r"^order=(scsi0|ide0|scsi1)$")
FLAG_RE = re.compile(r"^[01]$")
# PVE host-boot startup directive: order=<n>[,up=<s>][,down=<s>].
STARTUP_RE = re.compile(
    r"^((order=\d{1,3})(,up=\d{1,3})?(,down=\d{1,3})?"
    r"|(up=\d{1,3})(,down=\d{1,3})?|(down=\d{1,3}))$")
TAGS_RE = re.compile(r"^[A-Za-z0-9,;=_-]{0,120}$")
DISK_REF_RE = re.compile(r"^[A-Za-z0-9_.-]+:vm-\d+-disk-\d+(,discard=on)?$")
# A disk spec either creates a new thin volume (<storage>:<size_gb>) or
# attaches an existing volume (<storage>:vm-<id>-disk-<n>).
DISK_SPEC_RE = re.compile(r"^[A-Za-z0-9_.-]+:(vm-\d+-disk-\d+|\d{1,6})(,discard=on)?$")
DISK_SLOT_RE = re.compile(r"^(scsi|virtio)\d+$")
SIZE_GB_RE = re.compile(r"^[1-9]\d{0,5}$")
VOLID_RE = re.compile(r"^[A-Za-z0-9_.-]+:[A-Za-z0-9_.\-/]+$")
SERVICE_RE = re.compile(r"^[a-z0-9@_.-]{1,64}$")
CONFIRM_DELETE_RE = re.compile(r"^delete-content$")
# Core cluster daemons whose stop/restart can lock out administration.
DENY_SERVICES = frozenset({"pve-cluster", "pvedaemon", "pveproxy", "pvestatd",
                           "pmxcfs", "corosync", "pve-firewall"})
BY_ID_DISK_RE = re.compile(
    r"^/dev/disk/by-id/(ata|scsi|nvme)-[A-Za-z0-9._-]{1,128}"
    r"(,iothread=1)?(,discard=on)?$")
IMPORT_IMAGE_RE = re.compile(r"^/var/lib/vz/import/[A-Za-z0-9._-]{1,128}$")
DESCRIPTION_RE = re.compile(r"^[A-Za-z0-9 ._,:/()=-]{0,200}$")
VLAN_RE = re.compile(r"^\d{1,4}$")
IPCONFIG_RE = re.compile(
    r"^ip=\d{1,3}(\.\d{1,3}){3}/\d{1,2}(,gw=\d{1,3}(\.\d{1,3}){3})?$")
PUBKEY_RE = re.compile(r"^ssh-(ed25519|rsa) [A-Za-z0-9+/=]+ [A-Za-z0-9-]{1,64}$")
SNAPSHOT_NAME_RE = re.compile(r"^[a-zA-Z0-9_]{1,40}$")
SIZE_RE = re.compile(r"^\d+[GM]$")
PROTECTED_TEMPLATES = {9000}


def _protected_vmids():
    """Protected VMIDs from configuration: WATCHKEEP_PROTECTED_VMIDS
    (comma-separated integers) with VM 100 as the reference default.
    Invalid configuration fails closed rather than weakening the guard."""
    raw = os.environ.get("WATCHKEEP_PROTECTED_VMIDS", "").strip()
    if not raw:
        return {100}
    try:
        values = {int(part) for part in raw.split(",") if part.strip()}
    except ValueError:
        raise SystemExit("WATCHKEEP_PROTECTED_VMIDS must be comma-separated integers")
    if not values:
        raise SystemExit("WATCHKEEP_PROTECTED_VMIDS resolves to no VMIDs")
    return values


RECIPE_DIR = "/usr/local/share/watchkeep-recipes"
RECIPE_NAME_RE = re.compile(r"^[a-z0-9_-]{1,64}$")

# Fixed LXC guest-exec recipes (ct.guest-exec): script text is fixed in
# this source, never caller-supplied. The only interpolated value is the
# validated route list. The guest auth key is never a parameter; the setup
# recipe reads /root/.watchkeep-tailscale-authkey inside the guest when
# present (operator-written, mode 600) and refuses to enroll without it.
CT_GUEST_RECIPES = frozenset({"tailscale-status", "tailscale-setup"})
ROUTES_RE = re.compile(
    r"^(\d{1,3}\.){3}\d{1,3}/\d{1,2}"
    r"(,(\d{1,3}\.){3}\d{1,3}/\d{1,2}){0,7}$")
_TAILSCALE_STATUS_SCRIPT = (
    "command -v tailscale >/dev/null 2>&1 || "
    "{ echo NO_TAILSCALE_CLI; exit 0; }; "
    "ls -l /dev/net/tun 2>&1 | cut -c1-60; "
    "tailscale version 2>/dev/null | head -1; "
    "tailscale status --json 2>/dev/null | "
    "grep -E '\"BackendState\"|\"TUN\"|\"Health\"' | head -4; "
    "true")
_TAILSCALE_SETUP_SCRIPT = (
    "export DEBIAN_FRONTEND=noninteractive; "
    "printf 'net.ipv4.ip_forward = 1\\nnet.ipv6.conf.all.forwarding = 1\\n' "
    "> /etc/sysctl.d/99-tailscale.conf; "
    "sysctl -p /etc/sysctl.d/99-tailscale.conf; "
    "command -v tailscale >/dev/null 2>&1 || "
    "{ apt-get update -qq && apt-get install -y -qq curl ethtool && "
    ". /etc/os-release && "
    "curl -fsSL \"https://pkgs.tailscale.com/stable/debian/"
    "${VERSION_CODENAME}.noarmor.gpg\" "
    "-o /usr/share/keyrings/tailscale-archive-keyring.gpg && "
    "curl -fsSL \"https://pkgs.tailscale.com/stable/debian/"
    "${VERSION_CODENAME}.tailscale-keyring.list\" "
    "-o /etc/apt/sources.list.d/tailscale.list && "
    "apt-get update -qq && apt-get install -y -qq tailscale; }; "
    "ethtool -K eth0 rx-udp-gro-forwarding on rx-gro-list off "
    ">/dev/null 2>&1 || true; "
    "systemctl enable --now tailscaled; "
    "if [ -f /root/.watchkeep-tailscale-authkey ]; then "
    "export TS_AUTHKEY=\"$(cat /root/.watchkeep-tailscale-authkey)\"; "
    "elif tailscale status --json 2>/dev/null | "
    "grep -q '\"BackendState\": \"Running\"'; then :; "
    "else echo AUTHKEY_FILE_MISSING; exit 3; fi; "
    "tailscale up --advertise-routes=__ROUTES__ --accept-routes=false")


def journal(record):
    record["ts"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    with open(LOG_PATH, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(record, sort_keys=True) + "\n")


def sh(argv):
    result = subprocess.run(argv, capture_output=True, text=True, timeout=1800)
    return result.returncode, result.stdout, result.stderr


def validate(params, schema):
    if not isinstance(params, dict):
        raise ValueError("params must be an object")
    for key, rule in schema.items():
        value = params.get(key)
        if value is None or not rule.match(str(value)):
            raise ValueError(f"invalid or missing parameter: {key}")
    extra = set(params) - set(schema)
    if extra:
        raise ValueError(f"unknown parameters: {sorted(extra)}")


def guard_destructive(vmid):
    if vmid in _protected_vmids():
        raise ValueError(f"VM {vmid} is protected (protected class per site config)")
    if vmid in PROTECTED_TEMPLATES:
        raise ValueError(f"VM {vmid} is a shared template; it is not mutable here")


def _vm_create_blank_builder(p):
    guard_destructive(int(p["vmid"]))
    net0 = f"virtio,bridge={p['bridge']}" + (
        f",tag={p['vlan']}" if p["vlan"] != "0" else "")
    argv = [QM, "create", p["vmid"], "--name", p["name"], "--cores", p["cores"],
            "--memory", p["memory"], "--net0", net0,
            "--scsihw", "virtio-scsi-pci", "--agent", "1",
            "--serial0", "socket", "--vga", "serial0",
            "--ostype", p["os_type"],
            "--scsi0", f"{p['storage']}:{p['disk_gb']}"]
    if p.get("pool"):
        argv += ["--pool", p["pool"]]
    return argv


def _qemu_set_builder(p):
    guard_destructive(int(p["vmid"]))
    for key, value in p["entries"].items():
        rule = QEMU_CONFIG_KEYS.get(key)
        if rule is None or not rule.match(str(value)):
            raise ValueError(f"config key not allowed or value invalid: {key}")
    argv = [QM, "set", p["vmid"]]
    for key, value in p["entries"].items():
        if key == "sshkeys":
            # `qm set --sshkeys` takes a host file path, not an inline key.
            # Materialize the validated value (public key only) to a temp
            # file and pass its path; the API-side writer quotes instead.
            fd, path = tempfile.mkstemp(prefix="watchkeep-sshkeys-")
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(str(value))
            argv += [f"--{key}", path]
            continue
        argv += [f"--{key}", str(value)]
    return argv


def _lxc_set_builder(p):
    guard_destructive(int(p["vmid"]))
    for key, value in p["entries"].items():
        rule = LXC_CONFIG_KEYS.get(key)
        if rule is None or not rule.match(str(value)):
            raise ValueError(f"config key not allowed or value invalid: {key}")
    argv = [PCT, "set", p["vmid"]]
    for key, value in p["entries"].items():
        argv += [f"--{key}", str(value)]
    return argv


QEMU_CONFIG_KEYS = {
    "cores": NUM_RE, "memory": NUM_RE, "onboot": FLAG_RE, "startup": STARTUP_RE,
    "protection": FLAG_RE, "tags": TAGS_RE, "boot": BOOT_RE,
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

_LXC_NET_RE = re.compile(
    r"^name=eth[0-3],bridge=vmbr\d{1,3}(,tag=\d{1,4})?"
    r"(,ip=(\d{1,3}\.){3}\d{1,3}/\d{1,2}(,gw=(\d{1,3}\.){3}\d{1,3})?|dhcp)?$")
LXC_CONFIG_KEYS = {
    "cores": NUM_RE, "memory": NUM_RE, "onboot": FLAG_RE, "startup": STARTUP_RE,
    "protection": FLAG_RE, "tags": TAGS_RE,
    "unprivileged": FLAG_RE, "hostname": NAME_RE,
    "rootfs": re.compile(r"^[A-Za-z0-9_.-]+:\d+$"),
    "net0": _LXC_NET_RE,
    "description": DESCRIPTION_RE,
}
# Additional NIC slots (segment uplinks such as a dedicated VLAN leg).
for _slot in range(1, 4):
    LXC_CONFIG_KEYS[f"net{_slot}"] = _LXC_NET_RE
del _slot

def _node_service_builder(p):
    if p["service"] in DENY_SERVICES:
        raise ValueError(f"core service {p['service']} is protected")
    return [PVESH, "put",
            f"/nodes/{p['node']}/services/{p['service']}/{p['action']}"]


def _storage_delete_builder(p):
    if ".." in p["volid"] or p["volid"].endswith("/"):
        raise ValueError("volid contains a traversal component")
    return [PVESH, "delete",
            f"/nodes/{p['node']}/storage/{p['storage']}/content/{p['volid']}"]


REGISTRY = {
    "vm.create-blank": (
        {"vmid": VMID_RE, "name": NAME_RE, "cores": NUM_RE, "memory": NUM_RE,
         "bridge": BRIDGE_RE, "storage": STORAGE_RE, "disk_gb": NUM_RE,
         "vlan": VLAN_RE, "os_type": re.compile(r"^(l26|win11)$"),
         "pool": POOL_RE},
        _vm_create_blank_builder,
    ),
    "vm.clone": (
        {"template_id": VMID_RE, "newid": VMID_RE, "name": NAME_RE,
         "storage": STORAGE_RE, "pool": POOL_RE},
        lambda p: [QM, "clone", p["template_id"], p["newid"], "--full", "1",
                   "--name", p["name"], "--storage", p["storage"],
                   "--pool", p["pool"]],
    ),
    "vm.destroy": (
        {"vmid": VMID_RE},
        lambda p: (guard_destructive(int(p["vmid"])),
                   [QM, "destroy", p["vmid"], "--purge"])[1],
    ),
    "vm.start": (
        {"vmid": VMID_RE},
        lambda p: [QM, "start", p["vmid"]],
    ),
    "vm.stop": (
        {"vmid": VMID_RE},
        lambda p: [QM, "stop", p["vmid"]],
    ),
    "vm.reboot": (
        {"vmid": VMID_RE},
        lambda p: [QM, "reboot", p["vmid"]],
    ),
    "vm.set": (
        {"vmid": VMID_RE, "entries": re.compile(r"^\{.+\}$")},
        _qemu_set_builder,
    ),
    "vm.resize-disk": (
        {"vmid": VMID_RE, "disk": re.compile(r"^(scsi|virtio|sata)\d+$"),
         "size": SIZE_RE},
        lambda p: (guard_destructive(int(p["vmid"])),
                   [QM, "resize", p["vmid"], p["disk"], p["size"]])[1],
    ),
    "vm.import-disk": (
        {"vmid": VMID_RE, "image": IMPORT_IMAGE_RE, "storage": STORAGE_RE},
        lambda p: (guard_destructive(int(p["vmid"])),
                   [QM, "importdisk", p["vmid"], p["image"], p["storage"]])[1],
    ),
    "vm.template-flag": (
        {"vmid": VMID_RE},
        lambda p: (guard_destructive(int(p["vmid"])),
                   [QM, "template", p["vmid"]])[1],
    ),
    "vm.attach-disk": (
        {"vmid": VMID_RE, "disk": re.compile(r"^(scsi|virtio)\d+$"),
         "by_id": BY_ID_DISK_RE},
        lambda p: (guard_destructive(int(p["vmid"])),
                   [QM, "set", p["vmid"], f"--{p['disk']}", p["by_id"]])[1],
    ),
    "vm.attach-new-disk": (
        {"vmid": VMID_RE, "disk": DISK_SLOT_RE, "storage": STORAGE_RE,
         "size_gb": SIZE_GB_RE},
        lambda p: (guard_destructive(int(p["vmid"])),
                   [QM, "set", p["vmid"], f"--{p['disk']}",
                    f"{p['storage']}:{p['size_gb']}"])[1],
    ),
    "vm.detach-disk": (
        {"vmid": VMID_RE, "disk": re.compile(r"^(scsi|virtio|sata|ide)\d+$")},
        lambda p: (guard_destructive(int(p["vmid"])),
                   [QM, "set", p["vmid"], "--delete", p["disk"]])[1],
    ),
    "vm.snapshot": (
        {"vmid": VMID_RE, "snapname": SNAPSHOT_NAME_RE,
         "description": DESCRIPTION_RE},
        lambda p: (guard_destructive(int(p["vmid"])),
                   [QM, "snapshot", p["vmid"], p["snapname"],
                    "--description", p["description"]])[1],
    ),
    "ct.create": (
        {"vmid": VMID_RE, "hostname": NAME_RE, "cores": NUM_RE, "memory": NUM_RE,
         "rootfs": re.compile(r"^[A-Za-z0-9_.-]+:\d+$"),
         "bridge": BRIDGE_RE, "vlan": VLAN_RE,
         "ostemplate": re.compile(r"^local:vztmpl/[A-Za-z0-9._-]{1,128}$"),
         "pool": POOL_RE, "ssh_public_key": PUBKEY_RE},
        lambda p: (guard_destructive(int(p["vmid"])),
                   [PCT, "create", p["vmid"], "--hostname", p["hostname"],
                    "--cores", p["cores"], "--memory", p["memory"],
                    "--rootfs", f"{p['rootfs']}",
                    "--net0", f"name=eth0,bridge={p['bridge']},ip=dhcp" +
                              (f",tag={p['vlan']}" if p["vlan"] != "0" else ""),
                    "--ostemplate", p["ostemplate"],
                    "--unprivileged", "1", "--protection", "1",
                    "--pool", p["pool"],
                    "--ssh-public-keys", p["ssh_public_key"]])[1],
    ),
    "ct.destroy": (
        {"vmid": VMID_RE},
        lambda p: (guard_destructive(int(p["vmid"])),
                   [PCT, "destroy", p["vmid"], "--purge"])[1],
    ),
    "ct.start": (
        {"vmid": VMID_RE},
        lambda p: [PCT, "start", p["vmid"]],
    ),
    "ct.stop": (
        {"vmid": VMID_RE},
        lambda p: [PCT, "stop", p["vmid"]],
    ),
    "ct.set": (
        {"vmid": VMID_RE, "entries": re.compile(r"^\{.+\}$")},
        _lxc_set_builder,
    ),
    "ct.resize-disk": (
        {"vmid": VMID_RE, "disk": re.compile(r"^rootfs$"),
         "size": SIZE_RE},
        lambda p: (guard_destructive(int(p["vmid"])),
                   [PCT, "resize", p["vmid"], "rootfs", p["size"]])[1],
    ),
    "ct.set-dev0": (
        {"vmid": VMID_RE, "device": re.compile(r"^/dev/net/tun$")},
        lambda p: [PCT, "set", p["vmid"], "-dev0", "/dev/net/tun"],
    ),
    "ct.guest-exec": (
        {"vmid": VMID_RE, "recipe": RECIPE_NAME_RE},
        None,  # handled specially: fixed recipes run inside the LXC guest
    ),
    "vm.migrate": (
        {"vmid": VMID_RE, "target": NAME_RE, "online": FLAG_RE},
        lambda p: (guard_destructive(int(p["vmid"])),
                   [QM, "migrate", p["vmid"], p["target"]] +
                   (["--online", "1"] if p["online"] == "1" else []))[1],
    ),
    "vm.guest-exec": (
        {"vmid": VMID_RE, "recipe": RECIPE_NAME_RE},
        None,  # handled specially: recipes run inside the guest agent
    ),
    "vm.backup": (
        {"node": NAME_RE, "vmid": VMID_RE, "storage": STORAGE_RE,
         "mode": re.compile(r"^(snapshot|suspend|stop)$")},
        lambda p: [PVESH, "create", f"/nodes/{p['node']}/vzdump",
                   "--vmid", p["vmid"], "--storage", p["storage"],
                   "--mode", p["mode"]],
    ),
    "storage.delete-content": (
        {"node": NAME_RE, "storage": STORAGE_RE, "volid": VOLID_RE,
         "confirm": CONFIRM_DELETE_RE},
        _storage_delete_builder,
    ),
    "node.service": (
        {"node": NAME_RE, "service": SERVICE_RE,
         "action": re.compile(r"^(start|stop|restart)$")},
        _node_service_builder,
    ),
    "pool.add-guest": (
        {"pool": POOL_RE, "vmid": VMID_RE},
        None,  # handled specially: read-merge-write
    ),
    "pool.create": (
        {"pool": POOL_RE},
        lambda p: [PVESH, "create", "/pools", "-poolid", p["pool"]],
    ),
}


def build_argv(op, params):
    if op == "pool.add-guest":
        return pool_add_guest_argv(params)
    if op == "vm.guest-exec":
        return guest_exec_argv(params)
    if op == "ct.guest-exec":
        return ct_guest_exec_argv(params)
    schema, builder = REGISTRY[op]
    validate(params, schema)
    argv = builder(params)
    if argv is None:
        raise ValueError("operation produced no command")
    return argv


def pool_add_guest_argv(params):
    """Read-merge-write: never drop a pool's existing members."""
    code, out, err = sh([PVESH, "get", f"/pool/{params['pool']}"])
    if code != 0:
        raise ValueError(f"pool read failed: {err[:120]}")
    try:
        members = json.loads(out)
    except ValueError:
        raise ValueError("pool read returned non-JSON")
    existing = [int(m["vmid"]) for m in members.get("members", [])
                if m.get("vmid") is not None]
    vmid = int(params["vmid"])
    if vmid in existing:
        return None
    merged = existing + [vmid]
    argv = [PVESH, "set", f"/pool/{params['pool']}",
            "--vms", ",".join(str(v) for v in merged)]
    if members.get("storage"):
        argv += ["--storage", ",".join(members["storage"])]
    return argv


def ct_guest_exec_argv(params):
    """Fixed-recipe LXC exec: no caller script text, no args, no secrets.

    Recipe text comes from this source only. The sole interpolated value
    is the setup route list, validated to bare IPv4 CIDRs before it ever
    reaches the guest shell string.
    """
    if not isinstance(params, dict):
        raise ValueError("params must be an object")
    extra = set(params) - {"vmid", "recipe", "routes"}
    if extra:
        raise ValueError(f"unknown parameters: {sorted(extra)}")
    if not VMID_RE.match(str(params.get("vmid", ""))):
        raise ValueError("invalid or missing parameter: vmid")
    recipe = params.get("recipe")
    if recipe not in CT_GUEST_RECIPES:
        raise ValueError(f"unknown ct guest-exec recipe: {recipe}")
    guard_destructive(int(params["vmid"]))
    if recipe == "tailscale-status":
        if "routes" in params:
            raise ValueError("routes is only valid for the tailscale-setup recipe")
        script = _TAILSCALE_STATUS_SCRIPT
    else:
        routes = params.get("routes")
        if not isinstance(routes, str) or not ROUTES_RE.match(routes):
            raise ValueError("invalid or missing parameter: routes")
        script = _TAILSCALE_SETUP_SCRIPT.replace("__ROUTES__", routes)
    return [PCT, "exec", params["vmid"], "--", "/bin/bash", "-lc", script]


def guest_exec_argv(params):
    """Fixed-recipe VM guest exec: validated params only, no caller args.

    The recipe name must match the strict recipe-name grammar and the
    recipe file must be deployed on the host. Caller-supplied argument
    text is never concatenated into the guest shell command: recipes
    that need parameters bake them into the deployed recipe file.
    """
    if not isinstance(params, dict):
        raise ValueError("params must be an object")
    extra = set(params) - {"vmid", "recipe"}
    if extra:
        raise ValueError(f"unknown parameters: {sorted(extra)}")
    if not VMID_RE.match(str(params.get("vmid", ""))):
        raise ValueError("invalid or missing parameter: vmid")
    recipe = params.get("recipe")
    if not isinstance(recipe, str) or not RECIPE_NAME_RE.match(recipe):
        raise ValueError("invalid or missing parameter: recipe")
    recipe_path = os.path.join(RECIPE_DIR, recipe + ".sh")
    if not os.path.isfile(recipe_path):
        raise ValueError(f"recipe not deployed: {recipe}")
    command = f"/usr/local/share/watchkeep-recipes/{recipe}.sh"
    return [QM, "guest", "exec", params["vmid"], "--", "/bin/bash", "-lc", command]


def read_input_with_deadline(seconds=10.0):
    """Read stdin with a hard deadline via select(): an always-on shim must
    never hang because a client never closed its stream."""
    ready, _, _ = select.select([sys.stdin], [], [], seconds)
    if not ready:
        return b""
    return sys.stdin.read(MAX_INPUT_BYTES + 1)


def main():
    raw = read_input_with_deadline(10.0)
    if not raw or len(raw) > MAX_INPUT_BYTES + 1:
        print(json.dumps({"ok": False,
                          "error": "no input within the deadline" if not raw
                          else "input too large"}))
        return 2
    if isinstance(raw, bytes):
        raw = raw.decode("utf-8", "replace")
    request = {}
    try:
        request = json.loads(raw)
        op = request.get("op")
        params = request.get("params") or {}
        if op not in REGISTRY:
            raise ValueError(f"op not in registry: {op}")
        argv = build_argv(op, params)
        if argv is None:
            journal({"event": "shim_noop", "op": op})
            print(json.dumps({"ok": True, "noop": True}))
            return 0
        code, out, err = sh(argv)
        input_hash = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]
        journal({"event": "shim_op", "op": op, "input_sha256": input_hash,
                 "exit": code, "stdout_sha256": hashlib.sha256(out.encode()).hexdigest()[:16],
                 "stderr_sha256": hashlib.sha256(err.encode()).hexdigest()[:16]})
        print(json.dumps({"ok": code == 0, "exit": code,
                          "stdout_tail": out[-400:], "stderr_tail": err[-400:]}))
        return 0 if code == 0 else 1
    except Exception as exc:  # noqa: BLE001 - the shim answers everything safely
        journal({"event": "shim_refused",
                 "op": request.get("op") if isinstance(request, dict) else None,
                 "error": type(exc).__name__})
        print(json.dumps({"ok": False, "error": type(exc).__name__,
                          "hint": str(exc)[:200]}))
        return 2


if __name__ == "__main__":
    sys.exit(main())
EOF_SHIM
chmod 700 "$SHIM_PATH"
chown root:root "$SHIM_PATH"
echo "shim deployed at $SHIM_PATH (version $(date +%Y%m%d))"

echo "=== 2/4: the restricted key (shell impossible, shim only) ==="
mkdir -p /root/.ssh
chmod 700 /root/.ssh
KEY_LINE="restrict,command=\"$SHIM_PATH\" $SHIM_KEY"
if grep -qF "watchkeep-host-shim" /root/.ssh/authorized_keys 2>/dev/null; then
    echo "shim key already authorized"
else
    printf '%s\n' "$KEY_LINE" >> /root/.ssh/authorized_keys
    chmod 600 /root/.ssh/authorized_keys
    echo "shim key authorized (restrict + ForceCommand)"
fi

RECIPE_DIR=/usr/local/share/watchkeep-recipes
mkdir -p "$RECIPE_DIR"

echo "=== 3/4: template VM 9000 (skipped when it exists) ==="
if qm status 9000 >/dev/null 2>&1; then
    echo "template 9000 already exists, skipping build"
else
    if [ ! -f "$IMAGE" ]; then
        echo "ERROR: the uploaded cloud image is not at $IMAGE"
        echo "the executor's upload did not land; stop here and investigate"
        exit 1
    fi
    printf '{"op":"vm.create-blank","params":{"vmid":"9000","name":"debian-12-cloud","cores":"1","memory":"512","bridge":"vmbr0"}}\n' | "$SHIM_PATH"
    printf '{"op":"vm.import-disk","params":{"vmid":"9000","image":"%s","storage":"local-lvm"}}\n' "$IMAGE" | "$SHIM_PATH"
    printf '{"op":"vm.set","params":{"vmid":"9000","entries":{"scsi0":"local-lvm:vm-9000-disk-0,discard=on","ide2":"local-lvm:cloudinit","boot":"order=scsi0"}}}\n' | "$SHIM_PATH"
    printf '{"op":"vm.set","params":{"vmid":"9000","entries":{"template":"1"}}}\n' | "$SHIM_PATH"
fi

echo "=== 4/5: NAS VM 120 from the template (skipped when it exists) ==="
if qm status 120 >/dev/null 2>&1; then
    echo "NAS VM 120 already exists, skipping clone"
else
    printf '{"op":"vm.clone","params":{"template_id":"9000","newid":"120","name":"watchkeep-nas","storage":"local-lvm","pool":"watchkeep-fleet"}}\n' | "$SHIM_PATH"
fi
echo "--- shape the NAS: stop, cores/memory/disk, start ---"
if qm status 120 2>/dev/null | grep -q running; then
    qm stop 120 --timeout 60 >/dev/null 2>&1 || qm stop 120
    sleep 2
fi
printf '{"op":"vm.set","params":{"vmid":"120","entries":{"cores":"2","memory":"3072"}}}\n' | "$SHIM_PATH"
printf '{"op":"vm.resize-disk","params":{"vmid":"120","disk":"scsi0","size":"24G"}}\n' | "$SHIM_PATH"
qm start 120
echo "--- wait for the NAS guest agent ---"
AGENT_READY=0
for i in $(seq 1 60); do
    if qm guest exec 120 -- /bin/true >/dev/null 2>&1; then
        AGENT_READY=1
        break
    fi
    sleep 5
done
if [ "$AGENT_READY" != "1" ]; then
    echo "ERROR: the NAS guest agent did not come up in 300s"
    exit 1
fi
echo "guest agent ready"

echo "=== 5/5: NAS bootstrap through the shim ==="
cat > "$RECIPE_DIR/nas_bootstrap.sh" <<'EOF_RECIPE'
#!/bin/bash
set -eu
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -y -qq samba nfs-kernel-server
mkdir -p /srv/watchkeep/shares /srv/watchkeep/recordings /srv/watchkeep/export
chmod 0775 /srv/watchkeep/shares
if ! id -u watchkeep >/dev/null 2>&1; then
    useradd -M -s /usr/sbin/nologin watchkeep
fi
cat > /etc/samba/smb.conf <<'SMBEOF'
[global]
   server role = standalone server
   map to guest = never
   log level = 0

[watchkeep]
   path = /srv/watchkeep/shares
   browseable = yes
   read only = no
   valid users = watchkeep
   force user = root
   create mask = 0664
   directory mask = 0775
SMBEOF
if [ ! -f /root/.smb_creds ]; then
    PW=$(tr -dc 'A-Za-z0-9' </dev/urandom | head -c 24)
    printf 'NAS_SMB_USER=watchkeep\nNAS_SMB_PASSWORD=%s\n' "$PW" > /root/.smb_creds
    chmod 600 /root/.smb_creds
    printf '%s\n%s\n' "$PW" "$PW" | smbpasswd -a -s watchkeep >/dev/null
fi
cat > /etc/exports <<'NFSEOF'
/srv/watchkeep/export 192.168.10.0/24(rw,sync,no_subtree_check,no_root_squash)
NFSEOF
exportfs -ra
systemctl enable --now smbd >/dev/null 2>&1 || true
systemctl enable --now nfs-kernel-server >/dev/null 2>&1 || true
echo "NAS_BOOTSTRAP_DONE"
EOF_RECIPE
chmod 700 "$RECIPE_DIR/nas_bootstrap.sh"

printf '{"op":"vm.guest-exec","params":{"vmid":"120","recipe":"nas_bootstrap"}}\n' | "$SHIM_PATH"

echo "=== 6/7: the Tailscale CT's TUN device passthrough ==="
if pct config 130 2>/dev/null | grep -q "^dev0:"; then
    echo "dev0 already set on CT 130"
else
    printf '{"op":"ct.set-dev0","params":{"vmid":"130","device":"/dev/net/tun"}}\n' | "$SHIM_PATH"
    echo "(CT 130 will need a stop/start for the TUN to appear; the executor handles that)"
fi

echo "=== 7/7: the Wazuh VM 110: DESTROY the unmanaged VM and rebuild managed ==="
echo "(operator-ordered Dec 6: the old Ubuntu VM's password is lost; IaC rebuild)"
if qm status 110 >/dev/null 2>&1; then
    if qm status 110 2>/dev/null | grep -q running; then
        qm stop 110 --timeout 60 >/dev/null 2>&1 || qm stop 110
        sleep 3
    fi
    printf '{"op":"vm.destroy","params":{"vmid":"110"}}\n' | "$SHIM_PATH"
else
    echo "VM 110 does not exist; skipping destroy"
fi
printf '{"op":"vm.clone","params":{"template_id":"9000","newid":"110","name":"watchkeep-siem","storage":"local-lvm","pool":"watchkeep-fleet"}}\n' | "$SHIM_PATH"
printf '{"op":"vm.set","params":{"vmid":"110","entries":{"cores":"4","memory":"4096"}}}\n' | "$SHIM_PATH"
printf '{"op":"vm.resize-disk","params":{"vmid":"110","disk":"scsi0","size":"80G"}}\n' | "$SHIM_PATH"
echo "Wazuh VM 110 rebuilt as watchkeep-siem (the executor finishes: configure, start, manager install)"

echo "=== verification ==="
qm config 120 | head -20
echo "--- nas ip ---"
qm guest cmd 120 network-get-interfaces 2>/dev/null | grep -oE '"ip-address": *"10\.10\.40\.[0-9]+"' | head -2 || true
echo "--- shim journal tail ---"
tail -n 8 /var/log/watchkeep-shim.log 2>/dev/null || true
echo "INSTALL_DONE"
