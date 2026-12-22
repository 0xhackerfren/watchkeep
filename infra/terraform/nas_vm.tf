# New NAS VM (VMID 120).
#
# Minimal Debian + Samba per docs/ARCHITECTURE.md. Share layout, ACLs and
# backup staging are provisioned inside the guest after first boot, never from
# this file. The OS disk and the data disk are separate volumes so the OS can
# be rebuilt without touching share data.
#
# Requires a prebuilt Debian 12 cloud template whose VMID is var.nas_template_id
# (build steps in README). count = 0 by default keeps the default plan a no-op.
resource "proxmox_virtual_environment_vm" "nas" {
  count     = var.deploy_nas_vm ? 1 : 0
  name      = var.nas_vm_name
  node_name = var.pve_node_name
  vm_id     = var.nas_vm_id

  # Created stopped. The operator configures shares and backup staging from
  # the guest console, then starts it as a reviewed change.
  started    = false
  protection = true

  lifecycle {
    prevent_destroy = true
  }

  clone {
    vm_id = var.nas_template_id
    full  = true
  }

  cpu {
    cores = var.nas_cores
  }

  memory {
    dedicated = var.nas_memory_mb
  }

  disk {
    datastore_id = var.pve_datastore
    interface    = "scsi0"
    size         = var.nas_os_disk_gb
  }

  disk {
    datastore_id = var.pve_datastore
    interface    = "scsi1"
    size         = var.nas_data_disk_gb
  }

  network_device {
    bridge  = var.pve_bridge
    vlan_id = var.pve_vlan_id
  }
}
