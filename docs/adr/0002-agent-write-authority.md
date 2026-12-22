# ADR 0002: Split write authority with backup-first change control

**Status:** Accepted by operator, November 25, 2026. Implementation partial: the change-control core and its tests exist; no write credential is provisioned and no infrastructure has been changed under this ADR.

## Context

WATCHKEEP's agent should eventually manage infrastructure: create and configure service VMs and containers, and later adjust pfSense and Proxmox. The original design (`docs/AGENT_HANDOFF.md`, `docs/SECURITY_REVIEW.md`) forbids a model from holding firewall or hypervisor write credentials, and requires human approval for protected infrastructure. Reversing that boundary is an operator decision, so it is recorded here.

## Decision

Writes are split by tier, and every write follows one system rule.

1. **Service tier** (new lab VMs and containers, Uptime Kuma, NAS shares, Wazuh VM 110 after import): the executor may apply a change automatically, but only after a verified backup and a post-change verification. Failure triggers an automatic restore of the verified backup.
2. **Protected tier** (pfSense rules and interfaces, Proxmox nodes, bridges, and VM 100): every change requires a human to approve the exact plan. Approval is bound to a hash of the change ID, target, action, and diff, so a changed plan invalidates the approval.
3. **Unknown targets fail closed** to the protected tier.

### System rule: backup first, then rollback

`src/watchkeep/change_control.execute()` enforces this order for every write, and no other code path may write:

1. Policy check (protected tier needs an approved plan hash).
2. Backup, then verify the backup is usable. If not, abort before any apply.
3. Apply the change.
4. Verify the resulting state.
5. On any failure after apply, restore the verified backup. If the restore also fails, journal `rollback_failed` and raise for human recovery.

The journal records event names, hashes, and backup IDs. It never stores diff text or credentials.

## Consequences

- **Separation of credentials.** The change executor is a separate process from the MCP server. It holds write credentials, and the MCP server never imports or exposes it. All MCP tools remain read-only, and a test should assert this before any executor is wired up.
- **Read tooling grows with services.** Each new service adds read-only MCP tools and a source adapter. Writes never gain MCP tools.
- **Residual risk.** A compromised executor host, or a service-tier change that passes verification but is still wrong, is not fully prevented by rollback. Verification checks must be specific per service.
- **Prerequisites before any write.** Phase 1 baseline: an encrypted pfSense configuration export stored off-host, and a verified backup of VM 100 and VM 110. Read-only observation remains the default until these exist.
- **Operator exception (November 29, 2026): backup target on the same host.** No external storage exists, so the baseline backup target is a Samba container (unprivileged LXC) on the Proxmox host, added to Proxmox as CIFS storage. This protects against a bad change or VM corruption, which are the rollback cases. It does not protect against host failure, disk failure, or theft. The operator accepted this limit. Revisit when any external or second-disk storage exists. `docs/adr` is the record; the executor's network-type check still applies.

## Not decided here

- Whether the executor runs on the Mac mini or the Windows desktop.
- The Proxmox write identity (separate from the read-only observer token and from the Terraform identity).
- The pfSense write identity, which must be a separate API user from `watchkeep-api`.

## Operator waiver (November 29, 2026): baseline backups waived for the CT 131 creation flight

No backup storage exists yet. The operator waived the Phase 1 baseline-backup
prerequisite for the first dev rollout, scoped strictly to creation-only
flights: creating one new unprivileged, protection-flagged container modifies
nothing that exists, and a failed create leaves nothing to restore. The waiver
is journaled by the flight script as `baseline_waived_by_operator`. It expires
when backup storage exists: before any change that modifies, starts, or
destroys an existing guest, the Phase 1 baseline backups must exist. This
waiver does not change the split of write authority: the agent runtime still
holds no write credential, and mutation-capable code still lives only in the
executor process and the operator's Terraform shell.
