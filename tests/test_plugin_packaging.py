"""Plugin packaging contract tests: manifests, surfaces, lane gate, generator.

Mirrors the pentesting platform plugin layout: Cursor manifest,
portable manifest, MCP server declaration, skills/rules/commands/
agents/hooks, marketplace generator, and the direct-mutation shell
gate. All offline; the gate is exercised via subprocess stdin.
"""
from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from watchkeep import __version__  # noqa: E402


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


gen = _load("gen_plugin_marketplace", ROOT / "scripts" / "gen_plugin_marketplace.py")
# sync_public.py is private-only staging tooling (excluded from the
# public tree); the allowlist test skips when it is absent.
_SYNC_PATH = ROOT / "scripts" / "sync_public.py"
sync_public = _load("sync_public_plugin", _SYNC_PATH) if _SYNC_PATH.exists() else None


class ManifestTests(unittest.TestCase):
    def test_cursor_plugin_manifest_complete_and_versioned(self):
        doc = json.loads((ROOT / ".cursor-plugin" / "plugin.json").read_text(encoding="utf-8"))
        self.assertEqual(doc["name"], "watchkeep")
        self.assertEqual(doc["version"], __version__)
        for pointer in ("rules", "agents", "skills", "commands", "hooks", "mcpServers"):
            self.assertIn(pointer, doc)
        self.assertTrue((ROOT / doc["mcpServers"]).is_file())
        self.assertTrue((ROOT / doc["hooks"]).is_file())

    def test_portable_manifest_and_mcp_declaration(self):
        portable = json.loads((ROOT / "plugin.json").read_text(encoding="utf-8"))
        self.assertEqual(portable["name"], "watchkeep")
        self.assertEqual(portable["version"], __version__)
        mcp = json.loads((ROOT / "mcp.json").read_text(encoding="utf-8"))
        server = mcp["mcpServers"]["watchkeep"]
        self.assertEqual(server["type"], "stdio")
        self.assertTrue(any("mcp-launch" in arg for arg in server["args"]))

    def test_skill_rules_commands_agents_surfaces_exist(self):
        self.assertTrue((ROOT / "skills" / "watchkeep-operate" / "SKILL.md").is_file())
        for rule in ("watchkeep-safety.mdc", "watchkeep-adapters.mdc"):
            self.assertTrue((ROOT / "rules" / rule).is_file(), rule)
        for command in ("watchkeep-status.md", "watchkeep-triage.md", "watchkeep-doctor.md"):
            path = ROOT / "commands" / command
            text = path.read_text(encoding="utf-8")
            self.assertTrue(text.startswith("---"), command)
            self.assertIn("name:", text.split("---", 2)[1], command)
            self.assertIn("description:", text.split("---", 2)[1], command)
        for agent in ("watchkeep-observer.md", "watchkeep-planner.md"):
            text = (ROOT / "agents" / agent).read_text(encoding="utf-8")
            self.assertIn("readonly: true", text.split("---", 2)[1], agent)


class LaneGateTests(unittest.TestCase):
    GATE = ROOT / "hooks" / "gates" / "watchkeep_lane_gate.py"

    def _run_gate(self, command, env_extra=None):
        import os
        env = dict(os.environ)
        env.pop("WATCHKEEP_ALLOW_DIRECT_MUTATION", None)
        if env_extra:
            env.update(env_extra)
        return subprocess.run(
            [sys.executable, str(self.GATE)],
            input=json.dumps({"command": command}),
            capture_output=True, text=True, timeout=30, env=env,
        )

    def test_gate_blocks_direct_mutations(self):
        blocked = [
            "qm set 120 -cores 4",
            "pct exec 130 -- tailscale up",
            "terraform apply -auto-approve",
            "curl -X POST https://pve.example.invalid:8006/api2/json/nodes/pve/qemu/120/config -d cores=4",
            "python -c \"from watchkeep.proxmox_write import ProxmoxWriter\"",
        ]
        for command in blocked:
            proc = self._run_gate(command)
            self.assertEqual(proc.returncode, 2, command)
            self.assertIn("BLOCKED", proc.stderr)

    def test_gate_allows_sanctioned_paths(self):
        allowed = [
            "python -m watchkeep.cli doctor",
            "python -m unittest discover -s tests",
            "git status --short",
            "python scripts/run_provision.py --change-file plans/x.json --secrets secrets/tf.env --journal C:\\tmp\\j.jsonl --approved-plan-hash abc",
            "terraform -chdir=infra/stacks/proxmox plan",
        ]
        for command in allowed:
            proc = self._run_gate(command)
            self.assertEqual(proc.returncode, 0, command)

    def test_gate_break_glass_env_allows_with_warning(self):
        proc = self._run_gate("qm set 120 -cores 4", {"WATCHKEEP_ALLOW_DIRECT_MUTATION": "1"})
        self.assertEqual(proc.returncode, 0)
        self.assertIn("break-glass", proc.stderr)


class MarketplaceGeneratorTests(unittest.TestCase):
    def test_build_and_validate_roundtrip(self):
        sha = "a" * 40
        doc = gen.build_marketplace("0.2.0", sha)
        self.assertEqual(gen.validate_marketplace(doc, expected_version="0.2.0"), [])
        self.assertEqual(doc["plugins"][0]["source"]["ref"], sha)
        self.assertEqual(doc["metadata"]["version"], "0.2.0")

    def test_validate_rejects_wildcard_and_missing_owner_shape(self):
        doc = gen.build_marketplace("0.2.0", "b" * 40)
        doc["plugins"][0]["source"]["ref"] = "v0.2.0"
        errors = gen.validate_marketplace(doc)
        self.assertTrue(any("40-char" in e for e in errors), errors)

    def test_resolve_ref_rejects_short_sha(self):
        with self.assertRaises(ValueError):
            gen.resolve_ref("0.2.0", explicit="abc123")


class McpLaunchTests(unittest.TestCase):
    def test_launch_check_prints_version(self):
        proc = subprocess.run(
            [sys.executable, str(ROOT / "scripts" / "mcp-launch.py"), "--check"],
            capture_output=True, text=True, timeout=60,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn(__version__, proc.stdout)


@unittest.skipUnless(sync_public is not None, "sync_public is private-only staging tooling")
class SyncAllowlistTests(unittest.TestCase):
    def test_plugin_paths_included_private_tools_excluded(self):
        for pattern in (".cursor-plugin/*", "plugin.json", "mcp.json",
                        "skills/*", "rules/*", "commands/*", "agents/*", "hooks/*"):
            self.assertIn(pattern, sync_public.INCLUDE)
        for name in ("scripts/check_public_drift.py", "scripts/publish_public.py"):
            self.assertIn(name, sync_public.EXCLUDE)


if __name__ == "__main__":
    unittest.main()
