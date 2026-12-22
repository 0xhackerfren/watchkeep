# Tailscale subnet-router LXC (VMID 130, unprivileged).
#
# Scoped remote access only: the tailnet auth key and the approved subnet
# routes are operator secrets applied inside the guest after first boot, never
# in this repository. /dev/net/tun is passed through so the unprivileged
# container can create its WireGuard tunnel device.
resource "proxmox_virtual_environment_container" "tailscale" {
  count        = var.deploy_tailscale_ct ? 1 : 0
  node_name    = var.pve_node_name
  vm_id        = var.tailscale_ct_id
  unprivileged = true

  # Created stopped. `tailscale up` with approved routes happens inside the
  # guest; enabling auto-start is a separate reviewed change.
  started    = false
  protection = true

  lifecycle {
    prevent_destroy = true
  }

  initialization {
    hostname = var.tailscale_ct_name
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

  device_passthrough {
    path = "/dev/net/tun"
    mode = "0666"
  }
}
