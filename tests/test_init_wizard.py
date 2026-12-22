"""Offline tests for the observer init wizard helpers. No network, no real secrets."""
from __future__ import annotations

import base64
import os
import stat
import tempfile
import unittest
from pathlib import Path

from watchkeep.init_wizard import (
    collect_config,
    fetch_certificate_der,
    pem_encode_certificate,
    render_env_lines,
    sha256_fingerprint,
    validate_https_origin,
    write_observer_env,
)


class FakePrompts:
    """Queue-backed input_fn/secret_fn that records every prompt it receives."""

    def __init__(self, inputs, secrets):
        self._inputs = list(inputs)
        self._secrets = list(secrets)
        self.input_prompts: list[str] = []
        self.secret_prompts: list[str] = []

    def input_fn(self, prompt):
        self.input_prompts.append(prompt)
        if not self._inputs:
            raise AssertionError(f"unexpected input prompt: {prompt!r}")
        return self._inputs.pop(0)

    def secret_fn(self, prompt):
        self.secret_prompts.append(prompt)
        if not self._secrets:
            raise AssertionError(f"unexpected secret prompt: {prompt!r}")
        return self._secrets.pop(0)


class ValidateHttpsOriginTests(unittest.TestCase):
    def test_accepts_and_normalizes_trailing_slash(self):
        self.assertEqual(
            validate_https_origin("https://pve.example.invalid:8006/"),
            "https://pve.example.invalid:8006",
        )

    def test_strips_surrounding_whitespace(self):
        self.assertEqual(
            validate_https_origin("  https://pve.example.invalid:8006  "),
            "https://pve.example.invalid:8006",
        )

    def test_accepts_origin_without_port_or_slash(self):
        self.assertEqual(
            validate_https_origin("https://firewall.example.invalid"),
            "https://firewall.example.invalid",
        )

    def test_accepts_ipv6_host(self):
        self.assertEqual(
            validate_https_origin("https://[2001:db8::1]:8006/"),
            "https://[2001:db8::1]:8006",
        )

    def test_rejects_non_https_scheme(self):
        for value in ("http://pve.example.invalid:8006", "//pve.example.invalid:8006",
                      "pve.example.invalid:8006"):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    validate_https_origin(value)

    def test_rejects_query_and_fragment(self):
        for value in ("https://pve.example.invalid?debug=1",
                      "https://pve.example.invalid#section"):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    validate_https_origin(value)

    def test_rejects_embedded_credentials_without_leaking_them(self):
        # Built by concatenation so no credential-shaped literal ships in the repo.
        credential_url = "https://" + "user:dummy" + "@pve.example.invalid:8006"
        with self.assertRaises(ValueError) as ctx:
            validate_https_origin(credential_url)
        self.assertNotIn("dummy", str(ctx.exception))

    def test_rejects_path(self):
        with self.assertRaises(ValueError):
            validate_https_origin("https://pve.example.invalid/api2/json")

    def test_rejects_missing_hostname_and_empty(self):
        for value in ("", "   ", "https://", "https://:8006"):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    validate_https_origin(value)

    def test_rejects_invalid_port(self):
        for value in ("https://pve.example.invalid:notaport",
                      "https://pve.example.invalid:99999"):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    validate_https_origin(value)


