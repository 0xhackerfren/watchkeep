# WATCHKEEP deployment model

This is the canonical answer to "how does a new user get from a bare Proxmox
install to an agent-run home cloud," including the brownfield case (an
existing network like the operator's own: pfSense already running, VLANs and
rules already in place).

The ladder in [MISSION.md](MISSION.md) defines what the agent may do; this
document defines the order in which the environment is stood up so the agent
can climb it.

## Stage 0: the human baseline (the only manual part)

1. Install Proxmox VE on the box (firmware, disks, management address).
2. Optionally: an existing pfSense install (brownfield) or none (greenfield).
3. Clone this repository on the operator's workstation.

Nothing else is manual by design. If a step past Stage 0 requires the
operator, it exists because the ladder says it must (identity grants, firewall
approval), and it is delivered as a paste-able script, not as documentation
the operator must interpret.

## Stage 1: bootstrap pastes (operator, minutes)

Two console scripts, each printing one-time secrets in the COPY-NOW pattern:

- `deploy/pve/bootstrap_watchkeep.sh` (on the PVE host): service users, the
  two roles, the resource pool, ACLs, the provisioning token; the CA anchor
  flow; iterated live against PVE 7.0.x/8.x.
- `deploy/pfsense/bootstrap_watchkeep.sh` (on the pfSense console, option 8):
  the pfREST package, the read-only API identity, the source ACL, and the
  fleet allow-rules. **The operator's paste is the human approval** the
  ladder requires for firewall changes: one paste, one decision, recorded.

The operator drops the printed secrets into gitignored `secrets/*.env` and
reloads the MCP client. From here on the agent drives.

## Stage 2: agent discovery (the brownfield core)

The agent's first act is **always observation, never change**: it maps the
existing environment read-only and produces the observed baseline:

- Proxmox: nodes, bridges, VLAN-aware bridges, storage, existing guests,
  pools (API: read surface exists)
- pfSense: interfaces, VLANs, DHCP, DNS, firewall rules and their intents
  (pfREST reads once the integration is repaired)
- Services: whatever already runs (the inventory the agent will adopt, like
  VM 110's adoption tonight)

For a greenfield install the same flow runs against an empty map. Brownfield
and greenfield are therefore the SAME code path; only the baseline differs.
The baseline is journaled and becomes the reference for every later plan.

## Stage 3: design proposal and single design approval

The agent proposes the target design as a **delta against the observed
baseline**: existing working constructs are preserved and listed as "kept";
only additions and adjustments are proposed (new VLANs, the fleet guests, the
monitoring stack, the rule groups the design needs). The operator approves
the **design** once (a plan hash over the delta set).

This is the brownfield promise: the agent builds around what is there. A
network with working VLANs gets proposals that reference them, not a plan
that re-numbers someone's home.

## Stage 4: agent execution within approved recipes

Execution flows through the deterministic executor, one recipe class at a
time, each earning autonomy on evidence (L2 to L3):

- Proven (2026-11-29): `create` (LXC), `start`, `stop`, `destroy` for service
  tier guests, with prestate checks, config verification and destroy-rollback
- Next recipe classes: pfSense `vlan_create` / `rule_add` (via a scoped
  pfSense provisioner identity, distinct from the read-only observer),
  Proxmox `vm_from_cloud_image`, `bridge_vlan_aware` (protected tier:
  hash-approved per change, always)
- Guests join the fleet pool at birth; pool-scoped ACLs make rebuilds and
  fleet growth permission-free

## Stage 5: 24/7 management (L4)

The always-on runtime (local LLM compute) runs the loop: observe, triage,
propose, execute within approved recipes, verify, report; dashboards,
backup assurance, and the investigation workflow round it out. The operator's
ongoing role: policy, audit, escalations.

## The one-stop deployment target

When stages 1 to 4 are stable, the install collapses to:

```
1. install Proxmox (Stage 0)
2. paste the PVE script      -> secrets print once
3. paste the pfSense script  -> key prints once
4. open the agent conversation: "build my network"
```

The agent discovers, proposes, gets the single design approval, and builds.
Everything above Stage 0 is either paste-able, agent-executed within the
ladder, or explicitly human-gated with the reason recorded.

## Current implementation status (2026-11-29)

- Stage 0-1 (PVE side): **done and hardened by tonight's flight**; the
  pfSense script is v1, introspective, iterating against the operator's CE
  2.9.2 console output
- Stage 2: the Proxmox read surface exists (guest inventory, tasks,
  storage, node); the pfSense read repair (pfREST 403) is queued
- Stage 3-4: the create/start/stop/destroy recipe classes are live and
  flight-proven; the pfSense recipe classes and the design-delta proposer are
  the next builds
- Stage 5: the harness loop exists for status/backup skills; the 24/7
  packaging is the December gate work
