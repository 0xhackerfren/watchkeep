"""Offline tests for the gitignored secrets-file loader. No network, no real secrets."""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

from watchkeep.secrets_env import SecretEnvError, load_secrets


class SecretsEnvTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.secrets_dir = self.root / "secrets"
        self.secrets_dir.mkdir()

    def tearDown(self):
        self._tmp.cleanup()

    def _write(self, name: str, text: str) -> Path:
        path = self.secrets_dir / name
        path.write_text(text, encoding="utf-8")
        return path

    def test_loads_keys_and_returns_names_only(self):
        path = self._write("observer.env", "WATCHKEEP_PROXMOX_ENDPOINT=https://pve:8006\n"
                                           "WATCHKEEP_PROXMOX_TOKEN=tok-secret-value\n")
        env: dict[str, str] = {}
        names = load_secrets(path, self.secrets_dir, env)
        self.assertEqual(names, ["WATCHKEEP_PROXMOX_ENDPOINT", "WATCHKEEP_PROXMOX_TOKEN"])
        self.assertEqual(env["WATCHKEEP_PROXMOX_ENDPOINT"], "https://pve:8006")
        self.assertEqual(env["WATCHKEEP_PROXMOX_TOKEN"], "tok-secret-value")

    def test_strips_matching_quotes(self):
        path = self._write("quoted.env", 'WATCHKEEP_PROXMOX_ENDPOINT="https://pve:8006"\n')
        env: dict[str, str] = {}
        load_secrets(path, self.secrets_dir, env)
        self.assertEqual(env["WATCHKEEP_PROXMOX_ENDPOINT"], "https://pve:8006")

    def test_skips_blank_and_comment_lines(self):
        path = self._write("comments.env", "# operator observer token\n\nWATCHKEEP_PROXMOX_NODE=pve1\n")
        env: dict[str, str] = {}
        names = load_secrets(path, self.secrets_dir, env)
        self.assertEqual(names, ["WATCHKEEP_PROXMOX_NODE"])

    def test_rejects_relative_path(self):
        with self.assertRaises(SecretEnvError):
            load_secrets(Path("secrets/observer.env"), self.secrets_dir, {})

    def test_rejects_file_outside_secrets_root(self):
        outside = self.root / "observer.env"
        outside.write_text("WATCHKEEP_PROXMOX_TOKEN=x\n", encoding="utf-8")
        with self.assertRaises(SecretEnvError):
            load_secrets(outside, self.secrets_dir, {})

    def test_rejects_directory(self):
        with self.assertRaises(SecretEnvError):
            load_secrets(self.secrets_dir, self.secrets_dir, {})

    def test_rejects_missing_file(self):
        with self.assertRaises(SecretEnvError):
            load_secrets(self.secrets_dir / "missing.env", self.secrets_dir, {})

    @unittest.skipIf(os.name == "nt", "symlink creation needs privileges on Windows")
    def test_rejects_symlink(self):
        target = self._write("real.env", "WATCHKEEP_PROXMOX_TOKEN=x\n")
        link = self.secrets_dir / "link.env"
        link.symlink_to(target)
        with self.assertRaises(SecretEnvError):
            load_secrets(link, self.secrets_dir, {})

    def test_rejects_key_outside_watchkeep_namespace(self):
        path = self._write("bad.env", "OTHER_KEY=value\n")
        with self.assertRaises(SecretEnvError) as ctx:
            load_secrets(path, self.secrets_dir, {})
        self.assertNotIn("value", str(ctx.exception))

    def test_rejects_line_without_equals(self):
        path = self._write("broken.env", "WATCHKEEP_PROXMOX_TOKEN novalue\n")
        with self.assertRaises(SecretEnvError):
            load_secrets(path, self.secrets_dir, {})

    def test_rejects_empty_value(self):
        path = self._write("empty.env", "WATCHKEEP_PROXMOX_TOKEN=\n")
        with self.assertRaises(SecretEnvError):
            load_secrets(path, self.secrets_dir, {})

    def test_rejects_conflicting_existing_value(self):
        path = self._write("observer.env", "WATCHKEEP_PROXMOX_TOKEN=new-value\n")
        with self.assertRaises(SecretEnvError) as ctx:
            load_secrets(path, self.secrets_dir, {"WATCHKEEP_PROXMOX_TOKEN": "old-value"})
        self.assertNotIn("old-value", str(ctx.exception))
        self.assertNotIn("new-value", str(ctx.exception))

    def test_allows_identical_existing_value(self):
        path = self._write("observer.env", "WATCHKEEP_PROXMOX_TOKEN=same\n")
        env = {"WATCHKEEP_PROXMOX_TOKEN": "same"}
        names = load_secrets(path, self.secrets_dir, env)
        self.assertEqual(names, ["WATCHKEEP_PROXMOX_TOKEN"])

    def test_rejects_file_without_keys(self):
        path = self._write("blank.env", "# nothing here\n")
        with self.assertRaises(SecretEnvError):
            load_secrets(path, self.secrets_dir, {})

    def test_rejects_oversized_file(self):
        path = self._write("big.env", "WATCHKEEP_PROXMOX_TOKEN=" + "x" * 70000 + "\n")
        with self.assertRaises(SecretEnvError):
            load_secrets(path, self.secrets_dir, {})

    def test_error_messages_never_contain_values(self):
        secret = "SUPER-SECRET-VALUE"
        path = self._write("leak.env", f"WATCHKEEP_PROXMOX_TOKEN={secret}\nWATCHKEEP_BAD no equals\n")
        with self.assertRaises(SecretEnvError) as ctx:
            load_secrets(path, self.secrets_dir, {})
        self.assertNotIn(secret, str(ctx.exception))

    def test_default_rejects_operator_namespaces(self):
        path = self._write("mixed.env", "TF_VAR_proxmox_endpoint=https://pve:8006\n"
                                        "PROXMOX_VE_API_TOKEN=tok\n")
        with self.assertRaises(SecretEnvError):
            load_secrets(path, self.secrets_dir, {})

    def test_operator_prefixes_accept_terraform_keys(self):
        path = self._write("tf.env", "TF_VAR_proxmox_endpoint=https://pve:8006\n"
                                     "PROXMOX_VE_API_TOKEN=user@pve!tf=secret\n"
                                     "SSL_CERT_FILE=C:\\ca.pem\n"
                                     "WATCHKEEP_PROXMOX_NODE=proxmox\n")
        env: dict[str, str] = {}
        names = load_secrets(path, self.secrets_dir, env,
                             prefixes=("WATCHKEEP_", "TF_VAR_"))
        self.assertEqual(names, ["PROXMOX_VE_API_TOKEN", "SSL_CERT_FILE",
                                 "TF_VAR_proxmox_endpoint", "WATCHKEEP_PROXMOX_NODE"])
        self.assertEqual(env["PROXMOX_VE_API_TOKEN"], "user@pve!tf=secret")

    def test_operator_prefixes_still_reject_unknown_keys(self):
        path = self._write("junk.env", "SOMETHING_ELSE=x\n")
        with self.assertRaises(SecretEnvError):
            load_secrets(path, self.secrets_dir, {}, prefixes=("WATCHKEEP_", "TF_VAR_"))


if __name__ == "__main__":
    unittest.main()