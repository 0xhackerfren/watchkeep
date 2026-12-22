# WATCHKEEP mission and autonomy ladder

**Mission (set by the operator, November 29, 2026):** WATCHKEEP is a fully
autonomous security and network engineer that runs 24/7 on local LLM compute.
It observes, investigates, decides, acts and heals on the operator's
infrastructure. The operator's home network is the test bed; the destination is
an open-source launch.

This document is the canonical statement of the goal. Older documents that
describe WATCHKEEP as only a read-only observer describe an earlier stage of
this plan, not a different project.

## The autonomy ladder

Autonomy is shipped in evidence-gated levels. Each level is earned by running
the previous one under supervision and recording the results in journals. The
ladder is the product plan; skipping levels produces a demo that cannot be
released.

| Level | Name | What the agent does | What the human does | Status |
|---|---|---|---|---|
| L0 | Observer | Reads every source; journals evidence; reports UNKNOWN as UNKNOWN | Installs, watches | Shipped |
| L1 | Engineer-author | Authors every plan and proposal with tier and plan hash; navigates the full read surface of each API | Reviews | Build now |
| L2 | Approved executor | Executes one approved plan end to end: apply, verify, auto-rollback on failure | Types one approval hash per change | Live (Terraform path, CT 131 flight) |
| L3 | Recipe autonomy | Executes approved recipe classes on its own, within budgets and allowlists, journaled, verified, auto-rollback; halts and escalates anomalies | Approves each recipe class once; gets paged on anomalies | Next |
| L4 | Autonomous operator | Plans, decides, acts, verifies and heals across the service tier within operator-set policy; runs 24/7 unattended | Sets policy once; audits journals; handles escalations | Target |

## What never changes, because autonomy depends on it

1. **Mutations never execute inside an LLM process.** The LLM chooses what and
   why; deterministic executor code performs every mutation, enforces policy,
   journals every step and rolls back automatically on failure. This is the
   LLM-planner / deterministic-actuator split. It is what makes 24/7 operation
   survivable and what makes the project launchable.
2. **Everything is journaled.** Every observation, proposal, approval,
   execution, verification and rollback lands in append-only private journals
   with hashes. An autonomous engineer must always be auditable after the fact.
3. **UNKNOWN is never healthy.** Missing or failed sources are degraded or
   unknown. An agent that cannot observe must not act.
4. **The protected class stays supervised at every level:** pfSense, Proxmox
   nodes, bridges and VM 100. The firewall is the network; it graduates only
   through explicit operator policy after long supervised evidence, if ever.
5. **Secrets never enter chat, git, logs or MCP output.** Credentials live in
   gitignored `secrets/` files or the operator's secret store.
6. **No site-specific values in shared logic.** VMIDs, node names, bridges,
   storage names live in configuration, because the destination is open source.

## Compute plan

- **Mac mini M4 Pro:** the 24/7 WATCHKEEP/JÄGER agent runtime and executor host.
- **Windows RTX 3080 workstation:** development, heavier local inference, and
  the operator shell for approved executions during the test-bed phase.
- The agent runtime and the executor are separate processes with separate
  credentials; the runtime never holds write credentials directly.

## Setup mode: the elevated bootstrap window (operator decision, 2026-11-29)

Initial provisioning is allowed to run in **setup mode**: a time-boxed,
journaled window in which the agent holds elevated access (up to root CLI on
managed appliances such as pfSense) for the explicit purpose of standing up
the environment. Setup mode is entered by the operator pasting the setup
script (that paste is the recorded approval) and ends with an explicit
**lockdown step**: the agent removes its own elevated access and the
environment returns to restricted, API-only mode. The steady state never
carries the elevated channel. The Proxmox hypervisor's own root is never part
of setup mode; its identity layer is built by the operator's script and is
already least-privilege.

## Relationship to earlier documents

- [ADR 0002](adr/0002-agent-write-authority.md) defined split write authority
  with deny-by-default mutations. [ADR 0003](adr/0003-autonomy-ladder.md)
  supersedes its pacing (deny forever) while keeping its mechanics (executor
  separation, journals, backup-when-it-applies, rollback).
- The December 2026 beta gates remain the evidence schedule for climbing the
  ladder through L3 on the test bed.
