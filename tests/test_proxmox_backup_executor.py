"""Offline tests for the backup-only Proxmox executor. No network calls."""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from watchkeep.change_control import Change, ChangeError
from watchkeep.executor.proxmox_backup import (
    BackupFailed, ProxmoxBackupExecutor, run_baseline,
)
from watchkeep.proxmox_readonly import UnsafeConfiguration

ENDPOINT = "https://192.168.10.10:8006"
TOKEN = "watchkeep-exec@pve!executor=00000000-0000-0000-0000-000000000000"
UPID = "UPID:proxmox:0000ABCD:00123456:6789ABCD:vzdump:110:watchkeep-exec@pve:"
STORAGE = "nas-backup"


class FakeProxmox:
    """Scripted transport. Records calls; models storage listings and task outcomes."""

    def __init__(self, storage_type="nfs", task_status="OK", size=1024, volumes=None):
        self.storage_type = storage_type
        self.task_status = task_status
        self.size = size
        self.volumes = list(volumes or [])
        self.calls: list[tuple[str, str]] = []
        self.forms: list[dict] = []

    def __call__(self, method, path, query, form):
        self.calls.append((method, path))
        if method == "GET" and path == f"/api2/json/storage/{STORAGE}":
            return {"data": {"type": self.storage_type}}
        if method == "GET" and path == f"/api2/json/nodes/proxmox/storage/{STORAGE}/content":
            vmid = query["vmid"]
            return {"data": [
                {"volid": v, "size": self.size, "vmid": vmid}
                for v in self.volumes if v.startswith(f"{STORAGE}:backup/vzdump-qemu-{vmid}-")
            ]}
        if method == "POST" and path == "/api2/json/nodes/proxmox/vzdump":
            self.forms.append(form)
            vmid = form["vmid"]
            self.volumes.append(f"{STORAGE}:backup/vzdump-qemu-{vmid}-2026_11_29-09_00_00.vma.zst")
            return {"data": UPID}
        if method == "GET" and path == f"/api2/json/nodes/proxmox/tasks/{UPID}/status":
            return {"data": {"status": "stopped", "exitstatus": self.task_status}}
        raise AssertionError(f"unexpected call {method} {path}")


def make(fake: FakeProxmox, storage: str = STORAGE, endpoint: str = ENDPOINT) -> ProxmoxBackupExecutor:
    return ProxmoxBackupExecutor(endpoint, TOKEN, "proxmox", storage, transport=fake,
                                 sleep=lambda s: None, poll_limit=3, poll_seconds=0)


class ConstructorGuards(unittest.TestCase):
    def test_refuses_local_datastores_as_backup_target(self):
        for name in ("local", "local-lvm"):
            with self.assertRaises(UnsafeConfiguration):
                make(FakeProxmox(), storage=name)

    def test_refuses_plain_http_or_embedded_credentials(self):
        with self.assertRaises(UnsafeConfiguration):
            make(FakeProxmox(), endpoint="http://192.168.10.10:8006")
        with self.assertRaises(UnsafeConfiguration):
            make(FakeProxmox(), endpoint="https://user:pass@192.168.10.10:8006")

    def test_refuses_missing_token_shape(self):
        with self.assertRaises(UnsafeConfiguration):
            ProxmoxBackupExecutor(ENDPOINT, "no-equals-sign", "proxmox", STORAGE, transport=FakeProxmox())


