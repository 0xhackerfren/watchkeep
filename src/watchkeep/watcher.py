"""Bounded polling and append-only local snapshots; no automatic infrastructure changes."""
from __future__ import annotations
import json
import os
from pathlib import Path
import stat
import time
from typing import Callable

from .mcp_server import make_broker
from .notifications import notification_targets_from_env, notify_findings, send_one
from .snapshot import capture
from .state_store import StateStore
from .triage import triage

MAX_LOG_BYTES = 16 * 1024 * 1024
MAX_LINE_BYTES = 96 * 1024


def _within_user_profile(path: Path) -> bool:
    """True only when path resolves inside the current user's profile directory.

    On Windows, default profile ACLs are per-user, so this is the checkable
    equivalent of the POSIX group/world-write prohibition. Files outside the
    profile are refused rather than trusted on unverifiable ACLs.
    """
    try:
        resolved = path.resolve(strict=False)
        home = Path.home().resolve()
    except OSError:
        return False
    return resolved != home and home in resolved.parents


def save_snapshot(path: Path, snapshot: dict) -> None:
    if not path.is_absolute():
        raise ValueError("Audit output path must be absolute")
    if not path.parent.is_dir() or path.parent.is_symlink() or path.is_symlink():
        raise ValueError("Refusing unsafe audit log path")
    line = (json.dumps(snapshot, sort_keys=True, ensure_ascii=True, separators=(",", ":")) + "\n").encode()
    if len(line) > MAX_LINE_BYTES:
        raise ValueError("Snapshot too large")
    if path.exists() and path.stat().st_size + len(line) > MAX_LOG_BYTES:
        rotated = path.with_name(path.name + ".1")
        if rotated.is_symlink():
            raise ValueError("Refusing symlink rotation")
        os.replace(path, rotated)
    flags = os.O_APPEND | os.O_CREAT | os.O_WRONLY
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    fd = os.open(path, flags, 0o600)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            raise ValueError("Audit log must be private regular file")
        if info.st_nlink > 1:
            raise ValueError("Refusing multi-linked audit log")
        if os.name == "nt":
            if not _within_user_profile(path):
                raise ValueError("Audit log must stay inside the user profile on Windows")
        elif info.st_mode & 0o077:
            raise ValueError("Audit log must be private regular file")
        with os.fdopen(fd, "ab", closefd=False) as stream:
            stream.write(line)
            stream.flush()
    finally:
        os.close(fd)


def collect_loop(*, mode: str, output: Path, interval: int = 300,
                 iterations: int = 0, sleep: Callable[[float], None] = time.sleep,
                 triage_enabled: bool = False, state_path: Path | None = None,
                 notify: bool = False, notify_targets: list[str] | None = None,
                 notify_min_severity: str = "warning",
                 notify_send: Callable[..., bool] | None = None) -> int:
    """Poll and save snapshots; optionally triage, record state and notify.

    Each iteration captures and saves a snapshot exactly as before. When
    triage_enabled, state_path or notify is set, the saved snapshot is also
    triaged: findings are recorded in the SQLite state store when state_path
    is given (opened once for the whole loop), and when notify is set only
    new findings (with a state store) or all findings (without one) are sent
    to the notify targets. A ValueError from triage for one cycle is caught:
    the snapshot is already saved, nothing is recorded or sent for that
    cycle, and the loop continues. Notification failures never crash the
    loop. With all new options at their defaults behavior is unchanged.
    """
    if mode not in ("fixture", "live"):
        raise ValueError("Invalid mode")
    if not isinstance(interval, int) or interval < 60:
        raise ValueError("Minimum polling interval is 60 seconds")
    if not isinstance(iterations, int) or iterations < 0:
        raise ValueError("Iterations must be nonnegative")
    broker = make_broker(mode)
    store = StateStore(Path(state_path)) if state_path is not None else None
    count = 0
    try:
        while iterations == 0 or count < iterations:
            snapshot = capture(broker, mode)
            save_snapshot(output, snapshot)
            count += 1
            if triage_enabled or store is not None or notify:
                try:
                    result = triage(snapshot)
                except ValueError:
                    result = None
                if result is not None:
                    findings = result.get("findings", [])
                    new_findings = findings
                    if store is not None:
                        new_findings = store.record(snapshot, result)["new_findings"]
                    if notify and new_findings:
                        try:
                            targets = (notify_targets if notify_targets is not None
                                       else notification_targets_from_env())
                            notify_findings(
                                new_findings, targets, notify_min_severity,
                                send=notify_send if notify_send is not None else send_one)
                        except Exception:
                            pass
            if iterations == 0 or count < iterations:
                sleep(interval)
    finally:
        if store is not None:
            store.close()
    return count
