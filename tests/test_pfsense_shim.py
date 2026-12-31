"""Contract tests for the WATCHKEEP pfSense shim (PHP, not importable here).

The shim runs only on the firewall, so these tests pin the deploy-time
contract: the installer embeds the canonical shim verbatim, and the
rule.list projection carries the fields operators need to audit a rule
(descr, interface, source, destination, port). Omitting `source` forced a
raw `pfctl` read over admin SSH on 2026-12-20; this test keeps it visible.
"""
from __future__ import annotations

import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SHIM_PATH = ROOT / "deploy" / "pfsense" / "watchkeep_pfsense_shim.php"
INSTALLER_PATH = ROOT / "deploy" / "pfsense" / "watchkeep_pfsense_shim_install.sh"


def _embedded_lines(lines):
    start = next(i for i, line in enumerate(lines) if line.endswith("<<'EOF_SHIM'"))
    end = next(i for i, line in enumerate(lines) if i > start and line == "EOF_SHIM")
    return lines[start + 1:end], start


class PfSenseShimContractTests(unittest.TestCase):
    def test_installer_embeds_the_canonical_shim(self):
        canonical = SHIM_PATH.read_text(encoding="utf-8")
        lines = INSTALLER_PATH.read_text(encoding="utf-8").splitlines()
        embedded_lines, _ = _embedded_lines(lines)
        embedded = "\n".join(embedded_lines).rstrip("\n") + "\n"
        self.assertEqual(embedded, canonical)

    def test_embedded_shim_first_line_is_php(self):
        lines = INSTALLER_PATH.read_text(encoding="utf-8").splitlines()
        embedded_lines, _ = _embedded_lines(lines)
        self.assertEqual(embedded_lines[0], "#!/usr/local/bin/php")

    def test_dhcp_map_ops_exist_with_guard_invariants(self):
        shim = SHIM_PATH.read_text(encoding="utf-8")
        for op in ("dhcp.map.list", "dhcp.map.add", "dhcp.map.remove"):
            self.assertIn(f'if ($op === "{op}")', shim)
        add_start = shim.index('if ($op === "dhcp.map.add")')
        add_block = shim[add_start:shim.index('if ($op === "dhcp.map.remove")', add_start)]
        # Only WATCHKEEP-managed reservations may be created, config is
        # backed up before the write, and Kea is reconfigured in-process.
        self.assertIn("WATCHKEEP:", add_block)
        self.assertIn("pre-dhcp-", add_block)
        self.assertIn("services_dhcpd_configure", add_block)
        self.assertIn("write_config", add_block)
        rem_start = shim.index('if ($op === "dhcp.map.remove")')
        rem_block = shim[rem_start:shim.index('if ($op === "rule.batch")', rem_start)]
        # Removal only touches WATCHKEEP-managed reservations.
        self.assertIn("WATCHKEEP:", rem_block)
        self.assertIn("pre-dhcp-", rem_block)

    def test_vlan_and_interface_ops_exist_with_guard_invariants(self):
        shim = SHIM_PATH.read_text(encoding="utf-8")
        for op in ("vlan.add", "interface.add"):
            self.assertIn(f'if ($op === "{op}")', shim)
        vlan_start = shim.index('if ($op === "vlan.add")')
        vlan_block = shim[vlan_start:shim.index('if ($op === "interface.add")', vlan_start)]
        # Managed descriptions only, tag range checked, backed up first.
        self.assertIn("WATCHKEEP:", vlan_block)
        self.assertIn("4094", vlan_block)
        self.assertIn("pre-vlan-", vlan_block)
        self.assertIn("write_config", vlan_block)
        iface_start = shim.index('if ($op === "interface.add")')
        iface_block = shim[iface_start:shim.index('throw new Exception("op not in allowlist")', iface_start)]
        self.assertIn("WATCHKEEP:", iface_block)
        self.assertIn("pre-interface-", iface_block)
        self.assertIn("write_config", iface_block)
        self.assertIn("interface_configure", iface_block)
        # Anti-lockout invariant: refusing when the admin SSH rule is gone.
        self.assertIn("admin ssh from trusted home", iface_block)

    def test_rule_list_projection_includes_source(self):
        shim = SHIM_PATH.read_text(encoding="utf-8")
        start = shim.index('if ($op === "rule.list")')
        block = shim[start:shim.index('if ($op === "rule.add")', start)]
        self.assertIn('$r["source"]', block)
        self.assertIn('$r["destination"]', block)
        self.assertIn('$r["descr"]', block)


if __name__ == "__main__":
    unittest.main()
