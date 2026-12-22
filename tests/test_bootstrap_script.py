"""Regression tests for deploy/host/agent_access_bootstrap.sh (string level)."""
import unittest
from pathlib import Path

SCRIPT = (
    Path(__file__).resolve().parent.parent
    / "deploy" / "host" / "agent_access_bootstrap.sh"
)


class BootstrapScriptTests(unittest.TestCase):
    def setUp(self):
        self.text = SCRIPT.read_text(encoding="utf-8")

    def test_no_invalid_vm_monitor_privilege(self):
        # VM.Monitor does not exist on PVE 9.2; including it in PRIVS made
        # role creation fail 400 while the fallback hid the error.
        import re
        m = re.search(r'PRIVS="([^"]+)"', self.text)
        self.assertIsNotNone(m)
        self.assertNotIn("VM.Monitor", m.group(1).split())

    def test_role_converges_add_or_modify(self):
        self.assertIn("role add WatchkeepFull", self.text)
        self.assertIn("role modify WatchkeepFull", self.text)

    def test_core_privileges_present(self):
        for priv in ("VM.Audit", "VM.Config.Cloudinit", "VM.PowerMgmt", "Pool.Allocate"):
            self.assertIn(priv, self.text)


if __name__ == "__main__":
    unittest.main()
