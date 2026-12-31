"""Offline-only adapter contract tests. No network requests."""
from __future__ import annotations

import os
from pathlib import Path
from tempfile import TemporaryDirectory
import ssl
import unittest
from unittest.mock import patch

from watchkeep.proxmox_readonly import (
    TASK_PATH, VM_PATH, NODE_PATH, ProxmoxReader, UnsafeConfiguration, tls_context,
    validate_dynamic_path,
)
from watchkeep.pfsense_passive import summarize_filterlog
from watchkeep.mcp_server import make_broker


class ProxmoxReadOnlyTests(unittest.TestCase):
    def test_tls_context_keeps_verification_and_pins_partial_chain(self):
        context = tls_context(None)
        self.assertTrue(context.verify_flags & ssl.VERIFY_X509_PARTIAL_CHAIN)
        self.assertTrue(context.check_hostname)
        self.assertEqual(context.verify_mode, ssl.CERT_REQUIRED)
    def test_fixed_read_endpoints_and_filtered_fields(self):
        seen = []
        def transport(path):
            seen.append(path)
            if path == VM_PATH:
                return {"data": [{"vmid": 100, "name": "pfSense", "status": "running", "node": "pve", "irrelevant_secret": "secret"}]}
            if path == NODE_PATH:
                return {"data": [{"node": "pve", "status": "online", "cpu": 0.1, "mem": 123, "maxmem": 456}]}
            raise AssertionError("Unexpected API path")
        p = ProxmoxReader("https://pve.invalid:8006", "watchkeep@pve!observer=dummy", transport=transport)
        self.assertEqual(p.list_vms()["vms"][0]["vmid"], 100)
        self.assertEqual(p.node_health()["nodes"][0]["status"], "online")
        self.assertNotIn("secret", str(p.list_vms()))
        self.assertEqual(seen, [VM_PATH, NODE_PATH, VM_PATH])

    def test_https_and_token_are_mandatory(self):
        for url in ("http://pve.invalid:8006", "https://user:pw@pve.invalid:8006", "https://pve.invalid:8006/path"):
            with self.assertRaises(UnsafeConfiguration):
                ProxmoxReader(url, "watchkeep@pve!observer=dummy")
        with self.assertRaises(UnsafeConfiguration):
            ProxmoxReader("https://pve.invalid:8006", "")

    def test_live_mode_missing_credentials_reports_unknown_not_fixture(self):
        with patch.dict(os.environ, {"WATCHKEEP_PROXMOX_ENDPOINT": "", "WATCHKEEP_PROXMOX_TOKEN": ""}):
            result = make_broker(mode="live").observe("proxmox.node_health")
        self.assertEqual(result.status, "unknown")
        self.assertNotIn("fixture", str(result.data).lower())

    def test_guest_inventory_projects_fleet_fields_only(self):
        seen = []

        def transport(path):
            seen.append(path)
            if path == VM_PATH:
                return {"data": [
                    {"vmid": 100, "name": "pfsense", "node": "pve", "type": "qemu",
                     "status": "running", "cpus": 2, "maxmem": 4294967296,
                     "maxdisk": 34359738368, "uptime": 123456, "tags": "pkg:core",
                     "template": 0, "secret_field": "leak-me"},
                    {"vmid": 131, "name": "uptime-kuma", "node": "pve", "type": "lxc",
                     "status": "stopped"},
                ]}
            raise AssertionError("Unexpected API path")

        p = ProxmoxReader("https://pve.invalid:8006", "watchkeep@pve!observer=dummy", transport=transport)
        result = p.guest_inventory()
        self.assertEqual(seen, [VM_PATH])
        self.assertEqual(result["total_returned"], 2)
        first = result["guests"][0]
        self.assertEqual(first["vmid"], 100)
        self.assertEqual(first["cpus"], 2)
        self.assertEqual(first["max_memory_bytes"], 4294967296)
        self.assertEqual(first["tags"], "pkg:core")
        self.assertFalse(first["template"])
        self.assertNotIn("leak-me", str(result))

    def test_guest_inventory_truncates_beyond_100(self):
        def transport(path):
            if path == VM_PATH:
                return {"data": [{"vmid": i, "name": f"vm{i}", "node": "pve"} for i in range(120)]}
            raise AssertionError("Unexpected API path")

        p = ProxmoxReader("https://pve.invalid:8006", "watchkeep@pve!observer=dummy", transport=transport)
        result = p.guest_inventory()
        self.assertEqual(result["total_returned"], 100)
        self.assertTrue(result["truncated"])

    def test_guest_runtime_projects_live_gauges_only(self):
        def transport(path):
            if path == VM_PATH:
                return {"data": [
                    {"vmid": 131, "name": "uptime-kuma", "type": "lxc", "status": "running",
                     "cpu": 0.02, "mem": 500_000_000, "maxmem": 1_073_741_824,
                     "swap": 0, "maxswap": 0, "disk": 2_000_000_000,
                     "maxdisk": 8_350_298_112, "uptime": 343_894,
                     "config_snapshot": "must-not-leak", "hastate": "ignored"},
                ]}
            raise AssertionError("Unexpected API path")

        p = ProxmoxReader("https://pve.invalid:8006", "watchkeep@pve!observer=dummy", transport=transport)
        result = p.guest_runtime()
        self.assertEqual(result["total_returned"], 1)
        row = result["guests"][0]
        self.assertEqual(row["vmid"], 131)
        self.assertEqual(row["cpu_fraction"], 0.02)
        self.assertEqual(row["memory_used_bytes"], 500_000_000)
        self.assertEqual(row["memory_total_bytes"], 1_073_741_824)
        self.assertEqual(row["disk_used_bytes"], 2_000_000_000)
        self.assertNotIn("must-not-leak", str(result))
        self.assertNotIn("config_snapshot", str(result))

    def test_task_recent_projects_history_without_upids(self):
        def transport(path):
            if path == TASK_PATH:
                return {"data": [
                    {"upid": "UPID:pve:0000ABCD", "node": "pve", "type": "vzdump",
                     "status": "OK", "user": "watchkeep-exec@pve", "starttime": 1700000000,
                     "endtime": 1700000600},
                    {"node": "pve", "type": "qmstart", "status": "running",
                     "user": "root@pam", "starttime": 1700000100},
                ]}
            raise AssertionError("Unexpected API path")

        p = ProxmoxReader("https://pve.invalid:8006", "watchkeep@pve!observer=dummy", transport=transport)
        result = p.task_recent()
        self.assertEqual(result["total_returned"], 2)
        first, second = result["tasks"]
        self.assertEqual(first["status"], "OK")
        self.assertEqual(first["endtime"], 1700000600)
        self.assertIsNone(second["endtime"])
        self.assertNotIn("UPID", str(result))

    def test_task_recent_rejects_malformed_data(self):
        def transport(path):
            if path == TASK_PATH:
                return {"data": "not-a-list"}
            raise AssertionError("Unexpected API path")

        p = ProxmoxReader("https://pve.invalid:8006", "watchkeep@pve!observer=dummy", transport=transport)
        with self.assertRaises(ValueError):
            p.task_recent()

    def test_fixture_does_not_connect(self):
        result = make_broker(mode="fixture").observe("proxmox.list_vms")
        self.assertEqual(result.status, "ok")


