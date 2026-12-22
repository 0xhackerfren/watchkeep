# Read-only Proxmox API identity: operator setup and negative tests

> Applies **only after G1 passes**. Setup is performed by the human operator, not by WATCHKEEP. Do not store tokens, exact internal addresses or screenshots of credentials in the repository.

## Principle

WATCHKEEP's python allowlist is useful but **is not** an authorization boundary. Proxmox permission checks must independently deny write actions, even if a model's tool contract is compromised.

Proxmox supports privilege-separated API tokens. The effective rights are constrained by the **intersection of parent user privileges and token-specific privileges**. Keep privilege separation enabled; don't use a `root@pam` token, unrestricted admin account, SSH root credentials or `--privsep 0`. [Proxmox user/permission documentation](https://github.com/proxmox/pve-docs/blob/master/pveum.adoc).

## GUI setup checklist

1. Navigate to **Datacenter → Permissions → Users** and create a dedicated service user in an appropriate realm (e.g. `watchkeep@pve`). It should have no human/admin role.
2. In **Datacenter → Permissions → Roles**, create a role granting *read-only audit* privileges needed by the selected endpoints. Typical required privilege names include **Sys.Audit**, **VM.Audit**, and (only if collecting storage) **Datastore.Audit**. Minimize the path scope rather than granting unrelated privileges.
3. Grant the dedicated user that role on appropriate nodes/VM paths; no power-management, VM-modify, console or storage-write privileges.
4. Create its API token in **Datacenter → Permissions → API Tokens**, **privilege separation ON**. Grant corresponding read-only ACLs to the token itself; token ACLs alone aren't sufficient if the parent user doesn't have access.
5. Save the token **outside Git**, ideally an OS secret manager or protected system service environment with file permissions and service separation.
6. Confirm WATCHKEEP can call exactly `GET /api2/json/cluster/resources?type=vm` and `GET /api2/json/nodes`. Note exact Proxmox version and any endpoint-specific permission errors.
7. From a separate test client, prove the same token gets denied (403) for selected actions such as attempting to modify/start/stop a sacrificial test VM. **Never test negative writes against the primary pfSense VM 100.**
8. Rotate/revoke token and prove WATCHKEEP produces `UNKNOWN` on subsequent reads. No cached success should be presented as current health.

This is a *configuration checklist* rather than an executable credential-provisioning script. Identities should be established and reviewed before importing anything into IaC.

## TLS and network boundary

- Point WATCHKEEP to a fixed, operator-verified **HTTPS** management endpoint using `WATCHKEEP_PROXMOX_ENDPOINT`.
- Use the Proxmox certificate signed by your internal CA, installed in the Mac mini's trusted store, or provide the local CA bundle using `WATCHKEEP_PROXMOX_CA_FILE`.
- No `verify=False`, `insecure=true`, or automatic redirects to arbitrary domains. PVE admin port **8006 must not be exposed to the WAN**.
- Apply switch/VLAN or host egress controls to limit the agent's reach to the Proxmox management address and passive syslog collector. Reasoning and secrets belong in different security contexts.
- Set process limits and polling budgets; a model must not control API paths, query strings or collection frequency.

## What API results prove (and do not prove)

A successful response proves a scoped read succeeded. A reported `running` pfSense VM **does not** prove routing, DNS, inter-VLAN isolation or IPS correctness. The WATCHKEEP snapshot assessment explicitly says `telemetry_received_not_security_verified` when all sources respond.

Audit tests should cover unauthorized endpoints, token revocation, TLS failures, network outage and "alive but stale" telemetry.

## Write identities: executor backup token and Terraform provisioning identity

Added November 29, 2026. These are the only two write-capable Proxmox identities
in the system. Both follow the same shape as the observer: a dedicated
passwordless service user, a purpose-built role, a privilege-separated API
token, and ACLs granted to **both** the parent user and the token. Neither
identity is ever held by the agent runtime, the MCP server, or a chat session.
The reasoning model plans; these identities execute only what a human approved.

