"""Offline tests for the loopback dashboard (lane A)."""
from __future__ import annotations

import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

from watchkeep.dashboard import (
    dashboard_data,
    make_handler,
    render_html,
    validate_bind,
)
from watchkeep.state_store import StateStore


def _finding(code="restore_test_not_reported", severity="warning",
             source="backup.last_tested_restore", message=None):
    return {
        "code": code,
        "severity": severity,
        "source": source,
        "evidence_index": 0,
        "message": message if message is not None else f"{code} observed",
    }


def _populate_store(path: Path) -> None:
    store = StateStore(path)
    try:
        snapshot = {"generated_at": "2026-12-21T00:00:00+00:00", "mode": "fixture"}
        triage_result = {
            "verdict": "review_needed",
            "findings": [
                _finding(code="critical_code", severity="critical",
                         source="proxmox.list_vms"),
                _finding(code="warning_code", severity="warning",
                         source="nas.capacity"),
                _finding(code="info_code", severity="info",
                         source="pfsense.gateway_summary"),
            ],
        }
        store.record(snapshot, triage_result)
    finally:
        store.close()


class ValidateBindTests(unittest.TestCase):
    def test_loopback_without_token_passes(self):
        for host in ("127.0.0.1", "localhost", "::1"):
            validate_bind(host, None)

    def test_nonloopback_without_token_raises(self):
        with self.assertRaises(ValueError):
            validate_bind("0.0.0.0", None)
        with self.assertRaises(ValueError):
            validate_bind("192.168.10.10", "")
        with self.assertRaises(ValueError):
            validate_bind("192.168.0.5", None)

    def test_nonloopback_with_token_passes(self):
        validate_bind("0.0.0.0", "test-token")
        validate_bind("192.168.10.10", "test-token")


class DashboardDataTests(unittest.TestCase):
    def test_none_inputs_never_raise(self):
        data = dashboard_data()
        self.assertTrue(data["generated_at"])
        self.assertTrue(data["generated_at"].endswith("+00:00"))
        self.assertEqual(data["unknown_sources"], [])
        self.assertEqual(data["verdict"], "unknown_no_triage")
        self.assertEqual(data["incidents"], [])
        self.assertEqual(data["findings"], [])
        self.assertEqual(data["severity_counts"],
                         {"critical": 0, "warning": 0, "info": 0})

    def test_unknown_sources_sorted_unique_and_verdict(self):
        triage_result = {
            "verdict": "review_needed",
            "findings": [
                _finding(code="source_unknown", source="b.source"),
                _finding(code="source_unknown", source="a.source"),
                _finding(code="source_unknown", source="b.source"),
                _finding(code="other_code", source="z.source"),
            ],
        }
        data = dashboard_data(None, triage_result)
        self.assertEqual(data["unknown_sources"], ["a.source", "b.source"])
        self.assertEqual(data["verdict"], "review_needed")

    def test_severity_counts_from_state_store(self):
        with tempfile.TemporaryDirectory() as folder:
            store = StateStore(Path(folder) / "state.db")
            try:
                snapshot = {"generated_at": "2026-12-21T00:00:00+00:00",
                            "mode": "fixture"}
                triage_result = {
                    "verdict": "review_needed",
                    "findings": [
                        _finding(code="critical_code", severity="critical",
                                 source="proxmox.list_vms"),
                        _finding(code="warning_code", severity="warning",
                                 source="nas.capacity"),
                        _finding(code="info_code", severity="info",
                                 source="pfsense.gateway_summary"),
                    ],
                }
                store.record(snapshot, triage_result)
                data = dashboard_data(store)
            finally:
                store.close()
        self.assertEqual(data["severity_counts"],
                         {"critical": 1, "warning": 1, "info": 1})
        self.assertEqual(len(data["incidents"]), 3)
        self.assertEqual(len(data["findings"]), 3)


