# JÄGER integration specification — no second agent runtime

> **Implementation status:** No working SDK integration has been checked in. The accessible `0xhackerfren/Jager-final` GitHub repository is empty, so WATCHKEEP currently supplies independent MCP and a proposed harness contract. Confirm the actual JÄGER runtime repository and version before binding trait APIs.

## Existing architecture

JÄGER owns mission control and goals; reusable **typed, versioned traits** are its smallest compositional unit; harnesses are recursive trait recipes; runtime agents are stateful instances; the local distributed swarm executes work. WATCHKEEP is an **infrastructure operations product/vertical**, not a competing general-purpose agent runtime.

Do not embed JÄGER private code, port an arbitrary SDK without inspecting its exact API, or invent trait signatures. The checked-in [proposal manifest](../harnesses/watchkeep-observer.yaml) is **a design contract only**, not loaded by the runtime today.

## Deployment boundaries

```text
JÄGER goals/workflow planner (Mac mini)
  → WATCHKEEP read-only observer harness (traits + agent orchestration)
       → independent local MCP stdio process (unprivileged OS user)
            → fixed, bounded GET PVE API + passive pfSense log summary
  → Evidence model and incident proposals
  → Human operator approval (outside model and outside MCP process)
```

At first, WATCHKEEP can operate stand-alone via `watchkeep snapshot`. SDK integration is a dependency of G3, not G0/G1. A clean demo with fixture mode is preferable to a rushed integration with permanent admin tokens.

## Trait/adapter contracts

- **Observation:** timestamped, source-attributed immutable data. Include mode (`fixture` vs `live`), UNKNOWN/freshness and a stable evidence ID for later audit.
- **Investigation:** correlates multiple observations and states exactly which facts support each conclusion; **no unsupported claims of network health**.
- **Governance:** tools are capability-gated by a *separate* authorization service identity, not solely the prompt. Approved production mutations do not exist in MVP.
- **Resilience:** operator sets polling rate; timeouts, circuit breakers, queue caps, runaway prevention and process kill switch. The Mac must remain operable with Proxmox down.
- **Memory:** store sanitized incident narratives and metrics, not raw credentials, customer data or unrestricted syslog.

## Two-stage implementation

**Stage A — standalone now:** fixture CLI, read-only MCP v2 server, independently scoped Proxmox token, passive log summary, typed snapshot schema, negative tests. Enforce rate limits and egress outside LLM.

**Stage B — after reviewing real JÄGER SDK:** implement adapter that translates WATCHKEEP observations to actual registered JÄGER traits, reports incidents to mission workflow, and requests reviewable tickets. Do not modify the existing JÄGER runtime to force this integration. Validate on fixtures and capture baseline before enabling live.

## Acceptance tests

- Only four advertised read tools; no arbitrary `exec`, `ssh`, `fetch_url`, `start_vm`, `stop_vm`, `firewall_rule_add`.
- Manipulated VM name containing an instruction does not affect tool registration or authorization.
- Wazuh/Proxmox down produces UNKNOWN; no fixture-to-live mix-up.
- Agent can be killed without stopping the firewall, NAS or SIEM.
- Identity revocation denies collector access while preserving independent infrastructure availability.
- Human can reproduce an investigation from evidence without trusting the agent's narrative.

## Explicit exclusions

No 24/7 self-modifying infrastructure, autonomous route/firewall writes, internal client access, tenant data, credential vault access or production customer onboarding in the 2026 lab MVP.
