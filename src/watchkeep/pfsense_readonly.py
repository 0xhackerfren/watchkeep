"""Bounded pfREST v2 observations; fixed GETs, explicit field projection."""
from __future__ import annotations

import json
import math
import os
from urllib.parse import urlsplit
from urllib.request import Request, build_opener, ProxyHandler, HTTPSHandler

from .proxmox_readonly import _NoRedirect, UnsafeConfiguration, MAX_RESPONSE_BYTES, tls_context

INTERFACES_PATH = "/api/v2/status/interfaces"
GATEWAYS_PATH = "/api/v2/status/gateways"
ALLOWED_PATHS = frozenset({INTERFACES_PATH, GATEWAYS_PATH})


def _text(value):
    if value is not None and not isinstance(value, str):
        raise ValueError("Expected nullable string")
    return value[:96] if value is not None else None


def _number(value):
    if value is not None and (type(value) not in (int, float) or
                              not math.isfinite(value) or value < 0):
        raise ValueError("Expected nullable nonnegative finite number")
    return value


class PfSenseReader:
    def __init__(self, endpoint, api_key, ca_file=None, transport=None):
        parsed = urlsplit(endpoint)
        if (parsed.scheme != "https" or not parsed.hostname or
                parsed.username is not None or parsed.password is not None or
                parsed.query or parsed.fragment or parsed.path not in ("", "/")):
            raise UnsafeConfiguration("pfSense endpoint must be a trusted HTTPS origin")
        if not api_key or any(ord(c) < 33 or ord(c) > 126 for c in api_key):
            raise UnsafeConfiguration("Explicit pfREST API key required")
        try:
            parsed.port
        except ValueError:
            raise UnsafeConfiguration("Invalid pfSense port") from None
        self.endpoint = endpoint.rstrip("/")
        self._key = api_key
        self._ca_file = ca_file
        self._transport = transport or self._fetch_default

    @classmethod
    def from_env(cls):
        return cls(os.environ.get("WATCHKEEP_PFSENSE_ENDPOINT", ""),
                   os.environ.get("WATCHKEEP_PFSENSE_API_KEY", ""),
                   os.environ.get("WATCHKEEP_PFSENSE_CA_FILE") or None)

    def _fetch_default(self, path):
        if path not in ALLOWED_PATHS:
            raise UnsafeConfiguration("Forbidden pfREST API path")
        request = Request(self.endpoint + path, method="GET", headers={
            "X-API-Key": self._key, "Accept": "application/json"})
        context = tls_context(self._ca_file)
        opener = build_opener(ProxyHandler({}), HTTPSHandler(context=context), _NoRedirect())
        with opener.open(request, timeout=5) as response:
            payload = response.read(MAX_RESPONSE_BYTES + 1)
        if len(payload) > MAX_RESPONSE_BYTES:
            raise ValueError("pfREST response exceeds fixed limit")
        return json.loads(payload)

    def _read(self, path):
        if path not in ALLOWED_PATHS:
            raise UnsafeConfiguration("Forbidden pfREST API path")
        body = self._transport(path)
        if (not isinstance(body, dict) or type(body.get("code")) is not int or
                body["code"] != 200 or body.get("status") != "ok" or
                not isinstance(body.get("data"), list) or
                any(not isinstance(row, dict) for row in body["data"])):
            raise ValueError("Unexpected pfREST v2 response")
        return body["data"]

    def interface_summary(self):
        entries = self._read(INTERFACES_PATH)
        rows = []
        for item in entries[:64]:
            if not isinstance(item.get("name"), str) or not item["name"]:
                raise ValueError("Missing interface identity")
            if type(item.get("enable")) is not bool or "status" not in item:
                raise ValueError("Missing interface state")
            rows.append({"name": _text(item["name"]), "enabled": item["enable"],
                         "status": _text(item["status"]),
                         "in_errors": _number(item.get("inerrs")),
                         "out_errors": _number(item.get("outerrs")),
                         "in_bytes": _number(item.get("inbytes")),
                         "out_bytes": _number(item.get("outbytes"))})
        return {"interfaces": rows, "truncated": len(entries) > 64}

    def gateway_summary(self):
        entries = self._read(GATEWAYS_PATH)
        rows = []
        for item in entries[:32]:
            if not isinstance(item.get("name"), str) or not item["name"] or "status" not in item:
                raise ValueError("Missing gateway identity or state")
            rows.append({"name": _text(item["name"]), "status": _text(item["status"]),
                         "delay_ms": _number(item.get("delay")),
                         "loss_percent": _number(item.get("loss"))})
        return {"gateways": rows, "truncated": len(entries) > 32}
