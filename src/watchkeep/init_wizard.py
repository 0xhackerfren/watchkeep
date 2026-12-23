"""Interactive observer setup helpers: collect, render and store env config.

The wizard collects HTTPS origins, credentials, optional CA file paths and
captured certificates on the operator host. Credential prompts go through a
caller supplied secret prompt (for example a hidden input), endpoints and
paths through a plain prompt, so this module stays testable offline and
never prints a secret value itself. ``write_observer_env`` returns key
names only, never values, mirroring ``secrets_env`` conventions.

No site specific value lives here: every endpoint, key name and path comes
from the operator at prompt time and is stored under the canonical
``WATCHKEEP_*`` names documented in ``.env.example``.
"""
from __future__ import annotations

import base64
import hashlib
import os
import re
import socket
import ssl
import stat
from pathlib import Path
from typing import Callable
from urllib.parse import urlsplit

__all__ = [
    "ENV_KEYS",
    "collect_config",
    "fetch_certificate_der",
    "pem_encode_certificate",
    "render_env_lines",
    "sha256_fingerprint",
    "validate_https_origin",
    "write_observer_env",
]

#: Canonical observer keys in prompt and file order.
ENV_KEYS: tuple[str, ...] = (
    "WATCHKEEP_PROXMOX_ENDPOINT",
    "WATCHKEEP_PROXMOX_TOKEN",
    "WATCHKEEP_PROXMOX_CA_FILE",
    "WATCHKEEP_PFSENSE_ENDPOINT",
    "WATCHKEEP_PFSENSE_API_KEY",
    "WATCHKEEP_PFSENSE_CA_FILE",
    "WATCHKEEP_WAZUH_ENDPOINT",
    "WATCHKEEP_WAZUH_JWT",
    "WATCHKEEP_WAZUH_CA_FILE",
)
_ENV_KEY_SET = frozenset(ENV_KEYS)
_KEY_RE = re.compile(r"^[A-Z0-9_]+$")

_SECTIONS: tuple[tuple[str, str, str, str, str], ...] = (
    ("Proxmox", "WATCHKEEP_PROXMOX_ENDPOINT", "API token",
     "WATCHKEEP_PROXMOX_TOKEN", "WATCHKEEP_PROXMOX_CA_FILE"),
    ("pfSense", "WATCHKEEP_PFSENSE_ENDPOINT", "API key",
     "WATCHKEEP_PFSENSE_API_KEY", "WATCHKEEP_PFSENSE_CA_FILE"),
    ("Wazuh", "WATCHKEEP_WAZUH_ENDPOINT", "JWT",
     "WATCHKEEP_WAZUH_JWT", "WATCHKEEP_WAZUH_CA_FILE"),
)


def validate_https_origin(value: str) -> str:
    """Return ``value`` as a normalized HTTPS origin, or raise ``ValueError``.

    The origin must use the ``https`` scheme, name a host, and carry no
    credentials, query, fragment or path beyond ``""`` or ``"/"``. The
    returned origin has surrounding whitespace and any trailing slash
    removed, for example ``https://host:8006/`` becomes
    ``https://host:8006``. Error messages never echo the supplied value.
    """
    if not isinstance(value, str):
        raise ValueError("HTTPS endpoint must be a string")
    stripped = value.strip()
    if not stripped:
        raise ValueError("HTTPS endpoint must not be empty")
    if any(char.isspace() for char in stripped):
        raise ValueError("HTTPS endpoint must not contain whitespace")
    try:
        parsed = urlsplit(stripped)
    except ValueError:
        raise ValueError("HTTPS endpoint is not a valid HTTPS origin") from None
    if parsed.scheme != "https":
        raise ValueError("HTTPS endpoint must use the https scheme")
    try:
        hostname = parsed.hostname
        username = parsed.username
        password = parsed.password
    except ValueError:
        raise ValueError("HTTPS endpoint is not a valid HTTPS origin") from None
    if not hostname:
        raise ValueError("HTTPS endpoint must include a hostname")
    if username is not None or password is not None:
        raise ValueError("HTTPS endpoint must not include credentials")
    if parsed.query or parsed.fragment:
        raise ValueError("HTTPS endpoint must not include a query or fragment")
    if parsed.path not in ("", "/"):
        raise ValueError("HTTPS endpoint must not include a path")
    try:
        port = parsed.port
    except ValueError:
        raise ValueError("HTTPS endpoint has an invalid port") from None
    host = f"[{hostname}]" if ":" in hostname else hostname
    origin = f"https://{host}"
    if port is not None:
        origin += f":{port}"
    return origin


