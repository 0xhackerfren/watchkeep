"""Tailscale control-plane API: fixed-endpoint, read-only device counts.

One researched endpoint (https://tailscale.com/api):
GET /api/v2/tailnet/-/devices?fields=all

The "-" tailnet segment resolves to the token's own tailnet and fields=all
is required for advertisedRoutes/enabledRoutes. OAuth scope
devices:core:read, or a user API key, as a Bearer token. The API has no
pagination, so the response cap is the bound; oversize fails closed.

Projection is counts and booleans only (ADR 0006): device names,
hostnames, owner emails, tailnet addresses, MagicDNS names, node and
machine keys, and route CIDRs are dropped. Route CIDRs are LAN data;
advertised/enabled counts plus the fully-enabled flag carry the signal.
"""
from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from typing import Any, Callable
from urllib.parse import urlsplit
from urllib.request import (
    HTTPRedirectHandler, HTTPSHandler, ProxyHandler, Request, build_opener,
)

from .proxmox_readonly import tls_context

DEVICES_PATH = "/api/v2/tailnet/-/devices?fields=all"
ALLOWED_PATHS = frozenset({DEVICES_PATH})
DEFAULT_ENDPOINT = "https://api.tailscale.com"
MAX_BYTES = 1_048_576
MAX_DEVICES = 1000
MAX_ROUTERS_RETURNED = 100
EXIT_NODE_ROUTES = frozenset({"0.0.0.0/0", "::/0"})


class TailscaleConfigError(ValueError):
    pass


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, msg, headers, newurl):
        return None


