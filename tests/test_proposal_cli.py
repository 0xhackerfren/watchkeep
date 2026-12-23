"""Offline tests for standalone proposal recording and the agent propose CLI."""
from __future__ import annotations

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

from watchkeep.agent import Proposal, normalize_diff, record_proposal
from watchkeep.cli import main as cli_main


class RecordProposalTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.journal = Path(self._tmp.name) / "proposals.jsonl"

    def tearDown(self):
        self._tmp.cleanup()

    def test_records_service_tier_with_plan_hash_and_without_diff(self):
        proposal = Proposal("g2-uptime-monitor", "proxmox:ct:131", "create", "terraform: uptime-kuma CT")
        record = record_proposal(proposal, self.journal)
        self.assertEqual(record["tier"], "service")
        self.assertEqual(record["plan_hash"], proposal.change().plan_hash())
        self.assertEqual(record["target"], "proxmox:ct:131")
        self.assertEqual(record["action"], "create")
        text = self.journal.read_text()
        self.assertIn("proposal_recorded", text)
        self.assertNotIn("terraform: uptime-kuma CT", text)

    def test_records_protected_tier_for_unknown_target(self):
        proposal = Proposal("misc", "shell:root", "configure", "anything")
        record = record_proposal(proposal, self.journal)
        self.assertEqual(record["tier"], "protected")

    def test_two_identical_proposals_hash_identically(self):
        first = record_proposal(Proposal("code", "proxmox:ct:131", "create", "d"), self.journal)
        second = record_proposal(Proposal("code", "proxmox:ct:131", "create", "d"), self.journal)
        self.assertEqual(first["plan_hash"], second["plan_hash"])


class NormalizeDiffTests(unittest.TestCase):
    def test_normalizes_crlf_and_stays_deterministic(self):
        self.assertEqual(normalize_diff("a\r\nb\n"), "a\nb\n")
        self.assertEqual(normalize_diff("a\r\nb"), normalize_diff("a\nb"))

    def test_rejects_empty_and_non_string(self):
        with self.assertRaises(ValueError):
            normalize_diff("   \n")
        with self.assertRaises(ValueError):
            normalize_diff(None)  # type: ignore[arg-type]

    def test_rejects_oversized(self):
        with self.assertRaises(ValueError):
            normalize_diff("x" * 70000)

    def test_cli_and_module_hash_one_plan_for_same_text(self):
        diff = "line one\r\nline two\n"
        canonical = normalize_diff(diff)
        via_cli = Proposal("c", "proxmox:ct:131", "create", canonical).change().plan_hash()
        direct = Proposal("c", "proxmox:ct:131", "create", "line one\nline two\n").change().plan_hash()
        self.assertEqual(via_cli, direct)


class ProposeCliTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.diff_file = Path(self._tmp.name) / "diff.txt"
        self.journal = Path(self._tmp.name) / "journal.jsonl"

    def tearDown(self):
        self._tmp.cleanup()

    def _run(self, argv):
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            code = cli_main(argv)
        return code, stdout.getvalue()

    def test_cli_records_proposal_and_prints_record(self):
        self.diff_file.write_bytes(b"line one\r\nline two\n")
        code, out = self._run([
            "agent", "propose",
            "--finding-code", "g2-uptime-monitor",
            "--target", "proxmox:ct:131",
            "--action", "create",
            "--diff-file", str(self.diff_file),
            "--journal", str(self.journal),
        ])
        self.assertEqual(code, 0)
        record = json.loads(out)
        self.assertEqual(record["tier"], "service")
        expected = Proposal("g2-uptime-monitor", "proxmox:ct:131", "create",
                            "line one\nline two\n").change().plan_hash()
        self.assertEqual(record["plan_hash"], expected)
        journal_text = self.journal.read_text()
        self.assertIn("proposal_recorded", journal_text)
        self.assertNotIn("line one", journal_text)

    def test_cli_rejects_relative_journal(self):
        self.diff_file.write_text("d", encoding="utf-8")
        code, _ = self._run([
            "agent", "propose", "--finding-code", "c", "--target", "proxmox:ct:131",
            "--action", "create", "--diff-file", str(self.diff_file), "--journal", "relative.jsonl",
        ])
        self.assertEqual(code, 2)
        self.assertFalse(self.journal.exists())

    def test_cli_rejects_empty_target(self):
        self.diff_file.write_text("d", encoding="utf-8")
        code, _ = self._run([
            "agent", "propose", "--finding-code", "c", "--target", " ",
            "--action", "create", "--diff-file", str(self.diff_file), "--journal", str(self.journal),
        ])
        self.assertEqual(code, 2)
        self.assertFalse(self.journal.exists())

    def test_cli_rejects_empty_diff(self):
        self.diff_file.write_text("   \n", encoding="utf-8")
        code, _ = self._run([
            "agent", "propose", "--finding-code", "c", "--target", "proxmox:ct:131",
            "--action", "create", "--diff-file", str(self.diff_file), "--journal", str(self.journal),
        ])
        self.assertEqual(code, 2)
        self.assertFalse(self.journal.exists())

    def test_agent_run_still_works_after_adding_propose(self):
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            code = cli_main([
                "agent", "run", "backup_assurance",
                "--journal", str(Path(self._tmp.name) / "run.jsonl"),
            ])
        self.assertEqual(code, 0)
        report = json.loads(stdout.getvalue())
        self.assertEqual(report["skill"], "backup_assurance")
        self.assertTrue(report["simulation"])


if __name__ == "__main__":
    unittest.main()