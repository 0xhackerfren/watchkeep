"""Offline change-control tests with a fake backend. No infrastructure is touched."""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path

from watchkeep.change_control import (
    Change, ChangeError, RollbackFailed, Tier, execute, tier_for,
)


class FakeBackend:
    def __init__(self, *, backup_ok=True, verify_ok=True, apply_error=None,
                 restore_error=None, post_verify=True):
        self.calls: list[str] = []
        self.backup_ok = backup_ok
        self.verify_ok = verify_ok
        self.apply_error = apply_error
        self.restore_error = restore_error
        self.post_verify = post_verify

    def backup(self, target):
        self.calls.append("backup")
        return "bk-1"

    def verify_backup(self, backup_id):
        self.calls.append("verify_backup")
        return self.backup_ok

    def apply(self, change):
        self.calls.append("apply")
        if self.apply_error:
            raise self.apply_error

    def verify(self, change):
        self.calls.append("verify")
        return self.post_verify

    def restore(self, backup_id):
        self.calls.append("restore")
        if self.restore_error:
            raise self.restore_error


def _change(target="proxmox:vm:110"):
    return Change("chg-1", target, "configure", "cores: 4 -> 4; memory: 8192")


class TierTests(unittest.TestCase):
    def test_service_and_protected_targets(self):
        self.assertIs(tier_for("proxmox:vm:110"), Tier.SERVICE)
        self.assertIs(tier_for("proxmox:vm:100"), Tier.PROTECTED)
        self.assertIs(tier_for("proxmox:bridge:vmbr1"), Tier.PROTECTED)
        self.assertIs(tier_for("proxmox:node:proxmox"), Tier.PROTECTED)
        self.assertIs(tier_for("pfsense:rule"), Tier.PROTECTED)

    def test_unknown_target_fails_closed(self):
        self.assertIs(tier_for("shell:root"), Tier.PROTECTED)
        self.assertIs(tier_for(""), Tier.PROTECTED)


class ExecuteTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.journal = Path(self._tmp.name) / "changes.jsonl"

    def tearDown(self):
        self._tmp.cleanup()

    def _events(self):
        return [json.loads(line)["event"] for line in self.journal.read_text().splitlines()]

    def test_service_change_backs_up_first_and_applies(self):
        backend = FakeBackend()
        result = execute(_change(), backend, self.journal)
        self.assertEqual(backend.calls, ["backup", "verify_backup", "apply", "verify"])
        self.assertEqual(result["status"], "applied_verified")
        self.assertEqual(self._events(), ["backup_verified", "applied_verified"])

    def test_protected_target_refused_without_approval_and_untouched(self):
        backend = FakeBackend()
        with self.assertRaises(ChangeError):
            execute(_change("pfsense:rule"), backend, self.journal)
        self.assertEqual(backend.calls, [])
        self.assertEqual(self._events(), ["denied_requires_human_approval"])

    def test_protected_target_proceeds_with_exact_plan_hash(self):
        change = _change("pfsense:rule")
        backend = FakeBackend()
        execute(change, backend, self.journal, approved_plan_hash=change.plan_hash())
        self.assertEqual(backend.calls[0], "backup")

    def test_stale_approval_for_changed_plan_is_refused(self):
        approved = _change("pfsense:rule").plan_hash()
        changed = Change("chg-1", "pfsense:rule", "configure", "allow any -> any")
        backend = FakeBackend()
        with self.assertRaises(ChangeError):
            execute(changed, backend, self.journal, approved_plan_hash=approved)
        self.assertEqual(backend.calls, [])

    def test_unverified_backup_aborts_before_apply(self):
        backend = FakeBackend(backup_ok=False)
        with self.assertRaises(ChangeError):
            execute(_change(), backend, self.journal)
        self.assertNotIn("apply", backend.calls)
        self.assertEqual(self._events(), ["aborted_backup_unverified"])

    def test_apply_failure_restores_backup(self):
        backend = FakeBackend(apply_error=RuntimeError("boom"))
        with self.assertRaises(ChangeError) as ctx:
            execute(_change(), backend, self.journal)
        self.assertNotIsInstance(ctx.exception, RollbackFailed)
        self.assertEqual(backend.calls[-1], "restore")
        self.assertEqual(self._events()[-1], "rolled_back")

    def test_failed_post_verification_restores_backup(self):
        backend = FakeBackend(post_verify=False)
        with self.assertRaises(ChangeError):
            execute(_change(), backend, self.journal)
        self.assertEqual(backend.calls[-1], "restore")

    def test_restore_failure_is_escalated_and_journaled(self):
        backend = FakeBackend(apply_error=RuntimeError("boom"), restore_error=OSError("disk"))
        with self.assertRaises(RollbackFailed):
            execute(_change(), backend, self.journal)
        self.assertEqual(self._events()[-1], "rollback_failed")

    def test_journal_never_contains_diff_text_or_secrets(self):
        change = Change("chg-2", "proxmox:vm:110", "configure", "token=SECRET-VALUE")
        execute(change, FakeBackend(), self.journal)
        self.assertNotIn("SECRET-VALUE", self.journal.read_text())

    @unittest.skipIf(os.name == "nt", "POSIX permission bits only")
    def test_journal_is_private_on_posix(self):
        execute(_change(), FakeBackend(), self.journal)
        self.assertFalse(self.journal.stat().st_mode & 0o077)


if __name__ == "__main__":
    unittest.main()
