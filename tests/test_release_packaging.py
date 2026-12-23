"""Release packaging contract: pyproject, Docker, compose, release workflow.

Hermetic by design: no network, no Docker daemon, no bash required (the
bash -n checks skip when bash is unavailable). The env-var coverage check
extracts variable names dynamically from the src tree so a newly read
variable fails here until it is documented in .env.example.
"""
from __future__ import annotations

import re
import shutil
import subprocess
import tomllib
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]

# Variables read in src that are intentionally outside the dynamic
# extraction below. SSL_CERT_FILE is a generic TLS variable allowed by
# secrets_env.ALLOWED_EXACT_KEYS; it is documented in .env.example but is
# not WATCHKEEP-specific, so it stays out of the required set.
KNOWN_EXCLUSIONS = {"SSL_CERT_FILE"}

# Vars the release profile documents ahead of their readers (notify lane).
# They must stay present in .env.example even though src does not read
# them yet.
DOCUMENTED_AHEAD_OF_CODE = {
    "WATCHKEEP_NOTIFY_WEBHOOKS",
    "WATCHKEEP_NOTIFY_MIN_SEVERITY",
    "WATCHKEEP_NODE_SERVICE_ALLOWLIST",
    "WATCHKEEP_STATE_PATH",
}


def _src_env_names() -> set[str]:
    names: set[str] = set()
    pattern = re.compile(r"WATCHKEEP_[A-Z0-9_]+")
    for path in (REPO_ROOT / "src").rglob("*.py"):
        text = path.read_text(encoding="utf-8", errors="ignore")
        names.update(pattern.findall(text))
        if "PROXMOX_VE_API_TOKEN" in text:
            names.add("PROXMOX_VE_API_TOKEN")
    return names - KNOWN_EXCLUSIONS


class PyprojectTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = tomllib.loads(
            (REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))

    def test_readme_license_and_identity(self):
        project = self.data["project"]
        self.assertEqual(project["name"], "watchkeep-infra")
        self.assertEqual(project.get("readme"), "README.md")
        license_value = str(project.get("license", ""))
        self.assertIn("Apache", license_value)
        self.assertEqual(project.get("dynamic"), ["version"])

    def test_classifiers_cover_supported_runtimes(self):
        classifiers = self.data["project"].get("classifiers", [])
        joined = "\n".join(classifiers)
        self.assertIn("Programming Language :: Python :: 3.11", joined)
        self.assertIn("Programming Language :: Python :: 3.12", joined)
        self.assertIn("Operating System", joined)

    def test_console_extra_declares_pve_console_dependencies(self):
        extras = self.data["project"]["optional-dependencies"]
        console = " ".join(extras.get("console", [])).lower()
        self.assertIn("cryptography", console)
        self.assertIn("websockets", console)
        self.assertIn("pillow", console)
        self.assertIn("mcp", extras)

    def test_ruff_line_length(self):
        self.assertEqual(self.data["tool"]["ruff"]["line-length"], 100)


class DockerfileTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.text = (REPO_ROOT / "Dockerfile").read_text(encoding="utf-8")

    def test_runs_as_non_root_with_default_command(self):
        self.assertIn("python:3.12-slim", self.text)
        self.assertRegex(self.text, r"(?m)^USER watchkeep$")
        self.assertNotRegex(self.text, r"(?m)^USER root")
        self.assertIn("CMD", self.text)
        self.assertIn("snapshot", self.text)

    def test_healthcheck_needs_no_network(self):
        self.assertIn("HEALTHCHECK", self.text)
        self.assertIn("import watchkeep", self.text.replace("'", "").replace('"', ""))


class ComposeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import yaml

        cls.data = yaml.safe_load(
            (REPO_ROOT / "compose.yaml").read_text(encoding="utf-8"))

    def test_demo_service_starts_with_zero_secrets(self):
        services = self.data["services"]
        demo = services["watchkeep"]
        self.assertIn("demo", demo.get("profiles", []))
        self.assertIn("snapshot", " ".join(
            [demo.get("command", "")] if isinstance(demo.get("command"), str)
            else list(demo.get("command", []))))
        volumes = [str(v) for v in demo.get("volumes", [])]
        self.assertFalse(any("secrets" in v for v in volumes), volumes)
        self.assertFalse(any(v.startswith("./") for v in volumes), volumes)

    def test_watch_service_uses_absolute_journal_in_named_volume(self):
        watch = self.data["services"]["watch"]
        self.assertIn("watch", watch.get("profiles", []))
        command = watch.get("command", "")
        command_text = command if isinstance(command, str) else " ".join(command)
        self.assertIn("/var/lib/watchkeep/journal.jsonl", command_text)
        volumes = [str(v) for v in watch.get("volumes", [])]
        self.assertTrue(any("/var/lib/watchkeep" in v for v in volumes), volumes)
        self.assertIn("watchkeep-journal", self.data.get("volumes", {}))


class ReleaseWorkflowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.text = (REPO_ROOT / ".github" / "workflows" / "release.yml").read_text(
            encoding="utf-8")

    def test_tag_trigger_and_trusted_publishing(self):
        self.assertIn("v*", self.text)
        self.assertIn("id-token: write", self.text)
        self.assertIn("gh-action-pypi-publish", self.text)
        self.assertNotIn("password:", self.text.lower().split("pypi")[0][-200:])

    def test_container_published_to_ghcr(self):
        self.assertIn("ghcr.io/${{ github.repository }}", self.text)
        self.assertIn("buildx", self.text.lower())

    def test_workflow_yaml_parses(self):
        import yaml

        data = yaml.safe_load(self.text)
        triggers = data.get("on", data.get(True, {}))
        tags = str(triggers)
        self.assertIn("v*", tags)
        permissions = data.get("permissions", {})
        self.assertEqual(permissions.get("contents"), "read")
        self.assertEqual(permissions.get("id-token"), "write")


class EnvExampleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.text = (REPO_ROOT / ".env.example").read_text(encoding="utf-8")

    def test_covers_every_var_read_under_src(self):
        missing = sorted(n for n in _src_env_names() if n not in self.text)
        self.assertEqual(missing, [])

    def test_documents_loader_and_ahead_of_code_vars(self):
        self.assertIn("secrets_env", self.text)
        for name in DOCUMENTED_AHEAD_OF_CODE:
            self.assertIn(name, self.text)


class ContainerScriptTests(unittest.TestCase):
    def _bash_path(self, path: Path) -> str:
        if path.drive and len(path.drive) == 2:
            rest = str(path)[2:].replace("\\", "/")
            return f"/mnt/{path.drive[0].lower()}{rest}"
        return str(path).replace("\\", "/")

    def test_scripts_exist_with_bash_shebang(self):
        for rel in ("ct/watchkeep.sh", "install/watchkeep-install.sh"):
            text = (REPO_ROOT / rel).read_text(encoding="utf-8")
            self.assertTrue(
                text.startswith("#!/usr/bin/env bash") or text.startswith("#!/bin/bash"),
                rel)

    def test_scripts_pass_bash_n_when_bash_exists(self):
        if shutil.which("bash") is None:
            self.skipTest("bash not available on this host")
        for rel in ("ct/watchkeep.sh", "install/watchkeep-install.sh"):
            result = subprocess.run(
                ["bash", "-n", self._bash_path(REPO_ROOT / rel)],
                capture_output=True, text=True, timeout=60)
            self.assertEqual(result.returncode, 0, f"{rel}: {result.stderr}")


if __name__ == "__main__":
    unittest.main()
