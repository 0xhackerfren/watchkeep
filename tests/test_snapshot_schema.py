"""Validate snapshot contract shape with Python standard library only.

This is a structural smoke check, not a full JSON Schema validator.
"""
from __future__ import annotations

import json
from pathlib import Path
import unittest

from watchkeep.mcp_server import make_broker
from watchkeep.snapshot import capture

SCHEMA = Path(__file__).resolve().parents[1] / "schemas" / "snapshot.v1.schema.json"


class SnapshotSchemaSmokeTest(unittest.TestCase):
    def test_fixture_keys_and_enums_match_contract(self):
        schema = json.loads(SCHEMA.read_text(encoding="utf-8"))
        snap = capture(make_broker("fixture"), "fixture")
        self.assertEqual(set(snap), set(schema["required"]))
        self.assertEqual(snap["schema_version"], schema["properties"]["schema_version"]["const"])
        self.assertIn(snap["mode"], schema["properties"]["mode"]["enum"])
        self.assertIn(snap["assessment"], schema["properties"]["assessment"]["enum"])
        item_schema = schema["properties"]["evidence"]["items"]
        for item in snap["evidence"]:
            self.assertEqual(set(item), set(item_schema["required"]))
            self.assertIn(item["source"], item_schema["properties"]["source"]["enum"])
            self.assertIn(item["evidence_class"], item_schema["properties"]["evidence_class"]["enum"])
        self.assertTrue(snap["simulation"])

    def test_proposed_jager_harness_is_not_a_runtime_config(self):
        manifest = (SCHEMA.parents[1] / "harnesses" / "watchkeep-observer.yaml").read_text(encoding="utf-8")
        self.assertIn("proposal_not_installed", manifest)
        self.assertIn("mode: \"fixture\"", manifest)


if __name__ == "__main__":
    unittest.main()
