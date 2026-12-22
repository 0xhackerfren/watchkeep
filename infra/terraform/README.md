# Terraform on Proxmox - WATCHKEEP guest fleet as code (alternative path)

This directory defines the guest fleet as gated Terraform. It is the
**alternative** path: the canonical desired state is the YAML fleet manifest
(`fleet.example.yaml` copied to a gitignored `fleet.yaml`), reconciled by
`watchkeep fleet plan` and executed by the deterministic executor. Use
Terraform when you prefer HCL tooling; both paths are operator-gated and
never auto-applied. pfSense VM 100 is deliberately **not** managed here.

## Fleet definition (observed 2026-11-29 via read-only API)

| Guest | ID | Kind | Spec (defaults) | IaC mode |
|---|---|---|---|---|
| pfSense | 100 | VM | 2 vCPU / 4 GiB / 32-40 GiB, two VirtIO NICs on WAN + LAN bridges | **Manual only.** Running, protected. No Terraform resource, no import path in code; firewall interfaces stay approval-gated per ADR 0002. |
| Wazuh | 110 | VM | 4 vCPU / 8 GiB / 80 GiB, one NIC | **Adopted.** Exists stopped; import first, then drift-align. No clone block, `prevent_destroy`, PVE protection flag. |
| NAS | 120 | VM | 2 vCPU / 3 GiB / 24 GiB OS + 150 GiB data disk | **New.** Clone from a prebuilt Debian 12 cloud template. |
| Tailscale | 130 | LXC | 1 vCPU / 1 GiB / 8 GiB, unprivileged, `/dev/net/tun` passthrough | **New.** Subnet router; auth key and routes are operator secrets applied inside the guest. |
| Uptime Kuma | 131 | LXC | 1 vCPU / 1 GiB / 8 GiB, unprivileged | **New.** Availability monitor; an independent watchdog outside this host is still required. |

Numbering note: docs/ARCHITECTURE.md originally sketched NAS on 110 and Wazuh on 120. The node already has VMID 110 named `wazuh` (stopped placeholder), so the fleet follows observed reality: Wazuh stays 110, NAS takes 120. The architecture diagram was corrected to match.

Observed node capacity at planning time: 23.4 GiB RAM total, ~6.1 GiB in use with only pfSense running; `local-lvm` 816 GiB with ~813 GiB free. Full fleet allocation is 17 GiB guest RAM (4 + 8 + 3 + 1 + 1), leaving roughly 4 GiB headroom on the observed host. That is thinner than the 32 GiB planning assumption in docs/MASTER_PLAN.md; review before raising any allocation.

## Offline checks (no credentials)

```powershell
terraform fmt -check
terraform validate
```

`terraform init` was run once; the bpg/proxmox provider is pinned at 0.120.0 in `.terraform.lock.hcl` (committed). Do not assume newer provider versions preserve semantics.

## Operator shell environment

Never commit tokens, state or plans (all gitignored). In a manual operator shell:

```powershell
# From the operator secret store, not from this repository:
$env:PROXMOX_VE_API_TOKEN   = "<write-capable or read-only TF identity token>"
$env:TF_VAR_proxmox_endpoint = "https://<verified-management-address>:8006"
$env:SSL_CERT_FILE           = "C:\path\to\proxmox-ca.pem"   # Go TLS root store override for the pinned CA
```

The WATCHKEEP observer identity (`watchkeep@pve!observer`) is read-only by design: it can run plan and import but **cannot** apply. Applying requires a separate Terraform provisioning identity with only the rights needed for the gated resources, created per the least-privilege checklist in docs/RBAC.md. It is never injected into the WATCHKEEP MCP runtime.

## Safe progression

1. `terraform plan` with defaults: must report **no changes**. If it does not, stop and reconcile before anything else.
2. **Adopt VM 110** (state-only, no API write):
   ```powershell
   terraform import -var deploy_wazuh_vm=true 'proxmox_virtual_environment_vm.wazuh[0]' proxmox/110
   ```
   Then align `wazuh_vm.tf` with the imported config (real cores, memory, disk, bridge, cdrom) until the plan shows only intended changes. VM 110 was created from an Ubuntu 24.04 ISO per deploy/wazuh/README.md, so keep the cdrom block the import reveals until the ISO is no longer needed.
3. **Stage creation prerequisites** (documented operator steps, not automated here):
   - Build the Debian 12 cloud template for the NAS clone and record its VMID in `nas_template_id`.
   - Stage the LXC template with `pveam` and confirm the volume ID matches `lxc_template_file`.
4. **Plan the build** with gates on, save and hash it:
   ```powershell
   terraform plan -var deploy_wazuh_vm=true -var deploy_nas_vm=true -var deploy_tailscale_ct=true -var deploy_uptime_ct=true -out=tfplan-build
   Get-FileHash .\tfplan-build -Algorithm SHA256
   ```
5. **Approve the exact plan hash.** Proxmox writes are protected infrastructure: the operator approves this plan's SHA256, this plan only. A changed plan invalidates the approval.
6. **Apply from the operator shell** with the provisioning identity, covering the gated guests only - never VM 100:
   ```powershell
   terraform apply tfplan-build
   ```
7. **Bring guests up in order** (in-guest work, documented runbooks): start VM 110 and run `deploy/wazuh/bootstrap.sh` inside it; configure NAS shares plus ACLs inside VM 120; run `tailscale up` with approved routes inside CT 130; set up Kuma probes inside CT 131. Then run the G2 acceptance pass (docs/MIGRATION_ACCEPTANCE.md).

## Invariants

- Every resource is gated; the default plan is a no-op. Gates are flipped only in a manual operator shell, never by WATCHKEEP automation.
- Every guest resource carries `prevent_destroy` and (for adopted/new service guests) the PVE `protection` flag. Deletes are deliberate operator actions, not plan side effects.
- New guests are created **stopped**. Starting them, auto-start ordering after pfSense, and in-guest bootstrap are separate reviewed changes.
- No secret value (Tailscale key, SSH keys, tokens) is ever set from this directory; in-guest configuration happens from the operator's secret store.
- `terraform.tfstate`, `*.tfplan`, `terraform.tfvars` and `.terraform/` are local-only (gitignored): state carries infrastructure metadata.

## Current state

- Provider pinned and `.terraform` initialized; `terraform validate` passes.
- No `terraform.tfstate` existed before the VM 110 adoption import; check `terraform state list` for what has been adopted since.
- No Terraform-managed bridges, storage or firewall policies exist or will exist in this directory. Host networking and VM 100 stay manual.
