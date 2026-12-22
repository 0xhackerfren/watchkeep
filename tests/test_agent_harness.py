"""Offline agent-harness tests: allowlist, budget, state, journal, proposals."""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from watchkeep.agent import (
    AgentRun, BudgetExceeded, Proposal, RunState, SKILLS,
)
from watchkeep.broker import ALLOWED_TOOLS, PolicyDenied
from watchkeep.mcp_server import make_broker
from watchkeep.tools import OBSERVATION_TOOLS, PARAMETERIZED_TOOLS, by_name

WRITE_VERBS = ("exec", "shell", "restart", "stop", "delete", "apply", "create",
               "update", "set", "configure", "remove", "write")


class RegistryTests(unittest.TestCase):
    def test_registry_matches_broker_allowlist_exactly(self):
        self.assertEqual({spec.observation for spec in (*OBSERVATION_TOOLS, *PARAMETERIZED_TOOLS)},
                         set(ALLOWED_TOOLS))

    def test_names_are_unique_and_read_only(self):
        names = [spec.name for spec in (*OBSERVATION_TOOLS, *PARAMETERIZED_TOOLS)]
        self.assertEqual(len(names), len(set(names)))
        for spec in (*OBSERVATION_TOOLS, *PARAMETERIZED_TOOLS):
            self.assertTrue(spec.read_only)
            self.assertFalse(any(part in WRITE_VERBS for part in spec.name.split("_")), spec.name)

    def test_every_skill_references_only_registry_tools(self):
        for skill, names in SKILLS.items():
            for name in names:
                self.assertIn(name, by_name(), f"{skill} references unknown tool {name}")


class HarnessTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.journal = Path(self._tmp.name) / "agent.jsonl"

    def tearDown(self):
        self._tmp.cleanup()

    def _events(self):
        return [json.loads(line) for line in self.journal.read_text().splitlines()]

    def test_status_skill_fixture_runs_all_tools_and_journals_each(self):
        run = AgentRun(make_broker("fixture"), "status", self.journal)
        report = run.run()
        self.assertTrue(report["complete"])
        self.assertEqual(report["tool_calls"], len(SKILLS["status"]))
        self.assertTrue(report["simulation"])
        self.assertEqual(report["verdict"], "not_assessed")
        events = [e["event"] for e in self._events()]
        self.assertEqual(events.count("tool_called"), len(SKILLS["status"]))
        self.assertEqual(events[0], "run_started")
        self.assertEqual(events[-1], "run_reported")

    def test_unknown_and_write_named_tools_are_denied_and_journaled(self):
        run = AgentRun(make_broker("fixture"), "status", self.journal)
        for name in ("proxmox_delete_vm", "shell_exec", "pfsense_write_rule", "watchkeep_status_run"):
            with self.subTest(name=name), self.assertRaises(PolicyDenied):
                run.call(name)
        self.assertEqual(sum(e["event"] == "tool_denied" for e in self._events()), 4)
        self.assertEqual(run.tool_calls, 0)

    def test_budget_halts_without_a_healthy_verdict(self):
        run = AgentRun(make_broker("fixture"), "status", self.journal, max_tool_calls=3)
        report = run.run()
        self.assertFalse(report["complete"])
        self.assertEqual(report["verdict"], "incomplete_halted")
        self.assertEqual(report["findings"], [])
        self.assertEqual(report["state"], RunState.HALTED.value)
        self.assertIn("halted_budget", [e["event"] for e in self._events()])

    def test_budget_exceeded_raises_at_call_level(self):
        run = AgentRun(make_broker("fixture"), "backup_assurance", self.journal, max_tool_calls=1)
        run.call("backup_restore_evidence")
        with self.assertRaises(BudgetExceeded):
            run.call("nas_capacity_summary")

    def test_live_without_configuration_is_degraded_never_healthy(self):
        env = {"WATCHKEEP_PROXMOX_ENDPOINT": "", "WATCHKEEP_PROXMOX_TOKEN": "",
               "WATCHKEEP_PFSENSE_LOG_PATH": "", "WATCHKEEP_PFSENSE_ENDPOINT": "",
               "WATCHKEEP_PFSENSE_API_KEY": "", "WATCHKEEP_WAZUH_ENDPOINT": "",
               "WATCHKEEP_WAZUH_JWT": "", "WATCHKEEP_NAS_MOUNT_PATH": "",
               "WATCHKEEP_BACKUP_STATUS_PATH": ""}
        with patch.dict(os.environ, env):
            report = AgentRun(make_broker("live"), "status", self.journal, mode="live").run()
        self.assertTrue(report["complete"])
        self.assertEqual(report["state"], RunState.DEGRADED.value)
        self.assertEqual(report["unknown_sources"], len(SKILLS["status"]))
        self.assertNotEqual(report["verdict"], "no_obvious_findings_in_collected_telemetry")

    def test_propose_records_tier_and_hash_and_executes_nothing(self):
        run = AgentRun(make_broker("fixture"), "status", self.journal)
        proposal = Proposal("firewall_vm_not_running", "pfsense:rule", "configure", "allow any any")
        record = run.propose(proposal)
        self.assertEqual(record["tier"], "protected")
        self.assertEqual(record["plan_hash"], proposal.change().plan_hash())
        self.assertEqual(run.tool_calls, 0)
        self.assertIn("proposal_recorded", [e["event"] for e in self._events()])

    def test_journal_is_absolute_and_contains_no_payloads(self):
        with self.assertRaises(ValueError):
            AgentRun(make_broker("fixture"), "status", Path("relative.jsonl"))
        AgentRun(make_broker("fixture"), "status", self.journal).run()
        text = self.journal.read_text()
        self.assertNotIn('"data"', text)
        self.assertNotIn("collected_at", text)

    def test_unknown_skill_and_bad_budget_are_rejected(self):
        with self.assertRaises(ValueError):
            AgentRun(make_broker("fixture"), "reboot_everything", self.journal)
        with self.assertRaises(ValueError):
            AgentRun(make_broker("fixture"), "status", self.journal, max_tool_calls=0)


if __name__ == "__main__":
    unittest.main()
