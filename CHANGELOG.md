# Changelog

All notable changes to WATCHKEEP are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/); versioning follows
[SemVer](https://semver.org/).

## 1.0.0 - TBD (New Year ship)

### Added

- Authenticated local dashboard.
- `watchkeep init` wizard with CA capture.
- Digest reports.
- MCP sensors: pfSense firewall/NAT/DHCP summaries and Wazuh
  security-event summary, with plans run through the registry.
- Always-on watcher triage with SQLite incident store and ntfy/webhook
  notifications.
- `watchkeep_history` MCP tool.
- Demo mode and `doctor --live`.
- Docker and compose deployment, PyPI and GHCR release pipeline, and
  Proxmox CT one-liner.
- Write-surface protected-class hardening with full write journaling.
- Scrub pipeline hardening and gitleaks secret scanning.

### Changed

- Documentation corrections to match the implemented surface.

## Unreleased

### Added

- Apache-2.0 license, contribution guide, and this changelog.
- Fleet manifest v2: optional `data_disks`, per-guest `template_id`, top-level
  `network` section, placeholder validation, and reconcile drift on disk size
  (reported) in addition to cores and memory.
- `watchkeep fleet plan` CLI: reconciles a manifest against live inventory and
  emits executor change files for `scripts/run_provision.py`.
- `watchkeep_fleet_plan` MCP tool and the `fleet_reconcile` harness skill:
  manifest reconciliation is available read-only over MCP.
- Configurable protected VMID set via `WATCHKEEP_PROTECTED_VMIDS` (default
  `100`), honored by the writer, change-control tiers and the host shim.
- Configure recipe support for `cores` and `memory_mb` with verified rollback
  in the provisioning executor.
- `deploy/systemd/watchkeep.service.example` for 24/7 operation on Linux.
- `fleet.example.yaml`: templated reference home network (pfSense, NAS,
  Frigate NVR, Wazuh, Tailscale, Uptime Kuma) with placeholder values only.
- CI: secret scanning with gitleaks and Dependabot for pip and GitHub Actions.

### Changed

- Documentation rewritten to match the implemented surface: read-only
  observation plus the ADR 0005 readwrite mutation mode and executor recipes.
  Dated execution history moved under `docs/history/`.
- Guest bootstrap scripts (`deploy/guests/`) take site values (NAS address,
  export subnet) from arguments or environment instead of baking them in.
- `pyproject.toml` declares `pyyaml` as a core dependency and single-sources
  the package version.
- Terraform under `infra/terraform/` is documented as the alternative path;
  the YAML fleet manifest is canonical.
- The dry-run printer dispatch adapter moved to `examples/print-dispatch/` as
  a standalone example of the dry-run, ledger, no-retry pattern; the full
  print pipeline now lives in its own project.

### Fixed

- The expected MCP tool sets in tests and the stdio check are derived from the
  tool registry, so the registry and the exposed surface cannot drift.
- Drift detection scope is stated accurately (cores, memory, power state;
  disk drift reported, never auto-applied).
