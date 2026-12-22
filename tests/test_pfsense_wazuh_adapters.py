"""Offline tests for pfSense pfREST v2 and Wazuh FIM summary adapters.

Researched fixed paths:
- pfREST v2 endpoint sources in pfrest/pfSense-pkg-RESTAPI declare
  $this->url for each endpoint class, e.g. FirewallRulesEndpoint.inc
  ("/api/v2/firewall/rules"), FirewallNATPortForwardsEndpoint.inc
  ("/api/v2/firewall/nat/port_forwards") and
  StatusDHCPServerLeasesEndpoint.inc ("/api/v2/status/dhcp_server/leases").
  https://github.com/pfrest/pfSense-pkg-RESTAPI
- Wazuh manager API v4 OpenAPI spec (spec-v4.14.12.yaml) documents
  GET /syscheck/{agent_id} ("Return FIM findings in the specified agent");
  the manager agent id 000 is used as a fixed path constant.
  https://documentation.wazuh.com/4.14/user-manual/api/reference.html

Injected transports only; no network.
"""
from __future__ import annotations

import json
import unittest

from watchkeep.broker import ALLOWED_TOOLS
from watchkeep.fixtures import demo_broker
from watchkeep.mcp_server import make_broker
from watchkeep.pfsense_readonly import (
    ALLOWED_PATHS, DHCP_PATH, NAT_PATH, RULES_PATH, PfSenseReader,
)
from watchkeep.tools import by_name
from watchkeep.wazuh_readonly import (
    AGENT_PATH, ALLOWED_WAZUH_PATHS, FIM_PATH, WazuhConfigError, WazuhReader,
)


def _pfsense_reader(rows, seen=None):
    def transport(path):
        if seen is not None:
            seen.append(path)
        return {"code": 200, "status": "ok", "data": rows}
    return PfSenseReader("https://pfsense.invalid", "dummy-key", transport=transport)


def _wazuh_reader(fim_body=None, agent_body=None, seen=None):
    if agent_body is None:
        agent_body = {"error": 0, "data": {
            "affected_items": [{"status": "active"}], "total_affected_items": 1}}
    if fim_body is None:
        fim_body = {"error": 0, "data": {"affected_items": [], "total_affected_items": 0}}

    def fixed_transport(path):
        if seen is not None:
            seen.append(path)
        return fim_body
    return WazuhReader(
        "https://wazuh.invalid:55000", "dummy-jwt",
        transport=lambda: agent_body, fixed_transport=fixed_transport,
    )


POISON = ("POISON-SOURCE", "POISON-DEST", "POISON-IP", "POISON-MAC",
          "POISON-SECRET", "POISON-HOST", "POISON-PATH", "POISON-TITLE")


class PfSensePathTests(unittest.TestCase):
    def test_researched_path_constants_and_allowlist(self):
        self.assertEqual(RULES_PATH, "/api/v2/firewall/rules")
        self.assertEqual(NAT_PATH, "/api/v2/firewall/nat/port_forwards")
        self.assertEqual(DHCP_PATH, "/api/v2/status/dhcp_server/leases")
        for path in (RULES_PATH, NAT_PATH, DHCP_PATH):
            self.assertIn(path, ALLOWED_PATHS)


class PfSenseRulesTests(unittest.TestCase):
    def test_projection_drops_poison_fields(self):
        seen = []
        reader = _pfsense_reader([{
            "descr": "allow web", "type": "pass", "protocol": "tcp",
            "interface": "wan", "disabled": False,
            "source": "POISON-SOURCE", "destination": "POISON-DEST",
            "ip": "POISON-IP", "mac": "POISON-MAC", "secret": "POISON-SECRET",
            "source_port": "POISON-SOURCE",
        }], seen)
        result = reader.firewall_rules_summary()
        self.assertEqual(seen, [RULES_PATH])
        self.assertEqual(result["rules"], [{
            "description": "allow web", "action": "pass",
            "protocol": "tcp", "interface": "wan", "disabled": False,
        }])
        self.assertFalse(result["truncated"])
        dumped = json.dumps(result)
        for token in POISON:
            self.assertNotIn(token, dumped)

    def test_disabled_derivation_enable_and_description_fallback(self):
        reader = _pfsense_reader([
            {"descr": "a", "type": "block", "enable": True},
            {"description": "b", "action": "pass", "enable": False},
            {"descr": "c", "type": "pass", "disabled": True, "enable": True},
        ])
        rows = reader.firewall_rules_summary()["rules"]
        self.assertEqual([r["disabled"] for r in rows], [False, True, True])
        self.assertEqual(rows[1]["description"], "b")
        self.assertEqual(rows[1]["action"], "pass")
        self.assertIsNone(rows[0]["protocol"])
        self.assertIsNone(rows[0]["interface"])

    def test_missing_disabled_state_raises(self):
        for row in ({"descr": "x", "type": "pass"},
                    {"descr": "x", "type": "pass", "disabled": "yes"}):
            with self.assertRaises(ValueError):
                _pfsense_reader([row]).firewall_rules_summary()

    def test_rules_cap_128_truncated(self):
        rows = [{"descr": f"r{i}", "type": "pass", "disabled": False}
                for i in range(130)]
        result = _pfsense_reader(rows).firewall_rules_summary()
        self.assertEqual(len(result["rules"]), 128)
        self.assertTrue(result["truncated"])

    def test_bad_envelope_and_non_dict_row_raise(self):
        def bad_transport(path):
            return {"code": 403, "status": "error", "data": []}
        reader = PfSenseReader("https://pfsense.invalid", "dummy-key",
                               transport=bad_transport)
        with self.assertRaises(ValueError):
            reader.firewall_rules_summary()
        with self.assertRaises(ValueError):
            _pfsense_reader(["not-a-dict"]).firewall_rules_summary()


