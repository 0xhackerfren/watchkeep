
# Engineering handoff — JÄGER Infrastructure Operator (MVP)

**Purpose:** Implementation brief for a coding agent once Proxmox/pfSense/NAS/Wazuh are stable. This is a development instruction set, **not permission** to change live network infrastructure. Build from sanitized mock contracts first.

## Mission and acceptance boundary

Build a composable, versioned `infrastructure-operator` harness using the **existing** JÄGER SDK, trait registry, missions and Petri-net workflow rules. Do not start a competing orchestration framework. On the Mac mini, a dedicated restricted service continuously collects authorized read-only infrastructure facts, identifies incidents and drift, prepares sourced investigations, and produces daily reports. An independent broker must ensure all production mutations fail even if the model, prompts or telemetry are malicious.

### User-facing MVP journeys

1. **Status:** inventory Proxmox host/VM/storage, Wazuh agents/alerts, NAS/storage and configured health probes; every field has source and freshness.
2. **Investigate:** correlate Wazuh security events with Proxmox VM metadata and passive firewall/uptime signals; produce a timestamped hypothesis and source links; allow unknown/uncertain outcomes.
3. **Explain drift:** compare sanitized baseline and latest typed configuration facts; highlight changes with no secrets or entire raw config files.
4. **Assure recoverability:** report backup status and separately report last **tested** restore, including unprotected services.

### Explicit non-goals

No live VM stop/delete/create, host patching, firewall change, NAS deletions, endpoint isolation, unrestricted SSH, live shell execution, arbitrary HTTP fetch, direct password rotation, customer production logs or external SaaS control plane in MVP. Plan-only suggestions are allowed but cannot call an executor.

## Required components (adapt language to existing SDK)

```text
jager-infra/
  contracts/           # versioned schemas for assets, observations, incidents, sources, plans
  traits/              # infra-observer, secops-triage, backup-assurance, evidence-capture
  harnesses/           # recursive infrastructure-operator recipe for existing JÄGER framework
  adapters/            # proxmox, wazuh, pfsense-passive, nas, uptime
  broker/              # independent identity/policy/audit/approval service
  workflows/           # collect -> normalize -> correlate -> investigate -> summarize
  dashboard/           # uptime/status/incidents/evidence
  collectors/          # queue, heartbeat, rate limiting, retries, freshness
  policies/            # deny-by-default role/tool/target allowlist
  tests/               # contracts, fakes, injection, policy negatives, recovery
  infra/               # local Mac service, secrets setup guide, observability
  docs/                # deployment, incident-response, threat model, recovery
```

### Schemas (canonical, versioned)

```json
{
  "observation_id": "uuid",
  "schema_version": "1.0",
  "source_id": "site-1/pve01",
  "adapter_version": "0.1.0",
  "kind": "guest.status",
  "subject_id": "vm/100",
  "source_time_utc": "2026-12-01T12:00:00Z",
  "collected_time_utc": "2026-12-01T12:00:02Z",
  "freshness_ttl_seconds": 300,
  "state": "healthy|degraded|unreachable|unknown|stale",
  "verification": "api-authenticated|syslog-unauthenticated|synthetic",
  "classification": "internal",
  "redacted": true,
  "evidence_digest": "sha256:...",
  "summary_fields": { "running": true }
}
```

Data types above are illustrative. In implementation, `state` is **one** enumerated value, not a combined string. Store large original records in access-controlled evidence storage rather than in model context. Link stable source IDs/digests and timestamps. Avoid raw IPs, user IDs, tokens, passwords and client metadata in external-model calls by default.

### Adapter contracts and privileges

| Adapter | Minimum typed reads | Access model | Prohibited for MVP |
|---|---|---|---|
| Proxmox | node metrics, guests, status, task history, storage, backup task outcomes | privilege-separated API token limited to necessary paths/roles; TLS | VM start/stop/delete, root SSH, console proxy |
| Wazuh | agent health, bounded alert queries, rule references | dedicated read-only API role, query time/size limits | active response, remote command, rule writes |
| pfSense | passive syslog, gateway/probe status, redacted exported inventory | dedicated collector or operator-generated sanitized data | admin API, direct firewall configuration writes |
| NAS | free space, share health, last test restore, backup status | dedicated read-only service identity | read entire share, delete data, create writable share |
| Uptime/metrics | independent reachability/latency and timestamps | fixed probe targets | arbitrary network scanning or URL fetching |

