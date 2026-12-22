# ADR 0003: Consumer hardware baseline with measured expansion

**Status:** Accepted planning direction, December 6, 2026. No hardware purchase or infrastructure migration executed.

## Context

The existing desktop-class Proxmox deployment is reported adequate for the home network. WATCHKEEP needs a stable test environment and a path to continuously running local operation. Rack hardware adds features and capacity, but its purchase does not demonstrate safe workflows, recoverability or product value.

## Decision

1. Retain the existing desktop-class Proxmox host. Enterprise server components are optional, justified by a measured constraint or explicit feature requirement.
2. Allocate essential services conservatively and measure concurrent load before adding NVR, SIEM retention, labs or inference.
3. Prioritize tested off-host recovery and power protection ahead of speculative compute/network upgrades.
4. Move the single-agent runtime to a suitable always-on host in phase 2, preferably outside the monitored Proxmox host's failure domain. Validate model memory and latency separately from collector resources.
5. Keep virtualized pfSense during the lab stage with documented host-reboot outage and manual recovery. Consider physical separation when an availability objective warrants a separately reviewed migration.
6. Treat a second host as additional capacity until quorum, storage, network and recovery tests establish an actual failover capability.
7. Enterprise beta requires a separate customer deployment and sizing review. The home-lab choice does not certify customer production suitability.

## Alternatives

- Buy a used rack server now: deferred because no measured need has been established; compare total power, noise, component condition and serviceability if reconsidered.
- Replace routing with a dedicated appliance immediately: deferred pending an availability requirement and reviewed migration plan.
- Put agent, NAS and backups on one host indefinitely: acceptable only as an explicitly limited experiment; does not meet independent recovery requirements.

## Consequences and review

Single-host maintenance still interrupts co-located services. Consumer platforms may limit ECC, remote console, PCIe lanes, RAM and disk expansion. These are recorded constraints rather than reasons to assume failure. Measure and revisit using [hardware strategy](../HARDWARE_STRATEGY.md), especially when entering phase 2, adding cameras, expanding retention or onboarding a customer.

This ADR changes hardware planning only. [ADR 0002](0002-agent-write-authority.md) continues to govern write authority. The five-phase roadmap is in [project definition](../PROJECT_DEFINITION.md).
