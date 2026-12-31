"""Offline tests for the WATCHKEEP host shim v7 (the PVE control surface)."""
from __future__ import annotations

import importlib.util
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SHIM_PATH = ROOT / "deploy" / "host" / "watchkeep_shim.py"
INSTALLER_PATH = ROOT / "deploy" / "host" / "watchkeep_shim_install.sh"

_spec = importlib.util.spec_from_file_location("watchkeep_shim", SHIM_PATH)
shim = importlib.util.module_from_spec(_spec)
sys.modules["watchkeep_shim"] = shim
_spec.loader.exec_module(shim)


class ShimSurfaceTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        shim.LOG_PATH = str(Path(self._tmp.name) / "shim.log")
        self.calls = []

    def tearDown(self):
        self._tmp.cleanup()

    def _run(self, payload, sh_impl=None):
        """Inject the reader and the runner; run main; return parsed result."""
        original_sh = shim.sh
        original_reader = shim.read_input_with_deadline
        shim.sh = sh_impl if sh_impl is not None else (
            lambda argv: (self.calls.append(argv), (0, "ok", ""))[1])
        shim.read_input_with_deadline = (
            lambda seconds=10.0: json.dumps(payload).encode())
        buffer = io.StringIO()
        stdout = sys.stdout
        try:
            sys.stdout = buffer
            code = shim.main()
        finally:
            sys.stdout = stdout
            shim.sh = original_sh
            shim.read_input_with_deadline = original_reader
        out = buffer.getvalue()
        try:
            return code, json.loads(out), self.calls
        except json.JSONDecodeError:
            return code, {"raw": out[:200]}, self.calls

    def test_vm_start_builds_start_argv(self):
        code, result, calls = self._run(
            {"op": "vm.start", "params": {"vmid": "120"}})
        self.assertEqual(code, 0)
        self.assertEqual(calls[-1], [shim.QM, "start", "120"])
        self.assertTrue(result["ok"])

    def test_vm_clone_builds_exact_argv(self):
        code, result, calls = self._run({
            "op": "vm.clone",
            "params": {"template_id": "9000", "newid": "120",
                       "name": "watchkeep-nas", "storage": "local-lvm",
                       "pool": "watchkeep-fleet"}})
        self.assertEqual(code, 0)
        self.assertEqual(calls[-1], [shim.QM, "clone", "9000", "120",
                                     "--full", "1", "--name", "watchkeep-nas",
                                     "--storage", "local-lvm",
                                     "--pool", "watchkeep-fleet"])
        self.assertTrue(result["ok"])

    def test_vm_destroy_refuses_pfsense(self):
        code, result, calls = self._run(
            {"op": "vm.destroy", "params": {"vmid": "100"}})
        self.assertEqual(code, 2)
        self.assertEqual(calls, [])
        self.assertIn("protected", result.get("hint", ""))

    def test_vm_destroy_refuses_shared_template(self):
        code, result, calls = self._run(
            {"op": "vm.destroy", "params": {"vmid": "9000"}})
        self.assertEqual(code, 2)
        self.assertEqual(calls, [])

    def test_vm_set_validates_entries_against_allowlist(self):
        code, result, calls = self._run({
            "op": "vm.set",
            "params": {"vmid": "140",
                       "entries": {"cores": "4", "memory": "6144",
                                   "ipconfig0": "ip=192.168.10.140/24,gw=192.168.10.1"}}})
        self.assertEqual(code, 0)
        self.assertEqual(calls[-1][:3], [shim.QM, "set", "140"])

    def test_vm_set_rejects_hostile_value(self):
        code, result, calls = self._run({
            "op": "vm.set",
            "params": {"vmid": "140", "entries": {"description": "x; rm -rf /"}}})
        self.assertEqual(code, 2)
        self.assertEqual(calls, [])

    def test_vm_backup_builds_pvesh_argv(self):
        code, result, calls = self._run({
            "op": "vm.backup",
            "params": {"node": "proxmox", "vmid": "120",
                       "storage": "local", "mode": "snapshot"}})
        self.assertEqual(code, 0)
        self.assertEqual(calls[-1], [shim.PVESH, "create",
                                     "/nodes/proxmox/vzdump", "--vmid", "120",
                                     "--storage", "local",
                                     "--mode", "snapshot"])

    def test_storage_delete_content_confirm_and_traversal(self):
        code, result, calls = self._run({
            "op": "storage.delete-content",
            "params": {"node": "proxmox", "storage": "local",
                       "volid": "local:iso/debian.iso",
                       "confirm": "delete-content"}})
        self.assertEqual(code, 0)
        self.assertEqual(calls[-1], [shim.PVESH, "delete",
                                     "/nodes/proxmox/storage/local/content/"
                                     "local:iso/debian.iso"])
        self.calls = []
        for params in (
                {"node": "proxmox", "storage": "local",
                 "volid": "local:iso/debian.iso", "confirm": "yes"},
                {"node": "proxmox", "storage": "local",
                 "volid": "local:iso/../../etc/passwd",
                 "confirm": "delete-content"}):
            code, result, calls = self._run(
                {"op": "storage.delete-content", "params": params})
            self.assertEqual(code, 2)
            self.assertEqual(calls, [])
            self.calls = []

    def test_node_service_denies_core_daemons(self):
        code, result, calls = self._run({
            "op": "node.service",
            "params": {"node": "proxmox", "service": "pveproxy",
                       "action": "stop"}})
        self.assertEqual(code, 2)
        self.assertEqual(calls, [])
        code, result, calls = self._run({
            "op": "node.service",
            "params": {"node": "proxmox", "service": "spiceproxy",
                       "action": "restart"}})
        self.assertEqual(code, 0)
        self.assertEqual(calls[-1], [shim.PVESH, "put",
                                     "/nodes/proxmox/services/spiceproxy/restart"])

    def test_vm_migrate_builds_argv_and_refuses_pfsense(self):
        code, result, calls = self._run({
            "op": "vm.migrate",
            "params": {"vmid": "120", "target": "pve2", "online": "1"}})
        self.assertEqual(code, 0)
        self.assertEqual(calls[-1], [shim.QM, "migrate", "120", "pve2",
                                     "--online", "1"])
        self.calls = []
        code, result, calls = self._run({
            "op": "vm.migrate",
            "params": {"vmid": "100", "target": "pve2", "online": "0"}})
        self.assertEqual(code, 2)
        self.assertEqual(calls, [])

    def test_vm_attach_new_disk_builds_exact_argv(self):
        code, result, calls = self._run({
            "op": "vm.attach-new-disk",
            "params": {"vmid": "120", "disk": "scsi2",
                       "storage": "local-lvm", "size_gb": "512"}})
        self.assertEqual(code, 0)
        self.assertEqual(calls[-1], [shim.QM, "set", "120", "--scsi2",
                                     "local-lvm:512"])
        self.assertTrue(result["ok"])

    def test_vm_attach_new_disk_refuses_protected_and_template(self):
        for vmid in ("100", "9000"):
            code, result, calls = self._run({
                "op": "vm.attach-new-disk",
                "params": {"vmid": vmid, "disk": "scsi2",
                           "storage": "local-lvm", "size_gb": "512"}})
            self.assertEqual(code, 2)
            self.assertEqual(calls, [])

    def test_vm_attach_new_disk_rejects_bad_slot_size_storage(self):
        for params in (
                {"vmid": "120", "disk": "ide0", "storage": "local-lvm",
                 "size_gb": "512"},
                {"vmid": "120", "disk": "scsi2", "storage": "local-lvm",
                 "size_gb": "0"},
                {"vmid": "120", "disk": "scsi2", "storage": "local-lvm;rm",
                 "size_gb": "512"}):
            code, result, calls = self._run(
                {"op": "vm.attach-new-disk", "params": params})
            self.assertEqual(code, 2)
            self.assertEqual(calls, [])

    def test_vm_set_sshkeys_written_to_temp_file(self):
        # `qm set --sshkeys` takes a host file path, not an inline key.
        # The builder must materialize the validated inline value to a
        # temp file (public key material only) and pass its path.
        import os
        key = ("ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIGtestkeymaterial"
               " watchkeep-agent")
        code, result, calls = self._run({
            "op": "vm.set",
            "params": {"vmid": "150", "entries": {"sshkeys": key}}})
        self.assertEqual(code, 0)
        argv = calls[-1]
        idx = argv.index("--sshkeys")
        path = argv[idx + 1]
        self.assertNotEqual(path, key)
        try:
            with open(path, encoding="utf-8") as fh:
                self.assertEqual(fh.read(), key)
        finally:
            os.unlink(path)

    def test_pool_create_argv(self):
        code, result, calls = self._run({
            "op": "pool.create", "params": {"pool": "example-pool"}})
        self.assertEqual(code, 0)
        self.assertEqual(calls[-1][:3], [shim.PVESH, "create", "/pools"])
        self.assertIn("example-pool", calls[-1])

    def test_vm_set_allows_extra_nic_slots(self):
        code, result, calls = self._run({
            "op": "vm.set",
            "params": {"vmid": "120",
                       "entries": {"net1": "virtio,bridge=vmbr0,tag=30"}}})
        self.assertEqual(code, 0)
        self.calls = []
        code, result, calls = self._run({
            "op": "vm.set",
            "params": {"vmid": "120",
                       "entries": {"net8": "virtio,bridge=vmbr0"}}})
        self.assertEqual(code, 2)
        self.assertEqual(calls, [])

    def test_vm_set_allows_scsi2_disk_specs(self):
        for spec in ("local-lvm:512", "local-lvm:vm-120-disk-1"):
            code, result, calls = self._run({
                "op": "vm.set",
                "params": {"vmid": "120", "entries": {"scsi2": spec}}})
            self.assertEqual(code, 0)
            self.assertEqual(calls[-1][:3], [shim.QM, "set", "120"])

    def test_ct_create_builds_full_argv(self):
        code, result, calls = self._run({
            "op": "ct.create",
            "params": {"vmid": "130", "hostname": "tailscale", "cores": "1",
                       "memory": "1024", "rootfs": "local-lvm:8",
                       "bridge": "vmbr0", "vlan": "0",
                       "ostemplate": "local:vztmpl/"
                                     "debian-12-standard_12.12-1_amd64.tar.zst",
                       "pool": "watchkeep-fleet",
                       "ssh_public_key": "ssh-ed25519 "
                                         "AAAAC3NzaC1lZDI1NTE5AAAAIFakeTestKey"
                                         "0000000000000000000000000000 key"}})
        self.assertEqual(code, 0)
        argv = calls[-1]
        self.assertEqual(argv[0], shim.PCT)
        self.assertIn("--unprivileged", argv)
        self.assertIn("--protection", argv)

    def test_pct_dev0_only_allows_tun(self):
        code, result, calls = self._run(
            {"op": "ct.set-dev0", "params": {"vmid": "130", "device": "/dev/sda"}})
        self.assertEqual(code, 2)
        self.assertEqual(calls, [])
        code, result, calls = self._run(
            {"op": "ct.set-dev0", "params": {"vmid": "130",
                                             "device": "/dev/net/tun"}})
        self.assertEqual(code, 0)
        self.assertEqual(calls[-1], [shim.PCT, "set", "130", "-dev0",
                                     "/dev/net/tun"])

    def test_pool_add_guest_noop_when_member_exists(self):
        def pool_reader(argv):
            self.calls.append(argv)
            if argv[1] == "get" and "/pool/" in argv[2]:
                return 0, json.dumps({"members": [{"vmid": 120}]}), ""
            if argv[1] == "set" and "/pool/" in argv[2]:
                return 0, json.dumps({"note": "set"}), ""
            return 1, "", "unexpected"

        code, result, calls = self._run(
            {"op": "pool.add-guest",
             "params": {"pool": "watchkeep-fleet", "vmid": "120"}},
            sh_impl=pool_reader)
        self.assertEqual(code, 0)
        self.assertTrue(result.get("noop"))

    def test_unknown_op_refused(self):
        code, result, calls = self._run({"op": "rm.rf", "params": {}})
        self.assertEqual(code, 2)
        self.assertEqual(calls, [])

    def test_journal_records_hashes_not_inputs(self):
        self._run({"op": "vm.start", "params": {"vmid": "120"}})
        entries = [json.loads(line) for line in
                   Path(shim.LOG_PATH).read_text(encoding="utf-8").splitlines()]
        self.assertEqual(len(entries), 1)
        record = entries[0]
        self.assertEqual(record["op"], "vm.start")
        self.assertIn("input_sha256", record)
        self.assertNotIn("params", record)
        self.assertNotIn("vmid", record)

    def test_registry_covers_full_surface(self):
        expected = {
            "vm.create-blank", "vm.clone", "vm.destroy", "vm.start", "vm.stop",
            "vm.reboot", "vm.set", "vm.resize-disk", "vm.import-disk",
            "vm.template-flag", "vm.attach-disk", "vm.attach-new-disk",
            "vm.detach-disk", "vm.snapshot", "vm.migrate", "vm.backup",
            "vm.guest-exec", "storage.delete-content", "node.service",
            "ct.create", "ct.destroy", "ct.start", "ct.stop", "ct.set",
            "ct.resize-disk", "ct.set-dev0", "ct.guest-exec",
            "pool.add-guest", "pool.create",
        }
        self.assertEqual(set(shim.REGISTRY), expected)

    def test_ct_guest_exec_status_builds_fixed_pct_exec_argv(self):
        code, result, calls = self._run({
            "op": "ct.guest-exec",
            "params": {"vmid": "130", "recipe": "tailscale-status"}})
        self.assertEqual(code, 0)
        self.assertTrue(result["ok"])
        argv = calls[-1]
        self.assertEqual(argv[:5], [shim.PCT, "exec", "130", "--", "/bin/bash"])
        self.assertEqual(argv[5], "-lc")
        self.assertIn("NO_TAILSCALE_CLI", argv[6])
        self.assertIn("BackendState", argv[6])
        self.assertNotIn("advertise-routes", argv[6])

    def test_ct_guest_exec_setup_embeds_validated_routes_only(self):
        code, _result, calls = self._run({
            "op": "ct.guest-exec",
            "params": {"vmid": "130", "recipe": "tailscale-setup",
                       "routes": "192.168.10.0/24"}})
        self.assertEqual(code, 0)
        script = calls[-1][6]
        self.assertIn("--advertise-routes=192.168.10.0/24", script)
        self.assertIn("/root/.watchkeep-tailscale-authkey", script)
        self.assertNotIn("--authkey=", script)

    def test_ct_guest_exec_rejects_shell_metachars_in_routes(self):
        code, _result, calls = self._run({
            "op": "ct.guest-exec",
            "params": {"vmid": "130", "recipe": "tailscale-setup",
                       "routes": "192.168.10.0/24; rm -rf /"}})
        self.assertEqual(code, 2)
        self.assertEqual(calls, [])

    def test_ct_guest_exec_recipe_and_param_rules(self):
        bad_params = [
            {"vmid": "130", "recipe": "rm-rf"},
            {"vmid": "130", "recipe": "tailscale-setup"},
            {"vmid": "130", "recipe": "tailscale-status",
             "routes": "192.168.10.0/24"},
            {"vmid": "130", "recipe": "tailscale-status", "args": "id"},
            {"vmid": "100", "recipe": "tailscale-status"},
        ]
        for params in bad_params:
            code, _result, calls = self._run(
                {"op": "ct.guest-exec", "params": params})
            self.assertEqual(code, 2, params)
            self.assertEqual(calls, [], params)

    def test_ct_set_net1_second_nic_with_tag_and_static_ip(self):
        code, _result, calls = self._run({
            "op": "ct.set",
            "params": {"vmid": "130", "entries": {
                "net1": "name=eth1,bridge=vmbr0,tag=60,"
                        "ip=192.168.60.2/24,gw=192.168.60.1"}}})
        self.assertEqual(code, 0)
        self.assertEqual(calls[-1], [
            shim.PCT, "set", "130", "--net1",
            "name=eth1,bridge=vmbr0,tag=60,ip=192.168.60.2/24,gw=192.168.60.1"])

    def test_ct_set_net1_rejects_shell_metachars(self):
        code, _result, calls = self._run({
            "op": "ct.set",
            "params": {"vmid": "130", "entries": {
                "net1": "name=eth1,bridge=vmbr0; rm -rf /"}}})
        self.assertEqual(code, 2)
        self.assertEqual(calls, [])

    def test_vm_and_ct_set_accept_startup_reject_hostile(self):
        code, _result, calls = self._run({
            "op": "vm.set",
            "params": {"vmid": "120", "entries": {
                "onboot": "1", "startup": "order=2,up=15,down=60"}}})
        self.assertEqual(code, 0)
        self.assertIn("--startup", calls[-1])
        self.assertIn("order=2,up=15,down=60", calls[-1])
        code, _result, calls = self._run({
            "op": "ct.set",
            "params": {"vmid": "130", "entries": {
                "startup": "order=2,up=10,down=30"}}})
        self.assertEqual(code, 0)
        self.assertIn("--startup", calls[-1])
        before = len(calls)
        code, _result, calls = self._run({
            "op": "vm.set",
            "params": {"vmid": "120", "entries": {
                "startup": "order=1; rm -rf /"}}})
        self.assertEqual(code, 2)
        self.assertEqual(len(calls), before)

    def test_vm_guest_exec_rejects_args_traversal_and_extras(self):
        original = shim.RECIPE_DIR
        shim.RECIPE_DIR = str(self._tmp.name)
        try:
            Path(self._tmp.name, "nas_bootstrap.sh").write_text("#!/bin/bash\n", encoding="utf-8")
            bad_params = [
                {"vmid": "120", "recipe": "nas_bootstrap", "args": "; rm -rf /"},
                {"vmid": "120", "recipe": "nas_bootstrap", "args": "x"},
                {"vmid": "120", "recipe": "../evil"},
                {"vmid": "120", "recipe": "nas_bootstrap", "extra": "x"},
            ]
            for params in bad_params:
                before = len(self.calls)
                code, _result, calls = self._run(
                    {"op": "vm.guest-exec", "params": params})
                self.assertEqual(code, 2, params)
                self.assertEqual(len(calls), before, params)
        finally:
            shim.RECIPE_DIR = original

    def test_vm_guest_exec_clean_call_builds_fixed_argv(self):
        original = shim.RECIPE_DIR
        shim.RECIPE_DIR = str(self._tmp.name)
        try:
            Path(self._tmp.name, "nas_bootstrap.sh").write_text("#!/bin/bash\n", encoding="utf-8")
            code, result, calls = self._run({
                "op": "vm.guest-exec",
                "params": {"vmid": "120", "recipe": "nas_bootstrap"}})
        finally:
            shim.RECIPE_DIR = original
        self.assertEqual(code, 0)
        self.assertTrue(result["ok"])
        self.assertEqual(calls[-1], [
            shim.QM, "guest", "exec", "120", "--", "/bin/bash", "-lc",
            "/usr/local/share/watchkeep-recipes/nas_bootstrap.sh"])

    def test_empty_input_returns_error_fast(self):
        original_reader = shim.read_input_with_deadline
        shim.read_input_with_deadline = lambda seconds=10.0: b""
        buffer = io.StringIO()
        stdout = sys.stdout
        try:
            sys.stdout = buffer
            code = shim.main()
        finally:
            sys.stdout = stdout
            shim.read_input_with_deadline = original_reader
        self.assertEqual(code, 2)


