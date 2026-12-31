"""Offline tests for the Tailscale control-plane read-only adapter.

Researched fixed path (official API docs, https://tailscale.com/api):
GET /api/v2/tailnet/{tailnet}/devices with fields=all is required for
advertisedRoutes/enabledRoutes; the literal "-" tailnet resolves to the
token's own tailnet. OAuth scope devices:core:read. No pagination.

Injected transports only; no network. Poison fields cover every value
class ADR 0006 says must never leave the adapter: device names, owner
emails, tailnet addresses, MagicDNS names, keys, and route CIDRs.
"""
from __future__ import annotations

import importlib.util
import json
import unittest
from pathlib import Path

from watchkeep.agent import SKILLS
from watchkeep.broker import ALLOWED_TOOLS
from watchkeep.fixtures import demo_broker
from watchkeep.mcp_server import make_broker
from watchkeep.snapshot import SNAPSHOT_TOOLS
from watchkeep.tailscale_readonly import (
    ALLOWED_PATHS, DEVICES_PATH, MAX_BYTES, TailscaleConfigError, TailscaleReader,
)
from watchkeep.tools import by_name

REPO = Path(__file__).resolve().parents[1]
# sync_public.py is private-only staging tooling (excluded from the
# public tree). Denylist tests below need it and skip when absent.
_SYNC_PATH = REPO / "scripts" / "sync_public.py"
sync_public = None
if _SYNC_PATH.exists():
    _spec = importlib.util.spec_from_file_location("sync_public", _SYNC_PATH)
    sync_public = importlib.util.module_from_spec(_spec)
    _spec.loader.exec_module(sync_public)

POISON = ("POISON-NAME", "POISON-HOST", "POISON-EMAIL", "POISON-IP",
          "POISON-DNS", "POISON-NODEKEY", "POISON-MACHINEKEY",
          "POISON-ID", "POISON-ROUTE", "POISON-SECRET")


def _device(**overrides):
    device = {
        "id": "POISON-ID",
        "nodeId": "POISON-ID",
        "name": "POISON-NAME",
        "hostname": "POISON-HOST",
        "user": "POISON-EMAIL",
        "addresses": ["POISON-IP", "POISON-IP6"],
        "nodeKey": "POISON-NODEKEY",
        "machineKey": "POISON-MACHINEKEY",
        "secret": "POISON-SECRET",
        "os": "linux",
        "connectedToControl": True,
        "authorized": True,
        "isEphemeral": False,
        "keyExpiryDisabled": False,
        "expires": "2999-01-01T00:00:00Z",
        "advertisedRoutes": [],
        "enabledRoutes": [],
        "tags": ["tag:infra"],
    }
    device.update(overrides)
    return device


def _reader(devices, seen=None):
    def transport(path):
        if seen is not None:
            seen.append(path)
        return {"devices": devices}
    return TailscaleReader("https://api.tailscale.com", "dummy-token",
                           transport=transport)


class PathAndConfigTests(unittest.TestCase):
    def test_researched_path_constant_and_allowlist(self):
        self.assertEqual(DEVICES_PATH, "/api/v2/tailnet/-/devices?fields=all")
        self.assertEqual(ALLOWED_PATHS, frozenset({DEVICES_PATH}))

    def test_forbidden_paths_refused(self):
        reader = _reader([])
        for path in ("/api/v2/tailnet/-/devices",
                     "/api/v2/tailnet/-/devices?fields=default",
                     "/api/v2/device/123/routes",
                     "/api/v2/tailnet/POISON-ID/devices?fields=all"):
            with self.assertRaises(TailscaleConfigError):
                reader._fetch_path(path)

    def test_config_validation(self):
        for endpoint, token in (
            ("http://api.tailscale.com", "token"),
            ("https://user:pw@control.example.invalid", "token"),
            ("https://api.tailscale.com/api/v2", "token"),
            ("https://api.tailscale.com", ""),
            ("https://api.tailscale.com", "x" * 9000),
            ("", "token"),
        ):
            with self.assertRaises(TailscaleConfigError):
                TailscaleReader(endpoint, token)

    def test_response_cap_is_bounded(self):
        self.assertGreaterEqual(MAX_BYTES, 262_144)
        self.assertLessEqual(MAX_BYTES, 4_194_304)


class DeviceSummaryTests(unittest.TestCase):
    def test_counts_only_and_poison_absent(self):
        seen = []
        devices = [
            _device(),
            _device(connectedToControl=False, authorized=False,
                    isEphemeral=True, os="windows"),
            _device(expires="2001-01-01T00:00:00Z", os="macOS"),
            _device(keyExpiryDisabled=True, expires="2001-01-01T00:00:00Z"),
        ]
        result = _reader(devices, seen).device_summary()
        self.assertEqual(seen, [DEVICES_PATH])
        self.assertEqual(result["source"], "tailscale_control_plane")
        self.assertEqual(result["total_devices"], 4)
        self.assertEqual(result["connected_devices"], 3)
        self.assertEqual(result["authorized_devices"], 3)
        self.assertEqual(result["ephemeral_devices"], 1)
        self.assertEqual(result["expired_key_devices"], 1)
        self.assertEqual(result["subnet_router_devices"], 0)
        self.assertFalse(result["partial"])
        dumped = json.dumps(result)
        for token in POISON:
            self.assertNotIn(token, dumped)
        self.assertNotIn("tag:infra", dumped)

    def test_malformed_bodies_raise(self):
        bad_bodies = [
            {},
            {"devices": "POISON-NAME"},
            {"devices": ["POISON-NAME"]},
            {"devices": [_device(connectedToControl="yes")]},
            {"devices": [_device(advertisedRoutes="POISON-ROUTE")]},
            {"devices": [_device(enabledRoutes=[123])]},
            {"devices": [_device(expires="not-a-date")]},
            {"devices": [_device() for _ in range(1001)]},
        ]
        for body in bad_bodies:
            reader = TailscaleReader(
                "https://api.tailscale.com", "dummy-token",
                transport=lambda path, b=body: b)
            with self.assertRaises(ValueError):
                reader.device_summary()

    def test_empty_tailnet_is_zero_not_unknown_shape(self):
        result = _reader([]).device_summary()
        self.assertEqual(result["total_devices"], 0)
        self.assertEqual(result["connected_devices"], 0)


