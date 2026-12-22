# ADR-0001 — Two-NIC shared-LAN bridge with independent host management

**Status:** Accepted provisionally, pending physical network inventory.

## Decision

Use a Proxmox host with two physical NICs: one dedicated *WAN bridge without host IP* attached only to pfSense's WAN VirtIO interface; one VLAN-aware LAN bridge attached to pfSense's LAN VirtIO interface and a separate Proxmox management IP or tagged management subinterface. Do not pass the LAN NIC exclusively through to pfSense.

## Rationale

- No new physical NIC required on the old desktop.
- Proxmox web UI can be reachable on the same L2 management segment even when the pfSense VM and DHCP are down, provided the client has a compatible static address/switch VLAN configuration.
- Existing pfSense XML and VLAN policies remain authoritative; migration is an interface/parent reassignment, not a full policy rebuild.

## Risks/mitigations

- Mis-tagging the LAN trunk or management VLAN can sever access. Use local console and direct same-segment management fallback.
- Misidentifying the installer management NIC can expose PVE upstream. Label physical cables and verify actual link/interface mapping.
- The host is a single failure domain for firewall/NAS/SIEM. Preserve the old firewall SSD, off-host backups and independent Calix Wi-Fi.
- Upstream Calix Wi-Fi does not route into internal LAN by default.

## Alternatives

- Third dedicated management NIC: better isolation; future hardware upgrade.
- WAN/LAN PCI passthrough: conflicts with shared management LAN port without third NIC.
- Bare-metal pfSense: simpler recovery but doesn't provide the desired virtualization infrastructure.

## Exit criteria

Management reachable from designated client with pfSense stopped; prohibited access from WAN/Streaming VLAN demonstrably denied; VM 100 auto-starts; current pfSense rules/DHCP/NAT/VLANs unchanged in function.