class BackupFlow(unittest.TestCase):
    def test_backup_returns_the_single_new_volume(self):
        fake = FakeProxmox()
        volid = make(fake).backup("proxmox:vm:110")
        self.assertEqual(volid, f"{STORAGE}:backup/vzdump-qemu-110-2026_11_29-09_00_00.vma.zst")
        self.assertEqual(fake.forms[0]["mode"], "snapshot")
        self.assertEqual(fake.forms[0]["compress"], "zstd")

    def test_backup_refuses_vms_outside_allowlist(self):
        fake = FakeProxmox()
        with self.assertRaises(UnsafeConfiguration):
            make(fake).backup("proxmox:vm:9000")
        self.assertFalse(any(m == "POST" for m, _ in fake.calls))

    def test_backup_refuses_malformed_target(self):
        with self.assertRaises(UnsafeConfiguration):
            make(FakeProxmox()).backup("proxmox:node:proxmox")
        with self.assertRaises(UnsafeConfiguration):
            make(FakeProxmox()).backup("proxmox:vm:100; rm")

    def test_local_storage_type_is_refused_even_with_a_custom_name(self):
        with self.assertRaises(UnsafeConfiguration):
            make(FakeProxmox(storage_type="dir")).backup("proxmox:vm:110")

    def test_failed_task_raises_and_reports_no_backup(self):
        fake = FakeProxmox(task_status="backup failed: out of space")
        with self.assertRaises(BackupFailed):
            make(fake).backup("proxmox:vm:110")

    def test_task_that_never_stops_hits_poll_limit(self):
        class Forever(FakeProxmox):
            def __call__(self, method, path, query, form):
                if method == "GET" and path.endswith("/status"):
                    return {"data": {"status": "running"}}
                return super().__call__(method, path, query, form)

        with self.assertRaises(BackupFailed):
            make(Forever()).backup("proxmox:vm:110")


class VerifyBackup(unittest.TestCase):
    def test_verifies_listed_volume_with_positive_size(self):
        fake = FakeProxmox()
        volid = make(fake).backup("proxmox:vm:110")
        self.assertTrue(make(fake).verify_backup(volid))

    def test_zero_size_or_missing_volume_fails_closed(self):
        volid = f"{STORAGE}:backup/vzdump-qemu-110-2026_11_29-09_00_00.vma.zst"
        self.assertFalse(make(FakeProxmox(size=0, volumes=[volid])).verify_backup(volid))
        self.assertFalse(make(FakeProxmox(volumes=[])).verify_backup(volid))
        self.assertFalse(make(FakeProxmox()).verify_backup("not-a-backup-id"))


class BackupOnlyScope(unittest.TestCase):
    def test_apply_verify_restore_are_not_implemented(self):
        executor = make(FakeProxmox())
        change = Change("c1", "proxmox:vm:110", "configure", "diff")
        with self.assertRaises(NotImplementedError):
            executor.apply(change)
        with self.assertRaises(NotImplementedError):
            executor.verify(change)
        with self.assertRaises(NotImplementedError):
            executor.restore("anything")

    def test_only_get_and_post_reach_the_transport(self):
        fake = FakeProxmox()
        make(fake).backup("proxmox:vm:110")
        self.assertTrue(all(m in ("GET", "POST") for m, _ in fake.calls))


class BaselineRun(unittest.TestCase):
    def test_journals_each_step_and_returns_verified_backups(self):
        fake = FakeProxmox()
        with tempfile.TemporaryDirectory() as tmp:
            journal = Path(tmp) / "executor.jsonl"
            results = run_baseline(make(fake), [110], journal, "20261129")
            events = [json.loads(line)["event"] for line in journal.read_text(encoding="utf-8").splitlines()]
        self.assertEqual(events, ["backup_started", "backup_verified"])
        self.assertIn("110", results)

    def test_stops_on_first_failure_and_journals_it(self):
        fake = FakeProxmox(task_status="failed")
        with tempfile.TemporaryDirectory() as tmp:
            journal = Path(tmp) / "executor.jsonl"
            with self.assertRaises(BackupFailed):
                run_baseline(make(fake), [100, 110], journal, "20261129")
            text = journal.read_text(encoding="utf-8")
        events = [json.loads(line)["event"] for line in text.splitlines()]
        self.assertEqual(events, ["backup_started", "aborted_backup_failed"])
        self.assertEqual(sum(1 for m, p in fake.calls if m == "POST"), 1)


class McpIsolation(unittest.TestCase):
    def test_mcp_server_and_registry_never_import_the_executor(self):
        root = Path(__file__).resolve().parents[1] / "src" / "watchkeep"
        for name in ("mcp_server.py", "tools.py", "broker.py", "agent.py", "cli.py"):
            text = (root / name).read_text(encoding="utf-8")
            self.assertNotIn("watchkeep.executor", text, name)
            self.assertNotIn("proxmox_backup", text, name)


if __name__ == "__main__":
    unittest.main()