class PfSenseNatTests(unittest.TestCase):
    def test_projection_drops_address_detail(self):
        seen = []
        reader = _pfsense_reader([{
            "descr": "web forward", "protocol": "tcp", "disabled": True,
            "destination": "POISON-DEST", "target": "POISON-IP",
            "local_port": "POISON-SOURCE", "secret": "POISON-SECRET",
        }], seen)
        result = reader.nat_summary()
        self.assertEqual(seen, [NAT_PATH])
        self.assertEqual(result["port_forwards"], [{
            "description": "web forward", "protocol": "tcp", "disabled": True,
        }])
        dumped = json.dumps(result)
        for token in POISON:
            self.assertNotIn(token, dumped)

    def test_nat_disabled_derivation_and_missing_raises(self):
        rows = [{"descr": "n1", "protocol": "udp", "enable": False}]
        result = _pfsense_reader(rows).nat_summary()
        self.assertTrue(result["port_forwards"][0]["disabled"])
        with self.assertRaises(ValueError):
            _pfsense_reader([{"descr": "n2", "protocol": "tcp"}]).nat_summary()

    def test_nat_cap_128_truncated(self):
        rows = [{"descr": f"n{i}", "protocol": "tcp", "disabled": False}
                for i in range(129)]
        result = _pfsense_reader(rows).nat_summary()
        self.assertEqual(len(result["port_forwards"]), 128)
        self.assertTrue(result["truncated"])


class PfSenseDhcpTests(unittest.TestCase):
    def test_counts_only_no_lease_fields(self):
        seen = []
        reader = _pfsense_reader([
            {"ip": "POISON-IP", "mac": "POISON-MAC", "hostname": "POISON-HOST"},
            {"ip": "POISON-IP", "mac": "POISON-MAC", "name": "POISON-HOST"},
        ], seen)
        result = reader.dhcp_summary()
        self.assertEqual(seen, [DHCP_PATH])
        self.assertEqual(result, {"leases_sampled": 2, "total_reported": 2,
                                  "truncated": False})
        dumped = json.dumps(result)
        for token in POISON:
            self.assertNotIn(token, dumped)

    def test_dhcp_cap_256_truncated(self):
        rows = [{"ip": "192.168.0.10"} for _ in range(300)]
        result = _pfsense_reader(rows).dhcp_summary()
        self.assertEqual(result, {"leases_sampled": 256, "total_reported": 300,
                                  "truncated": True})


