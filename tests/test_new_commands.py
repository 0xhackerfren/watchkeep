"""CLI wiring for dashboard, init, and digest commands. No network.

Written before the CLI integration code. Dashboard server mode is covered by
test_dashboard.py; here only the static render path is exercised.
"""
from __future__ import annotations

import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

from watchkeep.cli import main
from watchkeep.state_store import StateStore


def _seed_store(path: Path) -> None:
    snapshot = {
        "schema_version": "watchkeep.snapshot.v1", "mode": "fixture",
        "simulation": True, "generated_at": "2026-12-21T20:00:00Z", "evidence": [],
    }
    triage_result = {"findings": [{
        "code": "proxmox_storage_high", "severity": "critical",
        "source": "proxmox.storage_summary", "evidence_index": 0,
        "message": "storage <b>full</b>",
    }]}
    with StateStore(path) as store:
        store.record(snapshot, triage_result)


class DigestCommandTests(unittest.TestCase):
    def test_digest_writes_markdown_from_state(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp) / "state.sqlite3"
            out = Path(tmp) / "digest.md"
            _seed_store(state)
            rc = main(["digest", "--state", str(state), "--out", str(out)])
            self.assertEqual(rc, 0)
            text = out.read_text(encoding="utf-8")
            self.assertIn("WATCHKEEP digest", text)
            self.assertIn("proxmox_storage_high", text)

    def test_digest_without_state_is_unknown_not_clean(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "digest.md"
            rc = main(["digest", "--out", str(out)])
            self.assertEqual(rc, 0)
            self.assertIn("UNKNOWN", out.read_text(encoding="utf-8"))

    def test_digest_relative_out_rejected(self):
        err = io.StringIO()
        with redirect_stdout(io.StringIO()), redirect_stderr(err):
            rc = main(["digest", "--out", "relative.md"])
        self.assertEqual(rc, 2)


class DashboardCommandTests(unittest.TestCase):
    def test_dashboard_render_out_writes_escaped_html(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp) / "state.sqlite3"
            out = Path(tmp) / "status.html"
            _seed_store(state)
            rc = main(["dashboard", "--state", str(state), "--render-out", str(out)])
            self.assertEqual(rc, 0)
            html = out.read_text(encoding="utf-8")
            self.assertIn("WATCHKEEP", html)
            self.assertIn("&lt;b&gt;", html)


class InitCommandTests(unittest.TestCase):
    ANSWERS = [
        "https://pve.example.invalid:8006",  # proxmox endpoint
        "",                                   # proxmox CA path
        "",                                   # pfsense endpoint (skip)
        "",                                   # wazuh endpoint (skip)
    ]

    def test_init_writes_observer_env_names_only_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            secrets_dir = Path(tmp) / "secrets"
            secrets_dir.mkdir()
            buf = io.StringIO()
            with mock.patch("builtins.input", side_effect=self.ANSWERS), \
                    mock.patch("getpass.getpass", return_value="dummy-token-value"), \
                    redirect_stdout(buf):
                rc = main(["init", "--secrets-dir", str(secrets_dir)])
            self.assertEqual(rc, 0)
            env_text = (secrets_dir / "observer.env").read_text(encoding="utf-8")
            self.assertIn("WATCHKEEP_PROXMOX_ENDPOINT=https://pve.example.invalid:8006", env_text)
            self.assertIn("WATCHKEEP_PROXMOX_TOKEN=dummy-token-value", env_text)
            self.assertNotIn("dummy-token-value", buf.getvalue())
            payload = json.loads(buf.getvalue())
            self.assertIn("WATCHKEEP_PROXMOX_TOKEN", payload["keys_written"])

    def test_init_relative_secrets_dir_rejected(self):
        err = io.StringIO()
        with redirect_stdout(io.StringIO()), redirect_stderr(err):
            rc = main(["init", "--secrets-dir", "relative-secrets"])
        self.assertEqual(rc, 2)


if __name__ == "__main__":
    unittest.main()