class CollectConfigTests(unittest.TestCase):
    def test_full_flow_maps_all_nine_keys(self):
        fake = FakePrompts(
            inputs=[
                "https://pve.example.invalid:8006/",
                "/secure/proxmox-ca.pem",
                "https://firewall.example.invalid/",
                "/secure/pfsense-ca.pem",
                "https://wazuh.example.invalid:55000/",
                "/secure/wazuh-ca.pem",
            ],
            secrets=["proxmox-token-fake", "pfsense-key-fake", "wazuh-jwt-fake"],
        )
        config = collect_config(fake.input_fn, fake.secret_fn)
        self.assertEqual(config, {
            "WATCHKEEP_PROXMOX_ENDPOINT": "https://pve.example.invalid:8006",
            "WATCHKEEP_PROXMOX_TOKEN": "proxmox-token-fake",
            "WATCHKEEP_PROXMOX_CA_FILE": "/secure/proxmox-ca.pem",
            "WATCHKEEP_PFSENSE_ENDPOINT": "https://firewall.example.invalid",
            "WATCHKEEP_PFSENSE_API_KEY": "pfsense-key-fake",
            "WATCHKEEP_PFSENSE_CA_FILE": "/secure/pfsense-ca.pem",
            "WATCHKEEP_WAZUH_ENDPOINT": "https://wazuh.example.invalid:55000",
            "WATCHKEEP_WAZUH_JWT": "wazuh-jwt-fake",
            "WATCHKEEP_WAZUH_CA_FILE": "/secure/wazuh-ca.pem",
        })
        self.assertEqual(len(fake.input_prompts), 6)
        self.assertEqual(len(fake.secret_prompts), 3)
        self.assertEqual(fake._inputs, [])
        self.assertEqual(fake._secrets, [])

    def test_skip_all_sections_when_endpoints_blank(self):
        fake = FakePrompts(inputs=["", "  ", ""], secrets=[])
        config = collect_config(fake.input_fn, fake.secret_fn)
        self.assertEqual(config, {})
        self.assertEqual(len(fake.input_prompts), 3)
        self.assertEqual(len(fake.secret_prompts), 0)

    def test_skips_only_blank_sections(self):
        fake = FakePrompts(
            inputs=["", "https://firewall.example.invalid", "", ""],
            secrets=["pfsense-key-fake"],
        )
        config = collect_config(fake.input_fn, fake.secret_fn)
        self.assertEqual(config, {
            "WATCHKEEP_PFSENSE_ENDPOINT": "https://firewall.example.invalid",
            "WATCHKEEP_PFSENSE_API_KEY": "pfsense-key-fake",
        })
        self.assertEqual(len(fake.input_prompts), 4)
        self.assertEqual(len(fake.secret_prompts), 1)

    def test_missing_secret_raises_for_each_section(self):
        cases = [
            (["https://pve.example.invalid:8006"], ["   "]),
            (["", "https://firewall.example.invalid"], [""]),
            (["", "", "https://wazuh.example.invalid:55000"], [""]),
        ]
        for inputs, secrets in cases:
            with self.subTest(inputs=inputs):
                fake = FakePrompts(inputs=inputs, secrets=secrets)
                with self.assertRaises(ValueError):
                    collect_config(fake.input_fn, fake.secret_fn)

    def test_invalid_endpoint_raises_without_prompting_for_secret(self):
        fake = FakePrompts(inputs=["http://pve.example.invalid:8006"], secrets=[])
        with self.assertRaises(ValueError):
            collect_config(fake.input_fn, fake.secret_fn)
        self.assertEqual(len(fake.secret_prompts), 0)


class RenderEnvLinesTests(unittest.TestCase):
    def test_lines_follow_canonical_order(self):
        config = {
            "WATCHKEEP_WAZUH_JWT": "wazuh-jwt-fake",
            "WATCHKEEP_PROXMOX_TOKEN": "proxmox-token-fake",
            "WATCHKEEP_PFSENSE_ENDPOINT": "https://firewall.example.invalid",
            "WATCHKEEP_PROXMOX_ENDPOINT": "https://pve.example.invalid:8006",
        }
        self.assertEqual(render_env_lines(config), [
            "WATCHKEEP_PROXMOX_ENDPOINT=https://pve.example.invalid:8006",
            "WATCHKEEP_PROXMOX_TOKEN=proxmox-token-fake",
            "WATCHKEEP_PFSENSE_ENDPOINT=https://firewall.example.invalid",
            "WATCHKEEP_WAZUH_JWT=wazuh-jwt-fake",
        ])

    def test_skips_empty_and_missing_values(self):
        config = {
            "WATCHKEEP_PROXMOX_ENDPOINT": "https://pve.example.invalid:8006",
            "WATCHKEEP_PROXMOX_TOKEN": "",
            "WATCHKEEP_PROXMOX_CA_FILE": "",
        }
        self.assertEqual(render_env_lines(config), [
            "WATCHKEEP_PROXMOX_ENDPOINT=https://pve.example.invalid:8006",
        ])
        self.assertEqual(render_env_lines({}), [])

    def test_extra_keys_follow_canonical_keys_sorted(self):
        config = {
            "OTHER_KEY": "keepme",
            "WATCHKEEP_PROXMOX_ENDPOINT": "https://pve.example.invalid:8006",
        }
        self.assertEqual(render_env_lines(config), [
            "WATCHKEEP_PROXMOX_ENDPOINT=https://pve.example.invalid:8006",
            "OTHER_KEY=keepme",
        ])

    def test_newline_in_value_raises(self):
        for bad in ("value\nINJECTED=1", "value\rINJECTED=1", "value\r\nINJECTED=1"):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    render_env_lines({"WATCHKEEP_PROXMOX_TOKEN": bad})


class WriteObserverEnvTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def test_creates_parent_dirs_and_returns_sorted_keys(self):
        path = self.root / "nested" / "secrets" / "observer.env"
        keys = write_observer_env(path, {
            "WATCHKEEP_PROXMOX_TOKEN": "proxmox-token-fake",
            "WATCHKEEP_PROXMOX_ENDPOINT": "https://pve.example.invalid:8006",
        })
        self.assertEqual(keys, ["WATCHKEEP_PROXMOX_ENDPOINT", "WATCHKEEP_PROXMOX_TOKEN"])
        self.assertEqual(path.read_text(encoding="utf-8").splitlines(), [
            "WATCHKEEP_PROXMOX_ENDPOINT=https://pve.example.invalid:8006",
            "WATCHKEEP_PROXMOX_TOKEN=proxmox-token-fake",
        ])

    def test_merge_preserves_unknown_and_overwrites_updated(self):
        path = self.root / "observer.env"
        path.write_text(
            "# operator observer file\n"
            "\n"
            "OTHER_KEY=keepme\n"
            "WATCHKEEP_PROXMOX_ENDPOINT=https://old.example.invalid:8006\n"
            "WATCHKEEP_WAZUH_ENDPOINT=https://wazuh.example.invalid:55000\n"
            "not a key value line\n"
            "lowercase=ignored\n",
            encoding="utf-8",
        )
        keys = write_observer_env(path, {
            "WATCHKEEP_PROXMOX_ENDPOINT": "https://pve.example.invalid:8006",
            "WATCHKEEP_PROXMOX_TOKEN": "proxmox-token-fake",
        })
        self.assertEqual(keys, [
            "OTHER_KEY",
            "WATCHKEEP_PROXMOX_ENDPOINT",
            "WATCHKEEP_PROXMOX_TOKEN",
            "WATCHKEEP_WAZUH_ENDPOINT",
        ])
        text = path.read_text(encoding="utf-8")
        self.assertIn("OTHER_KEY=keepme\n", text)
        self.assertIn("WATCHKEEP_PROXMOX_ENDPOINT=https://pve.example.invalid:8006\n", text)
        self.assertIn("WATCHKEEP_WAZUH_ENDPOINT=https://wazuh.example.invalid:55000\n", text)
        self.assertNotIn("old.example.invalid", text)
        self.assertNotIn("lowercase", text)

    def test_refuses_relative_path(self):
        with self.assertRaises(ValueError):
            write_observer_env(Path("observer.env"), {"OTHER_KEY": "value"})

    def test_newline_value_raises_and_leaves_existing_file_unchanged(self):
        path = self.root / "observer.env"
        original = "OTHER_KEY=keepme\n"
        path.write_text(original, encoding="utf-8")
        with self.assertRaises(ValueError):
            write_observer_env(path, {"WATCHKEEP_PROXMOX_TOKEN": "bad\nINJECTED=1"})
        self.assertEqual(path.read_text(encoding="utf-8"), original)

    def test_refuses_symlink_file(self):
        target = self.root / "real.env"
        target.write_text("OTHER_KEY=keepme\n", encoding="utf-8")
        link = self.root / "link.env"
        try:
            link.symlink_to(target)
        except OSError:
            self.skipTest("symlink creation unavailable on this host")
        with self.assertRaises(ValueError):
            write_observer_env(link, {"OTHER_KEY": "changed"})
        self.assertEqual(target.read_text(encoding="utf-8"), "OTHER_KEY=keepme\n")

    def test_refuses_symlink_parent(self):
        real_dir = self.root / "real"
        real_dir.mkdir()
        link_dir = self.root / "linked"
        try:
            link_dir.symlink_to(real_dir, target_is_directory=True)
        except OSError:
            self.skipTest("symlink creation unavailable on this host")
        with self.assertRaises(ValueError):
            write_observer_env(link_dir / "observer.env", {"OTHER_KEY": "value"})
        self.assertFalse((real_dir / "observer.env").exists())

    @unittest.skipIf(os.name != "posix", "POSIX file modes only")
    def test_posix_file_mode_is_owner_only(self):
        path = self.root / "observer.env"
        write_observer_env(path, {"OTHER_KEY": "value"})
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)

    def test_empty_config_creates_empty_file(self):
        path = self.root / "observer.env"
        keys = write_observer_env(path, {})
        self.assertEqual(keys, [])
        self.assertEqual(path.read_text(encoding="utf-8"), "")


