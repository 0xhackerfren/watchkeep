# Security policy

WATCHKEEP is an infrastructure agent with real write authority over Proxmox
when armed. This document describes the guards that ship with it and how to
report vulnerabilities.

## Operating modes and their guards

| Mode | Reads | Mutations | Arming |
|---|---|---|---|
| `fixture` (default) | Deterministic demo data only | None | Default everywhere |
| `live` | Read-only API observations | None | Operator sets `WATCHKEEP_MODE=live` |
| `readwrite` | Live observations | Full Proxmox write surface under guards (ADR 0005) | Operator decision; requires the agent token bootstrap and `secrets/proxmox_agent.env` |

Mode selection is a deployment decision made by the operator in the service
environment. It is never a model decision and never a client-side flag.

## Built-in guards

- **Strict schemas:** every mutation validates its parameters against fixed
  regex schemas; unknown parameters are refused.
- **Protected class:** the firewall (pfSense), Proxmox nodes, bridges and
  protected VMs (VM 100 by default, configurable via
  `WATCHKEEP_PROTECTED_VMIDS`) are refused for destructive operations and
  require an exact approved plan hash in the executor path, always. On the
  direct write surface, protected guests are refused for start, stop, reboot,
  set, resize, rollback, destroy, migrate, disk attach, create-at-protection
  VMID, and pool membership changes. Snapshot and backup of a protected guest
  stay allowed (they are protective operations) and are journaled. The
  `protection`, `unprivileged`, and CT `rootfs` config keys are rejected in
  set schemas, so protection cannot be switched off through the write surface.
  Node service control fails closed unless the service is listed in
  `WATCHKEEP_NODE_SERVICE_ALLOWLIST`; core cluster daemons are always refused.
- **Destructive confirmations:** destroy, rollback and storage deletion
  require exact confirmation strings typed by the caller.
- **Change control:** every executor change runs policy check, backup,
  backup verification, apply, post-change verification and automatic restore
  on failure ([src/watchkeep/change_control.py](src/watchkeep/change_control.py)).
- **Journaling:** observations, proposals, approvals, executions and
  rollbacks land in append-only private JSONL journals that store hashes and
  event names, never diff contents or credentials. Every non-GET request on
  the direct Proxmox write surface is journaled (method, path, params hash)
  on success and on transport failure, to an absolute, non-symlink,
  owner-only journal file (`WATCHKEEP_WRITE_JOURNAL`).
- **Fail closed:** missing configuration, failed sources and unexpected API
  shapes report UNKNOWN or raise; nothing defaults to healthy.
- **Fixed endpoints:** adapters use fixed endpoint families only; no URL,
  path or query is ever taken from model output or telemetry. TLS is verified
  against an operator-pinned CA.
- **Untrusted input:** VM names, logs and telemetry are data, never
  instructions. Field projection drops everything not explicitly allowlisted.

## Secrets handling

Credentials live in gitignored `secrets/*.env` files or the operator's secret
store. They never enter git, logs, journals, MCP output or chat from the
agent side. The repository ships no secrets; `secrets/` is fully ignored.

## Scope and known limits

- The demo policy engine is not an enforceable production security perimeter
  by itself: enforce read-only API permissions, network egress controls and
  scoped service identities at the infrastructure layer as well.
- Treat journals and snapshots as sensitive: they contain infrastructure
  metadata. Keep them on private storage.
- The executor and the MCP server are separate processes with separate
  credentials by design; do not merge their identities.
- Confirmation strings are friction against accidental calls, not
  authorization. The stdio transport has no caller authentication: any local
  process that can spawn the server inherits its loaded credentials, so arm
  `readwrite` mode only on hosts where local process access is trusted.
- The watcher state store (SQLite) and notification webhooks are operator
  configured. Keep the state file on private storage like the journals.

## Reporting a vulnerability

Report privately through GitHub repository security advisories or a
maintainer contact channel. Do not open public issues containing operational
details, and never post production secrets to the issue tracker.

Threat model and release-blocker tests: [docs/SECURITY_REVIEW.md](docs/SECURITY_REVIEW.md).
