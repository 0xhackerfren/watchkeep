"""Offline tests for site-specific protected VMID configuration.

The protected class is a site decision carried in configuration, never in
model output: WATCHKEEP_PROTECTED_VMIDS (comma-separated integers), with the
reference network's VM 100 as the default. Invalid configuration fails
closed; it must never silently disable protection.
"""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from watchkeep.change_control import Change, Tier, execute, tier_for
from watchkeep.site_config import PROTECTED_VMIDS_ENV, protected_vmids


class ProtectedVmidsTests(unittest.TestCase):
    def test_default_protects_vm_100(self):
        self.assertEqual(protected_vmids({}), frozenset({100}))

    def test_blank_env_means_default(self):
        self.assertEqual(protected_vmids({PROTECTED_VMIDS_ENV: "   "}),
                         frozenset({100}))

    def test_env_override_adds_vmids(self):
        self.assertEqual(protected_vmids({PROTECTED_VMIDS_ENV: "100,150"}),
                         frozenset({100, 150}))

    def test_env_override_can_shrink(self):
        self.assertEqual(protected_vmids({PROTECTED_VMIDS_ENV: "150"}),
                         frozenset({150}))

    def test_invalid_env_fails_closed(self):
        with self.assertRaises(ValueError):
            protected_vmids({PROTECTED_VMIDS_ENV: "100, firewall"})

    def test_empty_list_fails_closed(self):
        with self.assertRaises(ValueError):
            protected_vmids({PROTECTED_VMIDS_ENV: ",,"})


class TierConfigurationTests(unittest.TestCase):
    def test_vm_100_protected_by_default(self):
        self.assertIs(tier_for("proxmox:vm:100"), Tier.PROTECTED)

    def test_other_vmid_is_service_by_default(self):
        self.assertIs(tier_for("proxmox:vm:150"), Tier.SERVICE)

    def test_configured_vmid_is_protected(self):
        with patch.dict(os.environ, {PROTECTED_VMIDS_ENV: "150"}):
            self.assertIs(tier_for("proxmox:vm:150"), Tier.PROTECTED)

    def test_non_vmid_targets_unchanged(self):
        self.assertIs(tier_for("proxmox:node:proxmox"), Tier.PROTECTED)
        self.assertIs(tier_for("proxmox:bridge:vmbr0"), Tier.PROTECTED)
        self.assertIs(tier_for("pfsense:rule"), Tier.PROTECTED)
        self.assertIs(tier_for("proxmox:ct:131"), Tier.SERVICE)

    def test_unknown_class_fails_closed(self):
        self.assertIs(tier_for("esxi:vm:7"), Tier.PROTECTED)


class ExecutorIntegrationTests(unittest.TestCase):
    """The executor path refuses configured-protected targets without a hash."""

    def test_execute_refuses_configured_protected_without_hash(self):
        with patch.dict(os.environ, {PROTECTED_VMIDS_ENV: "150"}):
            change = Change("c1", "proxmox:vm:150", "create", "vmid: 150")
            with tempfile.TemporaryDirectory() as d:
                journal = Path(d) / "journal.jsonl"
                with self.assertRaises(Exception):
                    execute(change, _RefusingBackend(), journal)

    def test_execute_allows_service_target_without_hash(self):
        change = Change("c2", "proxmox:ct:131", "create", "vmid: 131")
        with tempfile.TemporaryDirectory() as d:
            journal = Path(d) / "journal.jsonl"
            result = execute(change, _RecordingBackend(), journal)
            self.assertEqual(result["status"], "applied_verified")


class _RefusingBackend:
    def backup(self, change):
        raise AssertionError("backup must not run for a protected target")

    def verify_backup(self, backup_id):
        return False

    def apply(self, change):
        raise AssertionError("apply must not run for a protected target")

    def verify(self, change):
        return False

    def restore(self, backup_id):
        pass


class _RecordingBackend:
    def backup(self, change):
        return "prestate-absent:131"

    def verify_backup(self, backup_id):
        return True

    def apply(self, change):
        pass

    def verify(self, change):
        return True

    def restore(self, backup_id):
        pass


if __name__ == "__main__":
    unittest.main()
