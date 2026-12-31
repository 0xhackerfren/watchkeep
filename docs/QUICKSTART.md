# Quickstart: from bare Proxmox to an agent-run fleet

This is the shortest path from a fresh Proxmox VE install to WATCHKEEP
observing your fleet, declaring a desired state, and executing approved
changes. Nothing past step 1 requires you to leave your desk.

## 0. What you need

- A Proxmox VE 8.x host with network access from your workstation.
- Python 3.11 or 3.12 on the workstation.
- An MCP client (Cursor, or any client that speaks MCP stdio) if you want the
  conversational surface. The CLI works without one.

## 1. Clone and verify (offline)

```bash
git clone https://github.com/0xhackerfren/watchkeep.git
cd watchkeep
python -m venv .venv
.venv/bin/python -m pip install -e .
watchkeep demo         # labeled fixture triage: no network, no secrets
watchkeep snapshot     # fixture mode: labeled simulation, no network
watchkeep doctor       # shows what is configured, never prints secrets
watchkeep doctor --live  # also test each configured source connection
```

Prefer containers? `docker compose --profile demo run --rm watchkeep` runs the
same fixture demo with zero configuration.

## 2. One-time host setup (identities, shim, agent access, Tailscale CT)

On the Proxmox host shell, from a checkout of this repository, run once:

```bash
deploy/pve/watchkeep_setup.sh <backup-storage-name> [node-name]
# example:
deploy/pve/watchkeep_setup.sh watchkeep-backup proxmox
```

This wraps the phase scripts below in order (each is idempotent and can
also be run standalone):

1. `deploy/pve/bootstrap_identities.sh`: service users, observer and
   provisioning roles, pool, scoped tokens.
2. `deploy/host/watchkeep_shim_install.sh`: the host shim dispatcher and
   its forced-command SSH key.
3. `deploy/host/agent_access_bootstrap.sh`: the agent API token for the
   readwrite MCP surface.
4. Tailscale CT phase: ensures the subnet-router container has
   `/dev/net/tun` passthrough and `nesting,keyctl` features, then (only
   if you enter routes) pushes your auth key file into the guest and runs
   the shim `tailscale-setup` recipe. Pressing Enter at the prompts skips
   enrollment; monitoring then reports UNKNOWN until keys are provisioned.

After this one run, the agent operates through the shim, executor, and
MCP surfaces without further host shells. The only remaining operator
actions are secret entry (API token into `secrets/observer.env`, guest
auth key at the prompt) and approval of advertised routes in the
Tailscale admin console. Manual phase script:

```bash
deploy/pve/bootstrap_identities.sh <backup-storage-name> [node-name]
```

The backup storage must already exist as network storage (Datacenter ->
Storage); local and local-lvm are refused. The script creates the service
users, the read-only observer role, the provisioning role, the resource pool
and the scoped API tokens, and prints each secret once (`COPY-NOW` pattern).
Store what it prints (or run `watchkeep init` on the workstation afterwards to
write `secrets/observer.env` interactively; secret values are never printed):

- `secrets/observer.env`: the read-only token and endpoint.
- `secrets/provisioner.env`: the provisioning token (executor only, never the
  MCP server).

If you plan to use the Terraform path, also run
`deploy/pve/bootstrap_tf_identity.sh`. The scripts are idempotent.

## 3. First live observation

```bash
watchkeep snapshot --live
```

Sources you have not set up yet (pfSense, Wazuh, NAS) report UNKNOWN. That is
correct: UNKNOWN is never healthy.

## 4. Declare your fleet

```bash
cp fleet.example.yaml fleet.yaml    # fleet.yaml is gitignored
```

Edit `fleet.yaml` to your guests: set the node name, bridge, storage, pool,
then one entry per guest. Guests marked `managed: false` (the firewall by
default) are observed and never touched. Then:

```bash
watchkeep fleet plan --manifest fleet.yaml
```

This reads live inventory through the read-only broker and prints the
reconcile plan: what would be created, configured, started, and what exists
outside the manifest (reported, never touched). With `--out-dir plans/` it
also writes executor change files.

## 5. Execute a change

Each change file carries its plan hash. Run it through the executor process:

```bash
python scripts/run_provision.py \
  --change-file plans/<change>.json \
  --secrets secrets/provisioner.env \
  --journal /absolute/path/journal.jsonl \
  --approved-plan-hash <hash shown by the plan>
```

In supervised mode (default) the operator types the exact plan hash. In
trusted mode (`WATCHKEEP_AUTONOMY=trusted`) service-tier changes apply
without per-flight approval; the protected class always needs the hash. The
executor backs up first (config prestate for modifications), verifies the
result, and rolls back automatically on failure.

## 6. Arm the MCP surface

For the read-only conversational surface:

```powershell
python scripts/install_cursor_mcp.py   # writes the local .cursor/mcp.json
```

Reload your MCP client. Observation tools are available immediately in
fixture mode; set `WATCHKEEP_MODE=live` in the MCP config environment for
live reads.

For the write surface (ADR 0005), on the PVE host:

```bash
deploy/host/agent_access_bootstrap.sh
```

Store the printed agent token in `secrets/proxmox_agent.env`, then set
`WATCHKEEP_MODE=readwrite` in the MCP service environment and reload the
client. Mutation tools appear with their own guards: schemas, protected-class
refusals, destructive confirmation strings, journaling.

## 7. Optional services

- pfSense: paste `deploy/pfsense/bootstrap_watchkeep.sh` on the pfSense
  console (option 8). Your paste is the recorded approval for those firewall
  changes.
- Wazuh: `deploy/wazuh/bootstrap.sh` inside the SIEM VM.
- Windows or macOS launcher for the local runtime: `deploy/windows/`,
  `deploy/mac/`.
- 24/7 service: see `deploy/systemd/watchkeep.service.example` and
  [OPERATIONS.md](OPERATIONS.md).
- Always-on loop with alerts: `watchkeep watch --live --output /absolute/path/journal.jsonl --state /absolute/path/state.sqlite3 --notify`
  runs triage each cycle, dedups incidents in SQLite, and posts new findings
  to `WATCHKEEP_NOTIFY_WEBHOOKS` (generic webhook URLs and/or ntfy topics).
  Review incidents anytime with `watchkeep history --state /absolute/path/state.sqlite3`
  or the `watchkeep_history` MCP tool (set `WATCHKEEP_STATE_PATH`).

## Where to go next

- The autonomy ladder and what each level requires: [MISSION.md](MISSION.md)
- The deployment model, brownfield and greenfield: [DEPLOYMENT_MODEL.md](DEPLOYMENT_MODEL.md)
- Identities and least privilege: [RBAC.md](RBAC.md)
- What is protected and why: [SECURITY.md](../SECURITY.md)
