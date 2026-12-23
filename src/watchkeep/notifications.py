"""Best-effort webhook notifications for new findings. Stdlib only.

Targets come from operator configuration (environment), never from telemetry.
ntfy-compatible URLs (host or path containing "ntfy") get a plain-text POST
with Title/Priority/Tags headers; everything else gets a small JSON body.
send_one never raises. Redirects are not followed and proxies from the
environment are ignored, matching the read-only adapters.
"""
from __future__ import annotations

import json
import os
from typing import Any, Callable, Mapping
from urllib.parse import urlsplit
from urllib.request import (
    HTTPRedirectHandler, ProxyHandler, Request, build_opener,
)

_severity_rank = {"info": 0, "warning": 1, "critical": 2}
_ntfy_priority = {"critical": "5", "warning": "4", "info": "3"}
_MAX_RESPONSE_BYTES = 64 * 1024

Opener = Callable[..., Any]


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, msg, headers, newurl):
        return None


_default_opener = None


def _open_default(request: Request, timeout: float = 10):
    global _default_opener
    if _default_opener is None:
        _default_opener = build_opener(ProxyHandler({}), _NoRedirect())
    return _default_opener.open(request, timeout=timeout)


def notification_min_severity_from_env(env: Mapping[str, str] | None = None) -> str:
    """Minimum severity to notify on, from WATCHKEEP_NOTIFY_MIN_SEVERITY."""
    env = os.environ if env is None else env
    raw = str(env.get("WATCHKEEP_NOTIFY_MIN_SEVERITY") or "warning").strip().lower()
    if raw not in _severity_rank:
        raise ValueError("WATCHKEEP_NOTIFY_MIN_SEVERITY must be info, warning or critical")
    return raw


def notification_targets_from_env(env: Mapping[str, str] | None = None) -> list[str]:
    """Webhook URLs from WATCHKEEP_NOTIFY_WEBHOOKS (comma separated).

    Also validates WATCHKEEP_NOTIFY_MIN_SEVERITY so misconfiguration fails
    early; read the effective minimum via notification_min_severity_from_env.
    """
    env = os.environ if env is None else env
    notification_min_severity_from_env(env)
    raw = str(env.get("WATCHKEEP_NOTIFY_WEBHOOKS") or "")
    return [part.strip() for part in raw.split(",") if part.strip()]


def _rank(severity: str) -> int:
    return _severity_rank.get(str(severity).lower(), _severity_rank["warning"])


def send_one(url: str, title: str, message: str, severity: str, *,
             timeout: float = 10, opener: Opener | None = None) -> bool:
    """POST one notification. Returns True only on a 2xx response; never raises."""
    try:
        parsed = urlsplit(str(url))
        if parsed.scheme not in ("http", "https") or not parsed.hostname:
            return False
        if parsed.username or parsed.password:
            return False
        sev = str(severity or "warning").lower()
        is_ntfy = "ntfy" in f"{parsed.hostname}{parsed.path}".lower()
        if is_ntfy:
            request = Request(
                str(url), data=str(message).encode("utf-8"),
                headers={"Title": str(title), "Tags": "warning",
                         "Priority": _ntfy_priority.get(sev, "3")},
                method="POST")
        else:
            body = json.dumps({"title": str(title), "message": str(message),
                               "severity": sev, "source": "watchkeep"},
                              ensure_ascii=True).encode("utf-8")
            request = Request(str(url), data=body,
                              headers={"Content-Type": "application/json"},
                              method="POST")
        open_fn = opener if opener is not None else _open_default
        with open_fn(request, timeout=timeout) as response:
            read = getattr(response, "read", None)
            if callable(read):
                read(_MAX_RESPONSE_BYTES)
            status = getattr(response, "status", 200)
        return isinstance(status, int) and 200 <= status < 300
    except Exception:
        return False


def notify_findings(findings, targets, min_severity: str = "warning", *,
                    send: Callable[..., bool] = send_one) -> dict[str, int]:
    """Send one message per eligible finding to every target.

    Findings below min_severity count as skipped. A failing target (send
    returns False or raises) counts as failed and never propagates.
    Eligible findings with no targets count as failed.
    """
    minimum = str(min_severity or "warning").lower()
    if minimum not in _severity_rank:
        raise ValueError("min_severity must be info, warning or critical")
    result = {"sent": 0, "failed": 0, "skipped": 0}
    targets = list(targets or [])
    for finding in findings or []:
        if not isinstance(finding, Mapping):
            result["skipped"] += 1
            continue
        severity = str(finding.get("severity") or "warning").lower()
        if _rank(severity) < _severity_rank[minimum]:
            result["skipped"] += 1
            continue
        code = str(finding.get("code") or "finding")
        title = f"WATCHKEEP {severity}: {code}"
        message = str(finding.get("message") or code)
        if not targets:
            result["failed"] += 1
            continue
        for url in targets:
            try:
                ok = send(url, title, message, severity)
            except Exception:
                ok = False
            result["sent" if ok else "failed"] += 1
    return result
