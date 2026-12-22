"""Offline tests for the markdown digest builder."""
from __future__ import annotations

import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from watchkeep.digest import _one_line, build_digest, write_digest
from watchkeep.state_store import StateStore

NOW = datetime(2026, 12, 21, 12, 0, 0, tzinfo=timezone.utc)


def _finding(code="restore_test_not_reported", severity="warning",
             source="backup.last_tested_restore", message="Restore test not reported"):
    return {"code": code, "severity": severity, "source": source,
            "message": message, "evidence_index": 0}


def _record(store, findings, ts="2026-12-21T00:00:00+00:00"):
    snapshot = {"generated_at": ts, "mode": "fixture", "simulation": False}
    triage_result = {"verdict": "review_needed", "findings": findings}
    store.record(snapshot, triage_result)
    return triage_result


class OneLineTests(unittest.TestCase):
    def test_flattens_cr_lf_and_collapses_whitespace(self):
        self.assertEqual(_one_line("  a\r\nb\t c  "), "a b c")
        self.assertEqual(_one_line("one\ntwo\rthree"), "one two three")
        self.assertEqual(_one_line(42), "42")

    def test_truncates_over_limit_with_ellipsis(self):
        result = _one_line("x" * 250)
        self.assertEqual(result, "x" * 197 + "...")
        self.assertEqual(len(result), 200)
        self.assertTrue(result.endswith("..."))
        self.assertEqual(_one_line("short"), "short")


