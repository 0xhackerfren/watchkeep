"""Offline tests for the fleet manifest loader and reconciler."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from watchkeep.fleet_manifest import load_manifest, load_and_reconcile, reconcile_plan

MANIFEST = """\
version: 1
node: proxmox
defaults:
  bridge: vmbr0
  storage: local-lvm
  pool: watchkeep-fleet
  vlan: "0"
guests:
  - vmid: 120
    kind: qemu
    name: watchkeep-nas
    cores: 2
    memory_mb: 3072
    disk_gb: 24
    template_id: 9000
    managed: true
  - vmid: 100
    kind: qemu
    name: Pfsense
    cores: 2
    memory_mb: 4096
    managed: false
"""

LIVE = [
    {"vmid": 100, "name": "Pfsense", "status": "running", "cpus": 2,
     "maxmem": 4294967296},
    {"vmid": 120, "name": "watchkeep-nas", "status": "stopped", "cpus": 2,
     "maxmem": 3221225472},
    {"vmid": 999, "name": "stray-guest", "status": "running", "cpus": 1,
     "maxmem": 1073741824},
]


class ManifestLoadTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.path = Path(self._tmp.name) / "fleet.yaml"
        self.path.write_text(MANIFEST, encoding="utf-8")

    def tearDown(self):
        self._tmp.cleanup()

    def test_load_valid_manifest(self):
        manifest = load_manifest(self.path)
        self.assertEqual(manifest["version"], 1)
        self.assertEqual(len(manifest["guests"]), 2)

    def test_bad_version_refused(self):
        self.path.write_text(MANIFEST.replace("version: 1", "version: 9"),
                             encoding="utf-8")
        with self.assertRaises(ValueError):
            load_manifest(self.path)

    def test_duplicate_vmid_refused(self):
        self.path.write_text(MANIFEST + "\n  - vmid: 120\n    kind: qemu\n"
                             "    name: dup\n    cores: 1\n    memory_mb: 1\n",
                             encoding="utf-8")
        with self.assertRaises(ValueError):
            load_manifest(self.path)

    def test_missing_guest_key_refused(self):
        self.path.write_text(MANIFEST.replace("    memory_mb: 3072\n", ""),
                             encoding="utf-8")
        with self.assertRaises(ValueError):
            load_manifest(self.path)


class ReconcileTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.path = Path(self._tmp.name) / "fleet.yaml"
        self.path.write_text(MANIFEST, encoding="utf-8")

    def tearDown(self):
        self._tmp.cleanup()

    def test_converged_fleet_produces_empty_plan(self):
        manifest = load_manifest(self.path)
        live = [
            {"vmid": 100, "name": "Pfsense", "status": "running", "cpus": 2,
             "maxmem": 4294967296},
            {"vmid": 120, "name": "watchkeep-nas", "status": "running",
             "cpus": 2, "maxmem": 3221225472},
        ]
        plan = reconcile_plan(manifest, live)
        self.assertTrue(plan["converged"])
        self.assertEqual(plan["create"], [])
        self.assertEqual(plan["configure"], [])

    def test_missing_guest_becomes_create(self):
        manifest = load_manifest(self.path)
        live = [{"vmid": 100, "name": "Pfsense", "status": "running",
                 "cpus": 2, "maxmem": 4294967296}]
        plan = reconcile_plan(manifest, live)
        self.assertEqual(len(plan["create"]), 1)
        self.assertEqual(plan["create"][0]["vmid"], 120)
        self.assertFalse(plan["converged"])

    def test_shape_drift_becomes_configure(self):
        manifest = load_manifest(self.path)
        live = [{"vmid": 100, "name": "Pfsense", "status": "running",
                 "cpus": 2, "maxmem": 4294967296},
                {"vmid": 120, "name": "watchkeep-nas", "status": "running",
                 "cpus": 8, "maxmem": 8589934592}]
        plan = reconcile_plan(manifest, live)
        self.assertEqual(len(plan["configure"]), 1)
        self.assertEqual(plan["configure"][0]["entries"]["cores"], 2)
        self.assertEqual(plan["configure"][0]["entries"]["memory_mb"], 3072)

    def test_stopped_guest_becomes_start(self):
        manifest = load_manifest(self.path)
        live = [{"vmid": 100, "name": "Pfsense", "status": "running",
                 "cpus": 2, "maxmem": 4294967296},
                {"vmid": 120, "name": "watchkeep-nas", "status": "stopped",
                 "cpus": 2, "maxmem": 3221225472}]
        plan = reconcile_plan(manifest, live)
        self.assertEqual(len(plan["start"]), 1)
        self.assertEqual(plan["start"][0]["vmid"], 120)

    def test_unmanaged_guest_observed_never_deleted(self):
        manifest = load_manifest(self.path)
        live = [{"vmid": 100, "name": "Pfsense", "status": "running",
                 "cpus": 2, "maxmem": 4294967296},
                {"vmid": 120, "name": "watchkeep-nas", "status": "running",
                 "cpus": 2, "maxmem": 3221225472},
                {"vmid": 999, "name": "stray", "status": "running",
                 "cpus": 1, "maxmem": 1073741824}]
        plan = reconcile_plan(manifest, live)
        self.assertEqual(len(plan["unmanaged_live"]), 1)
        self.assertEqual(plan["unmanaged_live"][0]["vmid"], 999)
        self.assertEqual(plan["create"], [])
        self.assertEqual(plan["configure"], [])

    def test_managed_guest_created_when_missing(self):
        manifest = load_manifest(self.path)
        live = [{"vmid": 100, "name": "Pfsense", "status": "running",
                 "cpus": 2, "maxmem": 4294967296}]
        plan = reconcile_plan(manifest, live)
        self.assertEqual(len(plan["create"]), 1)
        self.assertEqual(plan["create"][0]["vmid"], 120)

    def test_unmanaged_manifest_guest_never_created(self):
        manifest = load_manifest(self.path)
        live = [{"vmid": 100, "name": "Pfsense", "status": "running",
                 "cpus": 2, "maxmem": 4294967296}]
        # Remove the managed guest from the manifest so only pfSense remains.
        unmanaged_only = manifest
        unmanaged_only["guests"] = [
            g for g in unmanaged_only["guests"] if g["vmid"] != 120]
        plan = reconcile_plan(unmanaged_only, live)
        self.assertEqual(plan["create"], [])
        self.assertEqual(plan["configure"], [])
        # The unmanaged pfSense guest in the manifest is observed only.
        self.assertEqual(len(plan["unmanaged_live"]), 0)

    def test_end_to_end_load_and_reconcile(self):
        plan = load_and_reconcile(self.path, LIVE)
        self.assertIn("converged", plan)


V2_MANIFEST = """\
version: 2
node: pve
network:
  subnet: 192.168.10.0/24
  gateway: 192.168.10.1
