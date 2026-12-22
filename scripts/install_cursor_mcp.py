"""Write this checkout's local Cursor MCP configuration (.cursor/mcp.json).

Idempotent and secret-free. The file is gitignored because it contains absolute
local paths. Credentials are never written here: they stay in secrets/*.env or
the operator's secret store, and fixture mode is the default.

Run from anywhere:  python scripts/install_cursor_mcp.py
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main() -> int:
    venv_python = ROOT / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    if not venv_python.exists():
        print("Create the venv first: python -m venv .venv; .venv\\Scripts\\python.exe -m pip install -e \".[mcp]\"",
              file=sys.stderr)
        return 1
    config = {
        "mcpServers": {
            "watchkeep-agent": {
                "command": str(venv_python),
                "args": ["-m", "watchkeep.mcp_server"],
                "env": {
                    "WATCHKEEP_MODE": "fixture",
                    "PYTHONPATH": str(ROOT / "src"),
                    "WATCHKEEP_JOURNAL": str(Path.home() / ".watchkeep" / "journals" / "mcp.jsonl"),
                },
            }
        }
    }
    target = ROOT / ".cursor" / "mcp.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(config, indent=2) + "\n", encoding="utf-8")
    print(f"wrote {target} (fixture mode; reload the MCP server in Cursor)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