def _prompt_text(prompt_fn: Callable[[str], str], prompt: str) -> str:
    result = prompt_fn(prompt)
    if result is None:
        return ""
    return result.strip()


def collect_config(input_fn: Callable[[str], str],
                   secret_fn: Callable[[str], str]) -> dict[str, str]:
    """Prompt for each observer section and return the collected config.

    Sections are asked in Proxmox, pfSense, Wazuh order. A blank endpoint
    skips the rest of its section (no secret prompt, no CA prompt). When
    an endpoint is given, its credential is required through ``secret_fn``
    and a blank credential raises ``ValueError``; the CA file path prompt
    is optional and a blank answer stores nothing. Endpoints are
    validated and normalized with :func:`validate_https_origin`. Only
    keys the operator actually supplied are present in the result.
    """
    config: dict[str, str] = {}
    for label, endpoint_key, secret_label, secret_key, ca_key in _SECTIONS:
        endpoint = _prompt_text(
            input_fn, f"{label} endpoint (HTTPS origin, leave blank to skip): ")
        if not endpoint:
            continue
        config[endpoint_key] = validate_https_origin(endpoint)
        secret = _prompt_text(secret_fn, f"{label} {secret_label}: ")
        if not secret:
            raise ValueError(
                f"{label} {secret_label} is required when a {label} endpoint is given")
        config[secret_key] = secret
        ca_file = _prompt_text(input_fn, f"{label} CA file path (optional): ")
        if ca_file:
            config[ca_key] = ca_file
    return config


def render_env_lines(config: dict[str, str]) -> list[str]:
    """Render ``config`` as ``KEY=value`` lines in canonical key order.

    Missing and empty values are skipped. Extra keys follow the canonical
    keys in sorted order. A value containing a newline or carriage return
    raises ``ValueError`` so a value can never inject extra lines into an
    env file; the message names the key, never the value.
    """
    ordered = [key for key in ENV_KEYS if key in config]
    ordered += sorted(key for key in config if key not in _ENV_KEY_SET)
    lines: list[str] = []
    for key in ordered:
        value = config[key]
        if not value:
            continue
        if not isinstance(value, str):
            raise ValueError(f"Value for {key} must be a string")
        if "\n" in value or "\r" in value:
            raise ValueError(f"Value for {key} must not contain a newline")
        if not _KEY_RE.match(key):
            raise ValueError(f"Invalid environment key: {key}")
        lines.append(f"{key}={value}")
    return lines