defaults:
  bridge: vmbr0
  storage: local-lvm
  pool: watchkeep-fleet
  vlan: "0"
guests:
  - vmid: 110
    kind: qemu
    name: siem
    cores: 4
    memory_mb: 8192
    disk_gb: 80
    template_id: 9000
    data_disks:
      - name: blob
        size_gb: 32
    services: [wazuh-manager]
  - vmid: 100
    kind: qemu
    name: pfsense
    cores: 2
    memory_mb: 4096
    managed: false
"""


class ManifestV2Tests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.path = Path(self._tmp.name) / "fleet.yaml"
        self.path.write_text(V2_MANIFEST, encoding="utf-8")

    def tearDown(self):
        self._tmp.cleanup()

    def _write(self, text):
        self.path.write_text(text, encoding="utf-8")

    def test_v2_loads_with_network_section(self):
        manifest = load_manifest(self.path)
        self.assertEqual(manifest["version"], 2)
        self.assertEqual(manifest["network"]["gateway"], "192.168.10.1")

    def test_v1_still_loads(self):
        manifest = load_manifest(self.path)
        manifest["version"] = 1
        import yaml
        self.path.write_text(yaml.safe_dump(manifest), encoding="utf-8")
        self.assertEqual(load_manifest(self.path)["version"], 1)

    def test_unsupported_version_refused(self):
        self._write(V2_MANIFEST.replace("version: 2", "version: 3"))
        with self.assertRaises(ValueError):
            load_manifest(self.path)

    def test_data_disk_requires_name_and_size(self):
        self._write(V2_MANIFEST.replace("        size_gb: 32\n", ""))
        with self.assertRaises(ValueError):
            load_manifest(self.path)

    def test_template_id_must_be_numeric(self):
        self._write(V2_MANIFEST.replace("template_id: 9000", "template_id: debian-t"))
        with self.assertRaises(ValueError):
            load_manifest(self.path)

    def test_services_must_be_a_list(self):
        self._write(V2_MANIFEST.replace("services: [wazuh-manager]",
                                        "services: wazuh-manager"))
        with self.assertRaises(ValueError):
            load_manifest(self.path)

    def test_network_must_be_a_mapping(self):
        self._write(V2_MANIFEST.replace("network:\n  subnet: 192.168.10.0/24\n  gateway: 192.168.10.1\n",
                                        "network: nope\n"))
        with self.assertRaises(ValueError):
            load_manifest(self.path)

    def test_shipped_example_manifest_is_valid(self):
        example = Path(__file__).resolve().parents[1] / "fleet.example.yaml"
        manifest = load_manifest(example)
        self.assertEqual(manifest["version"], 2)
        kinds = {g["kind"] for g in manifest["guests"]}
        self.assertIn("lxc", kinds)
        self.assertIn("qemu", kinds)
        unmanaged = [g for g in manifest["guests"] if not g.get("managed", True)]
        self.assertEqual([g["vmid"] for g in unmanaged], [100])

    def test_shipped_example_has_no_real_addresses_or_keys(self):
        # Personal-range gating lives in the private repository's scrub gate;
        # this check covers only what the public tree can assert about itself.
        text = (Path(__file__).resolve().parents[1] / "fleet.example.yaml").read_text(encoding="utf-8")
        for pattern in ("home.arpa", "ssh-ed25519 AAAA",
                        "ssh-rsa AAAA", "/dev/disk/by-id/"):
            self.assertNotIn(pattern, text)


class ReconcileV2Tests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.path = Path(self._tmp.name) / "fleet.yaml"
        self.path.write_text(V2_MANIFEST, encoding="utf-8")

    def tearDown(self):
        self._tmp.cleanup()

    def test_unmanaged_missing_guest_is_only_reported(self):
        plan = load_and_reconcile(self.path, [])
        self.assertEqual([c["vmid"] for c in plan["create"]], [110])
        self.assertEqual(plan["missing_from_node"][0]["vmid"], 100)

    def test_qemu_create_requires_template_id(self):
        plan = load_and_reconcile(self.path, [])
        creates = {c["vmid"]: c for c in plan["create"]}
        self.assertIn(110, creates)
        self.assertEqual(creates[110]["template_id"], "9000")

    def test_qemu_without_template_id_is_blocked(self):
        text = V2_MANIFEST.replace("    template_id: 9000\n", "")
        self.path.write_text(text, encoding="utf-8")
        plan = load_and_reconcile(self.path, [])
        self.assertEqual(plan["create"], [])
        self.assertEqual(plan["blocked"][0]["vmid"], 110)
        self.assertIn("template_id", plan["blocked"][0]["reason"])

    def test_lxc_without_ostemplate_is_blocked(self):
        text = V2_MANIFEST + (
            "  - vmid: 131\n    kind: lxc\n    name: kuma\n"
            "    cores: 1\n    memory_mb: 1024\n")
        self.path.write_text(text, encoding="utf-8")
        plan = load_and_reconcile(self.path, [])
        self.assertEqual([b["vmid"] for b in plan["blocked"]], [131])

    def test_disk_drift_is_reported_not_configured(self):
        live = [{"vmid": 110, "name": "siem", "status": "running", "cpus": 4,
                 "maxmem": 8192 * 1024 * 1024, "maxdisk": 40 * 1024 ** 3}]
        plan = load_and_reconcile(self.path, live)
        self.assertEqual(plan["configure"], [])
        self.assertEqual(plan["disk_drift"][0]["vmid"], 110)
        self.assertEqual(plan["disk_drift"][0]["manifest_gb"], 80)

    def test_matching_disk_is_not_drift(self):
        live = [{"vmid": 110, "name": "siem", "status": "running", "cpus": 4,
                 "maxmem": 8192 * 1024 * 1024, "maxdisk": 80 * 1024 ** 3}]
        plan = load_and_reconcile(self.path, live)
        self.assertEqual(plan["disk_drift"], [])
        self.assertEqual(plan["configure"], [])

    def test_template_guests_are_never_reconciled(self):
        live = [{"vmid": 9000, "name": "debian-tmpl", "status": "stopped",
                 "template": True}]
        plan = load_and_reconcile(self.path, live)
        self.assertEqual([u["vmid"] for u in plan["unmanaged_live"]], [9000])


if __name__ == "__main__":
    unittest.main()