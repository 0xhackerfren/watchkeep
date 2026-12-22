"""End-to-end stdio validation of the WATCHKEEP MCP server.

Spawns the same process an MCP client (e.g. Cursor) would launch, performs
the initialize handshake, verifies the read-only tool surface and calls
the fixture snapshot tool. Fixture mode only: no network calls, no secrets.
The expected surface is derived from the tool registry so it cannot drift.
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from watchkeep.tools import by_name  # noqa: E402

# Registry tools plus the four conversation tools defined inline in the
# MCP server (snapshot, triage, status_run, propose_change).
EXPECTED_TOOLS = set(by_name()) | {
    "watchkeep_snapshot",
    "watchkeep_triage",
    "watchkeep_status_run",
    "watchkeep_propose_change",
}


async def main() -> int:
    try:
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client
    except ImportError:
        print("SKIP: official MCP SDK v2 not installed (pip install -e '.[mcp]')")
        return 0

    env = os.environ.copy()
    env["WATCHKEEP_MODE"] = "fixture"
    env["PYTHONPATH"] = str(ROOT / "src")
    params = StdioServerParameters(
        command=sys.executable, args=["-m", "watchkeep.mcp_server"], env=env,
    )
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            init = await session.initialize()
            server = init.server_info
            tools = await session.list_tools()
            names = sorted(tool.name for tool in tools.tools)
            if set(names) != EXPECTED_TOOLS:
                print(f"FAIL: tool surface mismatch: {names}")
                return 1
            result = await session.call_tool("watchkeep_snapshot", {})
            payload = getattr(result, "structuredContent", None)
            if payload is None:
                payload = json.loads(result.content[0].text)
            if not payload.get("simulation") or not payload.get("read_only"):
                print("FAIL: fixture snapshot is not labeled simulation/read_only")
                return 1
            print(f"PASS: stdio server '{server.name}' v{server.version}")
            print(f"PASS: {len(names)} read-only tools, fixture snapshot verified")
            return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))