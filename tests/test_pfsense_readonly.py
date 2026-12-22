"""Network-free API transport, credential and desktop diagnostics regression tests."""
import io
import json
import os
import ssl
import unittest
from contextlib import redirect_stdout
from unittest.mock import MagicMock, patch
from urllib.error import HTTPError, URLError

from watchkeep.cli import main
from watchkeep.connection import check_source
from watchkeep.pfsense_readonly import PfSenseReader, INTERFACES_PATH, GATEWAYS_PATH
from watchkeep.proxmox_readonly import UnsafeConfiguration, MAX_RESPONSE_BYTES


def body(data):
    return {"code": 200, "status": "ok", "data": data}


class PfSenseTests(unittest.TestCase):
    def test_fixed_paths_and_field_projection(self):
        seen = []
        def transport(path):
            seen.append(path)
            if path == INTERFACES_PATH:
                return body([{"name": "wan", "enable": True, "status": "up",
                              "inerrs": 0, "outerrs": 0, "inbytes": 24, "outbytes": 8,
                              "ipaddr": "PRIVATE_ADDRESS", "password": "SECRET"}])
            return body([{"name": "WAN_GW", "status": "online", "delay": 1.4,
                          "loss": 0.0, "srcip": "PRIVATE_ADDRESS"}])
        result = check_source("pfsense", lambda: PfSenseReader("https://firewall.invalid", "synthetic-key", transport=transport))
        self.assertEqual(result["status"], "ok")
        self.assertEqual(seen, [INTERFACES_PATH, GATEWAYS_PATH])
        self.assertNotIn("PRIVATE_ADDRESS", str(result))
        self.assertNotIn("SECRET", str(result))

    def test_refuses_unsafe_origins_and_header_injection(self):
        for endpoint in ("http://host.invalid", "https://user:pw@host.invalid", "https://host.invalid/path",
                         "https://host.invalid?x=1", "https://host.invalid#fragment", "https://host.invalid:bad"):
            with self.assertRaises(UnsafeConfiguration):
                PfSenseReader(endpoint, "synthetic")
        for key in ("", "key\r\nInjected: value", "key with spaces"):
            with self.assertRaises(UnsafeConfiguration):
                PfSenseReader("https://host.invalid", key)

    def test_malformed_responses_do_not_look_successful(self):
        for value in ([], body({}), {"code": 403, "status": "error", "data": []},
                      body([None]), body([{"name": "wan"}]),
                      body([{"name": "wan", "enable": True, "status": "up", "inerrs": -1}])):
            with self.subTest(value=value):
                result = check_source("pfsense", lambda: PfSenseReader("https://host.invalid", "synthetic", transport=lambda p: value))
                self.assertEqual(result["status"], "unknown")

    def test_verified_https_key_header_and_response_bound(self):
        response = MagicMock()
        response.read.return_value = json.dumps(body([])).encode()
        opener = MagicMock()
        opener.open.return_value.__enter__.return_value = response
        with patch("watchkeep.pfsense_readonly.tls_context") as tls, \
             patch("watchkeep.pfsense_readonly.build_opener", return_value=opener):
            reader = PfSenseReader("https://host.invalid", "synthetic-key", ca_file="trusted.pem")
            reader.interface_summary()
            tls.assert_called_once_with("trusted.pem")
            request = opener.open.call_args.args[0]
            self.assertEqual(request.get_method(), "GET")
            self.assertEqual(request.full_url, "https://host.invalid" + INTERFACES_PATH)
            self.assertIn(("X-api-key", "synthetic-key"), request.header_items())
            response.read.assert_called_with(MAX_RESPONSE_BYTES + 1)
            response.read.return_value = b"x" * (MAX_RESPONSE_BYTES + 1)
            with self.assertRaises(ValueError):
                reader.gateway_summary()
            with self.assertRaises(UnsafeConfiguration):
                reader._read("/api/v2/firewall/not-a-real-collection")

    def test_diagnostics_redact_auth_tls_and_network_errors(self):
        errors = [(HTTPError("https://secret.invalid", 401, "SECRET", {}, None), "authentication_failed"),
                  (HTTPError("https://secret.invalid", 403, "SECRET", {}, None), "access_denied"),
                  (URLError(ssl.SSLCertVerificationError("SECRET")), "tls_failed"),
                  (URLError("SECRET"), "connection_failed")]
        for exc, code in errors:
            def fail():
                raise exc
            result = check_source("pfsense", fail)
            self.assertEqual(result["error"], code)
            self.assertNotIn("SECRET", str(result))
            self.assertNotIn("secret.invalid", str(result))

    def test_cli_connect_failure_returns_nonzero_and_no_secret(self):
        out = io.StringIO()
        with patch.dict(os.environ, {"WATCHKEEP_PFSENSE_ENDPOINT": "", "WATCHKEEP_PFSENSE_API_KEY": "synthetic-secret"}), redirect_stdout(out):
            code = main(["connect", "pfsense"])
        self.assertEqual(code, 1)
        self.assertNotIn("synthetic-secret", out.getvalue())
        self.assertEqual(json.loads(out.getvalue())["status"], "unknown")

    def test_proxmox_and_wazuh_use_only_their_read_methods(self):
        for source, methods in (("proxmox", ["node_health", "list_vms", "storage_summary"]),
                                ("wazuh", ["agent_summary"])):
            reader = MagicMock()
            for method in methods:
                getattr(reader, method).return_value = {"sample": []}
            result = check_source(source, lambda: reader)
            self.assertEqual(result["status"], "ok")
            self.assertEqual([x["check"] for x in result["checks"]], methods)
            self.assertEqual([c[0] for c in reader.method_calls], methods)


if __name__ == "__main__":
    unittest.main()
