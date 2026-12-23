"""Offline tests for the SQLite state store (lane S4)."""
from __future__ import annotations

import sqlite3
import tempfile
import unittest
from pathlib import Path

from watchkeep.state_store import StateStore


def _finding(code="restore_test_not_reported", severity="warning",
             source="backup.last_tested_restore", index=7):
    return {"code": code, "severity": severity, "source": source,
            "evidence_index": index, "message": f"{code} observed"}


def _snapshot(ts, findings):
    return {"generated_at": ts, "mode": "fixture", "simulation": True}, {
        "verdict": "not_assessed", "findings": findings}


class StateStoreTests(unittest.TestCase):
    def test_rejects_relative_path_and_missing_parent(self):
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaises(ValueError):
                StateStore(Path("relative.db"))
            with self.assertRaises(ValueError):
                StateStore(Path(folder) / "missing" / "state.db")

    def test_record_creates_incident_once_then_increments(self):
        with tempfile.TemporaryDirectory() as folder:
            store = StateStore(Path(folder) / "state.db")
            snap, tri = _snapshot("2026-12-21T00:00:00+00:00", [_finding()])
            first = store.record(snap, tri)
            self.assertEqual(first["snapshot_id"], 1)
            self.assertEqual(first["total_findings"], 1)
            self.assertEqual([f["code"] for f in first["new_findings"]],
                             ["restore_test_not_reported"])
            self.assertEqual(first["escalated_findings"], [])
            snap2, tri2 = _snapshot("2026-12-21T00:05:00+00:00", [_finding()])
            second = store.record(snap2, tri2)
            self.assertEqual(second["snapshot_id"], 2)
            self.assertEqual(second["new_findings"], [])
            incidents = store.incidents()
            self.assertEqual(len(incidents), 1)
            self.assertEqual(incidents[0]["count"], 2)
            self.assertEqual(incidents[0]["status"], "open")
            self.assertEqual(incidents[0]["first_seen"], "2026-12-21T00:00:00+00:00")
            self.assertEqual(incidents[0]["last_seen"], "2026-12-21T00:05:00+00:00")
            self.assertEqual(incidents[0]["severity"], "warning")
            store.close()

    def test_escalated_only_when_count_hits_three(self):
        with tempfile.TemporaryDirectory() as folder:
            store = StateStore(Path(folder) / "state.db")
            results = []
            for minute in range(4):
                snap, tri = _snapshot(f"2026-12-21T00:0{minute}:00+00:00", [_finding()])
                results.append(store.record(snap, tri))
            self.assertEqual(results[0]["escalated_findings"], [])
            self.assertEqual(results[1]["escalated_findings"], [])
            self.assertEqual([f["code"] for f in results[2]["escalated_findings"]],
                             ["restore_test_not_reported"])
            self.assertEqual(results[3]["escalated_findings"], [])
            store.close()

    def test_distinct_findings_are_each_new_and_history_shape(self):
        with tempfile.TemporaryDirectory() as folder:
            store = StateStore(Path(folder) / "state.db")
            findings = [_finding(), _finding(code="offhost_backup_not_reported")]
            snap, tri = _snapshot("2026-12-21T00:00:00+00:00", findings)
            result = store.record(snap, tri)
            self.assertEqual(result["total_findings"], 2)
            self.assertEqual(len(result["new_findings"]), 2)
            history = store.history(limit=20)
            self.assertEqual(len(history), 2)
            for row in history:
                for key in ("id", "snapshot_id", "code", "severity", "source",
                            "message", "evidence_index", "created_at"):
                    self.assertIn(key, row)
            # Most recent finding first.
            self.assertEqual(history[0]["code"], "offhost_backup_not_reported")
            self.assertEqual(history[0]["created_at"], "2026-12-21T00:00:00+00:00")
            self.assertEqual(len(store.incidents()), 2)
            store.close()

    def test_context_manager_and_persistence(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "state.db"
            with StateStore(path) as store:
                snap, tri = _snapshot("2026-12-21T00:00:00+00:00", [_finding()])
                store.record(snap, tri)
            with StateStore(path) as reopened:
                self.assertEqual(len(reopened.incidents()), 1)

    def test_prune_removes_old_rows_keeps_new_and_open_incidents(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "state.db"
            store = StateStore(path)
            old_snap, old_tri = _snapshot("2020-01-01T00:00:00+00:00", [_finding()])
            store.record(old_snap, old_tri)
            new_snap, new_tri = _snapshot("2026-12-21T00:00:00+00:00", [_finding()])
            store.record(new_snap, new_tri)
            # Resolve the (single) incident with an old last_seen via direct SQL
            # setup, then add a fresh open incident that prune must keep.
            conn = sqlite3.connect(str(path))
            try:
                conn.execute("UPDATE incidents SET status='resolved', "
                             "last_seen='2020-01-01T00:00:00+00:00'")
                conn.execute("INSERT INTO incidents (code, severity, source, first_seen, "
                             "last_seen, count, status) VALUES ('fresh_code', 'info', "
                             "'some.source', '2026-12-21T00:00:00+00:00', "
                             "'2026-12-21T00:00:00+00:00', 1, 'open')")
                conn.commit()
            finally:
                conn.close()
            removed = store.prune(max_age_days=90)
            self.assertEqual(removed["snapshots"], 1)
            self.assertEqual(removed["findings"], 1)
            self.assertEqual(removed["incidents"], 1)
            self.assertEqual([i["code"] for i in store.incidents()], ["fresh_code"])
            remaining = store.history()
            self.assertEqual(len(remaining), 1)
            self.assertEqual(remaining[0]["created_at"], "2026-12-21T00:00:00+00:00")
            store.close()


if __name__ == "__main__":
    unittest.main()
