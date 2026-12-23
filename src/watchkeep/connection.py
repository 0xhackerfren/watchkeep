"""Operator connection diagnostics. Never include exception text or response bodies."""
from __future__ import annotations

import ssl
from urllib.error import HTTPError, URLError

from .pfsense_readonly import PfSenseReader
from .proxmox_readonly import UnsafeConfiguration
from .proxmox_readonly import ProxmoxReader
from .wazuh_readonly import WazuhReader, WazuhConfigError


def _failure(exc, source="pfsense"):
    if isinstance(exc, HTTPError):
        if exc.code == 401:
            return "authentication_failed", "Check the configured service credential and its expiration or revocation."
        if exc.code == 403:
            return "access_denied", "Check read-only identity privileges, API access controls and destination interface address."
        if exc.code == 404:
            return "endpoint_not_found", "Check the service URL and supported API version."
        return "http_error", "Check the firewall's local API logs."
    reason = exc.reason if isinstance(exc, URLError) else exc
    if isinstance(reason, ssl.SSLError):
        return "tls_failed", "Use a trusted CA PEM and an endpoint hostname or IP present in the certificate SAN."
    if isinstance(exc, (UnsafeConfiguration, WazuhConfigError)):
        return "configuration_missing_or_invalid", "Set a valid HTTPS origin and the source's WATCHKEEP credential."
    if isinstance(exc, FileNotFoundError):
        return "ca_file_missing", "Check the source's CA_FILE points to an existing PEM file."
    if isinstance(exc, (URLError, TimeoutError, ConnectionError, OSError)):
        return "connection_failed", "Check desktop routing, API destination address, HTTPS port and firewall rules."
    return "invalid_api_response", "Check the service version and response format in local API documentation."


def check_pfsense(reader_factory=PfSenseReader.from_env):
    """Two scoped reads; success is API connectivity, never overall network health."""
    return check_source("pfsense", reader_factory)


def check_source(source, reader_factory=None):
    factories = {"pfsense": PfSenseReader.from_env, "proxmox": ProxmoxReader.from_env,
                 "wazuh": WazuhReader.from_env}
    methods = {"pfsense": ("interface_summary", "gateway_summary"),
               "proxmox": ("node_health", "list_vms", "storage_summary"),
               "wazuh": ("agent_summary",)}
    if source not in factories:
        raise ValueError("Unsupported source")
    try:
        reader = (reader_factory or factories[source])()
    except Exception as exc:
        code, hint = _failure(exc, source)
        return {"source": source, "status": "unknown", "read_only": True,
                "error": code, "hint": hint, "checks": []}
    checks = []
    for name in methods[source]:
        try:
            data = getattr(reader, name)()
            checks.append({"check": name, "status": "ok", "data": data})
        except Exception as exc:
            code, hint = _failure(exc, source)
            checks.append({"check": name, "status": "unknown", "error": code, "hint": hint})
    return {"source": source, "status": "ok" if all(c["status"] == "ok" for c in checks) else "unknown",
            "read_only": True, "checks": checks,
            "note": "API connectivity only; empty inventories require independent privilege and configuration checks."}
