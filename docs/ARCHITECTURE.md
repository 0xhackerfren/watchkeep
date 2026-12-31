# WATCHKEEP system architecture (MVP)

**Planning baseline updated December 6, 2026.** See [project definition](PROJECT_DEFINITION.md), [hardware strategy](HARDWARE_STRATEGY.md) and [ADR 0003](adr/0004-consumer-hardware-baseline.md). Physical roles below are a deployment plan; verify actual inventory and live state separately.

## Physical roles

```mermaid
flowchart TD
  ISP["ISP / verified upstream"] --> Firewall["pfSense guest"]
  subgraph Host["Desktop-class Proxmox host"]
    Firewall
    Services["NAS, Wazuh and optional NVR guests"]
  end
  Firewall --> LAN["Managed LAN and existing VLANs"]
  Services --> LAN
  LAN --> Runtime["Windows bootstrap / later always-on local runtime"]
  Services --> Recovery["Physically independent backup target"]
```

The approximately 32 GiB RAM and 1 TB donor SSD in earlier plans are estimates. Guest IDs are historical examples and conflict across older docs (including Wazuh/NAS allocation); reconcile actual inventory and Terraform definitions before provisioning. Preserve VM 100 protections from ADR 0002 until an explicit configurable protected-resource policy replaces them. Do not infer that a listed NAS, NVR or backup is deployed.

The Calix fallback Wi-Fi path requires independent verification with pfSense unavailable. Do not assume an ISP-managed AP is a routing fallback; provisioning may also alter its configuration after reconnection.

The actual bridge names, IPs, VLAN parent NICs, upstream routing and downstream switch port tagging MUST be verified from physical inventory, never copied blindly from examples. Preserve current Trusted, Management and streaming VLAN 80 and existing Calix GigaSpire behaviors. Run the network parity/deny matrix before adding new VLANs or IPS/DNSBL.

## RAM planning, not promised resource isolation

| Workload | Nominal RAM | Notes |
|---|---:|---|
| pfSense | 4 GiB | 2 vCPU starting point; benchmark Suricata later |
| NAS | 3 GiB | Simple Debian SMB, not virtualized ZFS pool on sparse virtual disks |
| Wazuh | 8 GiB | 4 vCPU and bounded retention; lab telemetry only |
| Tailscale | 1 GiB | Could be CT/VM; isolate auth keys |
| Uptime Kuma | 1–2 GiB | Independent reachability probe desirable |
| PVE host and free capacity | ~14–15 GiB | Avoid overcommit and leave disk I/O headroom |

This base budget excludes NVR, local inference and research VMs. GPU inference on a workstation or Mac has a separate memory/context budget. Use [measured upgrade triggers and recording storage calculations](HARDWARE_STRATEGY.md) before changing allocations. No enterprise chassis, 64–128 GiB upgrade, dedicated firewall or multi-node cluster is required by this baseline.

## Agent planes

- **Data plane:** Proxmox read-only token, Wazuh read-only API, Tailscale control-plane API (counts only, ADR 0006), passive pfSense syslog/metrics, NAS/backup stats; source-bound records with timestamp, freshness, redaction, limits.
- **Reasoning plane:** an MCP client (Cursor or another local agent) plans against the read surface; the deterministic harness and skills run without a model. A supervised local runtime and JÄGER distributed integration are roadmap work.
- **Control plane:** the fleet manifest (`fleet.yaml`, gitignored) declares desired state; `watchkeep fleet plan` diffs it against live inventory and emits executor change files. The MCP write surface (readwrite mode, ADR 0005) covers direct CRUD under guards; the executor path adds backup, verification and rollback.
- **Authorization plane:** observation uses a read-only broker. Mutations flow through `change_control` (policy check, verified backup, apply, verify, restore) or the guarded writer; the protected class needs an exact approved plan hash at every autonomy level. See [ADR 0002](adr/0002-agent-write-authority.md).
- **Presentation plane:** CLI/MCP reports, evidence-first summaries and stale/unknown states; a remote authenticated dashboard remains roadmap work.
- **Recovery plane:** local keyboard/console, firewall rollback media, independent backup target; not dependent on WATCHKEEP or Proxmox being online.

```mermaid
flowchart TD
  subgraph agentHost["Agent host"]
    Manifest["fleet.yaml"] --> FleetPlan["watchkeep fleet plan"]
    MCP["watchkeep-mcp"]
  end
  FleetPlan -->|"change files"| Executor["Executor process"]
  Executor -->|"backup, apply, verify, rollback"| PVE["Proxmox API"]
  MCP -->|"reads always"| PVE
  MCP -->|"writes in readwrite mode"| PVE
  Executor --> Journal["Private JSONL journals"]
  MCP --> Journal
```

## Threat and product boundary

For future execution: proposals pass deterministic scope checks, exact-plan approval where required, verified backup, bounded apply, independent postconditions and recovery. See [ADR 0002](adr/0002-agent-write-authority.md) for write authority and [SECURITY_REVIEW.md](SECURITY_REVIEW.md) for the threat model and release-blocker tests. A separate process boundary is a design requirement, not proof that the current host is isolated.

Treat VM names, events, tool output, log lines, and attached documents as hostile, not program instructions. Avoid arbitrary URL fetch, arbitrary code execution, generic SSH, broad administrator tokens, unbounded SIEM search, secret ingestion, and unvalidated automatic remediation. No customer infrastructure in the home lab.

## Failure domains and later distribution

The firewall, NAS and other guests share a host failure domain. Keep tested recovery outside that host. A separate runtime can detect host loss but still shares any common switch, power and internet dependencies. Record those dependencies and avoid circular boot requirements (for example, NAS guest disks dependent on that same NAS guest).

Phase 2 proves one local runtime first. Phase 3 reuses JÄGER distributed workers with versioned site/asset/job identities, durable job state, bounded retries, idempotency, per-target coordination and state-bound approvals. Network partitions or duplicate deliveries must never grant additional authority. An extra worker or Proxmox node does not establish automatic failover. See [delivery gates](PROJECT_DEFINITION.md).

## References

- [Netgate: pfSense on Proxmox](https://docs.netgate.com/pfsense/en/latest/recipes/virtualize-proxmox-ve.html)
- [Netgate: VirtIO checksum offloading](https://docs.netgate.com/pfsense/en/latest/virtualization/virtio.html)
- [Wazuh quickstart sizing](https://documentation.wazuh.com/current/quickstart.html)
