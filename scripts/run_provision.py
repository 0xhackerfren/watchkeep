"""Run one provisioning change through change_control with the creation-only executor.

Executor-process entry point; never exposed via MCP. In supervised mode the
operator's typed plan hash must be passed as --approved-plan-hash; in trusted
mode (WATCHKEEP_AUTONOMY=trusted) service-tier creations apply automatically.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "src"))

from watchkeep import policy  # noqa: E402
from watchkeep.change_control import Change, execute  # noqa: E402
from watchkeep.executor.proxmox_provision import ProxmoxProvisionExecutor  # noqa: E402
from watchkeep.secrets_env import SecretEnvError, load_secrets  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Execute one provisioning recipe via change control")
    parser.add_argument("--change-file", required=True, help="JSON file: change_id, target, action, diff")
    parser.add_argument("--secrets", required=True, help="Absolute path inside the repository secrets/ directory")
    parser.add_argument("--journal", required=True, help="Absolute path to a private audit journal")
    parser.add_argument("--approved-plan-hash", default=None,
                        help="Operator-typed plan hash (supervised mode only)")
    args = parser.parse_args(argv)

    try:
        load_secrets(Path(args.secrets), REPO_ROOT / "secrets", prefixes=("WATCHKEEP_", "TF_VAR_"))
    except SecretEnvError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2

    spec = json.loads(Path(args.change_file).read_text(encoding="utf-8"))
    change = Change(spec["change_id"], spec["target"], spec["action"], spec["diff"])

    if policy.approval_required(change.target):
        if not args.approved_plan_hash:
            print(json.dumps({"refused": "approval_required", "plan_hash": change.plan_hash(),
                              "hint": "operator types this hash in chat or terminal"}, indent=2))
            return 4
        approved = args.approved_plan_hash.strip().lower()
        if approved != change.plan_hash():
            print("Refused: typed hash does not match the change. Nothing was applied.")
            return 4

    journal = Path(args.journal)
    if not journal.is_absolute():
        print("ERROR: --journal must be absolute", file=sys.stderr)
        return 2
    try:
        backend = ProxmoxProvisionExecutor.from_env()
    except Exception as exc:
        print(f"ERROR: executor configuration refused: {type(exc).__name__}", file=sys.stderr)
        return 2
    try:
        result = execute(change, backend, journal,
                         approved_plan_hash=None if not policy.approval_required(change.target)
                         else args.approved_plan_hash)
    except Exception as exc:
        print(f"ERROR: {type(exc).__name__}", file=sys.stderr)
        return 1
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())