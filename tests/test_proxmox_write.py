"""Offline tests for the Proxmox write surface (MCP CRUD tools)."""
from __future__ import annotations

import json
import unittest
from pathlib import Path

from watchkeep.proxmox_write import ProxmoxWriter


def make_writer(existing=None, state=None):
    calls = []
    guest_state = {"running": False} if state is None else state

    def transport(method, path, query=None, form=None):
        calls.append((method, path, json.dumps(form, sort_keys=True) if form else None))
        if path == "/api2/json/cluster/resources" and method == "GET":
            entries = [dict(g) for g in (existing or [])]
            return {"data": entries}
        if path.endswith("/status/start") and method == "POST":
            guest_state["running"] = True
            return {"data": "UPID:proxmox:0000ABCD:0000ABCD:0000ABCD:qmstart:"
                            f"{path.split('/')[7]}:watchkeep-agent@pve!agent:"}
        if path.endswith("/status/stop") and method == "POST":
            guest_state["running"] = False
            return {"data": "UPID:proxmox:0000ABCD:0000ABCD:0000ABCD:qmstop:"
                            f"{path.split('/')[7]}:watchkeep-agent@pve!agent:"}
        if path.endswith("/status/reboot") and method == "POST":
            return {"data": "UPID:proxmox:0000ABCD:0000ABCD:0000ABCD:qmreboot:"
                            f"{path.split('/')[7]}:watchkeep-agent@pve!agent:"}
        if path.endswith("/qemu") and method == "POST":
            existing.append({"vmid": int(form["vmid"]), "name": form["name"]})
            return {"data": "UPID:proxmox:0000ABCD:0000ABCD:0000ABCD:qmcreate:"
                            f"{form['vmid']}:watchkeep-agent@pve!agent:"}
        if path == "/api2/json/nodes/proxmox/lxc" and method == "POST":
            existing.append({"vmid": int(form["vmid"]), "name": form["hostname"]})
            return {"data": "UPID:proxmox:0000ABCD:0000ABCD:0000ABCD:vzcreate:"
                            f"{form['vmid']}:watchkeep-agent@pve!agent:"}
        if path == "/api2/json/nodes/proxmox/lxc" and method == "POST":
            existing.append({"vmid": int(form["vmid"]), "name": form["hostname"]})
            return {"data": "UPID:proxmox:0000ABCD:0000ABCD:0000ABCD:vzcreate:"
                            f"{form['vmid']}:watchkeep-agent@pve!agent:"}
        if "/qemu/" in path and method == "DELETE":
            vmid = path.rstrip("/").split("/")[-1]
            return {"data": "UPID:proxmox:0000ABCD:0000ABCD:0000ABCD:qmdestroy:"
                            f"{vmid}:watchkeep-agent@pve!agent:"}
        if "/lxc/" in path and method == "DELETE":
            vmid = path.rstrip("/").split("/")[-1]
            return {"data": "UPID:proxmox:0000ABCD:0000ABCD:0000ABCD:vzdestroy:"
                            f"{vmid}:watchkeep-agent@pve!agent:"}
        if "/lxc/" in path and "/status/" in path and method == "POST":
            action = path.split("/")[-1]
            return {"data": f"UPID:proxmox:0000ABCD:0000ABCD:0000ABCD:vz{action}:"
                            f"{path.split('/')[7]}:watchkeep-agent@pve!agent:"}
        if path.endswith("/config") and method == "GET":
            return {"data": {k: v for k, v in guest_state.items()
                             if k != "running"}}
        if path.endswith("/config") and method == "PUT":
            if form and "delete" in form:
                guest_state.pop(form["delete"], None)
            for key, value in (form or {}).items():
                if key != "delete":
                    guest_state[key] = value
            return {"data": None}
        if path.endswith("/migrate") and method == "POST":
            return {"data": "UPID:proxmox:0000ABCD:0000ABCD:0000ABCD:qmigrate:"
                            f"{path.split('/')[7]}:watchkeep-agent@pve!agent:"}
        if "/snapshot" in path and method == "POST":
            return {"data": "UPID:proxmox:0000ABCD:0000ABCD:0000ABCD:snapshot:"
                            f"{path.split('/')[7]}:watchkeep-agent@pve!agent:"}
        if "/resize" in path and method == "PUT":
            guest_state[form["disk"] + "_size"] = form["size"]
            return {"data": None}
        if "/storage/" in path and "/content/" in path and method == "DELETE":
            return {"data": None}
        if path.endswith("/vzdump") and method == "POST":
            return {"data": "UPID:proxmox:0000ABCD:0000ABCD:0000ABCD:vzdump:"
                            f"{form['vmid']}:watchkeep-agent@pve!agent:"}
        if "/services/" in path and method == "PUT":
            return {"data": None}
        if "/tasks/" in path and path.endswith("/status"):
            return {"data": {"status": "stopped", "exitstatus": "OK"}}
        if path.startswith("/api2/json/pool/") and method == "PUT":
            return {"data": None}
        raise AssertionError(f"Unexpected call {method} {path}")

    ex = ProxmoxWriter("https://pve.invalid:8006", "watchkeep-agent@pve!agent=x",
                       "proxmox", transport=transport, sleep=lambda s: None)
    return ex, calls