class WazuhFimTests(unittest.TestCase):
    def test_existing_agent_summary_still_works_with_old_transport(self):
        reader = _wazuh_reader()
        result = reader.agent_summary()
        self.assertEqual(result["counts_sampled"]["active"], 1)
        self.assertEqual(result["total_affected_items"], 1)

    def test_fim_path_constant_and_allowlist(self):
        self.assertEqual(FIM_PATH, "/syscheck/000?limit=100")
        self.assertEqual(ALLOWED_WAZUH_PATHS, frozenset({AGENT_PATH, FIM_PATH}))

    def test_fim_projection_counts_only_and_poison_absent(self):
        seen = []
        body = {"error": 0, "data": {"total_affected_items": 10, "affected_items": [
            {"agent": "001", "file": "/etc/POISON-PATH", "ip": "POISON-IP",
             "name": "POISON-HOST", "title": "POISON-TITLE"},
            {"agent": "001", "file": "/etc/POISON-PATH"},
            {"agent_id": "002", "file": "/etc/POISON-PATH"},
            {"file": "/etc/POISON-PATH", "type": "file", "changes": 1},
        ]}}
        result = _wazuh_reader(fim_body=body, seen=seen).fim_summary()
        self.assertEqual(seen, [FIM_PATH])
        self.assertEqual(result["source"], "wazuh_manager_api")
        self.assertEqual(result["total_affected_items"], 10)
        self.assertEqual(result["sample_size"], 4)
        self.assertTrue(result["partial"])
        self.assertEqual(result["by_agent"], [
            {"agent_id": "001", "count": 2},
            {"agent_id": "000", "count": 1},
            {"agent_id": "002", "count": 1},
        ])
        dumped = json.dumps(result)
        for token in POISON:
            self.assertNotIn(token, dumped)
        self.assertNotIn("/etc/", dumped)

    def test_fim_top10_and_numeric_id_tiebreak(self):
        items = ([{"agent": 10}] * 3 + [{"agent": 2}] * 3
                 + [{"agent": i} for i in range(20, 32)])
        body = {"error": 0, "data": {
            "affected_items": items, "total_affected_items": len(items)}}
        result = _wazuh_reader(fim_body=body).fim_summary()
        self.assertEqual(len(result["by_agent"]), 10)
        self.assertEqual(result["by_agent"][0], {"agent_id": 2, "count": 3})
        self.assertEqual(result["by_agent"][1], {"agent_id": 10, "count": 3})
        self.assertFalse(result["partial"])

    def test_fim_total_and_shape_validation(self):
        bad_bodies = [
            {"error": 0, "data": {"affected_items": [{"agent": "1"}, {"agent": "1"}],
                                  "total_affected_items": 1}},
            {"error": 0, "data": {"affected_items": [], "total_affected_items": "0"}},
            {"error": 0, "data": {"affected_items": [], "total_affected_items": True}},
            {"error": 0, "data": {"affected_items": []}},
            {"error": 0, "data": {"affected_items": ["nope"],
                                  "total_affected_items": 1}},
            {"error": 7, "data": {"affected_items": [], "total_affected_items": 0}},
            {"error": 0, "data": {"affected_items": "nope",
                                  "total_affected_items": 0}},
        ]
        for body in bad_bodies:
            with self.assertRaises(ValueError):
                _wazuh_reader(fim_body=body).fim_summary()

    def test_fim_empty_sample(self):
        result = _wazuh_reader().fim_summary()
        self.assertEqual(result["sample_size"], 0)
        self.assertEqual(result["by_agent"], [])
        self.assertFalse(result["partial"])

    def test_forbidden_path_refused(self):
        reader = _wazuh_reader()
        for path in ("/agents", "/syscheck/001?limit=100", "/etc/passwd"):
            with self.assertRaises((WazuhConfigError, ValueError)):
                reader._fetch_path(path)


class WiringTests(unittest.TestCase):
    def test_registry_and_allowlist_contain_new_tools(self):
        expected = {
            "pfsense_firewall_rules_summary": "pfsense.rules_summary",
            "pfsense_nat_summary": "pfsense.nat_summary",
            "pfsense_dhcp_summary": "pfsense.dhcp_summary",
            "wazuh_fim_summary": "wazuh.fim_summary",
        }
        registry = by_name()
        for name, observation in expected.items():
            self.assertIn(name, registry)
            self.assertEqual(registry[name].observation, observation)
            self.assertIn(observation, ALLOWED_TOOLS)

    def test_fixture_broker_observe_new_tools_ok(self):
        for mode_broker in (demo_broker(), make_broker(mode="fixture")):
            for observation in ("pfsense.rules_summary", "pfsense.nat_summary",
                                "pfsense.dhcp_summary", "wazuh.fim_summary"):
                result = mode_broker.observe(observation)
                self.assertEqual(result.status, "ok", observation)
            dhcp = mode_broker.observe("pfsense.dhcp_summary")
            self.assertEqual(dhcp.data["leases_sampled"], 0)
            fim = mode_broker.observe("wazuh.fim_summary")
            self.assertEqual(fim.data["by_agent"], [])

    def test_live_broker_registers_new_handlers(self):
        handlers = make_broker(mode="live")._handlers
        for observation in ("pfsense.rules_summary", "pfsense.nat_summary",
                            "pfsense.dhcp_summary", "wazuh.fim_summary"):
            self.assertIn(observation, handlers)


if __name__ == "__main__":
    unittest.main()
