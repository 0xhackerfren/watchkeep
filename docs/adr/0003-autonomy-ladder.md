# ADR 0003: The autonomy ladder supersedes deny-forever pacing

**Status:** Accepted by operator, November 29, 2026. Supersedes the pacing of
[ADR 0002](0002-agent-write-authority.md) ("any mutation is denied by default"
indefinitely); keeps ADR 0002's mechanics.

## Context

The operator set the mission: WATCHKEEP is a fully autonomous security and
network engineer running 24/7 on local LLM compute, tested on the home
network, headed for open source (see [MISSION.md](../MISSION.md)). ADR 0002's
mechanics (split write authority, executor separation, journals, backup-first,
rollback) were built for a permanently read-only agent and must be retained:
they are the safety core an autonomous agent requires. What changes is pacing:
denial forever becomes an evidence-gated climb to autonomy.

## Decision

### The ladder

Autonomy ships in levels; each level is earned by supervised operation of the
previous one, evidenced in journals:

- **L0 Observer:** read-only observation and reporting. Shipped.
- **L1 Engineer-author:** the agent authors all plans and proposals with tier
  and plan hash and navigates the full read surface of managed APIs. No
  execution. In development.
- **L2 Approved executor:** the agent executes one operator-approved plan end
  to end (apply, verify, auto-rollback). One typed approval hash per change.
  Live via the Terraform path and the executor.
- **L3 Recipe autonomy:** the operator approves parameterized recipe classes
  once; the agent then executes instances of those classes autonomously within
  explicit budgets (rate limits, resource caps, VMID ranges, time windows),
  journaled and verified, with automatic rollback. Anomalies halt the loop and
  escalate to the operator.
- **L4 Autonomous operator:** the agent plans, decides, acts, verifies and
  heals across the service tier within operator-set policy, 24/7 unattended.
  The operator sets policy, audits journals and handles escalations.

### Mechanics kept from ADR 0002, unchanged

1. Mutations never execute inside an LLM process. The 24/7 agent runtime
   requests actions from the deterministic executor process, which enforces
   policy (ladder level, allowlists, budgets), journals every step, and rolls
   back automatically on failure.
2. Every write is journaled with hashes; diff text and secrets never are.
3. Unknown targets fail closed to the protected tier.
4. Backup-first applies to any change that modifies or destroys existing
   state. Creation-only changes have nothing to restore; they require
   verification and journaling instead. The operator's November 29, 2026
   waiver (recorded in ADR 0002) is the standing example and expires when
   backup storage exists.
5. The protected class (pfSense, Proxmox nodes, bridges, VM 100) stays
   supervised at every level. Graduation requires explicit operator policy
   backed by long supervised evidence.

### What this changes in the tool surface

- The MCP surface gains proposal-authoring tools (plan-only: they record tier
  and plan hash and execute nothing) and grows the read-only navigation surface.
- The agent runtime (not the MCP chat surface) drives execution through the
  executor at L2 and above, always through approved plans or approved recipe
  classes.
- Free-form CRUD calls driven directly by an LLM conversation remain out of
  scope at every level: actions are recipes with validated parameters, not
  arbitrary API calls. Autonomy is policy-bound, not prompt-bound.

## Consequences

- The harness gains skills beyond observation: propose (L1), execute-approved
  (L2), and recipe execution with budgets (L3), each gated by journal evidence.
- The executor grows from backup-only to the recipe backends (provision,
  configure), one reviewed backend at a time, each with tests for deny paths.
- Open source readiness requires configuration-driven behavior (no site
  values in shared logic) and a documented, inspectable ladder; the safety
  machinery is the product differentiator, not overhead.
  evidence schedule for reaching L3 on the test bed.
