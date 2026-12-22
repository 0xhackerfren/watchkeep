"""Offline tests: Wazuh, PVE storage, NAS, backup evidence, watcher."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from datetime import datetime, timedelta, timezone
from watchkeep.wazuh_readonly import WazuhReader, WazuhConfigError, AGENT_PATH
from watchkeep.local_observers import nas_capacity, backup_last_tested_restore
from watchkeep.proxmox_readonly import ProxmoxReader, STORAGE_PATH
from watchkeep.watcher import collect_loop, save_snapshot
from watchkeep.mcp_server import make_broker

WINDOWS = os.name == "nt"


class WazuhTests(unittest.TestCase):
    def test_counts_no_names(self):
        api = {"error": 0, "data": {"total_affected_items": 3,
            "affected_items": [{"status": "active", "name": "secret1"},
                               {"status": "disconnected", "name": "secret2"},
                               {"status": "active", "name": "secret3"}]}}
        obj = WazuhReader("https://host.invalid:55000", "synthetic.jwt.token",
                          transport=lambda: api).agent_summary()
        self.assertEqual(obj["counts_sampled"]["active"], 2)
        self.assertFalse(obj["partial"])
        self.assertNotIn("secret", str(obj))
        self.assertEqual(AGENT_PATH, "/agents?limit=100&select=status")

    def test_fail_closed(self):
        for invalid in ({"error": 1, "data": {"affected_items": []}},
                        {"error": 0, "data": {"affected_items": []}},
                        {"error": 0, "data": {"total_affected_items": 3, "affected_items": "bad"}}):
            with self.assertRaises(ValueError):
                WazuhReader("https://host.invalid", "synthetic.jwt.token",
                            transport=lambda invalid=invalid: invalid).agent_summary()
        for endpoint in ("http://host.invalid", "https://x:y@host.invalid", "https://host.invalid/path"):
            with self.assertRaises(WazuhConfigError):
                WazuhReader(endpoint, "synthetic.jwt.token")

    def test_partial_page(self):
        obj = WazuhReader("https://host.invalid", "synthetic.jwt.token",
                          transport=lambda: {"error": 0, "data": {
                          "total_affected_items": 201, "affected_items": [{"status": "active"}]}}).agent_summary()
        self.assertTrue(obj["partial"])


class StorageTests(unittest.TestCase):
    def test_storage_read_is_fixed_endpoint(self):
        paths = []
        def transport(path):
            paths.append(path)
            return {"data": [{"storage": "local", "node": "pve", "disk": 12,
                              "maxdisk": 100, "private_key": "LEAK"}]}
        result = ProxmoxReader("https://pve.invalid", "user@pve!api=token", transport=transport).storage_summary()
        self.assertEqual(paths, [STORAGE_PATH])
        self.assertNotIn("LEAK", str(result))
        self.assertEqual(result["storage"][0]["used_bytes"], 12)


class NodeInventoryTests(unittest.TestCase):
    """Regression: node_disks/node_network/node_services called a missing
    _first_online_node helper, so every live read died with AttributeError
    while fixture mode (which never calls the reader) stayed green."""

    def _reader(self, nodes=None):
        paths = []

        def transport(path):
            paths.append(path)
            if path == "/api2/json/nodes":
                return {"data": nodes if nodes is not None else [
                    {"node": "oldnode", "status": "offline"},
                    {"node": "proxmox", "status": "online"}]}
            if path.endswith("/disks/list"):
                return {"data": [{"devpath": "/dev/sda", "model": "SSD",
                                  "serial": "S1", "size": 1000, "type": "ssd",
                                  "health": "PASSED", "wearout": 3,
                                  "used": "a", "private_key": "LEAK"}]}
            if path.endswith("/network"):
                return {"data": [{"iface": "vmbr0", "type": "bridge",
                                  "active": 1, "autostart": 1,
                                  "cidr": "192.168.10.10/24",
                                  "gateway": "192.168.10.1"}]}
            if path.endswith("/services"):
                return {"data": [{"unit": "pveproxy", "name": "PVE Proxy",
                                  "state": "running", "desc": "daemon"}]}
            raise AssertionError(f"unexpected path {path}")

        reader = ProxmoxReader("https://pve.invalid", "user@pve!api=token",
                               transport=transport)
        return reader, paths

    def test_node_disks_uses_first_online_node(self):
        with patch.dict(os.environ, {}, clear=True):
            reader, paths = self._reader()
            result = reader.node_disks()
        self.assertEqual(result["node"], "proxmox")
        self.assertEqual(result["disks"][0]["model"], "SSD")
        self.assertNotIn("LEAK", str(result))
        self.assertIn("/api2/json/nodes/proxmox/disks/list", paths)

    def test_node_network_and_services_project(self):
        with patch.dict(os.environ, {}, clear=True):
            reader, _ = self._reader()
            network = reader.node_network()
            services = reader.node_services()
        self.assertEqual(network["interfaces"][0]["iface"], "vmbr0")
        self.assertEqual(network["interfaces"][0]["cidr"], "192.168.10.10/24")
        self.assertEqual(services["services"][0]["state"], "running")

    def test_env_node_override_wins(self):
        with patch.dict(os.environ, {"WATCHKEEP_PROXMOX_NODE": "custom0"},
                        clear=True):
            reader, paths = self._reader()
            result = reader.node_disks()
        self.assertEqual(result["node"], "custom0")
        self.assertIn("/api2/json/nodes/custom0/disks/list", paths)

    def test_no_online_node_fails_closed(self):
        with patch.dict(os.environ, {}, clear=True):
            reader, _ = self._reader(
                nodes=[{"node": "oldnode", "status": "offline"}])
            with self.assertRaises(LookupError):
                reader.node_disks()


class LocalStatusTests(unittest.TestCase):
    def _write(self, folder, age=0):
        path = Path(folder) / "backup.json"
        path.write_text(json.dumps({
            "schema_version": "watchkeep.backup-status.v1",
            "generated_at": (datetime.now(timezone.utc) - timedelta(days=age)).isoformat(),
            "last_successful_backup_at": None,
            "last_restore_test_at": None,
            "repository": "off_host",
        }), encoding="utf-8")
        # Windows emulated mode bits only expose the read-only attribute, so a
        # "protected" report there means the read-only attribute is set (0o400).
        path.chmod(0o400 if WINDOWS else 0o600)
        return path

    def test_operator_report_only_and_bad_permissions(self):
        with tempfile.TemporaryDirectory() as folder:
            path = self._write(folder)
            with patch.dict(os.environ, {"WATCHKEEP_BACKUP_STATUS_PATH": str(path)}):
                report = backup_last_tested_restore()
                self.assertFalse(report["independently_verified"])
                path.chmod(0o666)
                with self.assertRaises(ValueError):
                    backup_last_tested_restore()

    def test_stale_becomes_unknown(self):
        with tempfile.TemporaryDirectory() as folder:
            path = self._write(folder, age=3)
            with patch.dict(os.environ, {"WATCHKEEP_BACKUP_STATUS_PATH": str(path)}):
                self.assertEqual(make_broker("live").observe("backup.last_tested_restore").status, "unknown")

    def test_unmounted_nas_is_not_healthy(self):
        with tempfile.TemporaryDirectory() as folder:
            with patch.dict(os.environ, {"WATCHKEEP_NAS_MOUNT_PATH": folder}):
                with patch("watchkeep.local_observers.os.path.ismount", return_value=False):
                    with self.assertRaises(ValueError):
                        nas_capacity()
                with patch("watchkeep.local_observers.os.path.ismount", return_value=True):
                    self.assertGreater(nas_capacity()["capacity_bytes"], 0)


class WatcherTests(unittest.TestCase):
    def test_one_cycle_fixture_and_private_file(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "snapshots.jsonl"
            self.assertEqual(collect_loop(mode="fixture", output=path, interval=60, iterations=1), 1)
            if WINDOWS:
                self.assertTrue(Path.home().resolve() in path.resolve().parents)
            else:
                self.assertFalse(path.stat().st_mode & 0o077)
            snap = json.loads(path.read_text().splitlines()[0])
            self.assertTrue(snap["simulation"])
            self.assertEqual(len(snap["evidence"]), 11)

    def test_symlink_and_rate_limit(self):
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / "target"
            target.write_text("unchanged")
            symlink = Path(folder) / "link"
            try:
                symlink.symlink_to(target)
            except OSError:
                # Windows without symlink privilege: a hard link aliases the
                # target file the same way and must also be refused.
                os.link(target, symlink)
            with self.assertRaises(ValueError):
                save_snapshot(symlink, {"simulation": True})
            self.assertEqual(target.read_text(), "unchanged")
            with self.assertRaises(ValueError):
                collect_loop(mode="fixture", output=Path(folder) / "snapshot", interval=0, iterations=1)


if __name__ == "__main__":
    unittest.main()
