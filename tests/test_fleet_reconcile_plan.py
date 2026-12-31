"""Manifest reconcile plans must translate into executor-acceptable changes.

The bridge under test: fleet_manifest.plan_to_changes emits change dicts in
the exact format scripts/run_provision.py consumes, whose diff text parses
with the provisioning executor's strict recipe parsers. Anything the executor
would refuse must never be emitted; it lands in the plan's blocked list or in
warnings instead.
"""
from __future__ import annotations

import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))

from watchkeep.change_control import Change  # noqa: E402
from watchkeep.executor.proxmox_provision import (  # noqa: E402
    ProvisionRefused,
    parse_configure_recipe,
    parse_recipe,
    parse_vm_recipe,
)
from watchkeep.fleet_manifest import (  # noqa: E402
    load_manifest,
    plan_to_changes,
    reconcile_plan,
)

MANIFEST = """\
version: 2
node: pve
defaults:
  bridge: vmbr0
  storage: local-lvm
  pool: watchkeep-fleet
  vlan: "0"
guests:
  - vmid: 100
    kind: qemu
    name: pfsense
    cores: 2
    memory_mb: 4096
    managed: false
  - vmid: 131
    kind: lxc
    name: uptime-kuma
    cores: 1
    memory_mb: 1024
    disk_gb: 8
    ostemplate: local:vztmpl/debian-12-standard_12.12-1_amd64.tar.zst
  - vmid: 120
    kind: qemu
    name: nas
    cores: 2
    memory_mb: 3072
    disk_gb: 24
    template_id: 9000
    ipconfig0: "ip=192.168.10.120/24,gw=192.168.10.1"
  - vmid: 140
    kind: qemu
    name: nvr
    cores: 4
    memory_mb: 6144
    disk_gb: 32
"""

LIVE = [
    {"vmid": 100, "name": "pfsense", "status": "running", "cpus": 2,
     "maxmem": 4 * 1024 ** 3},
]


class PlanToChangesTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.path = Path(self._tmp.name) / "fleet.yaml"
        self.path.write_text(MANIFEST, encoding="utf-8")
        self.manifest = load_manifest(self.path)
        self.plan = reconcile_plan(self.manifest, LIVE)
        self.result = plan_to_changes(self.plan, self.manifest)
        self.changes = self.result["changes"]
        self.by_target = {}
        for change in self.changes:
            self.by_target.setdefault((change["target"], change["action"]), []).append(change)

    def tearDown(self):
        self._tmp.cleanup()

    def test_lxc_create_diff_parses_with_executor(self):
        entries = self.by_target[("proxmox:ct:131", "create")]
        self.assertEqual(len(entries), 1)
        recipe = parse_recipe(entries[0]["diff"])
        self.assertEqual(recipe["hostname"], "uptime-kuma")
        self.assertEqual(recipe["cores"], "1")
        self.assertEqual(recipe["ostemplate"],
                         "local:vztmpl/debian-12-standard_12.12-1_amd64.tar.zst")

    def test_qemu_create_diff_parses_with_executor(self):
        entries = self.by_target[("proxmox:vm:120", "create")]
        recipe = parse_vm_recipe(entries[0]["diff"])
        self.assertEqual(recipe["template_id"], "9000")
        self.assertEqual(recipe["os_disk_gb"], "24")
        self.assertEqual(recipe["memory_mb"], "3072")

    def test_created_guest_gets_ipconfig_configure(self):
        entries = self.by_target[("proxmox:vm:120", "configure")]
        self.assertEqual(len(entries), 1)
        recipe = parse_configure_recipe(entries[0]["diff"])
        self.assertEqual(recipe["ipconfig0"], "ip=192.168.10.120/24,gw=192.168.10.1")

    def test_blocked_guest_emits_no_change(self):
        plan = reconcile_plan(self.manifest, LIVE)
        self.assertTrue(any(b["vmid"] == 140 for b in plan["blocked"]))
        targets = {c["target"] for c in self.changes}
        self.assertNotIn("proxmox:vm:140", targets)

    def test_unmanaged_guest_never_emits_changes(self):
        targets = {c["target"] for c in self.changes}
        self.assertNotIn("proxmox:vm:100", targets)

    def test_stopped_guest_gets_start_change(self):
        live = LIVE + [{"vmid": 131, "name": "uptime-kuma", "status": "stopped",
                        "cpus": 1, "maxmem": 1024 * 1024 * 1024}]
        plan = reconcile_plan(self.manifest, live)
        result = plan_to_changes(plan, self.manifest)
        starts = [c for c in result["changes"]
                  if c["target"] == "proxmox:ct:131" and c["action"] == "start"]
        self.assertEqual(len(starts), 1)
        self.assertEqual(starts[0]["diff"], "")

    def test_drift_configure_change_parses(self):
        live = LIVE + [{"vmid": 120, "name": "nas", "status": "running",
                        "cpus": 8, "maxmem": 8 * 1024 ** 3}]
        plan = reconcile_plan(self.manifest, live)
        result = plan_to_changes(plan, self.manifest)
        conf = [c for c in result["changes"]
                if c["target"] == "proxmox:vm:120" and c["action"] == "configure"]
        self.assertEqual(len(conf), 1)
        recipe = parse_configure_recipe(conf[0]["diff"])
        self.assertEqual(recipe["cores"], "2")
        self.assertEqual(recipe["memory_mb"], "3072")

    def _manifest_with_autostart(self):
        text = MANIFEST.replace(
            '    ipconfig0: "ip=192.168.10.120/24,gw=192.168.10.1"\n',
            '    ipconfig0: "ip=192.168.10.120/24,gw=192.168.10.1"\n'
            '    onboot: "1"\n'
            '    startup: order=2,up=15,down=60\n')
        self.path.write_text(text, encoding="utf-8")
        return load_manifest(self.path)

    def test_autostart_drift_emits_configure(self):
        manifest = self._manifest_with_autostart()
        live = LIVE + [{"vmid": 120, "name": "nas", "status": "running",
                        "cpus": 2, "maxmem": 3072 * 1024 * 1024,
                        "onboot": 0, "startup": "order=9"}]
        plan = reconcile_plan(manifest, live)
        result = plan_to_changes(plan, manifest)
        conf = [c for c in result["changes"]
                if c["target"] == "proxmox:vm:120" and c["action"] == "configure"]
        self.assertEqual(len(conf), 1)
        recipe = parse_configure_recipe(conf[0]["diff"])
        self.assertEqual(recipe["onboot"], "1")
        self.assertEqual(recipe["startup"], "order=2,up=15,down=60")

    def test_autostart_matching_emits_no_configure(self):
        manifest = self._manifest_with_autostart()
        live = LIVE + [{"vmid": 120, "name": "nas", "status": "running",
                        "cpus": 2, "maxmem": 3072 * 1024 * 1024,
                        "onboot": 1, "startup": "order=2,up=15,down=60"}]
        plan = reconcile_plan(manifest, live)
        result = plan_to_changes(plan, manifest)
        conf = [c for c in result["changes"]
                if c["target"] == "proxmox:vm:120" and c["action"] == "configure"]
        self.assertEqual(conf, [])

    def test_invalid_startup_value_rejected_at_load(self):
        text = MANIFEST.replace(
            '    ipconfig0: "ip=192.168.10.120/24,gw=192.168.10.1"\n',
            '    ipconfig0: "ip=192.168.10.120/24,gw=192.168.10.1"\n'
            '    startup: order=1; rm -rf /\n')
        self.path.write_text(text, encoding="utf-8")
        with self.assertRaises(ValueError):
            load_manifest(self.path)

    def test_every_change_carries_a_plan_hash(self):
        for change in self.changes:
            expected = Change(change["change_id"], change["target"],
                              change["action"], change["diff"]).plan_hash()
            self.assertEqual(change["plan_hash"], expected)

    def test_placeholder_ssh_key_warns_and_is_omitted(self):
        text = MANIFEST.replace('  vlan: "0"\n',
                                '  vlan: "0"\n  ssh_public_key: REPLACE_WITH_YOUR_SSH_PUBLIC_KEY\n')
        self.path.write_text(text, encoding="utf-8")
        manifest = load_manifest(self.path)
        plan = reconcile_plan(manifest, LIVE)
        result = plan_to_changes(plan, manifest)
        self.assertTrue(result["warnings"])
        lxc = [c for c in result["changes"] if c["target"] == "proxmox:ct:131"]
        self.assertNotIn("ssh_public_key", parse_recipe(lxc[0]["diff"]))

    def test_protected_vmid_guest_never_emits_changes(self):
        text = MANIFEST.replace(
            "  - vmid: 131\n    kind: lxc\n    name: uptime-kuma\n",
            "  - vmid: 150\n    kind: qemu\n    name: critical\n"
            "    cores: 2\n    memory_mb: 4096\n    disk_gb: 32\n"
            "    template_id: 9000\n")
        self.path.write_text(text, encoding="utf-8")
        manifest = load_manifest(self.path)
        plan = reconcile_plan(manifest, LIVE)
        with patch.dict(os.environ, {"WATCHKEEP_PROTECTED_VMIDS": "150"}):
            result = plan_to_changes(plan, manifest)
        targets = {c["target"] for c in result["changes"]}
        self.assertNotIn("proxmox:vm:150", targets)
        self.assertTrue(any("150" in w for w in result["warnings"]))

    def test_change_files_match_run_provision_format(self):
        for change in self.changes:
            for key in ("change_id", "target", "action", "diff"):
                self.assertIn(key, change)


class FleetPlanCliTests(unittest.TestCase):
    def test_cli_fleet_plan_fixture_mode(self):
        from watchkeep.cli import main as cli_main
        with tempfile.TemporaryDirectory() as d:
            manifest = Path(d) / "fleet.yaml"
            manifest.write_text(MANIFEST, encoding="utf-8")
            out_dir = Path(d) / "changes"
            stdout = io.StringIO()
            with redirect_stdout(stdout):
                code = cli_main(["fleet", "plan", "--manifest", str(manifest),
                                 "--out-dir", str(out_dir)])
            self.assertEqual(code, 0)
            payload = json.loads(stdout.getvalue())
            self.assertIn("plan", payload)
            self.assertIn("changes", payload)
            self.assertGreater(len(payload["changes"]), 0)
            files = sorted(out_dir.glob("*.json"))
            self.assertEqual(len(files), len(payload["changes"]))
            for path in files:
                spec = json.loads(path.read_text(encoding="utf-8"))
                for key in ("change_id", "target", "action", "diff"):
                    self.assertIn(key, spec)


if __name__ == "__main__":
    unittest.main()