class SubnetRouterSummaryTests(unittest.TestCase):
    def test_router_projection_counts_only(self):
        seen = []
        devices = [
            _device(advertisedRoutes=["POISON-ROUTE"],
                    enabledRoutes=["POISON-ROUTE"]),
            _device(advertisedRoutes=["POISON-ROUTE", "0.0.0.0/0"],
                    enabledRoutes=[], os="linux", connectedToControl=False),
            _device(os="linux"),
        ]
        result = _reader(devices, seen).subnet_router_summary()
        self.assertEqual(seen, [DEVICES_PATH])
        self.assertEqual(result["subnet_router_count"], 2)
        self.assertEqual(result["routers_not_fully_enabled"], 1)
        self.assertFalse(result["truncated"])
        self.assertEqual(result["subnet_routers"], [
            {"os": "linux", "connected": True, "authorized": True,
             "advertised_route_count": 1, "enabled_route_count": 1,
             "routes_fully_enabled": True, "advertises_exit_node": False},
            {"os": "linux", "connected": False, "authorized": True,
             "advertised_route_count": 2, "enabled_route_count": 0,
             "routes_fully_enabled": False, "advertises_exit_node": True},
        ])
        dumped = json.dumps(result)
        for token in POISON:
            self.assertNotIn(token, dumped)

    def test_router_cap_100_truncated(self):
        devices = [_device(advertisedRoutes=["POISON-ROUTE"],
                           enabledRoutes=[]) for _ in range(105)]
        result = _reader(devices).subnet_router_summary()
        self.assertEqual(len(result["subnet_routers"]), 100)
        self.assertTrue(result["truncated"])
        self.assertEqual(result["subnet_router_count"], 105)
        self.assertEqual(result["routers_not_fully_enabled"], 105)


class WiringTests(unittest.TestCase):
    def test_registry_and_allowlist_contain_new_tools(self):
        expected = {
            "tailscale_device_summary": "tailscale.devices_summary",
            "tailscale_subnet_router_summary": "tailscale.subnet_routers",
        }
        registry = by_name()
        for name, observation in expected.items():
            self.assertIn(name, registry)
            self.assertEqual(registry[name].observation, observation)
            self.assertIn(observation, ALLOWED_TOOLS)

    def test_fixture_broker_observe_new_tools_ok(self):
        for broker in (demo_broker(), make_broker(mode="fixture")):
            for observation in ("tailscale.devices_summary",
                                "tailscale.subnet_routers"):
                result = broker.observe(observation)
                self.assertEqual(result.status, "ok", observation)
            summary = broker.observe("tailscale.devices_summary")
            self.assertEqual(summary.data["total_devices"], 0)

    def test_live_broker_registers_new_handlers(self):
        handlers = make_broker(mode="live")._handlers
        for observation in ("tailscale.devices_summary",
                            "tailscale.subnet_routers"):
            self.assertIn(observation, handlers)

    def test_harness_remote_access_skill(self):
        self.assertIn("tailscale_device_summary", SKILLS["remote_access"])
        self.assertIn("tailscale_subnet_router_summary",
                      SKILLS["remote_access"])

    def test_snapshot_includes_tailscale_devices(self):
        self.assertIn("tailscale.devices_summary", SNAPSHOT_TOOLS)


@unittest.skipUnless(sync_public is not None, "sync_public is private-only staging tooling")
class DenylistTailscaleTests(unittest.TestCase):
    def labels(self, text):
        return {label for _matched, label in sync_public.scan_text(text)}

    def test_tailscale_key_shapes_flagged(self):
        # Built at runtime so this public test file stays denylist-clean.
        suffix = "k1234567890abcdef012345"
        self.assertIn("Tailscale key", self.labels(
            "key tskey-" + "api-" + suffix + " end"))
        self.assertIn("Tailscale key", self.labels(
            "key tskey-" + "auth-" + suffix + " end"))

    def test_tailnet_hostname_flagged(self):
        self.assertIn("Tailscale tailnet hostname", self.labels(
            "host mytailnet" + ".ts" + ".net up"))
        self.assertIn("Tailscale tailnet hostname", self.labels(
            "host device.my-tailnet" + ".ts" + ".net up"))

    def test_placeholders_not_flagged(self):
        for text in ("curl -u tskey-api-xxxxx: https://api.tailscale.com",
                     "device.ts.net", "example.ts.net", "node.ts.net"):
            self.assertNotIn("Tailscale key", self.labels(text), text)
            self.assertNotIn("Tailscale tailnet hostname",
                             self.labels(text), text)


if __name__ == "__main__":
    unittest.main()