class RenderHtmlTests(unittest.TestCase):
    def _base_data(self):
        return {
            "generated_at": "2026-12-21T00:00:00+00:00",
            "unknown_sources": [],
            "verdict": "unknown_no_triage",
            "incidents": [],
            "findings": [],
            "severity_counts": {"critical": 0, "warning": 0, "info": 0},
        }

    def test_render_escapes_malicious_finding_message(self):
        data = self._base_data()
        data["findings"] = [{
            "code": "<b>evil</b>",
            "severity": "critical",
            "message": "<script>alert(1)</script>",
        }]
        data["incidents"] = [{
            "code": "<script>alert(2)</script>",
            "severity": "warning",
            "count": 1,
            "status": "open",
            "last_seen": "2026-12-21T00:00:00+00:00",
        }]
        html = render_html(data)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", html)
        self.assertIn("&lt;b&gt;evil&lt;/b&gt;", html)
        self.assertNotIn("<script", html)
        self.assertNotIn("<script>", html)

    def test_unknown_banner_present_and_absent(self):
        with_unknown = self._base_data()
        with_unknown["unknown_sources"] = ["pfsense.gateway_summary"]
        html = render_html(with_unknown)
        self.assertIn("UNKNOWN", html)
        self.assertIn("unknown-banner", html)
        self.assertIn("pfsense.gateway_summary", html)

        without_unknown = render_html(self._base_data())
        self.assertNotIn("unknown-banner", without_unknown)
        self.assertNotIn("UNKNOWN", without_unknown)

    def test_render_tables_and_severity_classes(self):
        data = self._base_data()
        data["incidents"] = [{
            "code": "critical_code",
            "severity": "critical",
            "count": 2,
            "status": "open",
            "last_seen": "2026-12-21T00:00:00+00:00",
        }]
        data["findings"] = [{
            "code": "warning_code",
            "severity": "warning",
            "message": "a warning finding",
        }]
        html = render_html(data)
        self.assertIn("<style", html)
        self.assertNotIn("<script", html.lower())
        self.assertIn("critical_code", html)
        self.assertIn("warning_code", html)
        self.assertIn("a warning finding", html)
        self.assertIn("severity-critical", html)
        self.assertIn("severity-warning", html)
        self.assertIn("2026-12-21T00:00:00+00:00", html)


class LiveServerTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.state_path = Path(self._tmp.name) / "state.db"
        _populate_store(self.state_path)
        self._servers = []

    def tearDown(self):
        for server, thread in self._servers:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)
        self._servers.clear()
        self._tmp.cleanup()

    def _start(self, token=None, state_path=None):
        handler = make_handler(state_path or self.state_path, token=token)
        server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self._servers.append((server, thread))
        port = server.server_address[1]
        return f"http://127.0.0.1:{port}"

    def _get(self, url, headers=None):
        request = urllib.request.Request(url, headers=headers or {})
        try:
            with urllib.request.urlopen(request, timeout=5) as response:
                return response.status, response.headers, response.read()
        except urllib.error.HTTPError as error:
            return error.code, error.headers, error.read()

    def test_healthz_and_incidents_without_token(self):
        base = self._start()
        status, headers, body = self._get(base + "/healthz")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body), {"status": "ok"})
        self.assertIn("application/json", headers.get("Content-Type", ""))
        self.assertEqual(headers.get("Cache-Control"), "no-store")

        status, headers, body = self._get(base + "/api/incidents")
        self.assertEqual(status, 200)
        self.assertIn("application/json", headers.get("Content-Type", ""))
        self.assertEqual(headers.get("Cache-Control"), "no-store")
        payload = json.loads(body)
        self.assertEqual(len(payload["incidents"]), 3)
        self.assertEqual(len(payload["findings"]), 3)

        status, headers, body = self._get(base + "/")
        self.assertEqual(status, 200)
        self.assertIn("text/html", headers.get("Content-Type", ""))
        self.assertEqual(headers.get("Cache-Control"), "no-store")
        self.assertIn(b"critical_code", body)
        self.assertNotIn(b"<script", body.lower())

        status, _headers, _body = self._get(base + "/no-such-path")
        self.assertEqual(status, 404)

    def test_token_auth_healthz_open_others_gated(self):
        base = self._start(token="test-token-123")

        status, _h, body = self._get(base + "/healthz")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body), {"status": "ok"})

        status, _h, body = self._get(base + "/api/incidents")
        self.assertEqual(status, 401)
        self.assertEqual(json.loads(body), {"error": "unauthorized"})

        status, _h, body = self._get(
            base + "/api/incidents",
            headers={"Authorization": "Bearer wrong-token"})
        self.assertEqual(status, 401)
        self.assertEqual(json.loads(body), {"error": "unauthorized"})

        status, _h, body = self._get(
            base + "/api/incidents",
            headers={"Authorization": "Bearer test-token-123"})
        self.assertEqual(status, 200)
        self.assertEqual(len(json.loads(body)["incidents"]), 3)

        status, _h, _b = self._get(base + "/")
        self.assertEqual(status, 401)
        status, _h, _b = self._get(
            base + "/", headers={"Authorization": "Bearer test-token-123"})
        self.assertEqual(status, 200)

    def test_missing_state_returns_sanitized_500(self):
        missing = Path(self._tmp.name) / "missing.db"
        base = self._start(state_path=missing)
        status, headers, body = self._get(base + "/")
        self.assertEqual(status, 500)
        self.assertIn("application/json", headers.get("Content-Type", ""))
        payload = json.loads(body)
        self.assertEqual(payload, {"error": "state unavailable"})
        self.assertNotIn("missing.db", body.decode("utf-8", "replace"))
        self.assertNotIn("Traceback", body.decode("utf-8", "replace"))


if __name__ == "__main__":
    unittest.main()
