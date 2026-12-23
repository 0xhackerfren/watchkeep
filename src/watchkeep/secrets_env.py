r"""Load WATCHKEEP_* secrets from a gitignored env file into the process env.

Rules, enforced fail-closed:

- The file must be an absolute, non-symlink regular file inside the
  repository's ``secrets/`` directory (gitignored by name).
- Only allowed key namespaces are accepted. By default that is
  ``WATCHKEEP_*``; operator-side callers may widen to ``TF_VAR_*`` plus the
  two exact Terraform keys. Any other line is an error; a silently dropped
  secret is a silent failure.
- Values are never returned to callers, logged or printed. Errors name keys
  and line numbers, never values.
- A key that already exists in the environment with a different value is an
  error, so there is exactly one source of truth per key per process.
"""
from __future__ import annotations

import os
import re
import stat
from pathlib import Path
from typing import MutableMapping

KEY_RE = re.compile(r"^WATCHKEEP_[A-Z0-9_]+$")
TF_VAR_RE = re.compile(r"^[a-z0-9_]+$")
ALLOWED_EXACT_KEYS = frozenset({"PROXMOX_VE_API_TOKEN", "SSL_CERT_FILE"})
DEFAULT_ALLOWED_PREFIXES = ("WATCHKEEP_",)
MAX_FILE_BYTES = 65536


class SecretEnvError(ValueError):
    """Raised when a secrets file is missing, misplaced or malformed."""


def _key_allowed(key: str, prefixes: tuple[str, ...]) -> bool:
    if key in ALLOWED_EXACT_KEYS:
        return True
    for prefix in prefixes:
        if key.startswith(prefix):
            rest = key[len(prefix):]
            if prefix == "WATCHKEEP_":
                return bool(KEY_RE.match(key))
            if prefix == "TF_VAR_":
                return bool(TF_VAR_RE.match(rest))
            return bool(rest)
    return False


def load_secrets(path: Path, secrets_root: Path,
                 environ: MutableMapping[str, str] | None = None,
                 prefixes: tuple[str, ...] = DEFAULT_ALLOWED_PREFIXES) -> list[str]:
    """Load KEY=VALUE pairs from ``path`` into ``environ``; return key names.

    ``environ`` defaults to ``os.environ``. The return value contains only key
    names, never values. ``prefixes`` widens the accepted namespaces for
    operator-side callers; the agent-side default stays ``WATCHKEEP_``-only.
    """
    env = os.environ if environ is None else environ
    if not path.is_absolute():
        raise SecretEnvError("Secrets path must be absolute")
    if path.is_symlink():
        raise SecretEnvError("Secrets file must not be a symlink")
    try:
        info = path.stat()
    except OSError as exc:
        raise SecretEnvError(f"Secrets file unreadable: {type(exc).__name__}") from exc
    if not stat.S_ISREG(info.st_mode):
        raise SecretEnvError("Secrets path must be a regular file")
    if info.st_size > MAX_FILE_BYTES:
        raise SecretEnvError("Secrets file exceeds the fixed size limit")

    resolved_root = secrets_root.resolve()
    resolved = path.resolve()
    if resolved.parent != resolved_root:
        raise SecretEnvError("Secrets file must live directly in the repository secrets directory")

    loaded: list[str] = []
    text = path.read_text(encoding="utf-8")
    for lineno, raw in enumerate(text.splitlines(), start=1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if "=" not in line:
            raise SecretEnvError(f"Secrets line {lineno} is not KEY=VALUE")
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip()
        if value[:1] in ("'", '"') and len(value) >= 2 and value[-1:] == value[:1]:
            value = value[1:-1]
        if not _key_allowed(key, prefixes):
            raise SecretEnvError(f"Secrets line {lineno} uses a key outside the allowed namespaces")
        if not value:
            raise SecretEnvError(f"Secrets line {lineno} has an empty value for {key}")
        existing = env.get(key)
        if existing is not None and existing != value:
            raise SecretEnvError(f"Environment already holds a different value for {key}")
        env[key] = value
        loaded.append(key)
    if not loaded:
        raise SecretEnvError("Secrets file defined no keys")
    return sorted(loaded)