class BuildDigestTests(unittest.TestCase):
    def test_title_uses_now_date(self):
        digest = build_digest(now=NOW)
        self.assertEqual(digest.splitlines()[0], "# WATCHKEEP digest - 2026-12-21")
        digest_from_iso = build_digest(now="2026-01-02T03:04:05+00:00")
        self.assertEqual(digest_from_iso.splitlines()[0],
                         "# WATCHKEEP digest - 2026-01-02")

    def test_unknown_sources_section_first_and_lists_unique_sources(self):
        triage_result = {
            "verdict": "review_needed",
            "findings": [
                _finding(code="source_unknown", source="proxmox.list_vms",
                         message="Source is unavailable"),
                _finding(code="source_unknown", source="proxmox.list_vms",
                         message="Source is unavailable again"),
                _finding(code="source_unknown", source="nas.capacity",
                         message="Source is unavailable"),
                _finding(code="nas_capacity_high", source="nas.capacity",
                         message="NAS capacity high"),
            ],
        }
        digest = build_digest(triage_result=triage_result, now=NOW)
        self.assertIn("### UNKNOWN sources", digest)
        self.assertLess(digest.index("### UNKNOWN sources"),
                        digest.index("## Open incidents"))
        lines = digest.splitlines()
        self.assertEqual(lines.count("- proxmox.list_vms"), 1)
        self.assertEqual(lines.count("- nas.capacity"), 1)
        self.assertNotIn("No unknown sources in the latest triage.", digest)

    def test_no_unknown_line_when_findings_have_no_source_unknown(self):
        triage_result = {
            "verdict": "review_needed",
            "findings": [_finding(code="gateway_reported_down",
                                  source="pfsense.gateway_summary")],
        }
        digest = build_digest(triage_result=triage_result, now=NOW)
        self.assertIn("No unknown sources in the latest triage.", digest)
        self.assertIn("Verdict: review_needed", digest)

    def test_none_inputs_are_unknown_and_never_healthy(self):
        digest = build_digest(store=None, triage_result=None, now=NOW)
        self.assertIn("No triage available: status UNKNOWN (not assessed).", digest)
        self.assertIn("No state store read: incident history UNKNOWN.", digest)
        self.assertIn("UNKNOWN: no store.", digest)
        lowered = digest.lower()
        self.assertNotIn("healthy", lowered)
        self.assertNotIn("no_obvious_findings", lowered)
        self.assertIn("UNKNOWN", digest)

    def test_section_order_and_next_steps(self):
        digest = build_digest(now=NOW)
        self.assertLess(digest.index("## Status"), digest.index("## Open incidents"))
        self.assertLess(digest.index("## Open incidents"),
                        digest.index("## Recent findings"))
        self.assertLess(digest.index("## Recent findings"),
                        digest.index("## Next steps"))
        self.assertLess(digest.index("- Investigate UNKNOWN sources first."),
                        digest.index("- Review critical incidents."))
        self.assertLess(digest.index("- Review critical incidents."),
                        digest.index("- Confirm latest backup restore evidence."))

    def test_severity_counts_from_state_store(self):
        with tempfile.TemporaryDirectory() as folder:
            with StateStore(Path(folder) / "state.db") as store:
                triage_result = _record(store, [
                    _finding(code="firewall_vm_not_running", severity="critical",
                             source="proxmox.list_vms",
                             message="Firewall VM 100 is not reported running"),
                    _finding(code="restore_test_not_reported", severity="warning",
                             source="backup.last_tested_restore",
                             message="Restore test not reported"),
                ])
                digest = build_digest(store=store, triage_result=triage_result,
                                      now=NOW)
        self.assertIn("- critical: 1", digest)
        self.assertIn("- warning: 1", digest)
        self.assertIn("- info: 0", digest)
        self.assertLess(digest.index("- critical: 1"), digest.index("- warning: 1"))
        self.assertLess(digest.index("- warning: 1"), digest.index("- info: 0"))
        self.assertIn("- [critical] firewall_vm_not_running "
                      "(x1, last seen 2026-12-21T00:00:00+00:00)", digest)
        self.assertIn("- [warning] restore_test_not_reported "
                      "(x1, last seen 2026-12-21T00:00:00+00:00)", digest)
        self.assertIn("- [critical] firewall_vm_not_running: "
                      "Firewall VM 100 is not reported running "
                      "(proxmox.list_vms)", digest)
        self.assertIn("- [warning] restore_test_not_reported: "
                      "Restore test not reported (backup.last_tested_restore)",
                      digest)

    def test_empty_store_lines(self):
        with tempfile.TemporaryDirectory() as folder:
            with StateStore(Path(folder) / "state.db") as store:
                digest = build_digest(store=store, triage_result=None, now=NOW)
        self.assertIn("- critical: 0", digest)
        self.assertIn("- warning: 0", digest)
        self.assertIn("- info: 0", digest)
        self.assertIn("No open incidents recorded.", digest)
        self.assertIn("No findings recorded.", digest)

    def test_newline_message_flattened_to_single_bullet_line(self):
        with tempfile.TemporaryDirectory() as folder:
            with StateStore(Path(folder) / "state.db") as store:
                _record(store, [_finding(
                    code="messy_code", severity="warning", source="some.source",
                    message="bad `code`\nsecond line\r\nthird")])
                digest = build_digest(store=store, now=NOW)
        expected = "- [warning] messy_code: bad `code` second line third (some.source)"
        lines = digest.splitlines()
        self.assertEqual(lines.count(expected), 1)
        matching = [line for line in lines if "bad" in line]
        self.assertEqual(matching, [expected])
        self.assertNotIn("\nsecond", digest)

    def test_long_message_truncated_in_digest(self):
        with tempfile.TemporaryDirectory() as folder:
            with StateStore(Path(folder) / "state.db") as store:
                _record(store, [_finding(code="long_code", severity="info",
                                         source="some.source",
                                         message="y" * 300)])
                digest = build_digest(store=store, now=NOW)
        self.assertNotIn("y" * 250, digest)
        self.assertIn("y" * 197 + "...", digest)

    def test_deterministic_given_same_inputs(self):
        triage_result = {
            "verdict": "review_needed",
            "findings": [_finding(code="source_unknown", source="nas.capacity")],
        }
        first = build_digest(triage_result=triage_result, now=NOW)
        second = build_digest(triage_result=triage_result, now=NOW)
        self.assertEqual(first, second)


class WriteDigestTests(unittest.TestCase):
    def test_roundtrip_creates_parents_and_truncates(self):
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / "nested" / "digest.md"
            text = "# WATCHKEEP digest - 2026-12-21\n\nCafé evidence\n"
            write_digest(target, text)
            self.assertEqual(target.read_text(encoding="utf-8"), text)
            write_digest(target, "short\n")
            self.assertEqual(target.read_text(encoding="utf-8"), "short\n")

    def test_refuses_relative_path(self):
        with self.assertRaises(ValueError):
            write_digest(Path("relative_digest.md"), "# x\n")
        with self.assertRaises(ValueError):
            write_digest("relative_digest.md", "# x\n")

    def test_refuses_symlink_file(self):
        with tempfile.TemporaryDirectory() as folder:
            real = Path(folder) / "real.md"
            real.write_text("original\n", encoding="utf-8")
            link = Path(folder) / "link.md"
            try:
                link.symlink_to(real)
            except OSError as exc:
                self.skipTest(f"cannot create symlink on this host: {exc}")
            with self.assertRaises(ValueError):
                write_digest(link, "replaced\n")
            self.assertEqual(real.read_text(encoding="utf-8"), "original\n")


if __name__ == "__main__":
    unittest.main()
