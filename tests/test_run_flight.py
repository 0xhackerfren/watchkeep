"""Offline tests for the operator flight script's deterministic gates."""
from __future__ import annotations

import hashlib
import importlib.util
import json
import tempfile
import unittest
from pathlib import Path

_SPEC = importlib.util.spec_from_file_location(
    "run_flight", Path(__file__).resolve().parent.parent / "scripts" / "run_flight.py")
run_flight = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(run_flight)


def _journal_line(**record) -> str:
    return json.dumps({"at": "2026-11-29T00:00:00Z", **record}, sort_keys=True)


class BaselineGateTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.journal = Path(self._tmp.name) / "baseline.jsonl"

    def tearDown(self):
        self._tmp.cleanup()

    def _write(self, lines):
        self.journal.write_text("\n".join(lines) + "\n", encoding="utf-8")

    def test_refuses_when_journal_missing(self):
        self.assertFalse(run_flight.baseline_backups_verified(self.journal))

    def test_refuses_when_no_verified_backups(self):
        self._write([_journal_line(event="backup_started", target="proxmox:vm:100")])
        self.assertFalse(run_flight.baseline_backups_verified(self.journal))

    def test_refuses_when_only_one_vm_verified(self):
        self._write([
            _journal_line(event="backup_verified", target="proxmox:vm:100", backup_id="bk-1"),
        ])
        self.assertFalse(run_flight.baseline_backups_verified(self.journal))

    def test_accepts_when_both_vms_verified(self):
        self._write([
            _journal_line(event="backup_verified", target="proxmox:vm:100", backup_id="bk-1"),
            _journal_line(event="backup_verified", target="proxmox:vm:110", backup_id="bk-2"),
        ])
        self.assertTrue(run_flight.baseline_backups_verified(self.journal))

    def test_ignores_unrelated_targets_and_malformed_lines(self):
        self._write([
            "not json at all",
            _journal_line(event="backup_verified", target="proxmox:vm:999", backup_id="bk-9"),
            _journal_line(event="backup_verified", target="proxmox:vm:100", backup_id="bk-1"),
            _journal_line(event="backup_verified", target="proxmox:vm:110", backup_id="bk-2"),
        ])
        self.assertTrue(run_flight.baseline_backups_verified(self.journal))


class ApprovalGateTests(unittest.TestCase):
    def test_exact_hash_matches_case_insensitively(self):
        self.assertTrue(run_flight.approval_granted("ABC123", "abc123"))

    def test_whitespace_is_tolerated_but_nothing_else(self):
        self.assertTrue(run_flight.approval_granted("  abc123 \n", "abc123"))
        self.assertFalse(run_flight.approval_granted("abc124", "abc123"))

    def test_partial_or_empty_hash_never_approves(self):
        self.assertFalse(run_flight.approval_granted("abc", "abcdef"))
        self.assertFalse(run_flight.approval_granted("", "abcdef"))
        self.assertFalse(run_flight.approval_granted("   ", "abcdef"))

    def test_stale_hash_for_changed_plan_never_approves(self):
        self.assertFalse(run_flight.approval_granted("a" * 64, "b" * 64))


class BaselineStatusTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.journal = Path(self._tmp.name) / "baseline.jsonl"

    def tearDown(self):
        self._tmp.cleanup()

    def test_waive_overrides_missing_journal(self):
        self.assertEqual(run_flight.baseline_status(self.journal, waive=True), "waived")

    def test_missing_without_waive(self):
        self.assertEqual(run_flight.baseline_status(self.journal, waive=False), "missing")

    def test_verified_without_waive(self):
        self.journal.write_text("\n".join([
            json.dumps({"at": "x", "event": "backup_verified", "target": "proxmox:vm:100"}),
            json.dumps({"at": "x", "event": "backup_verified", "target": "proxmox:vm:110"}),
        ]) + "\n", encoding="utf-8")
        self.assertEqual(run_flight.baseline_status(self.journal, waive=False), "verified")

    def test_gate_map_covers_fleet(self):
        self.assertEqual(run_flight.PLAN_FILE_BY_GATE["deploy_uptime_ct"],
                         ("tfplan-uptime-ct", "proxmox:ct:131"))
        self.assertEqual(run_flight.PLAN_FILE_BY_GATE["deploy_nas_vm"],
                         ("tfplan-nas-vm", "proxmox:vm:120"))

    def test_plan_hash_is_sha256_of_file_bytes(self):
        with tempfile.TemporaryDirectory() as d:
            plan = Path(d) / "tfplan"
            plan.write_bytes(b"plan-bytes-here")
            digest = hashlib.sha256(b"plan-bytes-here").hexdigest()
            self.assertEqual(run_flight.plan_hash_for(plan), digest)


if __name__ == "__main__":
    unittest.main()