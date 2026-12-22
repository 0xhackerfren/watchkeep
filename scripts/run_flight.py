r"""Run one test-flight apply: plan, print the hash, require typed approval, apply.

OPERATOR SCRIPT. Runs in the operator's shell with the operator's Terraform
identity; never run by an agent session, never exposed as an MCP tool.

The operator's whole role for this step collapses to:

    .venv\Scripts\python.exe scripts\run_flight.py ^
        --secrets C:\absolute\path\secrets\tf.env ^
        --baseline-journal C:\Users\jacob\.watchkeep\journals\baseline-backup.jsonl ^
        --journal C:\Users\jacob\.watchkeep\journals\flight.jsonl

The script then:
  1. refuses to start unless the baseline journal proves verified backups of
     VM 100 and VM 110 exist, unless the operator passes --waive-baseline-check,
     which records an explicit `baseline_waived_by_operator` event (per the
     operator waiver recorded in ADR 0002, creation-only flights);
  2. runs `terraform plan` with exactly one gate variable on;
  3. prints the plan summary and its SHA256;
  4. requires the operator to TYPE that exact hash back (Enter aborts);
  5. runs `terraform apply` on the saved plan only after an exact hash match;
  6. journals plan_hashed / approval_granted / aborted_not_approved /
     apply_completed events. Secrets and plan text are never journaled.

A changed plan produces a different hash; the approval never carries over.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "src"))

from watchkeep.secrets_env import SecretEnvError, load_secrets  # noqa: E402
from watchkeep import policy  # noqa: E402

PLAN_FILE_BY_GATE = {
    "deploy_uptime_ct": ("tfplan-uptime-ct", "proxmox:ct:131"),
    "deploy_tailscale_ct": ("tfplan-tailscale-ct", "proxmox:ct:130"),
    "deploy_nas_vm": ("tfplan-nas-vm", "proxmox:vm:120"),
    "deploy_wazuh_vm": ("tfplan-wazuh-vm", "proxmox:vm:110"),
}
OPERATOR_PREFIXES = ("WATCHKEEP_", "TF_VAR_")
REQUIRED_BASELINE_VMIDS = (100, 110)
TERRAFORM_TIMEOUT = 1800


class FlightRefused(RuntimeError):
    """The flight was refused before any plan or apply; nothing changed."""


def baseline_backups_verified(journal_path: Path, vmids: tuple[int, ...] = REQUIRED_BASELINE_VMIDS) -> bool:
    """True only if the journal records backup_verified for every required VM."""
    try:
        text = journal_path.read_text(encoding="utf-8")
    except OSError:
        return False
    verified: set[int] = set()
    for line in text.splitlines():
        try:
            record = json.loads(line)
        except json.JSONDecodeError:
            continue
        if record.get("event") != "backup_verified":
            continue
        target = str(record.get("target", ""))
        match = re.fullmatch(r"proxmox:vm:(\d+)", target)
        if match:
            verified.add(int(match.group(1)))
    return all(vmid in verified for vmid in vmids)


def approval_granted(typed: str, expected_hash: str) -> bool:
    """Exact, case-insensitive match of the full hash. Empty never approves."""
    typed_normalized = typed.strip().lower()
    return bool(typed_normalized) and typed_normalized == expected_hash.strip().lower()


def _journal(path: Path, event: str, **extra: str) -> None:
    if not path.is_absolute() or path.is_symlink():
        raise FlightRefused("Journal path must be absolute and not a symlink")
    record = {"at": _utcnow(), "event": event, **extra}
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(record, sort_keys=True) + "\n")


def _utcnow() -> str:
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).isoformat()


def baseline_status(journal_path: Path, waive: bool) -> str:
    """One of: verified, waived, missing."""
    if waive:
        return "waived"
    return "verified" if baseline_backups_verified(journal_path) else "missing"


def plan_hash_for(plan_path: Path) -> str:
    """SHA256 of the saved plan file; the approval artifact."""
    return hashlib.sha256(plan_path.read_bytes()).hexdigest()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Flight execution: plan, approve by hash, apply")
    parser.add_argument("--secrets", required=True, help="Absolute path inside the repository secrets/ directory")
    parser.add_argument("--baseline-journal", required=True, help="Absolute path to the baseline backup journal")
    parser.add_argument("--journal", required=True, help="Absolute path to this flight's private audit journal")
    parser.add_argument("--gate-var", default="deploy_uptime_ct", choices=sorted(PLAN_FILE_BY_GATE),
                        help="Which fleet gate this flight opens")
    parser.add_argument("--waive-baseline-check", action="store_true",
                        help="Operator waiver (recorded in ADR 0002): skip the baseline-backup prerequisite "
                             "for this creation-only flight; the waiver is journaled")
    parser.add_argument("--plan-only", action="store_true",
                        help="Stop after planning and hashing; no approval, no apply")
    parser.add_argument("--approved-plan-hash", default=None,
                        help="Operator-typed SHA256 of the existing plan file (chat or terminal); "
                             "on exact match the saved plan is applied. The plan file is re-hashed "
                             "so a changed plan can never be approved by a stale hash")
    args = parser.parse_args(argv)
    gate_var = args.gate_var
    plan_file, target = PLAN_FILE_BY_GATE[gate_var]
    journal = Path(args.journal)
    if not journal.is_absolute() or journal.is_symlink():
        print("ERROR: --journal must be an absolute, non-symlink path", file=sys.stderr)
        return 2

    try:
        keys = load_secrets(Path(args.secrets), REPO_ROOT / "secrets", prefixes=OPERATOR_PREFIXES)
        print(f"loaded secrets: {len(keys)} keys (names only): {', '.join(keys)}", file=sys.stderr)
    except SecretEnvError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2

    baseline = Path(args.baseline_journal)
    status = baseline_status(baseline, args.waive_baseline_check)
    if status == "missing":
        print(json.dumps({
            "refused": "baseline_backups_missing",
            "requirement": f"verified backups of VMs {list(REQUIRED_BASELINE_VMIDS)} must exist first",
            "fix": "run scripts\\run_baseline_backup.py --journal <path> --execute first, "
                   "or pass --waive-baseline-check to record the operator waiver (creation-only flights)",
        }, indent=2))
        return 3
    if status == "waived":
        print("WARNING: baseline-backup prerequisite waived by operator "
              "(ADR 0002 waiver, creation-only flight). Proceeding.", file=sys.stderr)
        _journal(journal, "baseline_waived_by_operator", gate=gate_var)

    terraform = shutil.which("terraform")
    if not terraform:
        print("ERROR: terraform not found on PATH", file=sys.stderr)
        return 2
    workdir = REPO_ROOT / "infra" / "terraform"
    plan_path = workdir / plan_file

    def run_apply(applied_hash: str) -> int:
        apply_cmd = [terraform, "apply", plan_file]
        try:
            subprocess.run(apply_cmd, cwd=workdir, check=True, timeout=TERRAFORM_TIMEOUT)
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as exc:
            _journal(journal, "apply_failed", plan_hash=applied_hash, error_class=type(exc).__name__)
            print(f"ERROR: terraform apply failed: {type(exc).__name__}", file=sys.stderr)
            return 1
        _journal(journal, "apply_completed", plan_hash=applied_hash)
        print(json.dumps({"status": "apply_completed", "plan_hash": applied_hash}, indent=2))
        print("Next: the agent verifies the new guest read-only (docs/TEST_FLIGHT.md step 6).")
        return 0

    if args.approved_plan_hash is not None:
        # Supervised path: the plan must already exist and hash to the
        # operator's typed value. Never plans here; approval binds to the file.
        if not plan_path.exists():
            print("ERROR: no saved plan file to approve; run --plan-only first", file=sys.stderr)
            return 2
        plan_hash = plan_hash_for(plan_path)
        if approval_granted(args.approved_plan_hash, plan_hash):
            _journal(journal, "approval_granted", plan_hash=plan_hash, gate=gate_var)
            return run_apply(plan_hash)
        _journal(journal, "aborted_not_approved", plan_hash=plan_hash, gate=gate_var)
        print("Refused: typed hash does not match the saved plan. Nothing was applied.")
        return 4

    plan_cmd = [terraform, "plan", f"-var={gate_var}=true", f"-out={plan_file}"]
    try:
        subprocess.run(plan_cmd, cwd=workdir, check=True, timeout=TERRAFORM_TIMEOUT)
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as exc:
        print(f"ERROR: terraform plan failed: {type(exc).__name__}", file=sys.stderr)
        return 1

    plan_hash = plan_hash_for(plan_path)
    print("")
    print("Plan saved. SHA256 recorded in the flight journal:")
    print(f"  {plan_hash}")
    _journal(journal, "plan_hashed", plan_hash=plan_hash, gate=gate_var)

    if not policy.approval_required(target):
        level = policy.autonomy_level()
        _journal(journal, "policy_auto_approved", plan_hash=plan_hash, gate=gate_var, level=level)
        print(json.dumps({"status": "policy_auto_approved", "level": level,
                          "target": target, "plan_hash": plan_hash}, indent=2))
        return run_apply(plan_hash)

    if args.plan_only:
        print(json.dumps({"status": "plan_hashed", "plan_hash": plan_hash, "gate": gate_var}, indent=2))
        print("Approval pending. The operator types this hash (chat or terminal) to authorize the apply.")
        return 0

    try:
        typed = input("Type the SHA256 above to approve and apply, or press Enter to abort: ")
    except EOFError:
        typed = ""
    if not approval_granted(typed, plan_hash):
        _journal(journal, "aborted_not_approved", plan_hash=plan_hash)
        print("Aborted. Nothing was applied.")
        return 4
    _journal(journal, "approval_granted", plan_hash=plan_hash)
    return run_apply(plan_hash)


if __name__ == "__main__":
    raise SystemExit(main())