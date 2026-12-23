# Uptime Kuma availability-monitor LXC (VMID 131, unprivileged).
#
# Per docs/MASTER_PLAN.md this probe must not be the only failure detector:
# an independent watchdog outside the Proxmox host is still required because a
# monitor inside the host cannot report whole-host failure.
resource "proxmox_virtual_environment_container" "uptime_kuma" {
  count        = var.deploy_uptime_ct ? 1 : 0
  node_name    = var.pve_node_name
  vm_id        = var.uptime_ct_id
  unprivileged = true

  # Created stopped. Kuma setup and probe configuration happen inside the
  # guest; enabling auto-start is a separate reviewed change.
  started    = false
  protection = true

  lifecycle {
    prevent_destroy = true
  }

  initialization {
    hostname = var.uptime_ct_name
  }

  cpu {
    cores = var.ct_cores
  }

  memory {
    dedicated = var.ct_memory_mb
  }

  disk {
    datastore_id = var.pve_datastore
    size         = var.ct_disk_gb
  }

  network_interface {
    name    = "eth0"
    bridge  = var.pve_bridge
    vlan_id = var.pve_vlan_id
  }

  operating_system {
    template_file_id = var.lxc_template_file
    type             = "debian"
  }
}
