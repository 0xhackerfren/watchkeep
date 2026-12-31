"""Offline tests for the Proxmox write surface (MCP CRUD tools)."""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from watchkeep.proxmox_write import ProxmoxWriter, journal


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

    def test_vm_and_ct_set_accept_startup_reject_hostile(self):
        ex, calls = make_writer(existing=self.existing)
        result = ex.vm_set(120, {"startup": "order=2,up=15,down=60"})
        self.assertTrue(result["ok"])
        with self.assertRaises(ValueError):
            ex.vm_set(120, {"startup": "order=1; rm -rf /"})
        ex2, _calls2 = make_writer(existing=[{"vmid": 131, "name": "uptime-kuma"}])
        result2 = ex2.ct_set(131, {"onboot": "1", "startup": "order=3,up=5,down=30"})
        self.assertTrue(result2["ok"])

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
        with patch.dict(os.environ,
                        {"WATCHKEEP_NODE_SERVICE_ALLOWLIST": "spiceproxy"}):
            result = ex.node_service("spiceproxy", "restart")
            self.assertTrue(result["ok"])
            with self.assertRaises(ValueError):
                ex.node_service("spiceproxy", "dance")
            with self.assertRaises(ValueError):
                ex.node_service("pveproxy", "stop")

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
        result = ex.vm_set(120, {"net1": "virtio,bridge=vmbr0,tag=30"})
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

    def _protected_existing(self):
        return [{"vmid": 100, "name": "Pfsense", "status": "running"},
                {"vmid": 120, "name": "watchkeep-nas", "status": "running"}]

    def test_protected_vm_start_stop_reboot_refused(self):
        ex, calls = make_writer(existing=self._protected_existing())
        for operation in (ex.vm_start, ex.vm_stop, ex.vm_reboot):
            with self.assertRaises(ValueError):
                operation(100)

    def test_protected_vm_set_resize_rollback_refused(self):
        ex, calls = make_writer(existing=self._protected_existing())
        with self.assertRaises(ValueError):
            ex.vm_set(100, {"onboot": "1"})
        with self.assertRaises(ValueError):
            ex.vm_resize_disk(100, "scsi0", "32G")
        with self.assertRaises(ValueError):
            ex.vm_rollback(100, "pre-upgrade", confirm="rollback-100")

    def test_protected_ct_operations_refused(self):
        ex, calls = make_writer(existing=self._protected_existing())
        with self.assertRaises(ValueError):
            ex.ct_start(100)
        with self.assertRaises(ValueError):
            ex.ct_stop(100)
        with self.assertRaises(ValueError):
            ex.ct_set(100, {"onboot": "1"})
        with self.assertRaises(ValueError):
            ex.ct_resize_disk(100, "32G")

    def test_protected_create_refuses_requested_vmid(self):
        ex, calls = make_writer(existing=[])
        with self.assertRaises(ValueError):
            ex.vm_create({"vmid": "100", "name": "x", "cores": "2",
                          "memory_mb": "4096", "bridge": "vmbr0",
                          "storage": "local-lvm", "disk_gb": "24",
                          "vlan": "0", "os_type": "l26",
                          "pool": "example-pool", "tags": ""})
        with self.assertRaises(ValueError):
            ex.ct_create({
                "vmid": "100", "hostname": "tailscale", "cores": "1",
                "memory_mb": "1024", "rootfs": "local-lvm:8",
                "bridge": "vmbr0", "vlan": "0",
                "ostemplate": "local:vztmpl/debian-12-standard_12.12-1_amd64.tar.zst",
                "pool": "watchkeep-fleet",
                "ssh_public_key": "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIFakeTestKey"
                                  "0000000000000000000000000000 key"})

    def test_protected_pool_add_remove_refused(self):
        ex, calls = make_writer(existing=self._protected_existing())
        with self.assertRaises(ValueError):
            ex.pool_add("example-pool", 100)
        with self.assertRaises(ValueError):
            ex.pool_remove("example-pool", 100)

    def test_protected_snapshot_and_backup_allowed(self):
        ex, calls = make_writer(existing=self._protected_existing())
        with tempfile.TemporaryDirectory() as tmp:
            journal_path = Path(tmp) / "write-journal.jsonl"
            with patch.dict(os.environ,
                            {"WATCHKEEP_WRITE_JOURNAL": str(journal_path)}):
                snap = ex.vm_snapshot(100, "pre-upgrade")
                self.assertTrue(snap["ok"])
                backup = ex.vm_backup(100, "local", "snapshot")
                self.assertTrue(backup["ok"])
            lines = journal_path.read_text(encoding="utf-8").splitlines()
            self.assertEqual(len(lines), 2)

    def test_vm_set_rejects_protection_key(self):
        ex, calls = make_writer(existing=self.existing)
        with self.assertRaises(ValueError):
            ex.vm_set(120, {"protection": "1"})
        with self.assertRaises(ValueError):
            ex.vm_set(120, {"protection": "0"})

    def test_ct_set_rejects_unprivileged_rootfs_protection(self):
        ex, calls = make_writer(existing=self.existing)
        with self.assertRaises(ValueError):
            ex.ct_set(120, {"unprivileged": "1"})
        with self.assertRaises(ValueError):
            ex.ct_set(120, {"unprivileged": "0"})
        with self.assertRaises(ValueError):
            ex.ct_set(120, {"rootfs": "local-lvm:16"})
        with self.assertRaises(ValueError):
            ex.ct_set(120, {"protection": "0"})
        result = ex.ct_set(120, {"onboot": "1", "cores": "2"})
        self.assertTrue(result["ok"])

    def test_node_service_default_deny(self):
        ex, calls = make_writer(existing=self.existing)
        with patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(ValueError):
                ex.node_service("spiceproxy", "restart")
        with patch.dict(os.environ,
                        {"WATCHKEEP_NODE_SERVICE_ALLOWLIST": "other-service"}):
            with self.assertRaises(ValueError):
                ex.node_service("spiceproxy", "restart")
        with patch.dict(os.environ,
                        {"WATCHKEEP_NODE_SERVICE_ALLOWLIST": ""}):
            with self.assertRaises(ValueError):
                ex.node_service("spiceproxy", "restart")

    def test_node_service_allowlisted_ok(self):
        ex, calls = make_writer(existing=self.existing)
        with patch.dict(os.environ,
                        {"WATCHKEEP_NODE_SERVICE_ALLOWLIST":
                         "other-service, spiceproxy"}):
            result = ex.node_service("spiceproxy", "restart")
            self.assertTrue(result["ok"])
        puts = [c for c in calls if "/services/" in c[1]]
        self.assertTrue(puts)

    def test_mutation_journals_hash_only(self):
        ex, calls = make_writer(existing=self.existing)
        with tempfile.TemporaryDirectory() as tmp:
            journal_path = Path(tmp) / "write-journal.jsonl"
            with patch.dict(os.environ,
                            {"WATCHKEEP_WRITE_JOURNAL": str(journal_path)}):
                result = ex.vm_start(120)
                self.assertTrue(result["ok"])
            lines = journal_path.read_text(encoding="utf-8").splitlines()
            self.assertEqual(len(lines), 1)
            record = json.loads(lines[0])
            self.assertEqual(set(record),
                             {"ts", "method", "path", "params_sha256"})
            self.assertEqual(record["method"], "POST")
            self.assertIn("/qemu/120/status/start", record["path"])
            self.assertEqual(len(record["params_sha256"]), 64)
            self.assertNotIn("watchkeep-agent@pve!agent=x", lines[0])
            self.assertNotIn("PVEAPIToken", lines[0])

    def test_mutation_journals_on_transport_exception(self):
        def failing_transport(method, path, query=None, form=None):
            raise RuntimeError("transport boom")

        ex = ProxmoxWriter("https://pve.invalid:8006",
                           "watchkeep-agent@pve!agent=x", "proxmox",
                           transport=failing_transport,
                           sleep=lambda s: None)
        with tempfile.TemporaryDirectory() as tmp:
            journal_path = Path(tmp) / "write-journal.jsonl"
            with patch.dict(os.environ,
                            {"WATCHKEEP_WRITE_JOURNAL": str(journal_path)}):
                with self.assertRaises(RuntimeError):
                    ex.vm_start(120)
            lines = journal_path.read_text(encoding="utf-8").splitlines()
            self.assertEqual(len(lines), 1)
            record = json.loads(lines[0])
            self.assertEqual(record["method"], "POST")
            self.assertNotIn("watchkeep-agent@pve!agent=x", lines[0])

    def test_get_guest_exists_does_not_journal(self):
        ex, calls = make_writer(existing=self.existing)
        with tempfile.TemporaryDirectory() as tmp:
            journal_path = Path(tmp) / "write-journal.jsonl"
            with patch.dict(os.environ,
                            {"WATCHKEEP_WRITE_JOURNAL": str(journal_path)}):
                self.assertTrue(ex._guest_exists(120))
            self.assertFalse(journal_path.exists())

    def test_journal_rejects_relative_path(self):
        with patch.dict(os.environ,
                        {"WATCHKEEP_WRITE_JOURNAL": "relative-journal.jsonl"}):
            with self.assertRaises(ValueError):
                journal({"method": "POST", "path": "/x"})

    def test_journal_rejects_symlink_file_and_parent(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            real_file = root / "real-journal.jsonl"
            real_file.write_text("", encoding="utf-8")
            link_file = root / "link-journal.jsonl"
            try:
                os.symlink(real_file, link_file)
            except OSError:
                self.skipTest("symlink creation not permitted")
            with patch.dict(os.environ,
                            {"WATCHKEEP_WRITE_JOURNAL": str(link_file)}):
                with self.assertRaises(ValueError):
                    journal({"method": "POST", "path": "/x"})
            real_dir = root / "real-dir"
            real_dir.mkdir()
            link_dir = root / "link-dir"
            try:
                os.symlink(real_dir, link_dir, target_is_directory=True)
            except OSError:
                self.skipTest("symlink creation not permitted")
            with patch.dict(os.environ,
                            {"WATCHKEEP_WRITE_JOURNAL":
                             str(link_dir / "journal.jsonl")}):
                with self.assertRaises(ValueError):
                    journal({"method": "POST", "path": "/x"})

    def test_journal_symlink_checks_without_fs_symlink(self):
        with tempfile.TemporaryDirectory() as tmp:
            journal_path = str(Path(tmp) / "journal.jsonl")
            parent = str(Path(tmp))
            with patch.dict(os.environ,
                            {"WATCHKEEP_WRITE_JOURNAL": journal_path}):
                with patch("os.path.islink", return_value=True):
                    with self.assertRaises(ValueError):
                        journal({"method": "POST", "path": "/x"})
                with patch("os.path.islink",
                           side_effect=lambda p: p == parent):
                    with self.assertRaises(ValueError):
                        journal({"method": "POST", "path": "/x"})

    def test_journal_unset_is_noop(self):
        with patch.dict(os.environ, {"WATCHKEEP_WRITE_JOURNAL": ""}):
            journal({"method": "POST", "path": "/x"})

    def test_vm_create_caps(self):
        ex, calls = make_writer(existing=[])
        base = {"vmid": "130", "name": "x", "cores": "2",
                "memory_mb": "4096", "bridge": "vmbr0",
                "storage": "local-lvm", "disk_gb": "24",
                "vlan": "0", "os_type": "l26",
                "pool": "example-pool", "tags": ""}
        with self.assertRaises(ValueError):
            ex.vm_create({**base, "cores": "257"})
        with self.assertRaises(ValueError):
            ex.vm_create({**base, "memory_mb": "1048577"})
        with self.assertRaises(ValueError):
            ex.vm_create({**base, "disk_gb": "65537"})
        boundary = ex.vm_create({**base, "cores": "256",
                                 "memory_mb": "1048576", "disk_gb": "65536"})
        self.assertTrue(boundary["ok"])

    def test_ct_create_caps(self):
        ex, calls = make_writer(existing=[])
        base = {"vmid": "130", "hostname": "tailscale", "cores": "1",
                "memory_mb": "1024", "rootfs": "local-lvm:8",
                "bridge": "vmbr0", "vlan": "0",
                "ostemplate": "local:vztmpl/debian-12-standard_12.12-1_amd64.tar.zst",
                "pool": "watchkeep-fleet",
                "ssh_public_key": "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIFakeTestKey"
                                  "0000000000000000000000000000 key"}
        with self.assertRaises(ValueError):
            ex.ct_create({**base, "cores": "257"})
        with self.assertRaises(ValueError):
            ex.ct_create({**base, "memory_mb": "1048577"})
        boundary = ex.ct_create({**base, "cores": "256",
                                 "memory_mb": "1048576"})
        self.assertTrue(boundary["ok"])

    def test_vm_resize_disk_caps(self):
        ex, calls = make_writer(existing=self.existing)
        with self.assertRaises(ValueError):
            ex.vm_resize_disk(120, "scsi0", "65537G")
        with self.assertRaises(ValueError):
            ex.vm_resize_disk(120, "scsi0", "1048577M")
        self.assertTrue(ex.vm_resize_disk(120, "scsi0", "65536G")["ok"])
        self.assertTrue(ex.vm_resize_disk(120, "scsi0", "1048576M")["ok"])

    def test_vm_attach_new_disk_cap(self):
        ex, calls = make_writer(existing=self.existing)
        with self.assertRaises(ValueError):
            ex.vm_attach_new_disk(120, "scsi2", "local-lvm", 65537)
        result = ex.vm_attach_new_disk(120, "scsi3", "local-lvm", 65536)
        self.assertTrue(result["ok"])

    def test_from_env_requires_node(self):
        env = {"WATCHKEEP_PROXMOX_ENDPOINT": "https://pve.invalid:8006",
               "WATCHKEEP_AGENT_TOKEN": "watchkeep-agent@pve!agent=x",
               "WATCHKEEP_PROXMOX_CA_FILE": ""}
        with patch.dict(os.environ, env, clear=True):
            with self.assertRaises(ValueError):
                ProxmoxWriter.from_env()

    def test_from_env_uses_env_node(self):
        env = {"WATCHKEEP_PROXMOX_ENDPOINT": "https://pve.invalid:8006",
               "WATCHKEEP_AGENT_TOKEN": "watchkeep-agent@pve!agent=x",
               "WATCHKEEP_PROXMOX_NODE": "pve-test",
               "WATCHKEEP_PROXMOX_CA_FILE": ""}
        with patch.dict(os.environ, env, clear=True):
            writer = ProxmoxWriter.from_env()
            self.assertEqual(writer._node, "pve-test")


if __name__ == "__main__":
    unittest.main()