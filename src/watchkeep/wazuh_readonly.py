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
# Wazuh manager API v4 documents GET /syscheck/{agent_id} ("Return FIM
# findings in the specified agent") in spec-v4.14.12.yaml. Agent
# 000 is the manager's own agent id, so the full path stays a fixed
# constant; no caller or telemetry value ever enters it.
# https://documentation.wazuh.com/4.14/user-manual/api/reference.html
FIM_PATH = "/syscheck/000?limit=100"
MAX_BYTES = 131072
ALLOWED_WAZUH_PATHS = frozenset({AGENT_PATH, FIM_PATH})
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
        fixed_transport: Callable[[str], dict[str, Any]] | None = None,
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
        self._fixed_transport = fixed_transport

    @classmethod
    def from_env(cls) -> "WazuhReader":
        return cls(
            os.environ.get("WATCHKEEP_WAZUH_ENDPOINT", ""),
            os.environ.get("WATCHKEEP_WAZUH_JWT", ""),
            os.environ.get("WATCHKEEP_WAZUH_CA_FILE") or None,
        )

    def _fetch_path(self, path: str) -> dict[str, Any]:
        """Fetch one allowlisted fixed path via the injected or live transport."""
        if path not in ALLOWED_WAZUH_PATHS:
            raise WazuhConfigError("Forbidden Wazuh API path")
        if self._fixed_transport is not None:
            body = self._fixed_transport(path)
            if not isinstance(body, dict):
                raise ValueError("Malformed Wazuh response")
            return body
        return self._fetch_url(path)

    def _fetch(self) -> dict[str, Any]:
        return self._fetch_url(AGENT_PATH)

    def _fetch_url(self, path: str) -> dict[str, Any]:
        req = Request(
            self.endpoint + path,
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

    def fim_summary(self) -> dict[str, Any]:
        """Counts-only FIM sample from the fixed syscheck path.

        File paths, hashes and finding detail are dropped; only per-agent
        item counts survive. The documented endpoint is per-agent, so the
        fixed path samples the manager agent (000) and items without an
        agent field count against it.
        """
        body = self._fetch_path(FIM_PATH)
        if body.get("error") not in (0, None):
            raise ValueError("Wazuh API returned error")
        data = body.get("data")
        if not isinstance(data, dict) or not isinstance(data.get("affected_items"), list):
            raise ValueError("Missing syscheck data")
        entries = data["affected_items"]
        total = data.get("total_affected_items")
        if type(total) is not int or total < len(entries):
            raise ValueError("Missing or inconsistent total_affected_items")
        counts: dict[Any, int] = {}
        for item in entries:
            if not isinstance(item, dict):
                raise ValueError("Unexpected syscheck record")
            agent = item.get("agent", item.get("agent_id"))
            key = agent if type(agent) in (str, int) and agent != "" else "000"
            counts[key] = counts.get(key, 0) + 1

        def sort_key(entry):
            agent_id, count = entry
            if type(agent_id) is int:
                return (-count, 0, agent_id, "")
            return (-count, 1, 0, agent_id)

        by_agent = [{"agent_id": agent_id, "count": count}
                    for agent_id, count in sorted(counts.items(), key=sort_key)[:10]]
        return {
            "source": "wazuh_manager_api",
            "total_affected_items": total,
            "sample_size": len(entries),
            "partial": len(entries) < total,
            "by_agent": by_agent,
            "note": "Manager agent (000) FIM findings sample only; file paths and finding detail dropped",
        }
