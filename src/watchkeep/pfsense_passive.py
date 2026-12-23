"""Read-only, bounded summary of local passive pfSense syslog file.

No pfSense API, shell, packet capture, firewall config, or remote access.
The file path is an operator setting, not an MCP tool argument.
"""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
import os
import time

MAX_TAIL_BYTES = 131_072
MAX_LINES = 1000


def summarize_filterlog(path: Path) -> dict[str, object]:
    stat = path.stat()
    with path.open("rb") as handle:
        start = max(0, stat.st_size - MAX_TAIL_BYTES)
        handle.seek(start)
        raw = handle.read(MAX_TAIL_BYTES)
    # Drop the partial first line if a bounded tail started in the middle.
    if start:
        raw = raw.partition(b"\n")[2]
    lines = raw.decode("utf-8", errors="replace").splitlines()[-MAX_LINES:]
    matched = [line for line in lines if "filterlog" in line.lower()]
    # Counts are diagnostic only. Syslog syntax varies; never equate this to
    # a reliable security state, nor pass raw potentially malicious lines to a model.
    blocked = sum(",block," in line.lower() for line in matched)
    allowed = sum(",pass," in line.lower() for line in matched)
    age_seconds = max(0, round(time.time() - stat.st_mtime))
    return {
        "source": "local_syslog_file",
        "events_sampled": len(matched),
        "blocked_sampled": blocked,
        "passed_sampled": allowed,
        "file_age_seconds": age_seconds,
        "file_last_modified_utc": datetime.fromtimestamp(stat.st_mtime, timezone.utc).isoformat(),
        "stale": age_seconds > 300,
        "note": "Sampled local log tail, not a complete incident count or live health check",
    }


def from_env() -> dict[str, object]:
    filename = os.environ.get("WATCHKEEP_PFSENSE_LOG_PATH", "")
    if not filename:
        raise ValueError("Operator must configure passive syslog file path")
    path = Path(filename)
    if not path.is_absolute():
        raise ValueError("Syslog path must be absolute")
    return summarize_filterlog(path)
