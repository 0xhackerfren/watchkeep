# ADR 0005: Full-surface agent control of the Proxmox fleet

**Status:** Accepted by operator, December 20, 2026.

## Context

On December 20, 2026 the agent was blocked on a routine operation (attaching a new thin disk to the running NAS guest for the private print library, WATCHKEEP #8): the host shim could attach physical by-id disks and resize existing ones, but no layer could create a new storage-backed disk on an existing VM. The operator directed that the agent must have full surface control of the fleet and that missing capabilities be built into the MCP and harness rather than worked around at a console.

This supersedes the plan-only reading of AGENTS.md hard rule 1 for deployments the operator explicitly arms. It does not weaken ADR 0002: tiers, plan-hash approval, backup-first execution and rollback still govern the executor path.

## Decision

1. **Surface parity across three layers.** Every fleet operation the operator can perform from the Proxmox GUI should exist, with the same semantics, in: (a) the host shim registry (`deploy/host/watchkeep_shim.py`, qm/pct on the host), (b) executor recipes under change control (`src/watchkeep/executor/proxmox_provision.py`, API with config-prestate backup, verification and restore), and (c) the MCP write surface in readwrite mode (`src/watchkeep/proxmox_write.py`, registered only when `WATCHKEEP_MODE=readwrite`).
2. **New in this change:** `vm.attach-new-disk` (shim op `qm set <vmid> --<disk> <storage>:<size_gb>`), executor configure keys `scsi2`/`scsi3` accepting a disk spec (`<storage>:<size_gb>` creates a thin volume, `<storage>:vm-<id>-disk-<n>` attaches an existing volume), writer method `vm_attach_new_disk` with a slot-free check, and MCP tool `proxmox_vm_attach_disk`. Rollback is detach (config key delete); the volume itself is preserved for recovery.
3. **Guards retained at every layer:** VM 100 (pfSense) and template 9000 refused for destructive and set operations in the shim; VM 100 protected in the writer; strict per-parameter regex schemas; journal entries carry hashes, never inputs; destructive MCP tools require exact confirmation strings; unknown targets fail closed.
4. **Arming stays an operator deployment decision:** default MCP mode remains read-only. Readwrite mode requires the one-time host bootstrap (`deploy/host/agent_access_bootstrap.sh`) and the token secret in `secrets/`, never in git. The executor recipe path remains the preferred route for provisioning changes because it owns backup, verification and rollback.

## Remaining surface gaps (tracked follow-ups, not silent)

- No scheduled vzdump job CRUD; single-shot backup creation only (`vm.backup` shim op, `proxmox_vm_backup` MCP tool).
- pfSense shim covers firewall rules and DHCP static maps; interface and VLAN creation is not exposed (GUI territory, high blast radius).
- Executor recipes do not cover storage deletion, backup creation or node services; those stay direct shim/writer ops under confirm strings and the core-daemon deny list, by design.

Closed since the original list: executor NIC recipe keys (`net0` to `net7`, December 20), VM migrate (shim, writer, MCP), storage content deletion with exact-confirm and traversal rejection, node service control with core-daemon deny list.

## Consequences

- One-time operator console steps: reinstall the updated host shim and run the agent token bootstrap. Until then the new ops exist in the repo and tests but not on the host.
- Layer parity is enforced by tests: shim registry set, MCP readwrite tool set, executor recipe parsing.
