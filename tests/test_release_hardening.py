"""Hermetic checks for workflow pinning and release documentation.

No network access: every assertion reads files already in the checkout.
"""

import re
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
WORKFLOWS_DIR = ROOT / ".github" / "workflows"

USES_RE = re.compile(r"uses:\s*([^\s#]+)")
PINNED_RE = re.compile(r"@[0-9a-f]{40}$")


def load_yaml(path):
    with path.open(encoding="utf-8") as handle:
        return yaml.safe_load(handle)


def collect_nav_files(node):
    files = []
    if isinstance(node, dict):
        for value in node.values():
            files.extend(collect_nav_files(value))
    elif isinstance(node, list):
        for item in node:
            files.extend(collect_nav_files(item))
    elif isinstance(node, str):
        files.append(node)
    return files


class TestReleaseHardening(unittest.TestCase):
    def test_all_workflows_parse_and_are_sha_pinned(self):
        workflow_files = sorted(WORKFLOWS_DIR.glob("*.yml"))
        self.assertTrue(workflow_files, "expected at least one workflow file")
        for path in workflow_files:
            with self.subTest(workflow=path.name):
                parsed = load_yaml(path)
                self.assertIsInstance(parsed, dict)
                self.assertIn("jobs", parsed)
                text = path.read_text(encoding="utf-8")
                uses_refs = USES_RE.findall(text)
                self.assertTrue(uses_refs, f"{path.name}: expected uses: entries")
                for ref in uses_refs:
                    self.assertRegex(
                        ref,
                        PINNED_RE,
                        f"{path.name}:action {ref!r} is not pinned to a 40-hex commit SHA",
                    )

    def test_ci_runs_ruff_gate(self):
        text = (WORKFLOWS_DIR / "ci.yml").read_text(encoding="utf-8")
        self.assertIn("ruff check --select E9,F63,F7,F82 src scripts tests", text)

    def test_codeql_workflow_requests_security_events_write(self):
        path = WORKFLOWS_DIR / "codeql.yml"
        self.assertTrue(path.exists(), "codeql.yml workflow is missing")
        parsed = load_yaml(path)
        permissions = parsed.get("permissions") or {}
        self.assertEqual(permissions.get("security-events"), "write")
        self.assertEqual(permissions.get("contents"), "read")

    def test_mkdocs_nav_files_exist(self):
        path = ROOT / "mkdocs.yml"
        self.assertTrue(path.exists(), "mkdocs.yml is missing")
        parsed = load_yaml(path)
        self.assertIsInstance(parsed, dict)
        nav_files = collect_nav_files(parsed.get("nav") or [])
        self.assertTrue(nav_files, "mkdocs.yml nav is empty")
        for nav_file in nav_files:
            with self.subTest(nav_file=nav_file):
                self.assertTrue((ROOT / "docs" / nav_file).exists())

    def test_changelog_mentions_1_0_0(self):
        text = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
        self.assertIn("1.0.0", text)

    def test_release_checklist_covers_required_topics(self):
        path = ROOT / "docs" / "RELEASE_CHECKLIST.md"
        self.assertTrue(path.exists(), "docs/RELEASE_CHECKLIST.md is missing")
        text = path.read_text(encoding="utf-8").lower()
        self.assertIn("sync_public", text)
        self.assertIn("trusted publishing", text)
        self.assertIn("awesome-selfhosted", text)


if __name__ == "__main__":
    unittest.main()
