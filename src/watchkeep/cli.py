"""Local WATCHKEEP snapshot CLI.

Fixture mode is default even if a host has WATCHKEEP_MODE=live exported.
Explicit --live is required for a manual one-shot live observation.
"""
from __future__ import annotations

import argparse
import getpass
import json
import os
import sys
from typing import Any
from .agent import (
    AgentRun, DEFAULT_MAX_TOOL_CALLS, SKILLS, Proposal, normalize_diff, record_proposal,
)
from .dashboard import dashboard_data, render_html
from .dashboard import serve as serve_dashboard
from .digest import build_digest, write_digest
from .fleet_manifest import load_manifest, plan_to_changes, reconcile_plan
from .init_wizard import collect_config, write_observer_env
from .mcp_server import make_broker
from .notifications import (
    notification_min_severity_from_env, notification_targets_from_env,
)
from .site_config import protected_vmids
from .state_store import StateStore
from .snapshot import capture
from .triage import triage
from pathlib import Path
from .watcher import collect_loop
from .connection import check_source

REPO_ROOT = Path(__file__).resolve().parents[2]


def _default_manifest_path() -> str:
    return os.environ.get("WATCHKEEP_FLEET_MANIFEST") or str(REPO_ROOT / "fleet.yaml")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="WATCHKEEP operator diagnostics")
    subs = parser.add_subparsers(dest="command", required=True)
    doctor = subs.add_parser("doctor", help="Show configuration readiness; no network unless --live")
    doctor.add_argument("--live", action="store_true",
                        help="Also run bounded connection checks for each configured source")
    demo = subs.add_parser("demo", help="Print the labeled fixture demo triage (no network, no secrets)")
    connect = subs.add_parser("connect", help="Test one configured read-only API")
    connect.add_argument("source", choices=["pfsense", "proxmox", "wazuh"])
    snapshot = subs.add_parser("snapshot", help="Output bounded read-only JSON")
    snapshot.add_argument(
        "--live", action="store_true",
        help="Explicitly use configured read-only APIs (never writes)",
    )
    report = subs.add_parser("report", help="Explain deterministic evidence findings")
    report.add_argument("--live", action="store_true", help="Explicit opt-in to read-only APIs")
    watch = subs.add_parser("watch", help="Periodic read-only snapshot to private JSONL")
    watch.add_argument("--live", action="store_true", help="Explicitly enable configured read APIs")
    watch.add_argument("--interval", type=int, default=300)
    watch.add_argument("--iterations", type=int, default=0, help="0 means run until supervisor stops process")
    watch.add_argument("--output", required=True, help="Absolute path to protected JSONL file")
    watch.add_argument("--state", default=None, help="Absolute path to SQLite state store file")
    watch.add_argument("--notify", action="store_true",
                       help="Notify on new findings via WATCHKEEP_NOTIFY_WEBHOOKS")
    watch.add_argument("--notify-min-severity", default="warning",
                       choices=["info", "warning", "critical"],
                       help="Minimum finding severity that triggers a notification")
    history = subs.add_parser("history", help="Show recent incidents and findings from the state store")
    history.add_argument("--state", required=True, help="Absolute path to SQLite state store file")
    history.add_argument("--limit", type=int, default=20, help="Maximum findings to show")
    dashboard = subs.add_parser("dashboard", help="Serve the read-only status dashboard, or render it to a file")
    dashboard.add_argument("--state", required=True, help="Absolute path to SQLite state store file")
    dashboard.add_argument("--host", default="127.0.0.1", help="Bind host (loopback unless WATCHKEEP_DASHBOARD_TOKEN is set)")
    dashboard.add_argument("--port", type=int, default=8790, help="Bind port")
    dashboard.add_argument("--render-out", default=None,
                           help="Write a standalone HTML snapshot to this absolute path instead of serving")
    init = subs.add_parser("init", help="Interactive first-run wizard: writes secrets/observer.env (values never printed)")
    init.add_argument("--secrets-dir", default=None,
                      help="Absolute secrets directory (default: repo secrets/)")
    digest = subs.add_parser("digest", help="Write a Markdown digest report from the state store")
    digest.add_argument("--state", default=None, help="Absolute path to SQLite state store file")
    digest.add_argument("--out", required=True, help="Absolute path to write the Markdown digest")
    digest.add_argument("--live", action="store_true", help="Include a fresh live triage in the digest")
    agent = subs.add_parser("agent", help="Deterministic read-only agent harness")
    agent_subs = agent.add_subparsers(dest="agent_command", required=True)
    agent_run = agent_subs.add_parser("run", help="Run a named read-only skill and print its report")
    agent_run.add_argument("skill", choices=sorted(SKILLS))
    agent_run.add_argument("--live", action="store_true", help="Explicitly enable configured read APIs")
    agent_run.add_argument("--journal", required=True, help="Absolute path to a private audit journal")
    agent_run.add_argument("--max-tool-calls", type=int, default=DEFAULT_MAX_TOOL_CALLS)
    agent_propose = agent_subs.add_parser(
        "propose", help="Record a proposed change with its tier and plan hash; never executes anything")
    agent_propose.add_argument("--finding-code", required=True, help="Short stable code linking the proposal to its finding")
    agent_propose.add_argument("--target", required=True, help="Change target, e.g. proxmox:ct:131; unknown classes fail closed to protected")
    agent_propose.add_argument("--action", required=True, help="One of create, configure, update, backup")
    agent_propose.add_argument("--diff-file", required=True,
                               help="UTF-8 file holding the exact change text; CRLF is normalized to LF so the plan hash is stable")
    agent_propose.add_argument("--journal", required=True, help="Absolute path to a private audit journal")
    fleet = subs.add_parser("fleet", help="Fleet manifest operations (read-only planning)")
    fleet_subs = fleet.add_subparsers(dest="fleet_command", required=True)
    fleet_plan = fleet_subs.add_parser(
        "plan", help="Reconcile a manifest against inventory; print the plan and optionally write executor change files")
    fleet_plan.add_argument("--manifest", default=None,
                            help="Fleet manifest path (default: $WATCHKEEP_FLEET_MANIFEST or the repo fleet.yaml)")
    fleet_plan.add_argument("--live", action="store_true",
                            help="Read live inventory through configured read-only APIs")
    fleet_plan.add_argument("--out-dir", default=None,
                            help="Directory to write executor change JSON files into (run_provision.py format)")
    args = parser.parse_args(argv)

    if args.command == "agent" and args.agent_command == "propose":
        finding_code = args.finding_code.strip()
        target = args.target.strip()
        action = args.action.strip()
        if not finding_code or not target or not action:
            print(json.dumps({"error": "finding-code, target and action must be non-empty"}),
                  file=sys.stderr)
            return 2
        try:
            diff_text = normalize_diff(Path(args.diff_file).read_text(encoding="utf-8"))
        except OSError as exc:
            print(json.dumps({"error": f"diff file unreadable: {type(exc).__name__}"}),
                  file=sys.stderr)
            return 2
        except ValueError as exc:
            print(json.dumps({"error": str(exc)}), file=sys.stderr)
            return 2
        journal = Path(args.journal)
        if not journal.is_absolute():
            print(json.dumps({"error": "--journal must be an absolute path"}), file=sys.stderr)
            return 2
        proposal = Proposal(finding_code=finding_code, target=target, action=action, diff=diff_text)
        record = record_proposal(proposal, journal)
        print(json.dumps(record, indent=2, sort_keys=True, ensure_ascii=True))
        return 0

    if args.command == "agent":
        mode = "live" if args.live else "fixture"
        run = AgentRun(make_broker(mode), args.skill, Path(args.journal),
                       mode=mode, max_tool_calls=args.max_tool_calls)
        print(json.dumps(run.run(), indent=2, sort_keys=True, ensure_ascii=True))
        return 0

    if args.command == "fleet":
        mode = "live" if args.live else "fixture"
        broker = make_broker(mode)
        inventory = broker.observe("proxmox.guest_inventory")
        guests = inventory.data.get("guests", []) if inventory.status == "ok" else []
        manifest_path = args.manifest or _default_manifest_path()
        try:
            manifest = load_manifest(manifest_path)
        except (OSError, ValueError) as exc:
            print(json.dumps({"error": f"manifest unreadable or invalid: {type(exc).__name__}",
                              "hint": str(exc)[:120]}), file=sys.stderr)
            return 2
        plan = reconcile_plan(manifest, guests)
        result = plan_to_changes(plan, manifest)
        payload = {"mode": mode, "simulation": mode == "fixture",
                   "inventory_status": inventory.status,
                   "manifest": str(manifest_path),
                   "plan": plan, "changes": result["changes"],
                   "warnings": result["warnings"]}
        if args.out_dir:
            out_dir = Path(args.out_dir)
            out_dir.mkdir(parents=True, exist_ok=True)
            for change in result["changes"]:
                path = out_dir / f"{change['change_id']}.json"
                path.write_text(json.dumps(change, indent=2, sort_keys=True),
                                encoding="utf-8")
            payload["changes_written_to"] = str(out_dir)
        print(json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=True))
        return 0

    if args.command == "connect":
        output = check_source(args.source)
        print(json.dumps(output, indent=2, sort_keys=True, ensure_ascii=True))
        return 0 if output["status"] == "ok" else 1

    if args.command == "history":
        state_path = Path(args.state)
        if not state_path.is_absolute():
            print(json.dumps({"error": "--state must be an absolute path"}), file=sys.stderr)
            return 2
        if args.limit < 0:
            print(json.dumps({"error": "--limit must be nonnegative"}), file=sys.stderr)
            return 2
        if not state_path.is_file():
            print(json.dumps({"error": "state store not found"}), file=sys.stderr)
            return 2
        try:
            with StateStore(state_path) as store:
                output = {"incidents": store.incidents(), "findings": store.history(limit=args.limit)}
        except (OSError, ValueError) as exc:
            print(json.dumps({"error": f"state store unreadable: {type(exc).__name__}"}),
                  file=sys.stderr)
            return 2
        print(json.dumps(output, indent=2, sort_keys=True, ensure_ascii=True))
        return 0

    if args.command == "init":
        secrets_dir = Path(args.secrets_dir) if args.secrets_dir else REPO_ROOT / "secrets"
        if not secrets_dir.is_absolute():
            print(json.dumps({"error": "--secrets-dir must be an absolute path"}), file=sys.stderr)
            return 2
        try:
            config = collect_config(input, getpass.getpass)
            keys = write_observer_env(secrets_dir / "observer.env", config)
        except (ValueError, OSError) as exc:
            print(json.dumps({"error": str(exc)[:160]}), file=sys.stderr)
            return 2
        print(json.dumps({"keys_written": keys,
                          "path": str(secrets_dir / "observer.env"),
                          "note": "Key names only; values were written to the secrets file."},
                         indent=2, sort_keys=True, ensure_ascii=True))
        return 0

    if args.command == "digest":
        store = None
        store_obj = None
        if args.state:
            state_path = Path(args.state)
            if not state_path.is_absolute():
                print(json.dumps({"error": "--state must be an absolute path"}), file=sys.stderr)
                return 2
            if not state_path.is_file():
                print(json.dumps({"error": "state store not found"}), file=sys.stderr)
                return 2
            store_obj = StateStore(state_path)
            store = store_obj
        triage_result = None
        if args.live:
            triage_result = triage(capture(make_broker("live"), "live"))
        try:
            text = build_digest(store, triage_result)
            write_digest(Path(args.out), text)
        except (ValueError, OSError) as exc:
            print(json.dumps({"error": str(exc)[:160]}), file=sys.stderr)
            return 2
        finally:
            if store_obj is not None:
                store_obj.close()
        print(json.dumps({"written": args.out}, sort_keys=True, ensure_ascii=True))
        return 0

    if args.command == "dashboard":
        state_path = Path(args.state)
        if not state_path.is_absolute():
            print(json.dumps({"error": "--state must be an absolute path"}), file=sys.stderr)
            return 2
        if not state_path.is_file():
            print(json.dumps({"error": "state store not found"}), file=sys.stderr)
            return 2
        if args.render_out:
            out = Path(args.render_out)
            if not out.is_absolute() or out.is_symlink():
                print(json.dumps({"error": "--render-out must be a non-symlink absolute path"}),
                      file=sys.stderr)
                return 2
            try:
                out.parent.mkdir(parents=True, exist_ok=True)
                with StateStore(state_path) as store:
                    html = render_html(dashboard_data(store))
                out.write_text(html, encoding="utf-8")
            except (ValueError, OSError) as exc:
                print(json.dumps({"error": str(exc)[:160]}), file=sys.stderr)
                return 2
            print(json.dumps({"rendered": str(out)}, sort_keys=True, ensure_ascii=True))
            return 0
        token = os.environ.get("WATCHKEEP_DASHBOARD_TOKEN") or None
        try:
            return serve_dashboard(state_path, host=args.host, port=args.port, token=token)
        except (ValueError, OSError) as exc:
            print(json.dumps({"error": str(exc)[:160]}), file=sys.stderr)
            return 2

    if args.command == "watch":
        state_path = Path(args.state) if args.state else None
        if state_path is not None and not state_path.is_absolute():
            print(json.dumps({"error": "--state must be an absolute path"}), file=sys.stderr)
            return 2
        if state_path is not None and not state_path.parent.is_dir():
            try:
                state_path.parent.mkdir(parents=True, exist_ok=True)
            except OSError as exc:
                print(json.dumps({"error": f"state directory unusable: {type(exc).__name__}"}),
                      file=sys.stderr)
                return 2
        notify_targets = None
        if args.notify:
            try:
                notification_min_severity_from_env()
                notify_targets = notification_targets_from_env()
            except ValueError as exc:
                print(json.dumps({"error": str(exc)}), file=sys.stderr)
                return 2
        collect_loop(mode="live" if args.live else "fixture", output=Path(args.output),
                     interval=args.interval, iterations=args.iterations,
                     triage_enabled=bool(args.state or args.notify),
                     state_path=state_path, notify=args.notify,
                     notify_targets=notify_targets,
                     notify_min_severity=args.notify_min_severity)
        return 0

    if args.command == "demo":
        snap = capture(make_broker("fixture"), "fixture")
        result = triage(snap)
        output = {
            "mode": "fixture",
            "simulation": True,
            "read_only": True,
            "triage": result,
            "hint": ("Labeled simulation with deterministic fixture data. "
                     "Run 'watchkeep snapshot' for raw evidence or configure a "
                     "live source and run 'watchkeep report --live'."),
        }
        print(json.dumps(output, indent=2, sort_keys=True, ensure_ascii=True))
        return 0

    if args.command == "doctor":
        manifest_path = _default_manifest_path()
        manifest_present = Path(manifest_path).exists()
        manifest_valid = False
        if manifest_present:
            try:
                load_manifest(manifest_path)
                manifest_valid = True
            except Exception:
                manifest_valid = False
        output = {
            "status": "offline_preflight",
            "network_access": False,
            "configured": {
                "proxmox_endpoint": bool(os.environ.get("WATCHKEEP_PROXMOX_ENDPOINT")),
                "proxmox_token": bool(os.environ.get("WATCHKEEP_PROXMOX_TOKEN")),
                "proxmox_ca_file": bool(os.environ.get("WATCHKEEP_PROXMOX_CA_FILE")),
                "pfsense_endpoint": bool(os.environ.get("WATCHKEEP_PFSENSE_ENDPOINT")),
                "pfsense_api_key": bool(os.environ.get("WATCHKEEP_PFSENSE_API_KEY")),
                "pfsense_ca_file": bool(os.environ.get("WATCHKEEP_PFSENSE_CA_FILE")),
                "pfsense_log_file": bool(os.environ.get("WATCHKEEP_PFSENSE_LOG_PATH")),
                "wazuh_endpoint": bool(os.environ.get("WATCHKEEP_WAZUH_ENDPOINT")),
                "wazuh_jwt": bool(os.environ.get("WATCHKEEP_WAZUH_JWT")),
                "wazuh_ca_file": bool(os.environ.get("WATCHKEEP_WAZUH_CA_FILE")),
                "tailscale_api_token": bool(os.environ.get("WATCHKEEP_TAILSCALE_API_TOKEN")),
                "tailscale_endpoint": bool(os.environ.get("WATCHKEEP_TAILSCALE_ENDPOINT")),
                "fleet_manifest": manifest_present,
                "fleet_manifest_valid": manifest_valid,
                "fleet_manifest_path": manifest_path,
            },
            "protected_vmids": sorted(protected_vmids()),
            "warning": "Not a connection test, security assessment or permission audit",
        }
        if args.live:
            live_checks: dict[str, Any] = {}
            configured_sources = {
                "proxmox": output["configured"]["proxmox_endpoint"],
                "pfsense": output["configured"]["pfsense_endpoint"],
                "wazuh": output["configured"]["wazuh_endpoint"],
            }
            for source, is_configured in configured_sources.items():
                if not is_configured:
                    continue
                result = check_source(source)
                entry: dict[str, Any] = {
                    "status": result["status"],
                    "checks": [{"check": c["check"], "status": c["status"]}
                               for c in result.get("checks", [])],
                }
                if "error" in result:
                    entry["error"] = result["error"]
                    entry["hint"] = result.get("hint", "")
                live_checks[source] = entry
            output["live_checks"] = live_checks
            output["network_access"] = bool(live_checks)
            output["status"] = "offline_preflight_with_live_checks"
            if not live_checks:
                output["hint"] = ("No live sources configured. Set endpoints in "
                                  "secrets/observer.env (see .env.example), then rerun.")
    else:
        mode = "live" if args.live else "fixture"
        snap = capture(make_broker(mode), mode)
        output = triage(snap) if args.command == "report" else snap

    print(json.dumps(output, indent=2, sort_keys=True, ensure_ascii=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
