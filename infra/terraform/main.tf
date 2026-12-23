terraform {
  required_version = ">= 1.7.0"
  required_providers {
    proxmox = {
      source  = "bpg/proxmox"
      version = "~> 0.120.0"
    }
  }
}

# No resources here by design. The host bootstrap and production firewall
# cutover are manual until observed G1 parity, a rollback and change approval.
# PROXMOX_VE_API_TOKEN must be injected from a separate secret manager.
provider "proxmox" {
  endpoint = var.proxmox_endpoint
  insecure = false
}
