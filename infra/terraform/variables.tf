variable "proxmox_endpoint" {
  description = "Verified HTTPS Proxmox API endpoint; never a WAN address"
  type        = string
  validation {
    condition     = can(regex("^https://", var.proxmox_endpoint))
    error_message = "Use an HTTPS Proxmox endpoint."
  }
}

# ---------------------------------------------------------------------------
# Shared node placement. Defaults reflect what the read-only observer API
# reported on 2026-11-29: node "proxmox", datastore "local-lvm". Bridge and
# VLAN values are still operator-verified physical inventory, not assumptions.
# ---------------------------------------------------------------------------
variable "pve_node_name" {
  description = "Proxmox node hosting the WATCHKEEP guests (observed via read-only API as 'proxmox')"
  type        = string
  default     = "proxmox"
}

variable "pve_datastore" {
  description = "Datastore for guest disks (observed as 'local-lvm' with ~813 GiB free); confirm capacity before activation"
  type        = string
  default     = "local-lvm"
}

variable "pve_bridge" {
  description = "Network bridge for guest adapters; must be the verified Servers/LAN trunk, never the WAN bridge"
  type        = string
  default     = "vmbr0"
}

variable "pve_vlan_id" {
  description = "VLAN tag for guest adapters; 0 means untagged on the bridge; verify against physical inventory before activation"
  type        = number
  default     = 0
}

# ---------------------------------------------------------------------------
# Adopted Wazuh SIEM VM (VMID 110, observed stopped, Wazuh not yet installed).
# deploy_wazuh_vm gates apply/import only; import into state happens first.
# ---------------------------------------------------------------------------
variable "deploy_wazuh_vm" {
  description = "Apply gate for the adopted Wazuh VM; import proxmox/110 first, keep false until the plan is operator-approved"
  type        = bool
  default     = false
}

variable "wazuh_vm_id" {
  description = "VMID of the existing Wazuh VM (observed via read-only API as VMID 110)"
  type        = number
  default     = 110
}

variable "wazuh_vm_name" {
  description = "Name of the existing Wazuh VM (observed as 'wazuh')"
  type        = string
  default     = "wazuh"
}

variable "wazuh_cores" {
  description = "vCPU cores for the Wazuh VM per the Wazuh sizing runbook"
  type        = number
  default     = 4
}

variable "wazuh_memory_mb" {
  description = "Dedicated RAM in MiB for the Wazuh VM (8192 per the Wazuh quickstart for 1-25 agents)"
  type        = number
  default     = 8192
}

variable "wazuh_disk_gb" {
  description = "Disk size in GiB for the Wazuh VM; growth is applied only as a reviewed plan"
  type        = number
  default     = 80
}

# ---------------------------------------------------------------------------
# New NAS VM (VMID 120). The VMID 110 slot the architecture draft reserved for
# the NAS is already occupied by the adopted Wazuh VM, so the NAS takes the
# next free service ID.
# ---------------------------------------------------------------------------
variable "deploy_nas_vm" {
  description = "Apply gate for the NAS VM; keep false until the plan is operator-approved"
  type        = bool
  default     = false
}

variable "nas_vm_id" {
  description = "VMID for the new NAS VM"
  type        = number
  default     = 120
}

variable "nas_vm_name" {
  description = "Name of the new NAS VM"
  type        = string
  default     = "nas"
}

variable "nas_template_id" {
  description = "VMID of a prebuilt Debian 12 cloud template on the target node; required only when deploy_nas_vm is true"
  type        = number
  default     = 9000
}

variable "nas_cores" {
  description = "vCPU cores for the NAS VM per the capacity plan"
  type        = number
  default     = 2
}

variable "nas_memory_mb" {
  description = "Dedicated RAM in MiB for the NAS VM (3072 per the capacity plan; simple Samba, no ZFS)"
  type        = number
  default     = 3072
}

variable "nas_os_disk_gb" {
  description = "OS disk size in GiB for the NAS VM"
  type        = number
  default     = 24
}

variable "nas_data_disk_gb" {
  description = "Separate data disk size in GiB for the NAS VM (shares live here, not on the OS disk)"
  type        = number
  default     = 150
}

# ---------------------------------------------------------------------------
# Unprivileged LXC service containers (Tailscale subnet router, Uptime Kuma).
# The Tailscale auth key and approved subnet routes are operator secrets
# configured inside the guest, never in this repository.
# ---------------------------------------------------------------------------
variable "deploy_tailscale_ct" {
  description = "Apply gate for the Tailscale LXC; keep false until the plan is operator-approved"
  type        = bool
  default     = false
}

variable "tailscale_ct_id" {
  description = "VMID for the Tailscale LXC"
  type        = number
  default     = 130
}

variable "tailscale_ct_name" {
  description = "Hostname of the Tailscale LXC"
  type        = string
  default     = "tailscale"
}

variable "deploy_uptime_ct" {
  description = "Apply gate for the Uptime Kuma LXC; keep false until the plan is operator-approved"
  type        = bool
  default     = false
}

variable "uptime_ct_id" {
  description = "VMID for the Uptime Kuma LXC"
  type        = number
  default     = 131
}

variable "uptime_ct_name" {
  description = "Hostname of the Uptime Kuma LXC"
  type        = string
  default     = "uptime-kuma"
}

variable "lxc_template_file" {
  description = "Volume ID of an LXC OS template on the 'local' datastore; staged with pveam (available version observed 2026-11-29: debian-12-standard_12.12-1)"
  type        = string
  default     = "local:vztmpl/debian-12-standard_12.12-1_amd64.tar.zst"
}

variable "ct_cores" {
  description = "vCPU cores for each service LXC"
  type        = number
  default     = 1
}

variable "ct_memory_mb" {
  description = "Dedicated RAM in MiB for each service LXC (1 GiB per the capacity plan)"
  type        = number
  default     = 1024
}

variable "ct_disk_gb" {
  description = "Root disk size in GiB for each service LXC"
  type        = number
  default     = 8
}
