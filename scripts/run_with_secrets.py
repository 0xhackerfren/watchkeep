r"""Run a WATCHKEEP CLI command with secrets loaded from a gitignored env file.

The env file lives in the repository ``secrets/`` directory (gitignored) and
holds ``WATCHKEEP_*`` KEY=VALUE pairs. Values are loaded into this process
only; they are never printed. Only the number of loaded keys is reported.

Usage (PowerShell, from the repository root):

  .venv\Scripts\python.exe scripts\run_with_secrets.py ^
      --secrets C:\absolute\path\secrets\observer.env -- snapshot --live

  .venv\Scripts\python.exe scripts\run_with_secrets.py ^
      --secrets C:\absolute\path\secrets\observer.env -- agent run status --journal C:\absolute\agent.jsonl --live
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "src"))

from watchkeep.secrets_env import SecretEnvError, load_secrets  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    raw = list(sys.argv[1:] if argv is None else argv)
    if "--" not in raw:
        print("ERROR: a '--' separator followed by the command is required", file=sys.stderr)
        return 2
    split = raw.index("--")
    pre, command = raw[:split], raw[split + 1:]
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--secrets", required=True, help="Absolute path inside the repository secrets/ directory")
    args = parser.parse_args(pre)

    try:
        keys = load_secrets(Path(args.secrets), REPO_ROOT / "secrets")
    except SecretEnvError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    print(f"loaded secrets: {len(keys)} keys (names only): {', '.join(keys)}", file=sys.stderr)

    if not command:
        print("ERROR: no command after '--'", file=sys.stderr)
        return 2
    from watchkeep.cli import main as cli_main
    return cli_main(command)


if __name__ == "__main__":
    raise SystemExit(main())