class InstallerSyncTests(unittest.TestCase):
    def test_installer_embeds_the_canonical_shim(self):
        canonical = SHIM_PATH.read_text(encoding="utf-8")
        lines = INSTALLER_PATH.read_text(encoding="utf-8").splitlines()
        start_idx = next(i for i, line in enumerate(lines)
                         if line.endswith("<<'EOF_SHIM'"))
        end_idx = next(i for i, line in enumerate(lines)
                       if i > start_idx and line == "EOF_SHIM")
        embedded = "\n".join(lines[start_idx + 1:end_idx]).rstrip("\n") + "\n"
        self.assertEqual(embedded, canonical)

    def test_embedded_shim_first_line_is_python_shebang(self):
        """Regression: a bash shebang on the shim makes the host execute the
        python source as a shell script."""
        lines = INSTALLER_PATH.read_text(encoding="utf-8").splitlines()
        start_idx = next(i for i, line in enumerate(lines)
                         if line.endswith("<<'EOF_SHIM'"))
        self.assertEqual(lines[start_idx + 1], "#!/usr/bin/python3")

    def test_installer_embeds_the_shim_public_key(self):
        pub = ROOT / "secrets" / "watchkeep_host_shim_key.pub"
        if not pub.exists():
            self.skipTest("host shim keypair not present in secrets/")
        key_body = pub.read_text(encoding="utf-8").strip().split()[1]
        self.assertIn(key_body[:40], INSTALLER_PATH.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
