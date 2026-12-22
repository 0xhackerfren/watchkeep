"""Bounded polling and append-only local snapshots; no automatic infrastructure changes."""
from __future__ import annotations
import json
import os
from pathlib import Path
import stat
import time
from typing import Callable

from .mcp_server import make_broker
from .snapshot import capture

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
                 iterations: int = 0, sleep: Callable[[float], None] = time.sleep) -> int:
    if mode not in ("fixture", "live"):
        raise ValueError("Invalid mode")
    if not isinstance(interval, int) or interval < 60:
        raise ValueError("Minimum polling interval is 60 seconds")
    if not isinstance(iterations, int) or iterations < 0:
        raise ValueError("Iterations must be nonnegative")
    broker = make_broker(mode)
    count = 0
    while iterations == 0 or count < iterations:
        save_snapshot(output, capture(broker, mode))
        count += 1
        if iterations == 0 or count < iterations:
            sleep(interval)
    return count
