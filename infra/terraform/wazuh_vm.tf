# Adopted Wazuh SIEM VM (VMID 110, observed stopped via the read-only API).
#
# This resource ADOPTS the existing guest. It deliberately has no clone block:
# an apply without a prior import would fail closed on the duplicate VMID
# instead of silently replacing anything. The bootstrap.sh Wazuh installer runs
# INSIDE the VM only, never on the hypervisor.
#
# Adoption workflow (manual operator shell, see README "Adopting VM 110"):
#   terraform import -var deploy_wazuh_vm=true 'proxmox_virtual_environment_vm.wazuh[0]' proxmox/110
# Then align this block with the imported config until the plan shows only the
# intended changes. count = 0 by default keeps the default plan a no-op.
resource "proxmox_virtual_environment_vm" "wazuh" {
  count     = var.deploy_wazuh_vm ? 1 : 0
  name      = var.wazuh_vm_name
  node_name = var.pve_node_name
  vm_id     = var.wazuh_vm_id

  # Observed state is stopped. Starting the guest is a separate reviewed
  # change, not a side effect of adoption.
  started    = false
  protection = true

  lifecycle {
    prevent_destroy = true
  }

  cpu {
    cores = var.wazuh_cores
  }

  memory {
    dedicated = var.wazuh_memory_mb
  }

  disk {
    datastore_id = var.pve_datastore
    interface    = "scsi0"
    size         = var.wazuh_disk_gb
  }

  network_device {
    bridge  = var.pve_bridge
    vlan_id = var.pve_vlan_id
  }
}
