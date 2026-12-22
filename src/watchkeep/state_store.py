"""Local SQLite store for snapshots, findings and incidents.

Stdlib only, no network. All SQL is parameterized. The store file path must
be absolute and its parent directory must already exist; callers (the CLI)
are responsible for creating parent directories.

Incidents are keyed by (code, source). A finding is "new" when its incident
was created by this record call, and "escalated" when its open incident count
reaches exactly 3.
"""
from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Mapping

_SCHEMA = """
CREATE TABLE IF NOT EXISTS snapshots (
    id INTEGER PRIMARY KEY,
    created_at TEXT NOT NULL,
    mode TEXT NOT NULL DEFAULT '',
    verdict TEXT NOT NULL DEFAULT '',
    findings_count INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS findings (
    id INTEGER PRIMARY KEY,
    snapshot_id INTEGER NOT NULL REFERENCES snapshots(id),
    code TEXT NOT NULL,
    severity TEXT NOT NULL,
    source TEXT NOT NULL,
    message TEXT NOT NULL DEFAULT '',
    evidence_index INTEGER
);
CREATE INDEX IF NOT EXISTS idx_findings_snapshot ON findings(snapshot_id);
CREATE TABLE IF NOT EXISTS incidents (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL,
    source TEXT NOT NULL,
    severity TEXT NOT NULL,
    first_seen TEXT NOT NULL,
    last_seen TEXT NOT NULL,
    count INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'open',
    UNIQUE(code, source)
);
"""


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _timestamp(snapshot: Mapping[str, Any], triage_result: Mapping[str, Any]) -> str:
    for candidate in (snapshot.get("generated_at"), triage_result.get("generated_at")):
        if isinstance(candidate, str) and candidate.strip():
            return candidate
    return _now_iso()


def _valid_limit(limit: int) -> int:
    if not isinstance(limit, int) or isinstance(limit, bool) or limit < 0:
        raise ValueError("Limit must be a nonnegative integer")
    return limit


def _normalize_finding(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, Mapping):
        raw = {}
    index = raw.get("evidence_index")
    try:
        index = int(index) if index is not None else None
    except (TypeError, ValueError):
        index = None
    return {
        "code": str(raw.get("code") or ""),
        "severity": str(raw.get("severity") or "warning").lower(),
        "source": str(raw.get("source") or ""),
        "message": str(raw.get("message") or ""),
        "evidence_index": index,
    }


