"""History tool (MCP + harness registry), doctor --live, and demo command.

Written before the integration code. No network: live broker handlers are
exercised only against a local StateStore or with configuration absent.
"""
from __future__ import annotations

import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

from watchkeep.broker import ALLOWED_TOOLS
from watchkeep.cli import main
from watchkeep.mcp_server import make_broker
from watchkeep.state_store import StateStore
from watchkeep.tools import by_name


def _snapshot_with_finding() -> dict:
    return {
        "schema_version": "watchkeep.snapshot.v1",
        "mode": "live",
        "simulation": False,
        "generated_at": "2026-12-21T20:00:00Z",
        "evidence": [],
    }


def _triage_with_finding() -> dict:
    return {
        "findings": [{
            "code": "proxmox_storage_high", "severity": "warning",
            "source": "proxmox.storage_summary", "evidence_index": 0,
            "message": "One or more Proxmox storage pools report 90%+ utilization",
        }],
    }


class HistoryToolTests(unittest.TestCase):
    def test_registered_in_tools_and_broker_allowlist(self):
        self.assertIn("watchkeep_history", by_name())
        self.assertIn("watchkeep.history", ALLOWED_TOOLS)

    def test_fixture_broker_returns_empty_history(self):
        obs = make_broker("fixture").observe("watchkeep.history")
        self.assertEqual(obs.status, "ok")
        self.assertEqual(obs.data["incidents"], [])
        self.assertEqual(obs.data["findings"], [])

    def test_live_broker_without_state_path_is_unknown(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("WATCHKEEP_STATE_PATH", None)
            obs = make_broker("live").observe("watchkeep.history")
        self.assertEqual(obs.status, "unknown")

    def test_live_broker_reads_state_store(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp) / "state.sqlite3"
            with StateStore(state) as store:
                store.record(_snapshot_with_finding(), _triage_with_finding())
            with mock.patch.dict(os.environ, {"WATCHKEEP_STATE_PATH": str(state)}):
                obs = make_broker("live").observe("watchkeep.history")
            self.assertEqual(obs.status, "ok")
            self.assertEqual(len(obs.data["incidents"]), 1)
            self.assertEqual(obs.data["incidents"][0]["code"], "proxmox_storage_high")
            self.assertEqual(len(obs.data["findings"]), 1)


class DemoAndDoctorLiveTests(unittest.TestCase):
    def test_demo_command_prints_labeled_fixture_triage(self):
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = main(["demo"])
        self.assertEqual(rc, 0)
        payload = json.loads(buf.getvalue())
        self.assertTrue(payload["simulation"])
        self.assertIn("triage", payload)
        self.assertIn("findings", payload["triage"])

    def test_doctor_live_with_nothing_configured_skips_checks(self):
        clear = {k: "" for k in (
            "WATCHKEEP_PROXMOX_ENDPOINT", "WATCHKEEP_PFSENSE_ENDPOINT",
            "WATCHKEEP_WAZUH_ENDPOINT")}
        with mock.patch.dict(os.environ, clear):
            for key in clear:
                os.environ.pop(key, None)
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = main(["doctor", "--live"])
        self.assertEqual(rc, 0)
        payload = json.loads(buf.getvalue())
        self.assertEqual(payload["live_checks"], {})
        self.assertEqual(payload["status"], "offline_preflight_with_live_checks")


if __name__ == "__main__":
    unittest.main()
