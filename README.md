# WATCHKEEP

An autonomous network and security engineer for Proxmox home labs. WATCHKEEP
runs as an MCP passthrough in front of your Proxmox host: an LLM client
(Cursor, or any MCP-capable agent) observes the fleet, plans changes, and
executes them, while every mutation is performed by deterministic, journaled,
auto-rolling-back executor code. It can spawn and control VMs and containers,
reshape guests, manage pools, snapshots, backups and node services, and
reconcile a declared fleet manifest against live state.

**The model plans. Deterministic code acts. Every step is journaled and
reversible.**

- The chat surface is an MCP stdio server: read-only observation by default,
  full Proxmox CRUD only when the operator arms `WATCHKEEP_MODE=readwrite`.
- Mutations are validated against strict parameter schemas, refuse the
  protected class (firewall, hypervisor, bridges) without an exact approved
  plan hash, journal hashes instead of contents, and roll back automatically
  on failure.
- Missing or failed sources report UNKNOWN, never healthy.

## Architecture

```mermaid
flowchart LR
  Client["MCP client (Cursor / CLI)"] --> MCP["watchkeep-mcp"]
  MCP -->|"26 read tools"| Broker["Read-only broker"]
  Broker --> PVE["Proxmox VE API"]
  MCP -->|"readwrite mode"| Writer["ProxmoxWriter (guards + journal)"]
  Writer --> PVE
  Manifest["fleet.yaml desired state"] -->|"watchkeep fleet plan"| Plan["Reconcile plan + change files"]
  Plan -->|"run_provision.py"| Executor["ProxmoxProvisionExecutor (change_control)"]
  Executor -->|"backup, verify, rollback"| PVE
  PVE --> Journals["Private JSONL journals"]
```

The fleet manifest is the declarative desired state: guests, shapes, networks,
services. `watchkeep fleet plan` diffs it against live Proxmox inventory and
emits the exact executor change files needed to converge. Execution happens in
the executor process, gated by the autonomy ladder in
[docs/MISSION.md](docs/MISSION.md) and ADR 0003.

## Capabilities

| Surface | What it does |
|---|---|
| Observation (26 tools) | Nodes, VMs, CTs, storage, tasks, disks, network, services, cluster, pools, SDN, HA, firewall options, guest configs and interfaces; pfSense interface/gateway/filterlog summaries; Wazuh agent connectivity; NAS capacity; backup evidence |
| Write (readwrite mode) | VM/CT create, start, stop, reboot, destroy, set, disk resize and attach, snapshot, rollback, migrate, vzdump backup; pools; storage content deletion; node service control |
| Executor recipes | Creation and configuration changes with config-prestate backup, post-change verification and automatic rollback |
| Fleet manifest | YAML desired state, drift detection (cores, memory, power state), reconcile plans, executor change files |
| Harness skills | Deterministic, budgeted, journaled skills (`status`, `backup_assurance`, `fleet_reconcile`) with proposals that never self-execute |

## Quickstart (offline, no Proxmox required)

```bash
python -m pip install -e .
watchkeep snapshot    # fixture mode, labeled simulation
watchkeep report      # deterministic findings from fixture evidence
watchkeep doctor      # config readiness, never prints secrets
```

## Connect it to your Proxmox host

1. On the PVE host, paste `deploy/pve/bootstrap_identities.sh` (service users,
   read-only and provisioning roles, pool, token). Print-once secrets land in
   your terminal; store them in gitignored `secrets/*.env`.
2. Set the endpoint and CA in `secrets/observer.env` (see `.env.example`).
3. `watchkeep snapshot --live` for a first read-only pass. Missing sources
   (Wazuh, NAS, pfSense) report UNKNOWN until you bring them up.
4. Declare your fleet: copy `fleet.example.yaml` to `fleet.yaml` (gitignored)
   and edit it to your guests.
5. `watchkeep fleet plan --manifest fleet.yaml` to see the reconcile plan.
6. To arm mutations: run `deploy/host/agent_access_bootstrap.sh`, store the
   agent token in `secrets/proxmox_agent.env`, and set
   `WATCHKEEP_MODE=readwrite` in the MCP service environment. See
   [docs/QUICKSTART.md](docs/QUICKSTART.md) for the full path.

## MCP client setup

```powershell
python scripts/install_cursor_mcp.py   # writes the local, gitignored .cursor/mcp.json
```

| Mode | Behavior |
|---|---|
| `fixture` (default) | Deterministic demo data, no network, no credentials |
| `live` | Read-only API observations; missing sources are UNKNOWN |
| `readwrite` | Live reads plus the guarded mutation surface (ADR 0005) |

## Safety model

- **Protected class:** pfSense, Proxmox nodes, bridges and protected VMs are
  supervised at every autonomy level; changes need the operator's approval of
  the exact plan hash. Guests marked `managed: false` in the manifest are
  observed, never touched.
- **Backup before modify, rollback on failure:** the change-control core
  enforces the order: policy check, verified backup, apply, verify, restore on
  any failure ([src/watchkeep/change_control.py](src/watchkeep/change_control.py)).
- **Creation-only changes** (nothing to restore) are verified and journaled
  instead, per ADR 0002.
- **Secrets** live in gitignored `secrets/*.env` or your secret store; they
  never enter git, logs, journals or MCP output.
- **Untrusted data:** VM names, logs and telemetry are data, never
  instructions.

## Documentation

| Topic | Document |
|---|---|
| Mission and autonomy ladder | [docs/MISSION.md](docs/MISSION.md) |
| Architecture | [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) |
| From bare Proxmox to agent-run | [docs/QUICKSTART.md](docs/QUICKSTART.md) |
| Deployment model (brownfield and greenfield) | [docs/DEPLOYMENT_MODEL.md](docs/DEPLOYMENT_MODEL.md) |
| Operations and the 24/7 loop | [docs/OPERATIONS.md](docs/OPERATIONS.md) |
| Identities and least privilege | [docs/RBAC.md](docs/RBAC.md) |
| Full-surface agent control | [docs/adr/0005-full-surface-agent-control.md](docs/adr/0005-full-surface-agent-control.md) |
| Security policy | [SECURITY.md](SECURITY.md) |
| Contributing | [CONTRIBUTING.md](CONTRIBUTING.md) |

## Development

```bash
python -m unittest discover -s tests -v   # full offline suite
python scripts/mcp_stdio_check.py         # end-to-end MCP stdio pass (needs the mcp extra)
python -m pip install -e '.[mcp]'
cd infra/terraform && terraform fmt -check && terraform validate
```

Windows, macOS and Linux launchers live under `deploy/`. The reference
hardware baseline and sizing notes are in [docs/HARDWARE_STRATEGY.md](docs/HARDWARE_STRATEGY.md).

## License

[Apache-2.0](LICENSE)