class StateStore:
    """SQLite-backed snapshot/finding/incident store at an absolute path."""

    def __init__(self, path: Path):
        path = Path(path)
        if not path.is_absolute():
            raise ValueError("State store path must be absolute")
        if not path.parent.is_dir():
            raise ValueError("State store parent directory must exist")
        self.path = path
        self._conn = sqlite3.connect(str(path))
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA foreign_keys=ON")
        self._conn.executescript(_SCHEMA)
        self._conn.commit()
        self._closed = False

    def record(self, snapshot: dict, triage_result: dict) -> dict[str, Any]:
        """Store one snapshot and its findings; upsert incidents per finding.

        Returns snapshot_id, new_findings (incidents created by this call),
        escalated_findings (open incidents whose count reached exactly 3),
        and total_findings (findings in this snapshot).
        """
        ts = _timestamp(snapshot, triage_result)
        findings = [_normalize_finding(f) for f in triage_result.get("findings", [])]
        new_findings: list[dict[str, Any]] = []
        escalated_findings: list[dict[str, Any]] = []
        with self._conn:
            cursor = self._conn.execute(
                "INSERT INTO snapshots (created_at, mode, verdict, findings_count) "
                "VALUES (?, ?, ?, ?)",
                (ts, str(snapshot.get("mode") or triage_result.get("mode") or ""),
                 str(triage_result.get("verdict") or ""), len(findings)))
            snapshot_id = cursor.lastrowid
            for finding in findings:
                self._conn.execute(
                    "INSERT INTO findings (snapshot_id, code, severity, source, message, "
                    "evidence_index) VALUES (?, ?, ?, ?, ?, ?)",
                    (snapshot_id, finding["code"], finding["severity"], finding["source"],
                     finding["message"], finding["evidence_index"]))
                row = self._conn.execute(
                    "SELECT id, count, status FROM incidents WHERE code = ? AND source = ?",
                    (finding["code"], finding["source"])).fetchone()
                if row is None:
                    self._conn.execute(
                        "INSERT INTO incidents (code, source, severity, first_seen, last_seen, "
                        "count, status) VALUES (?, ?, ?, ?, ?, 1, 'open')",
                        (finding["code"], finding["source"], finding["severity"], ts, ts))
                    new_findings.append(finding)
                else:
                    new_count = int(row["count"]) + 1
                    self._conn.execute(
                        "UPDATE incidents SET severity = ?, last_seen = ?, count = ?, "
                        "status = 'open' WHERE id = ?",
                        (finding["severity"], ts, new_count, row["id"]))
                    if new_count == 3:
                        escalated_findings.append(finding)
        return {"snapshot_id": snapshot_id, "new_findings": new_findings,
                "escalated_findings": escalated_findings, "total_findings": len(findings)}

    def incidents(self, status: str | None = "open", limit: int = 100) -> list[dict[str, Any]]:
        _valid_limit(limit)
        if status is None:
            rows = self._conn.execute(
                "SELECT id, code, source, severity, first_seen, last_seen, count, status "
                "FROM incidents ORDER BY last_seen DESC, id DESC LIMIT ?",
                (limit,)).fetchall()
        else:
            rows = self._conn.execute(
                "SELECT id, code, source, severity, first_seen, last_seen, count, status "
                "FROM incidents WHERE status = ? ORDER BY last_seen DESC, id DESC LIMIT ?",
                (status, limit)).fetchall()
        return [dict(row) for row in rows]

    def history(self, limit: int = 20) -> list[dict[str, Any]]:
        _valid_limit(limit)
        rows = self._conn.execute(
            "SELECT f.id, f.snapshot_id, f.code, f.severity, f.source, f.message, "
            "f.evidence_index, s.created_at FROM findings f "
            "JOIN snapshots s ON s.id = f.snapshot_id "
            "ORDER BY f.id DESC LIMIT ?", (limit,)).fetchall()
        return [dict(row) for row in rows]

    def prune(self, max_age_days: int = 90) -> dict[str, int]:
        """Delete old findings/snapshots and old non-open incidents.

        Open incidents are never pruned. Returns deleted row counts keyed by
        findings, snapshots and incidents.
        """
        if not isinstance(max_age_days, int) or max_age_days < 0:
            raise ValueError("max_age_days must be a nonnegative integer")
        cutoff = (datetime.now(timezone.utc) - timedelta(days=max_age_days)).isoformat()
        with self._conn:
            cursor = self._conn.execute(
                "DELETE FROM findings WHERE snapshot_id IN "
                "(SELECT id FROM snapshots WHERE created_at < ?)", (cutoff,))
            findings_deleted = cursor.rowcount
            cursor = self._conn.execute(
                "DELETE FROM snapshots WHERE created_at < ?", (cutoff,))
            snapshots_deleted = cursor.rowcount
            cursor = self._conn.execute(
                "DELETE FROM incidents WHERE status <> 'open' AND last_seen < ?",
                (cutoff,))
            incidents_deleted = cursor.rowcount
        return {"findings": max(findings_deleted, 0),
                "snapshots": max(snapshots_deleted, 0),
                "incidents": max(incidents_deleted, 0)}

    def close(self) -> None:
        if not self._closed:
            self._conn.close()
            self._closed = True

    def __enter__(self) -> "StateStore":
        return self

    def __exit__(self, *exc: object) -> bool:
        self.close()
        return False
