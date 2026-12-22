"""Wazuh manager API: fixed-endpoint, read-only agent status counts.

A JWT issued to a dedicated Wazuh read-only API user must be injected by the
operator. No authentication or indexer writes, shell, arbitrary URLs or alerts
content queries. Authentication renewal is a service integration task.
"""
from __future__ import annotations

import json
import os
from urllib.parse import urlsplit
from urllib.request import Request, build_opener, HTTPSHandler, HTTPRedirectHandler, ProxyHandler
from typing import Any, Callable

from .proxmox_readonly import tls_context

AGENT_PATH = "/agents?limit=100&select=status"
MAX_BYTES = 131072
ALLOWED_STATUSES = frozenset({"active", "disconnected", "never_connected", "pending"})


class WazuhConfigError(ValueError):
    pass


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, msg, headers, newurl):
        return None


class WazuhReader:
    def __init__(
        self, endpoint: str, jwt: str, ca_file: str | None = None,
        transport: Callable[[], dict[str, Any]] | None = None,
    ):
        parsed = urlsplit(endpoint)
        if (parsed.scheme != "https" or not parsed.hostname or parsed.username
            or parsed.password or parsed.query or parsed.fragment
            or parsed.path not in ("", "/")):
            raise WazuhConfigError("Operator must configure a trusted HTTPS origin")
        if not jwt or len(jwt) > 8192:
            raise WazuhConfigError("Wazuh read-only JWT required")
        self.endpoint = endpoint.rstrip("/")
        self._jwt = jwt
        self._ca_file = ca_file
        self._transport = transport or self._fetch

    @classmethod
    def from_env(cls) -> "WazuhReader":
        return cls(
            os.environ.get("WATCHKEEP_WAZUH_ENDPOINT", ""),
            os.environ.get("WATCHKEEP_WAZUH_JWT", ""),
            os.environ.get("WATCHKEEP_WAZUH_CA_FILE") or None,
        )

    def _fetch(self) -> dict[str, Any]:
        req = Request(
            self.endpoint + AGENT_PATH,
            headers={"Authorization": "Bearer " + self._jwt, "Accept": "application/json"},
            method="GET",
        )
        context = tls_context(self._ca_file)
        with build_opener(ProxyHandler({}), HTTPSHandler(context=context), NoRedirect()).open(req, timeout=5) as response:
            raw = response.read(MAX_BYTES + 1)
        if len(raw) > MAX_BYTES:
            raise ValueError("Wazuh response exceeds maximum size")
        body = json.loads(raw)
        if not isinstance(body, dict):
            raise ValueError("Malformed Wazuh response")
        return body

    def agent_summary(self) -> dict[str, Any]:
        body = self._transport()
        if body.get("error") not in (0, None):
            raise ValueError("Wazuh API returned error")
        data = body.get("data")
        if not isinstance(data, dict) or not isinstance(data.get("affected_items"), list):
            raise ValueError("Missing agent data")
        entries = data["affected_items"]
        if len(entries) > 100:
            raise ValueError("Unexpected unbounded agent page")
        counts = {state: 0 for state in sorted(ALLOWED_STATUSES)}
        counts["other"] = 0
        for item in entries:
            if not isinstance(item, dict):
                raise ValueError("Unexpected agent record")
            state = item.get("status")
            counts[state if isinstance(state, str) and state in counts else "other"] += 1
        total = data.get("total_affected_items")
        if not isinstance(total, int) or total < len(entries):
            raise ValueError("Missing or inconsistent total_affected_items")
        return {
            "source": "wazuh_manager_api",
            "counts_sampled": counts,
            "sample_size": len(entries),
            "total_affected_items": total,
            "partial": len(entries) < total,
            "note": "Manager agent connectivity only; security alerts are in the separate indexer API",
        }
