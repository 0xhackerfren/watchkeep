# WATCHKEEP: project definition and delivery phases

**Decision baseline:** December 6, 2026. This defines the intended product; it is not a deployment or readiness claim.

## Purpose

WATCHKEEP is a self-hosted infrastructure operations system that helps an operator understand, investigate, provision and eventually maintain a network through evidence-backed workflows. It starts with a real home lab on desktop-class Proxmox hardware, matures into one continuously running local agent, and later integrates with the existing JÄGER distributed runtime for enterprise deployments.

The product should reduce time spent assembling infrastructure context, repeating setup work, diagnosing outages and checking recoverability. Success is a reproducible operational result with evidence and a recovery path. Buying a rack of servers is not a project milestone.

## Who it serves and what they need

| Initial user | Friction | Intended workflow | Measure |
|---|---|---|---|
| Home-lab operator | Several consoles and incomplete context | Ask for status and receive sourced facts, unknowns and next actions | Time to useful diagnosis; stale-source rate |
| Infrastructure engineer | Repeated service setup and configuration drift | Propose and verify a bounded provisioning recipe | Successful verified jobs; operator intervention time |
| Security operator | Alerts lack asset and network context | Investigate with source-linked timelines | Evidence completeness; reviewer agreement |
| Small IT team / design partner | Backups exist but recovery is uncertain | Track protected assets and demonstrate restores | Restore success; measured RPO and RTO |

Business hypotheses require interviews and pilot measurements. Self-hosting, lower operating effort and controlled changes are potential buyer benefits, not validated demand or revenue forecasts. See [business planning](BUSINESS_AND_SOC2.md).

## Scope and boundaries

- Observe Proxmox, pfSense, NAS, backups and Wazuh first. Add NVR/home automation health as integrations with explicit contracts.
- Keep household routing, storage and essential services useful while the agent is stopped or inference is unavailable.
- Keep read-only observation separate from privileged execution. Reuse the existing JÄGER runtime and integration contracts; verify its interfaces before coding against them.
- Use consumer compute by default; choose capacity and reliability features from measured needs. See [hardware strategy](HARDWARE_STRATEGY.md).
- Keep each future customer deployment separate from the home lab, with distinct credentials, data, policies and recovery ownership.
- Do not promise autonomous remediation, high availability, security assurance or compliance from a fixture demonstration.

## Evidence baseline

The operator reports that Proxmox/pfSense are working and that a newer provisioning POC can create Proxmox servers. The location, commit, permissions, verification and rollback behavior of that newer POC have not been inspected in this documentation update.

At inspected commit `e5aa9bb2a9c757e48716ebd9beadb5ed4a640edd`, this repository contains read-only adapters/MCP tools, a deterministic harness without a language model, and a change-control core accepting a backend interface. It does not contain a wired production provisioning executor or a verified distributed JÄGER integration. These are separate evidence categories; reconcile the POC before claiming implementation parity.

## Five delivery phases


| Phase | Deliverable | Exit evidence |
|---|---|---|
| 1. Working system | Reconcile current repo and provisioning POC; repeat one useful observe/investigate workflow and one scoped disposable-service provisioning workflow | Reproducible fixture demo; scoped identities; resource budget; exact policy decision; verified result and recovery on controlled failure |
| 2. One local agent, 24/7 | Supervised local runtime on an always-on host, with bounded inference, durable state, secret handling and independent heartbeat | Reboot/restart recovery; network/source/model outages produce degraded status; 24-hour smoke followed by at least 14 days of recorded burn-in; resource/cost trends; tested restore |
| 3. Distributed runtime | Integrate execution and observation with the underlying JÄGER swarm architecture | Versioned contracts; durable jobs; deduplication/idempotency; exclusive per-target execution; worker-loss and partition tests; approvals remain scoped to exact target and plan |
| 4. Enterprise beta | Isolated customer-hosted design-partner deployments with support and onboarding | Client authorization; threat review; site separation; upgrade/rollback drills; incident/support ownership; pilot outcomes and agreed service objectives |
| 5. Commercial launch | Repeatable supported product with a viable operating model | Validated pricing and demand; documented licensing; release process; support capacity; measured reliability and margins; legal and security review |

Phase 1 provisioning is a target requirement, not a new write permission. Observation remains read-only by default. Service and protected changes follow [ADR 0002](adr/0002-agent-write-authority.md), including verified backups and protected-target exact-plan approval. This update authorizes no live infrastructure changes.

## Architecture responsibilities

| Plane | Responsibility | Failure behavior |
|---|---|---|
| Observation | Typed, bounded telemetry with source, timestamp and freshness | Missing data becomes UNKNOWN/stale |
| State and evidence | Asset identities, observations, proposals, job state and evidence references | Durable recovery; facts separate from model interpretations |
| Reasoning | Local agent proposes investigations and changes using bounded tools | Stop or degrade without changing routing or granting authority |
| Policy and execution | Deterministic target classification, distinct credentials, backups, verification and recovery | Deny unknown scope; surface rollback failure for manual recovery |
| Presentation | Status, evidence, progress, proposed changes and action history | Show age, uncertainty and interrupted jobs |
| Recovery | Independent backup and local console/runbooks | Works without WATCHKEEP or its hypervisor |

These are logical boundaries. Phase 2 does not need six servers or a distributed database. Select the smallest deployable state store that meets durability needs; do not invent an existing database API.

## Measurement and research

Record manual baseline time and agent-assisted time for the same tasks, successful verifications, failed/rolled-back jobs, operator interventions, source freshness, inference latency, power and storage use. A controlled failure that is detected and recovered is valuable evidence; a confident but unsupported report is a failure.

Before selecting an autonomous planner or a distributed coordination method, produce a dated primary-source research review. Compare against deterministic workflows and a single-agent baseline, identify what the papers actually demonstrate, record limitations, and test locally with held-out outage/injection/partition cases. This documentation update checks infrastructure sizing references; it does not claim to complete that research review or establish research novelty.

## Engineering entry point

