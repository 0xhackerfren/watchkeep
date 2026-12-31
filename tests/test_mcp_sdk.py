"""MCP SDK integration and non-network snapshot tests."""
from __future__ import annotations

import asyncio
import importlib.util
import io
import json
import os
from contextlib import redirect_stdout
from pathlib import Path
import unittest
from unittest.mock import patch

from watchkeep.cli import main as cli_main
from watchkeep.mcp_server import make_broker, build_mcp
from watchkeep.snapshot import capture
from watchkeep.tools import by_name


class SnapshotTests(unittest.TestCase):
    def test_fixture_snapshot_identifies_simulation(self):
        snap = capture(make_broker("fixture"), "fixture")
        self.assertTrue(snap["simulation"])
        self.assertEqual(snap["assessment"], "not_assessed")
        self.assertTrue(snap["read_only"])
        self.assertEqual(len(snap["evidence"]), 12)
        self.assertTrue(all(x["evidence_class"] == "simulation" for x in snap["evidence"]))

    def test_live_without_env_fails_unknown_not_fake_healthy(self):
        with patch.dict(os.environ, {
            "WATCHKEEP_PROXMOX_ENDPOINT": "",
            "WATCHKEEP_PROXMOX_TOKEN": "",
            "WATCHKEEP_PFSENSE_LOG_PATH": "",
            "WATCHKEEP_PFSENSE_ENDPOINT": "",
            "WATCHKEEP_PFSENSE_API_KEY": "",
            "WATCHKEEP_TAILSCALE_API_TOKEN": "",
        }):
            snap = capture(make_broker("live"), "live")
        self.assertFalse(snap["simulation"])
        self.assertEqual(snap["unknown_sources"], 12)
        self.assertEqual(snap["assessment"], "incomplete")
        self.assertTrue(all(x["status"] == "unknown" for x in snap["evidence"]))

    def test_cli_snapshot_remains_fixture_even_if_live_env_set(self):
        stdout = io.StringIO()
        with patch.dict(os.environ, {"WATCHKEEP_MODE": "live"}), redirect_stdout(stdout):
            code = cli_main(["snapshot"])
        self.assertEqual(code, 0)
        self.assertTrue(json.loads(stdout.getvalue())["simulation"])

    def test_doctor_never_displays_secret(self):
        stdout = io.StringIO()
        with patch.dict(os.environ, {"WATCHKEEP_PROXMOX_TOKEN": "testSecretValue=hidden"}), redirect_stdout(stdout):
            cli_main(["doctor"])
        self.assertNotIn("testSecretValue", stdout.getvalue())
        self.assertTrue(json.loads(stdout.getvalue())["configured"]["proxmox_token"])


class OperatorSecretsAutoLoadTests(unittest.TestCase):
    def test_default_secrets_dir_is_repo_root(self):
        from watchkeep import mcp_server
        self.assertEqual(mcp_server.SECRETS_DIR, Path(mcp_server.__file__).resolve().parents[2] / "secrets")

    def test_missing_secrets_dir_is_a_noop(self):
        from watchkeep.mcp_server import _load_operator_secrets
        _load_operator_secrets(Path(os.devnull).parent / "definitely-missing-watchkeep")  # must not raise

    def test_observer_env_is_loaded_into_process(self):
        import tempfile
        from watchkeep.mcp_server import _load_operator_secrets
        with tempfile.TemporaryDirectory() as d:
            env_file = Path(d) / "observer.env"
            env_file.write_text("WATCHKEEP_PROXMOX_NODE=proxmox\n", encoding="utf-8")
            saved = os.environ.get("WATCHKEEP_PROXMOX_NODE")
            try:
                _load_operator_secrets(Path(d))
                self.assertEqual(os.environ.get("WATCHKEEP_PROXMOX_NODE"), "proxmox")
            finally:
                if saved is None:
                    os.environ.pop("WATCHKEEP_PROXMOX_NODE", None)
                else:
                    os.environ["WATCHKEEP_PROXMOX_NODE"] = saved

    def test_agent_env_is_loaded_into_process(self):
        import tempfile
        from watchkeep.mcp_server import _load_operator_secrets
        with tempfile.TemporaryDirectory() as d:
            env_file = Path(d) / "proxmox_agent.env"
            env_file.write_text(
                "WATCHKEEP_AGENT_TOKEN=watchkeep-agent@pve!agent=dummy\n",
                encoding="utf-8")
            saved = os.environ.get("WATCHKEEP_AGENT_TOKEN")
            try:
                _load_operator_secrets(Path(d))
                self.assertEqual(
                    os.environ.get("WATCHKEEP_AGENT_TOKEN"),
                    "watchkeep-agent@pve!agent=dummy")
            finally:
                if saved is None:
                    os.environ.pop("WATCHKEEP_AGENT_TOKEN", None)
                else:
                    os.environ["WATCHKEEP_AGENT_TOKEN"] = saved

    def test_refused_secrets_file_does_not_crash_server_start(self):
        import tempfile
        from watchkeep.mcp_server import _load_operator_secrets
        with tempfile.TemporaryDirectory() as d:
            env_file = Path(d) / "observer.env"
            env_file.write_text("BAD_KEY=nope\n", encoding="utf-8")
            _load_operator_secrets(Path(d))  # sanitized refusal, no raise


