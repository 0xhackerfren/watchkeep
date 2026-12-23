"""Read-only loopback dashboard over the local state store.

Stdlib only. Unauthenticated binds are loopback only; a non-loopback bind
requires a bearer token. All interpolated HTML values are escaped.
"""
from __future__ import annotations

import hmac
import html
import json
from collections.abc import Mapping
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from .state_store import StateStore

__all__ = ["validate_bind", "dashboard_data", "render_html", "make_handler", "serve"]

_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
_KNOWN_SEVERITIES = frozenset({"critical", "warning", "info"})


def validate_bind(host: str, token: str | None) -> None:
    """Reject a non-loopback bind when no token is configured.

    Port validity is handled by the caller (the socket bind in serve).
    """
    if token:
        return
    normalized = host.strip().lower() if isinstance(host, str) else ""
    if normalized not in _LOOPBACK_HOSTS:
        raise ValueError("Non-loopback dashboard bind requires a token")


def dashboard_data(
    store: Any = None,
    triage_result: Any = None,
    *,
    incident_limit: int = 50,
    finding_limit: int = 20,
) -> dict[str, Any]:
    """Build the dashboard payload. Never raises on None inputs."""
    verdict = "unknown_no_triage"
    unknown_sources: list[str] = []
    if isinstance(triage_result, Mapping):
        raw_verdict = triage_result.get("verdict")
        if raw_verdict:
            verdict = str(raw_verdict)
        raw_findings = triage_result.get("findings")
        if isinstance(raw_findings, list):
            seen: set[str] = set()
            for finding in raw_findings:
                if not isinstance(finding, Mapping):
                    continue
                if finding.get("code") != "source_unknown":
                    continue
                source = finding.get("source")
                if isinstance(source, str) and source:
                    seen.add(source)
            unknown_sources = sorted(seen)

    incidents: list[Any] = []
    findings: list[Any] = []
    if store is not None:
        incidents = store.incidents(limit=incident_limit) or []
        findings = store.history(limit=finding_limit) or []

    severity_counts: dict[str, int] = {"critical": 0, "warning": 0, "info": 0}
    if isinstance(incidents, list):
        for incident in incidents:
            if not isinstance(incident, Mapping):
                continue
            severity = str(incident.get("severity") or "").strip().lower()
            if severity:
                severity_counts[severity] = severity_counts.get(severity, 0) + 1

    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "unknown_sources": unknown_sources,
        "verdict": verdict,
        "incidents": incidents,
        "findings": findings,
        "severity_counts": severity_counts,
    }


def _esc(value: Any) -> str:
    if value is None:
        return ""
    return html.escape(str(value), quote=True)


def _severity_span(value: Any) -> str:
    text = "" if value is None else str(value)
    normalized = text.strip().lower()
    css_key = normalized if normalized in _KNOWN_SEVERITIES else "unknown"
    return (
        f'<span class="severity severity-{css_key}">'
        f"{html.escape(text, quote=True)}</span>"
    )


