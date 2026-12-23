"""Offline tests for webhook notifications (lane S4). No network."""
from __future__ import annotations

import json
import unittest

from watchkeep.notifications import (
    notification_min_severity_from_env,
    notification_targets_from_env,
    notify_findings,
    send_one,
)


class FakeResponse:
    def __init__(self, status=200, body=b"ok"):
        self.status = status
        self._body = body
        self.read_sizes = []

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def read(self, size=-1):
        self.read_sizes.append(size)
        return self._body[:size] if size and size > 0 else self._body


class FakeOpener:
    def __init__(self, response=None, error=None):
        self.calls = []
        self.response = response or FakeResponse()
        self.error = error

    def __call__(self, request, timeout=None):
        self.calls.append((request, timeout))
        if self.error is not None:
            raise self.error
        return self.response


def _finding(severity, code="restore_test_not_reported"):
    return {"code": code, "severity": severity, "source": "backup.last_tested_restore",
            "evidence_index": 7, "message": "Restore test not reported"}


class EnvParsingTests(unittest.TestCase):
    def test_targets_split_strip_and_skip_empty(self):
        env = {"WATCHKEEP_NOTIFY_WEBHOOKS": " https://a.example/hook,,https://b.example/hook "}
        self.assertEqual(notification_targets_from_env(env),
                         ["https://a.example/hook", "https://b.example/hook"])

    def test_targets_empty_when_unset(self):
        self.assertEqual(notification_targets_from_env({}), [])

    def test_min_severity_default_and_override(self):
        self.assertEqual(notification_min_severity_from_env({}), "warning")
        self.assertEqual(
            notification_min_severity_from_env({"WATCHKEEP_NOTIFY_MIN_SEVERITY": " Critical "}),
            "critical")
        # targets parsing validates the severity too
        with self.assertRaises(ValueError):
            notification_targets_from_env({"WATCHKEEP_NOTIFY_MIN_SEVERITY": "loud"})
        with self.assertRaises(ValueError):
            notification_min_severity_from_env({"WATCHKEEP_NOTIFY_MIN_SEVERITY": "loud"})


class SendOneTests(unittest.TestCase):
    def test_generic_webhook_json_body(self):
        opener = FakeOpener()
        ok = send_one("https://example.com/hook", "WATCHKEEP warning: x",
                      "something happened", "warning", timeout=5, opener=opener)
        self.assertTrue(ok)
        request, timeout = opener.calls[0]
        self.assertEqual(timeout, 5)
        self.assertEqual(request.get_method(), "POST")
        self.assertEqual(request.full_url, "https://example.com/hook")
        self.assertIn("application/json", request.get_header("Content-type") or "")
        body = json.loads(request.data.decode("utf-8"))
        self.assertEqual(body, {"title": "WATCHKEEP warning: x",
                                "message": "something happened",
                                "severity": "warning", "source": "watchkeep"})
        self.assertEqual(opener.response.read_sizes, [64 * 1024])

    def test_ntfy_headers_and_body(self):
        opener = FakeOpener()
        ok = send_one("https://ntfy.sh/watchkeep-topic", "WATCHKEEP critical: fw_down",
                      "firewall down", "critical", opener=opener)
        self.assertTrue(ok)
        request, _ = opener.calls[0]
        self.assertEqual(request.get_method(), "POST")
        self.assertEqual(request.data, "firewall down".encode())
        self.assertEqual(request.get_header("Title"), "WATCHKEEP critical: fw_down")
        self.assertEqual(request.get_header("Priority"), "5")
        self.assertEqual(request.get_header("Tags"), "warning")

    def test_ntfy_priority_mapping(self):
        for severity, expected in (("info", "3"), ("warning", "4"), ("critical", "5")):
            opener = FakeOpener()
            self.assertTrue(send_one("https://ntfy.sh/t", "t", "m", severity, opener=opener))
            self.assertEqual(opener.calls[0][0].get_header("Priority"), expected)

    def test_bad_scheme_and_credentials_return_false_without_calling(self):
        opener = FakeOpener()
        self.assertFalse(send_one("ftp://example.com/hook", "t", "m", "warning", opener=opener))
        self.assertFalse(send_one("https://user:secret@example.com/hook", "t", "m",
                                  "warning", opener=opener))
        self.assertFalse(send_one("not-a-url", "t", "m", "warning", opener=opener))
        self.assertEqual(opener.calls, [])

    def test_opener_error_and_bad_status_return_false_not_raise(self):
        self.assertFalse(send_one("https://example.com/hook", "t", "m", "warning",
                                  opener=FakeOpener(error=OSError("boom"))))
        self.assertFalse(send_one("https://example.com/hook", "t", "m", "warning",
                                  opener=FakeOpener(response=FakeResponse(status=503))))


class NotifyFindingsTests(unittest.TestCase):
    def test_severity_filter_and_counts(self):
        sent = []

        def fake_send(url, title, message, severity):
            sent.append((url, title, message, severity))
            return True

        findings = [_finding("info", "gateway_monitoring_empty"),
                    _finding("warning"), _finding("critical", "firewall_vm_not_running")]
        result = notify_findings(findings, ["https://ntfy.sh/t"], "warning", send=fake_send)
        self.assertEqual(result, {"sent": 2, "failed": 0, "skipped": 1})
        self.assertEqual(sent[0][1], "WATCHKEEP warning: restore_test_not_reported")
        self.assertEqual(sent[1][1], "WATCHKEEP critical: firewall_vm_not_running")

    def test_send_failure_and_exception_count_as_failed(self):
        def flaky(url, title, message, severity):
            if "critical" in title:
                raise RuntimeError("boom")
            return False

        findings = [_finding("warning"), _finding("critical", "x_down")]
        result = notify_findings(findings, ["https://ntfy.sh/t"], "info", send=flaky)
        self.assertEqual(result, {"sent": 0, "failed": 2, "skipped": 0})

    def test_no_targets_counts_eligible_as_failed(self):
        result = notify_findings([_finding("warning")], [], "warning",
                                 send=lambda *a: True)
        self.assertEqual(result, {"sent": 0, "failed": 1, "skipped": 0})


if __name__ == "__main__":
    unittest.main()