def write_observer_env(path: str | Path, config: dict[str, str]) -> list[str]:
    """Merge ``config`` into the env file at ``path``; return the keys present.

    The path must be absolute and neither the file nor its parent
    directory may be a symlink. Missing parent directories are created.
    An existing file is parsed for ``KEY=value`` lines (comments and
    blanks ignored, keys must match ``^[A-Z0-9_]+$``); the new config
    wins over existing values and unknown existing keys are preserved.
    The merged content is rendered before the file is opened, so an
    invalid value leaves any existing file untouched. The file is
    written with ``os.open`` (``O_NOFOLLOW`` where available) at mode
    ``0o600``, tightened with ``fchmod`` on POSIX. Only key names are
    returned, never values.
    """
    target = Path(path)
    if not target.is_absolute():
        raise ValueError("Observer env path must be absolute")
    parent = target.parent
    if parent.is_symlink():
        raise ValueError("Observer env parent must not be a symlink")
    if target.is_symlink():
        raise ValueError("Observer env file must not be a symlink")

    merged: dict[str, str] = {}
    if target.exists():
        info = target.stat()
        if not stat.S_ISREG(info.st_mode):
            raise ValueError("Observer env path must be a regular file")
        for raw in target.read_text(encoding="utf-8").splitlines():
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            key, separator, value = line.partition("=")
            if not separator:
                continue
            key = key.strip()
            value = value.strip()
            if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
                value = value[1:-1]
            if _KEY_RE.match(key):
                merged[key] = value
    for key, value in config.items():
        if value:
            merged[key] = value

    # Render before touching the filesystem so a bad value cannot
    # truncate an existing file or leave a half created one behind.
    lines = render_env_lines(merged)
    data = "".join(f"{line}\n" for line in lines).encode("utf-8")

    if not parent.exists():
        parent.mkdir(parents=True, exist_ok=True)
    if parent.is_symlink():
        raise ValueError("Observer env parent must not be a symlink")
    if target.is_symlink():
        raise ValueError("Observer env file must not be a symlink")

    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC
    flags |= getattr(os, "O_NOFOLLOW", 0)
    flags |= getattr(os, "O_BINARY", 0)
    fd = os.open(target, flags, 0o600)
    try:
        if os.name == "posix" and hasattr(os, "fchmod"):
            os.fchmod(fd, 0o600)
        view = memoryview(data)
        while view:
            written = os.write(fd, view)
            if written <= 0:
                raise OSError("short write to observer env file")
            view = view[written:]
    finally:
        os.close(fd)
    return sorted(line.partition("=")[0] for line in lines)


def pem_encode_certificate(der: bytes) -> str:
    """Encode DER certificate bytes as PEM text wrapped at 64 columns."""
    if not der:
        raise ValueError("Certificate DER data must not be empty")
    encoded = base64.b64encode(der).decode("ascii")
    body = "\n".join(encoded[index:index + 64]
                     for index in range(0, len(encoded), 64))
    return f"-----BEGIN CERTIFICATE-----\n{body}\n-----END CERTIFICATE-----\n"


def sha256_fingerprint(der: bytes) -> str:
    """Return the lowercase hex SHA-256 fingerprint of DER certificate bytes."""
    return hashlib.sha256(der).hexdigest()


def _default_connector(host: str, port: int, timeout: float) -> bytes:
    # Capture only: verification is intentionally off because the operator
    # pins the returned fingerprint out of band before trusting this host.
    # This connection does not trust the presented certificate.
    context = ssl.create_default_context()
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    with socket.create_connection((host, port), timeout=timeout) as sock:
        with context.wrap_socket(sock, server_hostname=host) as tls_sock:
            der = tls_sock.getpeercert(binary_form=True)
    if not der:
        raise ValueError("Peer did not present a certificate")
    return der


def fetch_certificate_der(host: str, port: int = 443, *, timeout: float = 5,
                          connector: Callable[[str, int, float], bytes] | None = None
                          ) -> bytes:
    """Fetch the DER certificate presented by ``host``:``port``.

    The host must be a bare hostname: non-empty, with no spaces, slashes
    or ``@`` credentials. The default connector captures the peer
    certificate without trusting it (hostname checking and chain
    verification disabled for capture only): callers must pin the
    fingerprint out of band, for example by comparing
    :func:`sha256_fingerprint` of the result against a value obtained
    through a trusted channel, before trusting the host. Tests inject a
    ``connector(host, port, timeout) -> bytes`` instead of using a socket.
    """
    if not isinstance(host, str):
        raise ValueError("Host must be a string")
    cleaned = host.strip()
    if not cleaned:
        raise ValueError("Host must not be empty")
    if any(char.isspace() or char in "/\\@" for char in cleaned):
        raise ValueError("Host must be a bare hostname without spaces, slashes or credentials")
    connect = connector or _default_connector
    der = connect(cleaned, port, timeout)
    if not der:
        raise ValueError("No certificate received from peer")
    return der
