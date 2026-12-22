"""Deterministic markdown digest from triage results and the state store.

Stdlib only, no network, no side effects except writing the digest file
when :func:`write_digest` is called. Interpolated values are flattened
to a single line so untrusted text cannot inject extra markdown lines.
UNKNOWN is never reported as healthy.
"""
from __future__ import annotations

import os
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Mapping

SEVERITIES: tuple[str, ...] = ("critical", "warning", "info")

_MAX_INCIDENTS = 20
_MAX_FINDINGS = 20


def _one_line(value: Any, limit: int = 200) -> str:
    """Return ``value`` as a single flattened line, truncated to ``limit``.

    CR and LF become spaces, runs of whitespace collapse to one space,
    and the result is stripped. Text over ``limit`` is cut so the total
    length stays within ``limit`` and ends with ``"..."``.
    """
    if not isinstance(limit, int) or isinstance(limit, bool) or limit < 0:
        raise ValueError("Limit must be a nonnegative integer")
    text = str(value).replace("\r", " ").replace("\n", " ")
    text = " ".join(text.split())
    if len(text) <= limit:
        return text
    if limit < 3:
        return text[:limit]
    return text[:limit - 3] + "..."


def _digest_date(now: Any) -> str:
    if now is None:
        return datetime.now(timezone.utc).date().isoformat()
    if isinstance(now, datetime):
        moment = now
        if moment.tzinfo is not None:
            moment = moment.astimezone(timezone.utc)
        return moment.date().isoformat()
    if isinstance(now, date):
        return now.isoformat()
    if isinstance(now, str):
        text = now.strip()
        try:
            moment = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError:
            prefix = text[:10]
            if prefix and all(ch.isdigit() or ch == "-" for ch in prefix):
                return prefix
            return datetime.now(timezone.utc).date().isoformat()
        if moment.tzinfo is not None:
            moment = moment.astimezone(timezone.utc)
        return moment.date().isoformat()
    if hasattr(now, "isoformat"):
        return _one_line(now.isoformat())[:10]
    return datetime.now(timezone.utc).date().isoformat()


def _mapping_list(value: Any) -> list[Mapping[str, Any]]:
    if value is None:
        return []
    rows = list(value)
    return [row for row in rows if isinstance(row, Mapping)]


def _count_text(value: Any) -> str:
    try:
        return str(int(value))
    except (TypeError, ValueError):
        return _one_line(value)


def _status_lines(triage_result: Any) -> list[str]:
    if triage_result is None:
        return ["No triage available: status UNKNOWN (not assessed)."]
    findings: list[Mapping[str, Any]] = []
    verdict: Any = None
    if isinstance(triage_result, Mapping):
        findings = _mapping_list(triage_result.get("findings"))
        verdict = triage_result.get("verdict")
        if not verdict:
            verdict = triage_result.get("status")
    lines: list[str] = []
    unknown_sources: list[str] = []
    seen: set[str] = set()
    has_unknown = False
    for finding in findings:
        if str(finding.get("code") or "") != "source_unknown":
            continue
        has_unknown = True
        source = _one_line(finding.get("source") or "")
        if not source:
            source = "unknown"
        if source not in seen:
            seen.add(source)
            unknown_sources.append(source)
    if has_unknown:
        lines.append("### UNKNOWN sources")
        for source in unknown_sources:
            lines.append(f"- {source}")
    elif findings:
        lines.append("No unknown sources in the latest triage.")
    verdict_text = _one_line(verdict or "unknown") or "unknown"
    lines.append(f"Verdict: {verdict_text}")
    return lines


def _incident_lines(store: Any) -> list[str]:
    if store is None:
        return ["No state store read: incident history UNKNOWN."]
    incidents = _mapping_list(store.incidents())
    counts = {severity: 0 for severity in SEVERITIES}
    for incident in incidents:
        severity_key = _one_line(incident.get("severity") or "").lower()
        if severity_key in counts:
            counts[severity_key] += 1
    lines = [f"- {severity}: {counts[severity]}" for severity in SEVERITIES]
    if not incidents:
        lines.append("No open incidents recorded.")
        return lines
    for incident in incidents[:_MAX_INCIDENTS]:
        severity = _one_line(incident.get("severity") or "")
        code = _one_line(incident.get("code") or "")
        count = _count_text(incident.get("count"))
        last_seen = _one_line(incident.get("last_seen") or "")
        lines.append(f"- [{severity}] {code} (x{count}, last seen {last_seen})")
    return lines


def _finding_lines(store: Any) -> list[str]:
    if store is None:
        return ["UNKNOWN: no store."]
    findings = _mapping_list(store.history())
    if not findings:
        return ["No findings recorded."]
    lines = []
    for finding in findings[:_MAX_FINDINGS]:
        severity = _one_line(finding.get("severity") or "")
        code = _one_line(finding.get("code") or "")
        message = _one_line(finding.get("message") or "")
        source = _one_line(finding.get("source") or "")
        lines.append(f"- [{severity}] {code}: {message} ({source})")
    return lines


def build_digest(store: Any = None, triage_result: Any = None, *,
                 now: Any = None) -> str:
    """Build a deterministic markdown digest from the given inputs.

    ``store`` is duck-typed like :class:`watchkeep.state_store.StateStore`
    (``incidents()`` and ``history()``). ``triage_result`` is a mapping
    like the output of :func:`watchkeep.triage.triage`. ``now`` may be a
    datetime, a date, or an ISO string; when omitted the current UTC
    date is used.
    """
    lines: list[str] = [
        f"# WATCHKEEP digest - {_digest_date(now)}",
        "",
        "## Status",
    ]
    lines.extend(_status_lines(triage_result))
    lines.append("")
    lines.append("## Open incidents")
    lines.extend(_incident_lines(store))
    lines.append("")
    lines.append("## Recent findings")
    lines.extend(_finding_lines(store))
    lines.append("")
    lines.append("## Next steps")
    lines.append("- Investigate UNKNOWN sources first.")
    lines.append("- Review critical incidents.")
    lines.append("- Confirm latest backup restore evidence.")
    return "\n".join(lines) + "\n"


def write_digest(path: Path | str, text: str) -> None:
    """Write ``text`` as UTF-8 to an absolute ``path``, truncating it.

    Refuses relative paths and symlink files. Parent directories are
    created as needed. The file is opened with ``0o600`` permissions
    and ``O_NOFOLLOW`` where the platform provides it.
    """
    if not isinstance(text, str):
        raise TypeError("Digest text must be str")
    dest = Path(path)
    if not dest.is_absolute():
        raise ValueError("Digest path must be absolute")
    if dest.is_symlink():
        raise ValueError("Refusing symlink digest path")
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.is_symlink():
        raise ValueError("Refusing symlink digest path")
    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC
    flags |= getattr(os, "O_BINARY", 0)
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    fd = os.open(dest, flags, 0o600)
    try:
        with os.fdopen(fd, "wb", closefd=False) as stream:
            stream.write(text.encode("utf-8"))
            stream.flush()
    finally:
        os.close(fd)