**pfSense caution:** CE/Plus and Netgate Nexus eligibility must be verified on the actual host. Do not quietly add third-party pfREST or broad pfSense SSH credentials as a shortcut.

### Service-to-service trust rules

- Host broker and agent under a dedicated restricted OS account/container/VM on Mac mini; broker secret storage isolated from LLM process and agent-generated code.
- Explicit target and port allowlists; no general egress; no hostname/URL dereference based on telemetry text.
- TLS hostname/certificate verification; independent service credentials per system; rotation and revocation documented.
- If remote MCP HTTP is necessary, use authenticated transport and proper client authorization. Prefer local IPC for co-resident internal components. An exposed MCP endpoint is not an access-control architecture.
- Preprocessing rejects oversize inputs, drops disallowed fields, escapes untrusted text and stores source/time/classification metadata.
- Queue jobs bounded per source and per incident; timeouts, retries with jitter/backoff, deduplication, dead-letter queue.
- Degraded, stale or missing evidence must be visible; do not fabricate success, root cause or compliance state.

### Broker safety requirements

The broker is code, **not a model prompt**. In December, any mutation is denied by default. Architecture must support future narrow approved recipes, but those implementations remain dormant:

`proposal -> policy evaluate -> human exact-diff approval -> recheck target/version -> deterministic recipe -> independently verify -> audit/rollback plan`.

For every denied call record actor, tool, target, policy version, reason, timestamp and correlation ID without leaking credentials or full raw payloads. Test fake approvals in log bodies and invalid signatures; they must have zero authority.

### Workflow state machine

- `scheduled -> collecting -> normalized -> investigating -> reported -> closed`
- On missing source: `collecting -> degraded` + separate recovery/freshness alert; not `healthy`.
- On denial: `investigating -> proposal_saved` (never `executing` in MVP).
- A manual reviewer can mark an incident resolved and add an interpretation; they cannot change source facts.

## Sprint tasks / order

**Day 8:** inspect and pin JÄGER SDK interfaces; define schemas; broker deny-all; mock adapters and CI.

**Day 9:** Proxmox scoped API adapter, inventory/status/backup results and fixtures.

**Day 10:** Wazuh bounded queries and passive pfSense log normalization, hostile event fixtures.

**Day 11:** NAS/monitoring adapter and source-linked incident state machine.

**Day 12:** status UI, digest, evidence export, independent heartbeat, freeze indicator.

**Day 13:** adversarial tests (see `SECURITY_REVIEW.md`), outage/replay/flood/secret fixture tests.

**Day 14:** service packaging and deployment on Mac; run documented `make dev`, `make test`, `make security-test`, `make smoke` (or repository-equivalent commands); 24-hour smoke test; extend to a real 14-day burn-in.

**Scope-cut rule:** prioritize broker + Proxmox + Wazuh + monitoring and one excellent investigation over incomplete support for 10 systems.

## Release acceptance

- [ ] All production API identities independently verified as incapable of mutation, including when compromised.
- [ ] 100% of defined mutation-negative tests denied; approval spoof/replay/log prompt injections inert.
- [ ] Source events use timestamps, provenance, sensitivity and freshness; no `missing=healthy` mistake.
- [ ] Daily digest can be reproduced from a sanitized offline fixture set and produces supporting evidence IDs.
- [ ] Broker service restart cannot resume privileged mutations; kill switch and secret revocation documented.
- [ ] CI includes lint/types/tests/dependency/secret scan; no hardcoded tokens or SSH passwords.
- [ ] Time/resource budgets observed on Mac; model inference concurrency and monetary spend bounded.
- [ ] Internet loss and Proxmox loss generate deterministic degraded states, not fabricated remediations.
- [ ] System runs 24 hours without interruption as a **smoke test**, then goes through at least 14 days of tracked burn-in before inviting users.

## Copy/paste implementation prompt

> Implement the JÄGER Infrastructure Operator read-only MVP according to `AGENT_HANDOFF.md` and `MASTER_PLAN.md`. First inspect the current JÄGER SDK and describe integration points; do not invent existing interfaces. Create contracts and fake adapters before live integrations. Keep model reasoning isolated from broker permissions. Do not modify production pfSense, Proxmox bridges, storage, firewall rules or secrets. Use read-only scoped Proxmox and Wazuh identities only after review. Build a repeatable sanitized demonstration with a failed-login finding, sourced investigation, daily digest, and prompt-injection negative test. Report completed work and evidence for each acceptance gate. Any live mutation requires a separately approved future change ticket.
