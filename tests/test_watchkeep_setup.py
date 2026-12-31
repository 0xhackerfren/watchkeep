"""Contract tests for deploy/pve/watchkeep_setup.sh (string level).

The setup script is the one-time host entry point (QUICKSTART step 2):
it must run the existing phase installers in order, never hardcode site
values or secrets, and finish with the Tailscale CT phase through the
host shim guest-exec lane.
"""
from __future__ import annotations

import unittest
from pathlib import Path

SCRIPT = (
    Path(__file__).resolve().parent.parent
    / "deploy" / "pve" / "watchkeep_setup.sh"
)


class WatchkeepSetupScriptTests(unittest.TestCase):
    def setUp(self):
        self.text = SCRIPT.read_text(encoding="utf-8")

    def test_phase_installers_run_in_order(self):
        text = self.text
        identities = text.index("bootstrap_identities.sh")
        shim = text.index("watchkeep_shim_install.sh")
        agent = text.index("agent_access_bootstrap.sh")
        tun = text.index("/dev/net/tun")
        setup_recipe = text.index("tailscale-setup")
        self.assertLess(identities, shim)
        self.assertLess(shim, agent)
        self.assertLess(agent, tun)
        self.assertLess(tun, setup_recipe)

    def test_tailscale_ct_phase_guards_and_prompts(self):
        text = self.text
        self.assertIn("pct status", text)
        self.assertIn("nesting=1,keyctl=1", text)
        self.assertIn("ct.guest-exec", text)
        self.assertIn("tailscale-status", text)
        self.assertIn("/root/.watchkeep-tailscale-authkey", text)
        self.assertIn("pct push", text)
        # Secret entry is silent and the prompt is skippable.
        self.assertIn("read -s", text)

    def test_no_site_values_or_secret_shapes(self):
        text = self.text
        self.assertNotIn("192.168.1.", text)
        self.assertNotIn("tskey-api-", text)
        self.assertNotIn("tskey-auth-", text)
        self.assertNotIn(".ts.net", text)

    def test_usage_requires_backup_storage(self):
        self.assertIn("set -eu", self.text)
        self.assertIn("backup storage", self.text.lower())


if __name__ == "__main__":
    unittest.main()