@unittest.skipUnless(importlib.util.find_spec("mcp"), "Install optional MCP SDK v2 to run tool tests")
class MCPServerTests(unittest.IsolatedAsyncioTestCase):
    async def test_only_read_tools_registered(self):
        server = build_mcp("fixture")
        tools = server.list_tools()
        if asyncio.iscoroutine(tools):
            tools = await tools
        names = {tool.name for tool in tools}
        # Derived from the registry so the surface cannot drift from tools.py.
        # The fixed conversation tools are the four defined inline in
        # mcp_server.build_mcp (snapshot, triage, status_run, propose_change).
        expected = set(by_name()) | {
            "watchkeep_snapshot", "watchkeep_triage",
            "watchkeep_status_run", "watchkeep_propose_change",
        }
        self.assertEqual(names, expected)
        self.assertFalse(any(n.startswith(("exec", "shell", "restart", "stop", "delete", "apply")) for n in names))

    async def test_registry_tools_are_all_registered(self):
        server = build_mcp("fixture")
        tools = server.list_tools()
        if asyncio.iscoroutine(tools):
            tools = await tools
        names = {tool.name for tool in tools}
        for spec_name in by_name():
            self.assertIn(spec_name, names)



@unittest.skipUnless(importlib.util.find_spec("mcp"), "Install optional MCP SDK v2 to run tool tests")
class ReadWriteModeTests(unittest.IsolatedAsyncioTestCase):
    async def test_readwrite_mode_registers_write_tools(self):
        import os
        from watchkeep.mcp_server import build_mcp as build
        old = os.environ.pop("WATCHKEEP_AGENT_TOKEN", None)
        old_node = os.environ.pop("WATCHKEEP_PROXMOX_NODE", None)
        old_endpoint = os.environ.pop("WATCHKEEP_PROXMOX_ENDPOINT", None)
        old_ca = os.environ.pop("WATCHKEEP_PROXMOX_CA_FILE", None)
        old_mode = os.environ.pop("WATCHKEEP_MODE", None)
        try:
            server = build("readwrite")
            tools = server.list_tools()
            if asyncio.iscoroutine(tools):
                tools = await tools
            names = {tool.name for tool in tools}
            self.assertIn("proxmox_vm_start", names)
            self.assertIn("proxmox_vm_destroy", names)
            self.assertIn("proxmox_vm_attach_disk", names)
            self.assertIn("proxmox_vm_migrate", names)
            self.assertIn("proxmox_vm_backup", names)
            self.assertIn("proxmox_storage_delete_content", names)
            self.assertIn("proxmox_node_service", names)
            self.assertIn("proxmox_ct_create", names)
            self.assertIn("proxmox_pool_add", names)
            self.assertIn("proxmox_pool_create", names)
            self.assertGreater(len(names), 40)
        finally:
            if old is not None:
                os.environ["WATCHKEEP_AGENT_TOKEN"] = old
            if old_node is not None:
                os.environ["WATCHKEEP_PROXMOX_NODE"] = old_node
            if old_endpoint is not None:
                os.environ["WATCHKEEP_PROXMOX_ENDPOINT"] = old_endpoint
            if old_ca is not None:
                os.environ["WATCHKEEP_PROXMOX_CA_FILE"] = old_ca
            if old_mode is not None:
                os.environ["WATCHKEEP_MODE"] = old_mode

    async def test_readonly_mode_has_no_write_tools(self):
        from watchkeep.mcp_server import build_mcp as build
        server = build("fixture")
        tools = server.list_tools()
        if asyncio.iscoroutine(tools):
            tools = await tools
        names = {tool.name for tool in tools}
        for name in names:
            self.assertNotIn("vm_destroy", name)
            self.assertNotIn("ct_destroy", name)
            self.assertNotIn("attach_disk", name)
            self.assertNotIn("vm_migrate", name)
            self.assertNotIn("vm_backup", name)
            self.assertNotIn("storage_delete", name)
            self.assertNotEqual(name, "proxmox_node_service")


if __name__ == "__main__":
    unittest.main()