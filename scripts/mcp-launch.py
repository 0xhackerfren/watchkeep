"""Launch the Watchkeep MCP stdio server from a plugin install.

Used by the plugin mcp.json (command: python scripts/mcp-launch.py).
Inserts the plugin's src/ tree on sys.path so no pip install is
required for the fixture surface. Live modes still need operator
secrets in the process environment (see docs/PLUGIN.md); without
them every tool reports UNKNOWN, never fixture data.

Usage:
    python scripts/mcp-launch.py           # serve on stdio
    python scripts/mcp-launch.py --check   # print version + src path, exit 0
"""
from __future__ import annotations

import sys
from pathlib import Path

PLUGIN_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = PLUGIN_ROOT / "src"


def ensure_src_on_path() -> Path:
    text = str(SRC_DIR)
    if text not in sys.path:
        sys.path.insert(0, text)
    return SRC_DIR


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    ensure_src_on_path()
    if "--check" in args:
        import watchkeep

        print(f"watchkeep {watchkeep.__version__} src={SRC_DIR}")
        return 0
    from watchkeep.mcp_server import main as server_main

    server_main()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
