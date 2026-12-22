"""Offline tests for the autonomy policy levels."""
from __future__ import annotations

import unittest

from watchkeep import policy


class AutonomyLevelTests(unittest.TestCase):
    def test_default_and_unknown_fail_closed_to_supervised(self):
        self.assertEqual(policy.autonomy_level({}), "supervised")
        self.assertEqual(policy.autonomy_level({"WATCHKEEP_AUTONOMY": "yolo"}), "supervised")
        self.assertEqual(policy.autonomy_level({"WATCHKEEP_AUTONOMY": "  TRUSTED "}), "trusted")

    def test_supervised_requires_approval_for_everything(self):
        self.assertTrue(policy.approval_required("proxmox:ct:131", level="supervised"))
        self.assertTrue(policy.approval_required("pfsense:rule", level="supervised"))

    def test_trusted_auto_applies_service_tier_only(self):
        self.assertFalse(policy.approval_required("proxmox:ct:131", level="trusted"))
        self.assertFalse(policy.approval_required("proxmox:vm:120", level="trusted"))

    def test_protected_class_needs_approval_at_every_level(self):
        self.assertTrue(policy.approval_required("proxmox:vm:100", level="trusted"))
        self.assertTrue(policy.approval_required("pfsense:rule", level="trusted"))
        self.assertTrue(policy.approval_required("proxmox:bridge:vmbr0", level="trusted"))
        self.assertTrue(policy.approval_required("unknown:thing", level="trusted"))


if __name__ == "__main__":
    unittest.main()