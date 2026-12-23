"""Offline WATCHKEEP smoke verification using only the Python standard library.

Does not require the MCP SDK or a Proxmox host and never makes network calls.
The test suite has a separate optional MCP SDK smoke test when installed.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
env = os.environ.copy()
env["PYTHONPATH"] = str(ROOT / "src")
env["WATCHKEEP_MODE"] = "fixture"

def run(args: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, *args],
        cwd=ROOT, env=env, capture_output=True,
        text=True, check=False, timeout=60,
    )


def main() -> int:
    tests = run(["-m", "unittest", "discover", "-s", "tests", "-v"])
    sys.stdout.write(tests.stdout)
    sys.stderr.write(tests.stderr)
    if tests.returncode:
        return tests.returncode
    snapshot = run(["-m", "watchkeep.cli", "snapshot"])
    if snapshot.returncode:
        sys.stderr.write(snapshot.stderr)
        return snapshot.returncode
    result = json.loads(snapshot.stdout)
    assert result["simulation"] is True
    assert result["assessment"] == "not_assessed"
    assert result["read_only"] is True
    print("PASS: Offline unit tests and explicitly simulated snapshot")
    print("NOTE: Does not verify actual infrastructure, SDK installation, or live credentials")
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