| Identity | Role privileges | ACL paths | Held by |
|---|---|---|---|
| `watchkeep-exec@pve!vzdump` | `VM.Backup`, `Datastore.AllocateSpace`, `Datastore.Audit` | `/vms/100`, `/vms/110`, `/storage/<backup-storage>` | `scripts/run_baseline_backup.py` only |
| `watchkeep-tf@pve!tf` | `VM.Allocate`, `VM.Audit`, `VM.Config.Memory`, `VM.Config.CPU`, `VM.Config.Network`, `VM.Config.Disk`, `VM.Config.Options`, `SDN.Use`, `Datastore.AllocateSpace` | `/vms/131` (later `/vms/120`, `/vms/110` per flight), `/storage/local-lvm`, `/sdn/zones/localnetwork` | Terraform apply in the operator shell only |

The `VM.Config.*` privileges were completed on 2026-11-29 after the first live
creation attempts returned precise 403s (`VM.Config.Options` for the
protection flag, then `VM.Config.Memory`): PVE checks every creation parameter
against its own config privilege. `SDN.Use` on the classic-bridge zone
(`/sdn/zones/localnetwork`) followed: newer PVE routes NIC attachment to
bridges through the SDN layer. The complete set above is exactly what a
creation recipe touches, and still excludes power management, migration,
console and every path outside the granted VMIDs.

Both identities additionally get the existing read-only `WatchkeepAudit` role
(`Sys.Audit`, `VM.Audit`, `Datastore.Audit`) at `/nodes/<node>` (propagate),
`/storage/local`, and `/storage/local-lvm`, because both need to read node and
storage state before acting. Grant `/vms` paths per guest as each flight is
approved; never at `/` for write roles.

Known residuals, accepted and recorded:

- **PVE 7.0.x cannot grant token-level ACLs:** the ACL endpoint (API and
  `pveum`) rejects token IDs in its users parameter (observed 2026-11-29 on
  7.0.2-6). Tokens on this build therefore run with `--privsep 0` and inherit
  the parent user's ACLs; the parent user's grants are the effective boundary
  and are scoped per path in this document. Revisit privilege separation when
  the host runs a PVE version that accepts token ACLs.
- **Exposed-secret procedure:** any token secret that lands in chat, a log, or
  a screenshot is burned; rotate immediately (`token delete` + `token add`) and
  update the local secrets file. The rotation prints the new value once.
- The executor token can also **delete** backup volumes on its storage
  (`Datastore.AllocateSpace` covers volume deletion). Scope it to exactly the
  one backup storage, keep that storage off the guest fleet, and rotate on any
  suspicion.
- The provisioning token can create and destroy only at its granted `/vms`
  paths. `prevent_destroy` plus the PVE protection flag on every fleet resource
  are the second lock; the ACL is the first.
- Starting a guest is **not** granted (`VM.PowerMgmt` absent from both roles);
  startup remains a separate reviewed change.

Least-privilege loop: start with exactly the privileges above. If an apply or
backup fails with a specific permission error, add the single missing
privilege as a reviewed change, never a broad admin role. Then re-run the
negative tests below.

### Negative tests (before first real use, from a separate test client)

Never test negative writes against pfSense VM 100.

1. Executor token: `POST /nodes/<node>/qemu/<disposable-vmid>/status/start`
   must return 403 (`VM.PowerMgmt` not granted). Use VM 110 or a sacrificial
   VM, not VM 100.
2. Executor token: `GET /nodes/<node>/storage/<backup-storage>/content` must
   return 200, and the same call against `local-lvm` must return 403.
3. Provisioning token: `POST /nodes/<node>/lxc` with `vmid: 999` must return
   403 (no `VM.Allocate` outside granted paths). A create attempt for an
   already-approved path must stay in the operator's approved plan only.
4. Provisioning token: `POST /nodes/<node>/qemu/<any>/status/start` must
   return 403.
5. Revocation drill: delete the executor token, re-run the baseline script
   dry-run then execute; it must fail with UNKNOWN/degraded behavior, never a
   cached success. Recreate the token afterward.

Record the drill results (pass/fail and date, no secrets) in the flight's
GitHub issue before step 2 of the test flight runs.
