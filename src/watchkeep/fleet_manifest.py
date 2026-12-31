"""WATCHKEEP fleet manifest: load, validate, reconcile, and emit changes.

The fleet manifest is the declarative desired state of the fleet. The agent's
job on each run: read the manifest, read live Proxmox state through read-only
tools, produce a reconciliation plan of the mutations needed to converge, and
translate that plan into executor change files for scripts/run_provision.py.
Execution always happens in the executor process, under change control, with
journaling and the protection guards at every step.

Everything private stays out of the manifest file itself: credentials live in
the agent's secret store, and the manifest refers to guests by identity and
shape, never by secret. fleet.yaml (the live copy) is gitignored;
fleet.example.yaml ships as the templated reference network.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import yaml

MANIFEST_SCHEMA_VERSION = 2
SUPPORTED_VERSIONS = (1, 2)

KINDS = ("qemu", "lxc")
GUEST_REQUIRED_KEYS = ("vmid", "kind", "name", "cores", "memory_mb")
GUEST_OPTIONAL_KEYS = ("disk_gb", "rootfs", "ipconfig0", "ipconfig1", "tags",
                       "onboot", "startup", "ostemplate", "services", "note",
                       "managed", "passthrough_disks", "data_disks",
                       "template_id", "vlan", "os_type")
DEFAULTS_KEYS = ("bridge", "storage", "pool", "vlan", "os_type",
                 "ssh_public_key", "onboot", "startup")
_STARTUP_RE = re.compile(
    r"^((order=\d{1,3})(,up=\d{1,3})?(,down=\d{1,3})?"
    r"|(up=\d{1,3})(,down=\d{1,3})?|(down=\d{1,3}))$")

_VMID_RE = re.compile(r"^\d{2,9}$")
_IPCONFIG_RE = re.compile(
    r"^ip=\d{1,3}(\.\d{1,3}){3}/\d{1,2}(,gw=\d{1,3}(\.\d{1,3}){3})?$")
_SSH_PUBKEY_RE = re.compile(r"^ssh-(ed25519|rsa) [A-Za-z0-9+/=]+ [A-Za-z0-9-]{1,64}$")
_GIB = 1024 ** 3


def _require_mapping(value: Any, what: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ValueError(f"{what} must be a mapping")
    return value


def load_manifest(path: str | Path) -> dict[str, Any]:
    """Load and validate a fleet manifest (schema v1 or v2)."""
    raw = Path(path).read_text(encoding="utf-8")
    manifest = yaml.safe_load(raw)
    if not isinstance(manifest, dict):
        raise ValueError("manifest must be a mapping")
    if manifest.get("version") not in SUPPORTED_VERSIONS:
        raise ValueError(
            f"unsupported manifest version: {manifest.get('version')} "
            f"(supported: {', '.join(str(v) for v in SUPPORTED_VERSIONS)})")
    if not isinstance(manifest.get("node"), str) or not manifest["node"]:
        raise ValueError("manifest.node is required")
    if "network" in manifest:
        network = _require_mapping(manifest["network"], "manifest.network")
        for key, value in network.items():
            if not isinstance(key, str) or not isinstance(value, str):
                raise ValueError("manifest.network entries must be string: string")
    guests = manifest.get("guests")
    if not isinstance(guests, list) or not guests:
        raise ValueError("manifest.guests must be a non-empty list")
    defaults = manifest.get("defaults") or {}
    if not isinstance(defaults, dict):
        raise ValueError("manifest.defaults must be a mapping")
    seen: set[int] = set()
    for guest in guests:
        if not isinstance(guest, dict):
            raise ValueError("each guest must be a mapping")
        for key in GUEST_REQUIRED_KEYS:
            if key not in guest:
                raise ValueError(f"guest missing required key: {key}")
        unknown = set(guest) - set(GUEST_REQUIRED_KEYS) - set(GUEST_OPTIONAL_KEYS)
        if unknown:
            raise ValueError(f"guest has unknown keys: {sorted(unknown)}")
        vmid = int(guest["vmid"])
        if not _VMID_RE.match(str(guest["vmid"])):
            raise ValueError(f"guest {vmid}: vmid must be a 2-9 digit number")
        if vmid in seen:
            raise ValueError(f"duplicate guest vmid: {vmid}")
        seen.add(vmid)
        if guest["kind"] not in KINDS:
            raise ValueError(f"guest {vmid}: kind must be one of {KINDS}")
        managed = guest.get("managed", True)
        if not isinstance(managed, bool):
            raise ValueError(f"guest {vmid}: managed must be a boolean")
        if "template_id" in guest and not _VMID_RE.match(str(guest["template_id"])):
            raise ValueError(f"guest {vmid}: template_id must be a 2-9 digit vmid")
        if "ostemplate" in guest and not isinstance(guest["ostemplate"], str):
            raise ValueError(f"guest {vmid}: ostemplate must be a string")
        if "services" in guest:
            services = guest["services"]
            if (not isinstance(services, list)
                    or not all(isinstance(s, str) and s for s in services)):
                raise ValueError(f"guest {vmid}: services must be a list of names")
        for key in ("ipconfig0", "ipconfig1"):
            if key in guest and not _IPCONFIG_RE.match(str(guest[key])):
                raise ValueError(f"guest {vmid}: {key} must look like ip=a.b.c.d/nn,gw=e.f.g.h")
        if "onboot" in guest and str(guest["onboot"]) not in ("0", "1"):
            raise ValueError(f"guest {vmid}: onboot must be 0 or 1")
        if "startup" in guest and not _STARTUP_RE.match(str(guest["startup"])):
            raise ValueError(
                f"guest {vmid}: startup must look like order=<n>,up=<s>,down=<s>")
        if "data_disks" in guest:
            disks = guest["data_disks"]
            if not isinstance(disks, list):
                raise ValueError(f"guest {vmid}: data_disks must be a list")
            for disk in disks:
                _require_mapping(disk, f"guest {vmid} data_disks entry")
                if not isinstance(disk.get("name"), str) or not disk.get("name"):
                    raise ValueError(f"guest {vmid}: data disk needs a name")
                size = disk.get("size_gb")
                if not isinstance(size, int) or isinstance(size, bool) or size <= 0:
                    raise ValueError(f"guest {vmid}: data disk {disk.get('name')!r} "
                                     "needs a positive integer size_gb")
        if "passthrough_disks" in guest:
            passthrough = guest["passthrough_disks"]
            if not isinstance(passthrough, list):
                raise ValueError(f"guest {vmid}: passthrough_disks must be a list")
            for disk in passthrough:
                _require_mapping(disk, f"guest {vmid} passthrough_disks entry")
                by_id = str(disk.get("by_id", ""))
                if not by_id.startswith("/dev/disk/by-id/") or not disk.get("guest_dev"):
                    raise ValueError(f"guest {vmid}: passthrough disk needs "
                                     "by_id (/dev/disk/by-id/...) and guest_dev")
    return manifest


def _live_int(live: dict[str, Any], *keys: str) -> Any:
    for key in keys:
        if live.get(key) is not None:
            return live[key]
    return None


def reconcile_plan(manifest: dict[str, Any],
                   live_guests: list[dict[str, Any]]) -> dict[str, Any]:
    """Diff the manifest's desired state against live Proxmox guests.

    Returns a plan the agent turns into executor changes. Guests marked
    `managed: false` are observed only. Unmanaged live guests are reported,
    never deleted; deletion is always an explicit operator act. Drift
    detection covers cores, memory and power state; disk size differences are
    reported in `disk_drift` (informational, includes any data disks) and are
    never auto-applied. Entries that cannot be expressed as a safe executor
    change land in `blocked` with a reason.
    """
    live_by_id: dict[int, dict[str, Any]] = {}
    for guest in live_guests:
        if isinstance(guest, dict) and guest.get("vmid") is not None:
            live_by_id[int(guest["vmid"])] = guest

    plan: dict[str, Any] = {
        "create": [], "configure": [], "start": [], "stop": [],
        "unmanaged_live": [], "missing_from_node": [],
        "blocked": [], "disk_drift": [],
    }
    defaults = manifest.get("defaults") or {}
    for guest in manifest["guests"]:
        vmid = int(guest["vmid"])
        managed = guest.get("managed", True)
        live = live_by_id.get(vmid)
        if live is None:
            if managed:
                reason = _creation_blocker(guest)
                if reason:
                    plan["blocked"].append({"vmid": vmid, "name": guest["name"],
                                            "reason": reason})
                    continue
                entry = {
                    "vmid": vmid, "kind": guest["kind"], "name": guest["name"],
                    "cores": guest["cores"], "memory_mb": guest["memory_mb"],
                    "disk_gb": guest.get("disk_gb"),
                    "rootfs": guest.get("rootfs"),
                    "ostemplate": guest.get("ostemplate"),
                    "template_id": (str(guest["template_id"])
                                    if guest.get("template_id") is not None else None),
                    "ipconfig0": guest.get("ipconfig0"),
                    "tags": guest.get("tags"),
                    "pool": guest.get("pool", defaults.get("pool")),
                }
                plan["create"].append(entry)
            else:
                plan["missing_from_node"].append({"vmid": vmid,
                                                  "name": guest["name"],
                                                  "managed": False})
            continue
        if not managed:
            continue
        # Shape drift: cores and memory (the values a configure change can
        # safely set). Disk size drift is reported, never auto-applied.
        drift: dict[str, Any] = {}
        cpus = _live_int(live, "cpus")
        if cpus is not None and guest.get("cores") and int(cpus) != int(guest["cores"]):
            drift["cores"] = guest["cores"]
        memory = _live_int(live, "max_memory_bytes", "maxmem")
        if memory is not None and guest.get("memory_mb") \
                and int(memory) != int(guest["memory_mb"]) * 1024 * 1024:
            drift["memory_mb"] = guest["memory_mb"]
        # Host-reboot autostart drift, when the live row carries the fields
        # (guest config reads do; cluster inventory rows may not).
        want_onboot = _default_or(guest, defaults, "onboot")
        if want_onboot is not None and live.get("onboot") is not None \
                and str(live["onboot"]) != str(want_onboot):
            drift["onboot"] = str(want_onboot)
        want_startup = _default_or(guest, defaults, "startup")
        if want_startup is not None and live.get("startup") is not None \
                and str(live["startup"]) != str(want_startup):
            drift["startup"] = str(want_startup)
        if drift:
            plan["configure"].append({"vmid": vmid, "name": guest["name"],
                                      "entries": drift})
        disk_bytes = _live_int(live, "max_disk_bytes", "maxdisk")
        if disk_bytes is not None and guest.get("disk_gb"):
            live_gb = int(disk_bytes) // _GIB
            want_gb = int(guest["disk_gb"])
            if abs(live_gb - want_gb) >= 1:
                plan["disk_drift"].append({
                    "vmid": vmid, "name": guest["name"],
                    "live_gb": live_gb, "manifest_gb": want_gb,
                    "note": "informational; includes any data disks; "
                            "resize is a separate reviewed change"})
        if live.get("status") == "stopped":
            plan["start"].append({"vmid": vmid, "name": guest["name"]})

    for vmid, live in sorted(live_by_id.items()):
        if not any(int(g["vmid"]) == vmid for g in manifest["guests"]):
            plan["unmanaged_live"].append({
                "vmid": vmid, "name": str(live.get("name", "")),
                "status": str(live.get("status", "")),
                "template": bool(live.get("template", False)),
                "note": "live guest not in the manifest; observed, never touched"})
    plan["converged"] = not any(plan[key] for key in
                                ("create", "configure", "start", "stop", "blocked"))
    return plan


def _creation_blocker(guest: dict[str, Any]) -> str | None:
    """Why this guest cannot be expressed as a creation recipe, if at all."""
    if guest["kind"] == "qemu" and not guest.get("template_id"):
        return ("qemu create requires template_id: the executor clones a "
                "cloud-init template; build one first (template recipe class)")
    if guest["kind"] == "lxc" and not guest.get("ostemplate"):
        return "lxc create requires ostemplate (e.g. local:vztmpl/debian-12-standard_...)"
    return None


def _default_or(guest: dict[str, Any], defaults: dict[str, Any], key: str) -> Any:
    return guest.get(key, defaults.get(key))


def plan_to_changes(plan: dict[str, Any], manifest: dict[str, Any]) -> dict[str, Any]:
    """Translate a reconcile plan into executor change files.

    Returns {"changes": [...], "warnings": [...]}. Each change dict carries
    change_id, target, action, diff and plan_hash: the exact format
    scripts/run_provision.py consumes. Every diff is validated with the
    executor's own strict parsers before it is emitted; anything the executor
    would refuse is dropped into warnings instead. Guests whose vmid is in
    the configured protected set never emit changes.
    """
    from .change_control import Change
    from .site_config import protected_vmids

    from .executor.proxmox_provision import (
        ProvisionRefused,
        parse_configure_recipe,
        parse_recipe,
        parse_vm_recipe,
    )

    warnings: list[str] = []
    changes: list[dict[str, Any]] = []
    defaults = manifest.get("defaults") or {}
    guests_by_id = {int(g["vmid"]): g for g in manifest["guests"]}
    protected = protected_vmids()

    ssh_key = defaults.get("ssh_public_key")
    if ssh_key is not None and not _SSH_PUBKEY_RE.match(str(ssh_key)):
        warnings.append("defaults.ssh_public_key is not a valid public key "
                        "(placeholder?); guests will be created without the "
                        "agent key until it is set")
        ssh_key = None

    def _emit(target: str, action: str, diff: str, vmid: int, label: str) -> None:
        change_id = f"fleet-{vmid}-{action}"
        change = Change(change_id, target, action, diff)
        changes.append({
            "change_id": change_id, "target": target, "action": action,
            "diff": diff, "plan_hash": change.plan_hash(), "note": label,
        })

    def _target(guest: dict[str, Any]) -> str:
        base = "vm" if guest["kind"] == "qemu" else "ct"
        return f"proxmox:{base}:{int(guest['vmid'])}"

    def _guard(vmid: int) -> bool:
        if vmid in protected:
            warnings.append(
                f"guest {vmid} is in the protected VMID set; no change was "
                "emitted (remove it from the protected set only as a "
                "deliberate operator decision)")
            return True
        return False

    # Creation first, then configuration, then lifecycle: the executor order.
    for entry in plan.get("create", []):
        vmid = int(entry["vmid"])
        guest = guests_by_id[vmid]
        if _guard(vmid):
            continue
        target = _target(guest)
        try:
            if guest["kind"] == "lxc":
                lines = [
                    f"vmid: {vmid}",
                    f"hostname: {guest['name']}",
                    f"cores: {guest['cores']}",
                    f"memory_mb: {guest['memory_mb']}",
                ]
                if guest.get("disk_gb") is not None:
                    lines.append(f"disk_gb: {guest['disk_gb']}")
                lines += [
                    f"bridge: {_default_or(guest, defaults, 'bridge')}",
                    f"vlan_id: {_default_or(guest, defaults, 'vlan') or '0'}",
                    f"ostemplate: {guest['ostemplate']}",
                    f"storage: {_default_or(guest, defaults, 'storage')}",
                ]
                if ssh_key:
                    lines.append(f"ssh_public_key: {ssh_key}")
                pool = _default_or(guest, defaults, "pool")
                if pool:
                    lines.append(f"pool: {pool}")
                diff = "\n".join(lines)
                parse_recipe(diff)
            else:
                lines = [
                    f"vmid: {vmid}",
                    f"name: {guest['name']}",
                    f"cores: {guest['cores']}",
                    f"memory_mb: {guest['memory_mb']}",
                    f"template_id: {guest['template_id']}",
                    f"bridge: {_default_or(guest, defaults, 'bridge')}",
                    f"vlan_id: {_default_or(guest, defaults, 'vlan') or '0'}",
                    f"os_disk_gb: {guest['disk_gb']}",
                    f"storage: {_default_or(guest, defaults, 'storage')}",
                ]
                if ssh_key:
                    lines.append(f"ssh_public_key: {ssh_key}")
                pool = _default_or(guest, defaults, "pool")
                if pool:
                    lines.append(f"pool: {pool}")
                data_disks = guest.get("data_disks") or []
                if data_disks:
                    lines.append(f"data_disk_gb: {int(data_disks[0]['size_gb'])}")
                    if len(data_disks) > 1:
                        warnings.append(
                            f"guest {vmid}: the creation recipe attaches one "
                            f"data disk; {len(data_disks) - 1} additional "
                            "data disk(s) need a follow-up attach change")
                diff = "\n".join(lines)
                parse_vm_recipe(diff)
        except ProvisionRefused as exc:
            warnings.append(f"guest {vmid}: creation change refused by the "
                            f"executor schema ({exc}); nothing was emitted")
            continue
        _emit(target, "create", diff, vmid, "create from manifest")
        for key in ("ipconfig0", "ipconfig1"):
            if guest.get(key):
                conf_diff = f"{key}: {guest[key]}"
                try:
                    parse_configure_recipe(conf_diff)
                except ProvisionRefused:
                    warnings.append(f"guest {vmid}: {key} value does not match "
                                    "the executor schema; nothing was emitted")
                    continue
                _emit(target, "configure", conf_diff, vmid, f"set {key}")

    for entry in plan.get("configure", []):
        vmid = int(entry["vmid"])
        guest = guests_by_id.get(vmid)
        if guest is None:
            continue
        if _guard(vmid):
            continue
        lines = [f"{key}: {value}" for key, value in entry["entries"].items()]
        diff = "\n".join(lines)
        try:
            parse_configure_recipe(diff)
        except ProvisionRefused as exc:
            warnings.append(f"guest {vmid}: configure change refused by the "
                            f"executor schema ({exc}); nothing was emitted")
            continue
        _emit(_target(guest), "configure", diff, vmid, "shape drift from manifest")

    for entry in plan.get("start", []):
        vmid = int(entry["vmid"])
        guest = guests_by_id.get(vmid)
        if guest is None or _guard(vmid):
            continue
        _emit(_target(guest), "start", "", vmid, "manifest wants the guest running")

    for entry in plan.get("stop", []):
        vmid = int(entry["vmid"])
        guest = guests_by_id.get(vmid)
        if guest is None or _guard(vmid):
            continue
        _emit(_target(guest), "stop", "", vmid, "manifest wants the guest stopped")

    return {"changes": changes, "warnings": warnings}


def load_and_reconcile(path: str | Path,
                       live_guests: list[dict[str, Any]]) -> dict[str, Any]:
    manifest = load_manifest(path)
    return reconcile_plan(manifest, live_guests)