class WriteSurfaceTests(unittest.TestCase):
    def setUp(self):
        self.existing = [{"vmid": 120, "name": "watchkeep-nas", "status": "running"}]

    def test_vm_start_stop_reboot(self):
        ex, calls = make_writer(existing=self.existing)
        start = ex.vm_start(120)
        self.assertTrue(start["ok"])
        stop = ex.vm_stop(120)
        self.assertTrue(stop["ok"])
        reboot = ex.vm_reboot(120)
        self.assertTrue(reboot["ok"])

    def test_vm_destroy_requires_confirmation(self):
        ex, calls = make_writer(existing=self.existing)
        with self.assertRaises(ValueError):
            ex.vm_destroy(120, confirm="yes")
        with self.assertRaises(ValueError):
            ex.vm_destroy(120, confirm="destroy-vm-999")

    def test_vm_destroy_refuses_pfSense(self):
        ex, calls = make_writer(existing=[{"vmid": 100, "name": "Pfsense"}])
        with self.assertRaises(ValueError):
            ex.vm_destroy(100, confirm="destroy-vm-100")

    def test_vm_destroy_with_correct_confirmation(self):
        ex, calls = make_writer(existing=self.existing)
        result = ex.vm_destroy(120, confirm="destroy-vm-120")
        self.assertTrue(result["ok"])

    def test_vm_create_refuses_collision(self):
        ex, calls = make_writer(existing=self.existing)
        with self.assertRaises(ValueError):
            ex.vm_create({"vmid": "120", "name": "x", "cores": "2",
                          "memory_mb": "4096", "bridge": "vmbr0",
                          "storage": "local-lvm", "disk_gb": "24",
                          "vlan": "0", "os_type": "l26"})

    def test_vm_create_validates_params(self):
        ex, calls = make_writer(existing=[])
        with self.assertRaises(ValueError):
            ex.vm_create({"vmid": "120", "name": "x", "cores": "99999",
                          "memory_mb": "4096", "bridge": "vmbr0",
                          "storage": "local-lvm", "disk_gb": "24",
                          "vlan": "0", "os_type": "l26"})

    def test_vm_set_validates_keys(self):
        ex, calls = make_writer(existing=self.existing)
        with self.assertRaises(ValueError):
            ex.vm_set(120, {"root_password": "hunter2"})
        result = ex.vm_set(120, {"onboot": "1", "cores": "2"})
        self.assertTrue(result["ok"])

    def test_pool_create_puts_pool(self):
        ex, calls = make_writer(existing=self.existing)
        result = ex.pool_create("example-pool")
        self.assertTrue(result["ok"])
        puts = [c for c in calls if c[0] == "PUT"]
        self.assertIn("/api2/json/pool/example-pool", [c[1] for c in puts])
        with self.assertRaises(ValueError):
            ex.pool_create("bad/name")

    def test_vm_set_quotes_sshkeys_for_api(self):
        # PVE rejects raw sshkeys values ("invalid urlencoded string");
        # the executor already quotes, vm_set must too.
        from urllib.parse import quote
        ex, calls = make_writer(existing=self.existing)
        key = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIGtest watchkeep-agent"
        result = ex.vm_set(120, {"ciuser": "root", "sshkeys": key})
        self.assertTrue(result["ok"])
        puts = [c for c in calls if c[0] == "PUT" and c[1].endswith("/config")]
        self.assertTrue(puts)
        form = json.loads(puts[-1][2])
        self.assertEqual(form["sshkeys"], quote(key, safe=""))
        self.assertEqual(form["ciuser"], "root")

    def test_storage_delete_requires_exact_confirm(self):
        ex, calls = make_writer(existing=self.existing)
        with self.assertRaises(ValueError):
            ex.storage_delete_content("local", "local:iso/debian.iso", "yes")
        result = ex.storage_delete_content(
            "local", "local:iso/debian.iso", "delete-content-local")
        self.assertTrue(result["ok"])
        deletes = [c for c in calls if c[0] == "DELETE" and "/storage/" in c[1]]
        self.assertTrue(deletes)

    def test_storage_delete_rejects_traversal_volid(self):
        ex, calls = make_writer(existing=self.existing)
        with self.assertRaises(ValueError):
            ex.storage_delete_content(
                "local", "local:iso/../../etc/passwd", "delete-content-local")

    def test_vm_backup_posts_vzdump(self):
        ex, calls = make_writer(existing=self.existing)
        result = ex.vm_backup(120, "local", "snapshot")
        self.assertTrue(result["ok"])
        posts = [c for c in calls if c[1].endswith("/vzdump")]
        self.assertTrue(posts)
        with self.assertRaises(ValueError):
            ex.vm_backup(120, "local", "explode")

    def test_node_service_denies_core_daemons(self):
        ex, calls = make_writer(existing=self.existing)
        with self.assertRaises(ValueError):
            ex.node_service("pveproxy", "stop")
        result = ex.node_service("spiceproxy", "restart")
        self.assertTrue(result["ok"])
        with self.assertRaises(ValueError):
            ex.node_service("spiceproxy", "dance")

    def test_vm_migrate_posts_and_refuses_pfsense(self):
        ex, calls = make_writer(existing=self.existing)
        result = ex.vm_migrate(120, "pve2", online=True)
        self.assertTrue(result["ok"])
        posts = [c for c in calls if c[0] == "POST" and c[1].endswith("/migrate")]
        self.assertTrue(posts)
        self.assertIn('"target": "pve2"', posts[0][2] or "")
        ex100, _ = make_writer(existing=[{"vmid": 100, "name": "Pfsense"}])
        with self.assertRaises(ValueError):
            ex100.vm_migrate(100, "pve2")

    def test_vm_set_allows_extra_nic_slots(self):
        ex, calls = make_writer(existing=self.existing)
        result = ex.vm_set(120, {"net1": "virtio,bridge=vmbr0,tag=40"})
        self.assertTrue(result["ok"])
        with self.assertRaises(ValueError):
            ex.vm_set(120, {"net8": "virtio,bridge=vmbr0"})

    def test_vm_attach_new_disk_puts_create_spec(self):
        ex, calls = make_writer(existing=self.existing)
        result = ex.vm_attach_new_disk(120, "scsi2", "local-lvm", 512)
        self.assertTrue(result["ok"])
        puts = [c for c in calls if c[0] == "PUT"]
        self.assertTrue(any('"scsi2": "local-lvm:512"' in (c[2] or "")
                            for c in puts))

    def test_vm_attach_new_disk_refuses_occupied_slot(self):
        ex, calls = make_writer(
            existing=self.existing,
            state={"scsi2": "local-lvm:vm-120-disk-1,size=8G"})
        with self.assertRaises(ValueError):
            ex.vm_attach_new_disk(120, "scsi2", "local-lvm", 512)

    def test_vm_attach_new_disk_refuses_pfsense(self):
        ex, calls = make_writer(existing=[{"vmid": 100, "name": "Pfsense"}])
        with self.assertRaises(ValueError):
            ex.vm_attach_new_disk(100, "scsi2", "local-lvm", 512)

    def test_vm_attach_new_disk_validates_slot_and_size(self):
        ex, calls = make_writer(existing=self.existing)
        with self.assertRaises(ValueError):
            ex.vm_attach_new_disk(120, "ide0", "local-lvm", 512)
        with self.assertRaises(ValueError):
            ex.vm_attach_new_disk(120, "scsi2", "local-lvm", 0)

    def test_ct_create_and_destroy(self):
        ex, calls = make_writer(existing=[])
        create = ex.ct_create({
            "vmid": "130", "hostname": "tailscale", "cores": "1",
            "memory_mb": "1024", "rootfs": "local-lvm:8", "bridge": "vmbr0",
            "vlan": "0",
            "ostemplate": "local:vztmpl/debian-12-standard_12.12-1_amd64.tar.zst",
            "pool": "watchkeep-fleet",
            "ssh_public_key": "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIFakeTestKey"
                              "0000000000000000000000000000 key"})
        self.assertTrue(create["ok"])
        destroy = ex.ct_destroy(130, confirm="destroy-ct-130")
        self.assertTrue(destroy["ok"])

    def test_snapshot_and_rollback_confirmation(self):
        ex, calls = make_writer(existing=self.existing)
        snap = ex.vm_snapshot(120, "pre-upgrade")
        self.assertTrue(snap["ok"])
        with self.assertRaises(ValueError):
            ex.vm_rollback(120, "pre-upgrade", confirm="nope")
        rollback = ex.vm_rollback(120, "pre-upgrade", confirm="rollback-120")
        self.assertTrue(rollback["ok"])

    def test_resize_validates(self):
        ex, calls = make_writer(existing=self.existing)
        with self.assertRaises(ValueError):
            ex.vm_resize_disk(120, "scsi0", "9999X")
        resize = ex.vm_resize_disk(120, "scsi0", "32G")
        self.assertTrue(resize["ok"])


if __name__ == "__main__":
    unittest.main()