class TailscaleReader:
    def __init__(
        self,
        endpoint: str,
        token: str,
        ca_file: str | None = None,
        transport: Callable[[str], dict[str, Any]] | None = None,
    ):
        parsed = urlsplit(endpoint)
        if (parsed.scheme != "https" or not parsed.hostname
                or parsed.username is not None or parsed.password is not None
                or parsed.query or parsed.fragment
                or parsed.path not in ("", "/")):
            raise TailscaleConfigError(
                "Tailscale endpoint must be a trusted HTTPS origin")
        if not token or len(token) > 8192:
            raise TailscaleConfigError("Tailscale API token required")
        self.endpoint = endpoint.rstrip("/")
        self._token = token
        self._ca_file = ca_file
        self._transport = transport or self._fetch_default

    @classmethod
    def from_env(cls) -> "TailscaleReader":
        return cls(
            os.environ.get("WATCHKEEP_TAILSCALE_ENDPOINT") or DEFAULT_ENDPOINT,
            os.environ.get("WATCHKEEP_TAILSCALE_API_TOKEN", ""),
            os.environ.get("WATCHKEEP_TAILSCALE_CA_FILE") or None,
        )

    def _fetch_default(self, path: str) -> dict[str, Any]:
        if path not in ALLOWED_PATHS:
            raise TailscaleConfigError("Forbidden Tailscale API path")
        context = tls_context(self._ca_file)
        request = Request(
            self.endpoint + path,
            headers={
                "Authorization": "Bearer " + self._token,
                "Accept": "application/json",
            },
            method="GET",
        )
        opener = build_opener(
            ProxyHandler({}), HTTPSHandler(context=context), _NoRedirect())
        with opener.open(request, timeout=5) as response:
            payload = response.read(MAX_BYTES + 1)
        if len(payload) > MAX_BYTES:
            raise ValueError("Tailscale response exceeds maximum size")
        body = json.loads(payload)
        if not isinstance(body, dict):
            raise ValueError("Malformed Tailscale response")
        return body

    def _fetch_path(self, path: str) -> dict[str, Any]:
        if path not in ALLOWED_PATHS:
            raise TailscaleConfigError("Forbidden Tailscale API path")
        body = self._transport(path)
        if not isinstance(body, dict):
            raise ValueError("Malformed Tailscale response")
        return body

    def _devices(self) -> list[dict[str, Any]]:
        body = self._fetch_path(DEVICES_PATH)
        devices = body.get("devices")
        if not isinstance(devices, list):
            raise ValueError("Missing devices list")
        if len(devices) > MAX_DEVICES:
            raise ValueError("Unexpected unbounded device list")
        for device in devices:
            if not isinstance(device, dict):
                raise ValueError("Unexpected device record")
        return devices

    @staticmethod
    def _bool_field(device: dict[str, Any], key: str) -> bool:
        if key not in device:
            return False
        value = device[key]
        if not isinstance(value, bool):
            raise ValueError("Malformed device state field")
        return value

    @staticmethod
    def _routes(device: dict[str, Any], key: str) -> list[str]:
        if key not in device:
            return []
        value = device[key]
        if not isinstance(value, list) or any(
                not isinstance(route, str) for route in value):
            raise ValueError("Malformed device routes field")
        return value

    @classmethod
    def _key_expired(cls, device: dict[str, Any],
                     now: datetime | None = None) -> bool:
        if cls._bool_field(device, "keyExpiryDisabled"):
            return False
        expires = device.get("expires")
        if expires is None:
            return False
        if not isinstance(expires, str):
            raise ValueError("Malformed device key expiry field")
        try:
            parsed = datetime.fromisoformat(expires.replace("Z", "+00:00"))
        except ValueError:
            raise ValueError("Malformed device key expiry field") from None
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        current = now or datetime.now(timezone.utc)
        return parsed <= current

    @classmethod
    def _os_name(cls, device: dict[str, Any]) -> str:
        value = device.get("os")
        if value is None:
            return "unknown"
        if not isinstance(value, str):
            raise ValueError("Malformed device os field")
        return value[:16] or "unknown"

    def device_summary(self) -> dict[str, Any]:
        devices = self._devices()
        connected = authorized = ephemeral = expired = routers = 0
        exit_nodes = 0
        for device in devices:
            connected += self._bool_field(device, "connectedToControl")
            authorized += self._bool_field(device, "authorized")
            ephemeral += self._bool_field(device, "isEphemeral")
            expired += self._key_expired(device)
            advertised = self._routes(device, "advertisedRoutes")
            # Validate the enabled list too, even though only counts surface.
            self._routes(device, "enabledRoutes")
            if advertised:
                routers += 1
                if EXIT_NODE_ROUTES.intersection(advertised):
                    exit_nodes += 1
        return {
            "source": "tailscale_control_plane",
            "total_devices": len(devices),
            "connected_devices": connected,
            "authorized_devices": authorized,
            "ephemeral_devices": ephemeral,
            "expired_key_devices": expired,
            "subnet_router_devices": routers,
            "exit_node_devices": exit_nodes,
            "sample_size": len(devices),
            "partial": False,
        }

    def subnet_router_summary(self) -> dict[str, Any]:
        devices = self._devices()
        routers = []
        not_fully_enabled = 0
        total = 0
        for device in devices:
            advertised = self._routes(device, "advertisedRoutes")
            enabled = self._routes(device, "enabledRoutes")
            if not advertised:
                continue
            total += 1
            fully_enabled = set(advertised) <= set(enabled)
            if not fully_enabled:
                not_fully_enabled += 1
            if len(routers) < MAX_ROUTERS_RETURNED:
                routers.append({
                    "os": self._os_name(device),
                    "connected": self._bool_field(device, "connectedToControl"),
                    "authorized": self._bool_field(device, "authorized"),
                    "advertised_route_count": len(advertised),
                    "enabled_route_count": len(enabled),
                    "routes_fully_enabled": fully_enabled,
                    "advertises_exit_node": bool(
                        EXIT_NODE_ROUTES.intersection(advertised)),
                })
        return {
            "source": "tailscale_control_plane",
            "subnet_routers": routers,
            "subnet_router_count": total,
            "routers_not_fully_enabled": not_fully_enabled,
            "truncated": total > MAX_ROUTERS_RETURNED,
        }