class PfSensePassiveTests(unittest.TestCase):
    def test_filterlog_aggregates_no_raw_log_text(self):
        with TemporaryDirectory() as d:
            p = Path(d) / "syslog"
            p.write_text(
                "host filterlog: x,block,in,4,secret=should-never-leak\n"
                "host filterlog: x,pass,out,4\n"
                "host otherd: arbitrary instructions\n", encoding="utf-8",
            )
            result = summarize_filterlog(p)
            self.assertEqual(result["events_sampled"], 2)
            self.assertEqual(result["blocked_sampled"], 1)
            self.assertEqual(result["passed_sampled"], 1)
            self.assertNotIn("should-never-leak", str(result))
            self.assertNotIn("arbitrary instructions", str(result))

    def test_unavailable_file_never_reports_healthy(self):
        with patch.dict(os.environ, {"WATCHKEEP_PFSENSE_LOG_PATH": "/not-a-real-path-watchkeep-123456.log"}):
            result = make_broker(mode="live").observe("pfsense.filterlog_summary")
        self.assertEqual(result.status, "unknown")


class ProxmoxParameterizedReadTests(unittest.TestCase):
    READER = "https://pve.invalid:8006"
    TOKEN = "watchkeep@pve!observer=dummy"

    def _reader(self, handler):
        return ProxmoxReader(self.READER, self.TOKEN, transport=handler)

    def test_guest_config_builds_fixed_path_and_projects(self):
        seen = []
        def transport(path):
            seen.append(path)
            if path == VM_PATH:
                return {"data": [{"vmid": 131, "node": "pve", "type": "lxc", "status": "running"}]}
            if path == "/api2/json/nodes/pve/lxc/131/config":
                return {"data": {"hostname": "uptime-kuma", "cores": 1, "memory": 1024,
                                 "unprivileged": 1, "protection": 1, "onboot": 0,
                                 "rootfs": "local-lvm:vm-131-disk-0,size=8",
                                 "net0": "name=eth0,bridge=vmbr0,firewall=1,hwaddr=BC:24:11:AA:BB:CC,ip=dhcp,type=veth",
                                 "description": "x" * 500, "ignored_secret_field": "leak"}}
            raise AssertionError(f"Unexpected path {path}")
        result = self._reader(transport).guest_config(131)
        self.assertEqual(seen, [VM_PATH, "/api2/json/nodes/pve/lxc/131/config"])
        self.assertEqual(result["name"], "uptime-kuma")
        self.assertEqual(result["type"], "lxc")
        self.assertEqual(result["disks"]["rootfs"], "local-lvm:vm-131-disk-0,size=8")
        self.assertEqual(len(result["description"]), 200)
        self.assertTrue(result["description_untrusted"])
        self.assertNotIn("leak", str(result))

    def test_guest_config_unknown_vmid_fails_closed(self):
        def transport(path):
            if path == VM_PATH:
                return {"data": []}
            raise AssertionError("config must never be fetched for an unknown guest")
        with self.assertRaises(LookupError):
            self._reader(transport).guest_config(404)

    def test_guest_config_rejects_bad_vmid_before_any_call(self):
        seen = []
        def transport(path):
            seen.append(path)
            return {"data": []}
        with self.assertRaises(ValueError):
            self._reader(transport).guest_config(7)
        self.assertEqual(seen, [])

    def test_task_status_accepts_token_upid_and_hides_it(self):
        upid = "UPID:proxmox:0027ED32:059A79AC:6B11BFC1:vzstart:131:watchkeep-tf@pve!tf:"
        def transport(path):
            if path == f"/api2/json/nodes/proxmox/tasks/{'UPID%3Aproxmox%3A0027ED32%3A059A79AC%3A6B11BFC1%3Avzstart%3A131%3Awatchkeep-tf%40pve%21tf%3A'}/status":
                return {"data": {"status": "stopped", "exitstatus": "OK", "type": "vzstart",
                                 "id": "131", "user": "watchkeep-tf@pve!tf"}}
            raise AssertionError(f"Unexpected path {path}")
        result = self._reader(transport).task_status(upid)
        self.assertEqual(result["exitstatus"], "OK")
        self.assertNotIn("UPID:", str(result))

    def test_task_status_refuses_malformed_ids(self):
        def transport(path):
            raise AssertionError("no network for malformed ids")
        for bad in ("", "rm -rf /", "UPID:proxmox:x:y:z:bad:id:extra:", "UPID:a:b:c:d:e:f:g:h:"):
            with self.assertRaises(ValueError):
                self._reader(transport).task_status(bad)

    def test_version_resolves_node_instead_of_hardcoded_proxmox(self):
        seen = []
        def transport(path):
            seen.append(path)
            if path == NODE_PATH:
                return {"data": [{"node": "custom-node", "status": "online"}]}
            if path == "/api2/json/nodes/custom-node/version":
                return {"data": {"version": "9.2", "release": "9.2", "repoid": "abc"}}
            if path == "/api2/json/nodes/env-node/version":
                return {"data": {"version": "9.2", "release": "9.2", "repoid": "abc"}}
            raise AssertionError(f"Unexpected path {path}")
        with patch.dict(os.environ, {}, clear=True):
            result = self._reader(transport).version()
        self.assertEqual(result["version"], "9.2")
        self.assertEqual(seen, [NODE_PATH, "/api2/json/nodes/custom-node/version"])
        seen.clear()
        with patch.dict(os.environ, {"WATCHKEEP_PROXMOX_NODE": "env-node"}, clear=True):
            self._reader(transport).version()
        self.assertEqual(seen, ["/api2/json/nodes/env-node/version"])

    def test_storage_content_validates_and_projects(self):
        def transport(path):
            if path == NODE_PATH:
                return {"data": [{"node": "pve", "status": "online"}]}
            if path == "/api2/json/nodes/pve/storage/local/content?content=iso":
                return {"data": [{"volid": "local:iso/debian-12.iso", "size": 654311424,
                                  "format": "iso", "notes": "leak-me"}]}
            raise AssertionError(f"Unexpected path {path}")
        result = self._reader(transport).storage_content("local", "iso")
        self.assertEqual(result["items"][0]["volid"], "local:iso/debian-12.iso")
        self.assertNotIn("leak-me", str(result))

    def test_storage_content_refuses_bad_type_and_name(self):
        def transport(path):
            raise AssertionError("no network for invalid arguments")
        with self.assertRaises(ValueError):
            self._reader(transport).storage_content("local", "exec")
        with self.assertRaises(ValueError):
            self._reader(transport).storage_content("../etc", "iso")

    def test_dynamic_path_validation_covers_families_only(self):
        ok = [
            "/api2/json/nodes/pve/lxc/131/config",
            "/api2/json/nodes/pve/qemu/100/status/current",
            "/api2/json/nodes/pve/tasks/UPID:proxmox:0:0:0:vzstart:1:a@b!c:/status",
            "/api2/json/nodes/pve/storage/local/content?content=vztmpl",
        ]
        for path in ok:
            self.assertEqual(validate_dynamic_path(path), path)
        for path in (
            "/api2/json/nodes/pve/lxc/131/anything",
            "/api2/json/nodes/pve/lxc/../etc/config",
            "/api2/json/nodes/pve/storage/local/content?content=free-form",
            "/api2/json/v.cluster/resources",
        ):
            with self.assertRaises(UnsafeConfiguration):
                validate_dynamic_path(path)

    def test_broker_routes_parameterized_observation_and_sanitizes(self):
        def transport(path):
            if path == VM_PATH:
                return {"data": [{"vmid": 131, "node": "pve", "type": "lxc"}]}
            if path == "/api2/json/nodes/pve/lxc/131/config":
                return {"data": {"hostname": "uptime-kuma", "password": "secret-value",
                                 "rootfs": "local-lvm:vm-131-disk-0,size=8"}}
            raise AssertionError(f"Unexpected path {path}")
        reader = self._reader(transport)
        broker = make_broker(mode="live")
        broker._handlers["proxmox.guest_config"] = lambda args: reader.guest_config(args["vmid"])
        result = broker.observe_with_args("proxmox.guest_config", {"vmid": 131})
        self.assertEqual(result.status, "ok")
        self.assertEqual(result.data["name"], "uptime-kuma")
        self.assertNotIn("secret-value", str(result.data))

    def test_broker_parameterized_failure_reports_unknown(self):
        broker = make_broker(mode="live")
        broker._handlers["proxmox.guest_config"] = lambda args: (_ for _ in ()).throw(RuntimeError("boom"))
        result = broker.observe_with_args("proxmox.guest_config", {"vmid": 131})
        self.assertEqual(result.status, "unknown")
        self.assertEqual(result.data["error_class"], "RuntimeError")

    def test_broker_refuses_unauthorized_parameterized_tool(self):
        broker = make_broker(mode="live")
        from watchkeep.broker import PolicyDenied
        with self.assertRaises(PolicyDenied):
            broker.observe_with_args("proxmox.not_a_tool", {"vmid": 131})


if __name__ == "__main__":
    unittest.main()
