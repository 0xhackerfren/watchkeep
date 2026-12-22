"""Watcher triage/state/notify integration and CLI history (lane S4)."""
from __future__ import annotations

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from watchkeep.cli import main
from watchkeep.state_store import StateStore
from watchkeep.watcher import collect_loop


class CollectLoopTriageTests(unittest.TestCase):
    def test_two_cycles_notify_only_for_new_findings(self):
        with tempfile.TemporaryDirectory() as folder:
            output = Path(folder) / "snapshots.jsonl"
            state = Path(folder) / "state.db"
            sent = []

            def fake_send(url, title, message, severity):
                sent.append((url, title, message, severity))
                return True

            count = collect_loop(
                mode="fixture", output=output, interval=60, iterations=2,
                sleep=lambda _seconds: None, state_path=state,
                notify=True, notify_targets=["https://ntfy.sh/watchkeep-topic"],
                notify_min_severity="warning", notify_send=fake_send)
            self.assertEqual(count, 2)
            lines = output.read_text(encoding="utf-8").splitlines()
            self.assertEqual(len(lines), 2)
            # Fixture triage: two warning findings, one info (filtered out).
            # First cycle notifies both warnings; second cycle repeats the
            # same findings, so nothing is new and nothing is sent.
            self.assertEqual(len(sent), 2)
            self.assertTrue(all(s[3] == "warning" for s in sent))
            with StateStore(state) as store:
                incidents = store.incidents()
                # code+source incidents: 2 warnings + 1 info from fixture triage
                self.assertEqual(len(incidents), 3)
                self.assertTrue(all(i["count"] == 2 for i in incidents))
                self.assertTrue(all(i["status"] == "open" for i in incidents))

    def test_notify_without_state_sends_every_cycle(self):
        with tempfile.TemporaryDirectory() as folder:
            output = Path(folder) / "snapshots.jsonl"
            sent = []
            count = collect_loop(
                mode="fixture", output=output, interval=60, iterations=2,
                sleep=lambda _seconds: None, notify=True,
                notify_targets=["https://ntfy.sh/watchkeep-topic"],
                notify_min_severity="warning",
                notify_send=lambda *args: sent.append(args) or True)
            self.assertEqual(count, 2)
            self.assertEqual(len(sent), 4)  # 2 warning findings x 2 cycles

    def test_no_triage_flags_preserves_old_behavior(self):
        with tempfile.TemporaryDirectory() as folder:
            output = Path(folder) / "snapshots.jsonl"
            count = collect_loop(mode="fixture", output=output, interval=60, iterations=1)
            self.assertEqual(count, 1)
            self.assertEqual(len(output.read_text(encoding="utf-8").splitlines()), 1)
            self.assertFalse((Path(folder) / "state.db").exists())

    def test_triage_value_error_does_not_crash_loop(self):
        with tempfile.TemporaryDirectory() as folder:
            output = Path(folder) / "snapshots.jsonl"
            state = Path(folder) / "state.db"
            with patch("watchkeep.watcher.triage", side_effect=ValueError("bad")):
                count = collect_loop(mode="fixture", output=output, interval=60,
                                     iterations=1, state_path=state)
            self.assertEqual(count, 1)
            self.assertEqual(len(output.read_text(encoding="utf-8").splitlines()), 1)
            with StateStore(state) as store:
                self.assertEqual(store.history(), [])


class CliHistoryTests(unittest.TestCase):
    def test_watch_with_state_then_history(self):
        with tempfile.TemporaryDirectory() as folder:
            output = str(Path(folder) / "snapshots.jsonl")
            state = str(Path(folder) / "state.db")
            self.assertEqual(
                main(["watch", "--output", output, "--iterations", "1",
                      "--state", state]), 0)
            buffer = io.StringIO()
            with contextlib.redirect_stdout(buffer):
                code = main(["history", "--state", state, "--limit", "5"])
            self.assertEqual(code, 0)
            payload = json.loads(buffer.getvalue())
            self.assertEqual(len(payload["incidents"]), 3)
            self.assertEqual(len(payload["findings"]), 3)

    def test_history_missing_store_errors_exit_2(self):
        with tempfile.TemporaryDirectory() as folder:
            missing = str(Path(folder) / "nope.db")
            buffer = io.StringIO()
            with contextlib.redirect_stderr(buffer):
                code = main(["history", "--state", missing])
            self.assertEqual(code, 2)
            self.assertIn("error", json.loads(buffer.getvalue()))
            self.assertFalse(Path(missing).exists())

    def test_history_rejects_relative_state(self):
        buffer = io.StringIO()
        with contextlib.redirect_stderr(buffer):
            code = main(["history", "--state", "relative.db"])
        self.assertEqual(code, 2)


if __name__ == "__main__":
    unittest.main()