def render_html(data: Any) -> str:
    """Render a standalone dashboard page. No scripts are emitted."""
    if not isinstance(data, Mapping):
        data = {}

    unknown_sources = data.get("unknown_sources") or []
    if not isinstance(unknown_sources, (list, tuple)):
        unknown_sources = []
    incidents = data.get("incidents") or []
    if not isinstance(incidents, (list, tuple)):
        incidents = []
    findings = data.get("findings") or []
    if not isinstance(findings, (list, tuple)):
        findings = []

    banner = ""
    banner_css = ""
    if unknown_sources:
        sources = ", ".join(_esc(source) for source in unknown_sources)
        banner = (
            '<div class="unknown-banner">UNKNOWN: source unavailable: '
            f"{sources}</div>"
        )
        banner_css = (
            ".unknown-banner { background: #b00020; color: #fff; "
            "padding: 1em; margin-bottom: 1em; font-weight: bold; }\n"
        )

    incident_rows = []
    for incident in incidents:
        if not isinstance(incident, Mapping):
            incident = {}
        incident_rows.append(
            "<tr>"
            f"<td>{_esc(incident.get('code'))}</td>"
            f"<td>{_severity_span(incident.get('severity'))}</td>"
            f"<td>{_esc(incident.get('count'))}</td>"
            f"<td>{_esc(incident.get('status'))}</td>"
            f"<td>{_esc(incident.get('last_seen'))}</td>"
            "</tr>"
        )
    if not incident_rows:
        incident_rows.append('<tr><td colspan="5">No incidents recorded</td></tr>')

    finding_rows = []
    for finding in findings:
        if not isinstance(finding, Mapping):
            finding = {}
        finding_rows.append(
            "<tr>"
            f"<td>{_esc(finding.get('code'))}</td>"
            f"<td>{_severity_span(finding.get('severity'))}</td>"
            f"<td>{_esc(finding.get('message'))}</td>"
            "</tr>"
        )
    if not finding_rows:
        finding_rows.append('<tr><td colspan="3">No recent findings</td></tr>')

    return (
        "<!DOCTYPE html>\n"
        '<html lang="en">\n'
        "<head>\n"
        '<meta charset="utf-8">\n'
        "<title>WATCHKEEP dashboard</title>\n"
        "<style>\n"
        "body { font-family: sans-serif; margin: 2em; background: #111; color: #eee; }\n"
        "table { border-collapse: collapse; margin-bottom: 2em; }\n"
        "th, td { border: 1px solid #555; padding: 0.4em 0.8em; text-align: left; }\n"
        f"{banner_css}"
        ".severity-critical { color: #ff5252; font-weight: bold; }\n"
        ".severity-warning { color: #ffb74d; font-weight: bold; }\n"
        ".severity-info { color: #64b5f6; }\n"
        ".severity-unknown { color: #ccc; }\n"
        "</style>\n"
        "</head>\n"
        "<body>\n"
        "<h1>WATCHKEEP dashboard</h1>\n"
        f"<p>Generated: {_esc(data.get('generated_at'))}</p>\n"
        f"<p>Verdict: {_esc(data.get('verdict'))}</p>\n"
        f"{banner}\n"
        "<h2>Incidents</h2>\n"
        "<table>\n"
        "<thead><tr><th>code</th><th>severity</th><th>count</th>"
        "<th>status</th><th>last_seen</th></tr></thead>\n"
        f"<tbody>{''.join(incident_rows)}</tbody>\n"
        "</table>\n"
        "<h2>Recent findings</h2>\n"
        "<table>\n"
        "<thead><tr><th>code</th><th>severity</th><th>message</th></tr></thead>\n"
        f"<tbody>{''.join(finding_rows)}</tbody>\n"
        "</table>\n"
        "</body>\n"
        "</html>\n"
    )


def make_handler(state_path: Any, token: str | None = None):
    """Return a request handler class bound to the given state path."""
    path_obj = Path(state_path)
    expected_token = token if token else None

    class DashboardHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            return

        def do_GET(self) -> None:
            path = urlsplit(self.path).path
            if path == "/healthz":
                self._send_json(200, {"status": "ok"})
                return
            if expected_token is not None and not self._authorized():
                self._send_json(401, {"error": "unauthorized"})
                return
            if path == "/":
                data = self._load_data()
                if data is None:
                    return
                self._send_html(200, render_html(data))
                return
            if path == "/api/incidents":
                data = self._load_data()
                if data is None:
                    return
                self._send_json(
                    200,
                    {
                        "incidents": data.get("incidents", []),
                        "findings": data.get("findings", []),
                    },
                )
                return
            self._send_json(404, {"error": "not found"})

        def _authorized(self) -> bool:
            header = self.headers.get("Authorization", "") or ""
            expected = f"Bearer {expected_token}"
            try:
                return hmac.compare_digest(header, expected)
            except TypeError:
                return hmac.compare_digest(
                    header.encode("utf-8", "ignore"),
                    expected.encode("utf-8"),
                )

        def _load_data(self) -> dict[str, Any] | None:
            try:
                if not path_obj.is_file():
                    raise FileNotFoundError("state path missing")
                store = StateStore(path_obj)
                try:
                    return dashboard_data(store, None)
                finally:
                    store.close()
            except Exception:
                self._send_json(500, {"error": "state unavailable"})
                return None

        def _send_json(self, status: int, payload: dict[str, Any]) -> None:
            body = json.dumps(payload).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _send_html(self, status: int, text: str) -> None:
            body = text.encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    return DashboardHandler


def serve(
    state_path: Any,
    host: str = "127.0.0.1",
    port: int = 8790,
    token: str | None = None,
) -> int:
    """Serve the dashboard until interrupted. Returns 0 on shutdown."""
    validate_bind(host, token)
    server = ThreadingHTTPServer((host, port), make_handler(state_path, token=token))
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        return 0
    finally:
        server.server_close()
    return 0