class CertificateHelpersTests(unittest.TestCase):
    def test_pem_roundtrip(self):
        der = bytes(range(256)) * 3
        pem = pem_encode_certificate(der)
        lines = pem.splitlines()
        self.assertEqual(lines[0], "-----BEGIN CERTIFICATE-----")
        self.assertEqual(lines[-1], "-----END CERTIFICATE-----")
        self.assertTrue(pem.endswith("-----END CERTIFICATE-----\n"))
        body_lines = lines[1:-1]
        self.assertTrue(all(0 < len(line) <= 64 for line in body_lines))
        self.assertEqual(base64.b64decode("".join(body_lines)), der)

    def test_pem_wraps_at_64_columns(self):
        pem = pem_encode_certificate(b"\x00" * 49)
        body_lines = pem.splitlines()[1:-1]
        self.assertEqual([len(line) for line in body_lines], [64, 4])

    def test_pem_rejects_empty_der(self):
        with self.assertRaises(ValueError):
            pem_encode_certificate(b"")

    def test_fingerprint_matches_known_sha256_of_abc(self):
        self.assertEqual(
            sha256_fingerprint(b"abc"),
            "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad",
        )

    def test_fingerprint_is_lowercase_hex(self):
        fingerprint = sha256_fingerprint(b"\x30\x03\x02\x01\x05")
        self.assertEqual(fingerprint, fingerprint.lower())
        self.assertEqual(len(fingerprint), 64)


class FetchCertificateDerTests(unittest.TestCase):
    def test_fake_connector_returns_bytes_with_default_port_and_timeout(self):
        calls = []

        def fake_connector(host, port, timeout):
            calls.append((host, port, timeout))
            return b"\x30\x03fake-der"

        der = fetch_certificate_der("pve.example.invalid", connector=fake_connector)
        self.assertEqual(der, b"\x30\x03fake-der")
        self.assertEqual(calls, [("pve.example.invalid", 443, 5)])

    def test_fake_connector_receives_custom_port_timeout_and_stripped_host(self):
        calls = []

        def fake_connector(host, port, timeout):
            calls.append((host, port, timeout))
            return b"\x30\x00"

        fetch_certificate_der("  wazuh.example.invalid  ", 55000, timeout=9,
                              connector=fake_connector)
        self.assertEqual(calls, [("wazuh.example.invalid", 55000, 9)])

    def test_invalid_host_rejected_before_connector_runs(self):
        calls = []

        def fake_connector(host, port, timeout):
            calls.append((host, port, timeout))
            return b"\x30\x00"

        for bad_host in ("", "   ", "ho st", "host/path", "user@host", "host name"):
            with self.subTest(host=bad_host):
                with self.assertRaises(ValueError):
                    fetch_certificate_der(bad_host, connector=fake_connector)
        self.assertEqual(calls, [])


if __name__ == "__main__":
    unittest.main()
